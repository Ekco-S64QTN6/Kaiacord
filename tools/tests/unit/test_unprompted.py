"""The one system every unprompted post goes through: gate, label, send, cross-post."""
import asyncio
import random
import time
import types
from collections import deque

import pytest

from utils.core import unprompted as up

LABEL = "🧵 **Train of thought:**"


@pytest.fixture
def cfg(monkeypatch):
    """A config the test controls; anything unset falls back to the module default."""
    values = {"bluesky.enabled": True}

    class Cfg:
        max_memory_messages = 10

        def get(self, key, default=None):
            return values.get(key, default)

    monkeypatch.setattr(up, "_config", lambda: Cfg())
    up._last_label.clear()
    return values


def _state(**kw):
    s = types.SimpleNamespace(unprompted_date="", unprompted_count=0, unprompted_sources={},
                              unprompted_last_sent=0.0, channel_memory={})
    s.save = lambda: None

    def append_channel_turns(channel_id, turns, maxlen=None):
        from collections import deque
        s.channel_memory.setdefault(channel_id, deque(maxlen=maxlen)).extend(turns)
        return True
    s.append_channel_turns = append_channel_turns
    s.__dict__.update(kw)
    return s


# ── compose ────────────────────────────────────────────────────────────────
def test_a_single_post_is_label_then_text():
    assert up.compose("💬 **Passing thought:**", "hm.") == ["💬 **Passing thought:** hm."]


def test_a_thread_is_one_message_not_a_code_block_per_post():
    out = up.compose(LABEL, posts=["first.", "second.", "third."])
    assert out == [f"{LABEL} first.\n\nsecond.\n\nthird."]
    assert "```" not in out[0] and "[Thread" not in out[0]


def test_a_long_thread_splits_between_posts():
    out = up.compose(LABEL, posts=["a" * 900, "b" * 900, "c" * 900])
    assert all(len(m) <= 2000 for m in out)
    assert out[0].startswith(LABEL) and not out[1].startswith(LABEL)
    assert "".join(out).count("a" * 900) == 1


def test_a_post_longer_than_a_message_is_still_sent_whole():
    out = up.compose("", "word " * 600)
    assert all(len(m) <= 2000 for m in out)
    assert " ".join(m.strip() for m in out).split() == ("word " * 600).split()


def test_no_label_means_no_leading_space():
    assert up.compose("", "hey starkind.") == ["hey starkind."]


# ── labels ─────────────────────────────────────────────────────────────────
def test_render():
    assert up.render("🪡 Unspooling") == "🪡 **Unspooling:**"
    assert up.render("Plain") == "**Plain:**"
    assert up.render("") == ""


def test_an_observation_is_always_an_observation(cfg):
    for _ in range(20):
        assert up.pick_label("observation", "i used to think? what if? " * 50) == "💭 **Observation:**"


def test_an_absence_checkin_goes_out_unlabelled(cfg):
    assert up.pick_label("proactive", "hey, been a while.", source="absence") == ""


@pytest.mark.parametrize("kind, text, source, brief, expected", [
    ("proactive", "i used to think that was obvious. now i'm not so sure anymore.",
     "", "", "🪡 **Unspooling:**"),
    ("proactive", "hm.", "knowledge", "You recently read something related to: 'x'.",
     "🌀 **Down the rabbit hole:**"),
    ("proactive", "a thought.", "", "You recently changed your mind about 'x'.",
     "🪡 **Unspooling:**"),
    ("quip", "what if the whole thing is backwards? does anyone else see it? why do we?",
     "", "", "🦋 **Thinking out loud:**"),
])
def test_the_post_steers_the_label(cfg, kind, text, source, brief, expected):
    seen = [up.pick_label(kind, text, source=source, brief=brief, scope=str(i),
                          rng=random.Random(i)) for i in range(200)]
    assert seen.count(expected) > len(seen) / 2, (expected, set(seen))


def test_a_label_is_not_repeated_back_to_back(cfg):
    rng = random.Random(7)
    seen = [up.pick_label("quip", "hm.", scope="chan", rng=rng) for _ in range(300)]
    repeats = sum(a == b for a, b in zip(seen, seen[1:]))
    assert len(set(seen)) >= 3
    assert repeats < len(seen) * 0.35


def test_labels_only_come_from_the_kinds_own_list(cfg):
    allowed = {up.render(up.DEFAULT_LABELS[k]) for k in up.KIND_LABELS["quip"]}
    for i in range(200):
        assert up.pick_label("quip", "long " * 200, scope=str(i)) in allowed


def test_rotate_off_gives_the_home_label(cfg):
    cfg["unprompted.rotate"] = False
    assert up.pick_label("proactive", "i used to think…") == "☕ **Apropos of nothing:**"
    assert up.pick_label("thread", "x", posts=5) == "🧵 **Train of thought:**"


def test_a_retired_label_is_never_used(cfg):
    cfg["unprompted.labels.passing_thought"] = ""
    for i in range(200):
        assert up.pick_label("quip", "hm.", scope=str(i)) != "💬 **Passing thought:**"


def test_a_hand_set_legacy_prefix_is_still_honoured(cfg):
    cfg["quip.broadcast_prefix"] = "🎲 **Custom:**"
    assert up.pick_label("quip", "anything") == "🎲 **Custom:**"


# ── the gate ───────────────────────────────────────────────────────────────
def test_the_gate_is_shared_by_all_four_sources(cfg):
    cfg.update({"unprompted.max_per_day": 2, "unprompted.min_interval_minutes": 0})
    state = _state()
    now = time.time()
    up.record(state, now)
    up.record(state, now)
    for source in up.SOURCES:
        ok, why = up.gate(state, source, now)
        assert not ok and "daily limit 2/2" in why


def test_each_source_keeps_its_own_gap_and_says_how_long_is_left(cfg):
    """A quip must not spend the monologue's turn: 31 of 41 monologue posts
    were held by a gap another source had started."""
    cfg.update({"unprompted.max_per_day": 0, "unprompted.min_interval_minutes": 60,
                "unprompted.shared_gap_minutes": 10})
    state = _state()
    from datetime import datetime
    now = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    up.record(state, now, source="quip")
    ok, why = up.gate(state, "quip", now + 600)
    assert not ok and "50 min left of quip's 60 min gap" in why
    ok, why = up.gate(state, "monologue", now + 300)
    assert not ok and "5 min left of the 10 min gap between any two posts" in why
    assert up.gate(state, "monologue", now + 601)[0]
    assert up.gate(state, "quip", now + 3601)[0]


def test_a_source_can_have_its_own_gap_and_daily_limit(cfg):
    cfg.update({"unprompted.max_per_day": 16, "unprompted.min_interval_minutes": 45,
                "unprompted.shared_gap_minutes": 0,
                "unprompted.per_source.monologue.min_interval_minutes": 30,
                "unprompted.per_source.monologue.max_per_day": 2})
    state = _state()
    # Midday: from late evening, now + 70 minutes is tomorrow and the count resets.
    from datetime import datetime
    now = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    up.record(state, now, source="monologue")
    assert up.gate(state, "monologue", now + 31 * 60)[0]
    up.record(state, now + 31 * 60, source="monologue")
    ok, why = up.gate(state, "monologue", now + 70 * 60)
    assert not ok and "monologue's daily limit 2/2" in why
    assert up.gate(state, "quip", now + 70 * 60)[0]


def test_a_new_day_resets_the_count(cfg):
    cfg.update({"unprompted.max_per_day": 1, "unprompted.min_interval_minutes": 0})
    state = _state(unprompted_date="2000-01-01", unprompted_count=99)
    assert up.gate(state, "quip")[0]


def test_switches(cfg):
    cfg["unprompted.sources.monologue"] = False
    assert not up.gate(_state(), "monologue")[0]
    assert up.gate(_state(), "quip")[0]
    cfg["unprompted.enabled"] = False
    assert not any(up.gate(_state(), s)[0] for s in up.SOURCES)


def test_posting_hours(cfg):
    from datetime import datetime
    cfg.update({"unprompted.respect_quiet_hours": True,
                "unprompted.quiet_hour_start": 22, "unprompted.quiet_hour_end": 6})
    assert up.within_hours(datetime(2026, 9, 22, 23, 0))
    assert up.within_hours(datetime(2026, 9, 22, 3, 0))
    assert not up.within_hours(datetime(2026, 9, 22, 12, 0))
    cfg["unprompted.respect_quiet_hours"] = False
    assert up.within_hours(datetime(2026, 9, 22, 12, 0))


# ── sending ────────────────────────────────────────────────────────────────
class _Channel:
    id = 42

    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(text)


def _speak(monkeypatch, cfg, *, bluesky_on, manual=False, cross_post=True,
           posts=None, text="a thought.", state=None):
    calls = []

    async def fake_post(text):
        calls.append(("single", text))
        return True, "uri"

    async def fake_thread(chunks):
        calls.append(("thread", list(chunks)))
        return True, "uri"

    import utils.social.kaia_bluesky as bsky
    monkeypatch.setattr(bsky, "post_to_bluesky", fake_post)
    monkeypatch.setattr(bsky, "post_thread_to_bluesky", fake_thread)
    cfg["unprompted.bluesky.quip"] = bluesky_on
    cfg.update({"unprompted.max_per_day": 1, "unprompted.min_interval_minutes": 0})
    state = state or _state()
    ctx = types.SimpleNamespace(bot_state=state)
    channel = _Channel()
    result = asyncio.run(up.speak(ctx, channel, "quip", text, posts=posts,
                                  kind="thread" if posts else None,
                                  manual=manual, cross_post=cross_post))
    return result, channel, calls, state


def test_speak_sends_remembers_cross_posts_and_spends_the_allowance(monkeypatch, cfg):
    result, channel, calls, state = _speak(monkeypatch, cfg, bluesky_on=True)
    assert result.posted and result.bluesky is True
    assert channel.sent and channel.sent[0].endswith("a thought.")
    assert calls == [("single", "a thought.")]                 # no label on the feed
    assert list(state.channel_memory[42])[-1]["content"] == "a thought."
    assert state.unprompted_count == 1


def test_a_thread_goes_to_bluesky_as_a_thread(monkeypatch, cfg):
    result, _, calls, _ = _speak(monkeypatch, cfg, bluesky_on=True,
                                 posts=["one.", "two.", "three."])
    assert calls == [("thread", ["one.", "two.", "three."])]


def test_a_post_that_breaks_off_was_still_said(monkeypatch, cfg):
    """Part one was in the channel and nothing knew of it: said again an hour later."""
    monkeypatch.setattr(up, "compose", lambda label, text, posts: [f"{label} one", "two"])
    real = _Channel.send

    async def send(self, text):
        if self.sent:
            raise RuntimeError("503")
        await real(self, text)
    monkeypatch.setattr(_Channel, "send", send)
    kept = []
    monkeypatch.setattr(up, "said", lambda state, body: kept.append(body))
    result, channel, calls, state = _speak(monkeypatch, cfg, bluesky_on=True)
    assert result.posted and len(channel.sent) == 1 and state.unprompted_count == 1
    assert kept == ["one"] and calls == []        # only what was heard is remembered, and half a post goes nowhere else


def test_a_source_off_the_bluesky_list_stays_on_discord(monkeypatch, cfg):
    result, channel, calls, _ = _speak(monkeypatch, cfg, bluesky_on=False)
    assert result.posted and channel.sent and calls == [] and result.bluesky is None


def test_a_checkin_is_never_cross_posted(monkeypatch, cfg):
    _, _, calls, _ = _speak(monkeypatch, cfg, bluesky_on=True, cross_post=False)
    assert calls == []


def test_a_closed_gate_sends_nothing(monkeypatch, cfg):
    full = _state(unprompted_date=time.strftime("%Y-%m-%d"), unprompted_count=1)
    result, channel, calls, _ = _speak(monkeypatch, cfg, bluesky_on=True, state=full)
    assert not result.posted and "daily limit" in result.reason
    assert channel.sent == [] and calls == []


def test_a_manual_quip_skips_the_gate_and_spends_nothing(monkeypatch, cfg):
    full = _state(unprompted_date=time.strftime("%Y-%m-%d"), unprompted_count=1)
    result, channel, _, state = _speak(monkeypatch, cfg, bluesky_on=True,
                                       manual=True, state=full)
    assert result.posted and channel.sent and state.unprompted_count == 1


def test_descriptive_labels_are_only_worn_when_earned(cfg):
    """'Unspooling' on a post that questions nothing would stop meaning anything."""
    descriptive = {up.render(up.DEFAULT_LABELS[k]) for k in
                   ("unspooling", "rabbit_hole", "long_thought", "train_of_thought")}
    for kind in ("quip", "proactive", "monologue"):
        for i in range(300):
            label = up.pick_label(kind, "the servers were quiet today.", scope=f"{kind}{i}",
                                  rng=random.Random(i))
            assert label not in descriptive, (kind, label)


def test_a_mocked_config_can_never_reach_a_public_feed(monkeypatch):
    """A MagicMock config answers every key with something truthy. A test that
    mocked the config reached the real Bluesky posting function that way; a
    cross-post needs a literal `true`."""
    from unittest.mock import MagicMock
    monkeypatch.setattr(up, "_config", lambda: MagicMock())
    assert not up.cross_posts("quip")
    assert not up.cross_posts_x("quip")
    assert up.pick_label("quip", "x", rng=random.Random(1)).startswith(("💬", "☕", "🦋"))


def test_an_afterthought_wears_its_own_label():
    from utils.core import unprompted
    assert unprompted.compose(unprompted.pick_label("afterthought"), "actually, one more thing.") == [
        "🕰️ **Afterthought:** actually, one more thing."]


def test_the_overnight_log_is_posted_but_not_kept_as_one_of_her_turns(monkeypatch, cfg):
    """Held in channel history, its readings were copied into later replies."""
    cfg.update({"unprompted.max_per_day": 1, "unprompted.min_interval_minutes": 0})
    state = _state()
    channel = _Channel()
    result = asyncio.run(up.speak(types.SimpleNamespace(bot_state=state), channel, "overnight",
                                  "the planetary k index is 4.3."))
    assert result.posted and channel.sent
    assert not state.channel_memory.get(42)


def test_a_post_with_a_box_sends_the_box_and_no_label_line(monkeypatch, cfg):
    cfg.update({"unprompted.max_per_day": 1, "unprompted.min_interval_minutes": 0})
    sent = []

    class _Boxed(_Channel):
        async def send(self, content=None, embed=None):
            sent.append((content, embed))
    box = object()
    result = asyncio.run(up.speak(types.SimpleNamespace(bot_state=_state()), _Boxed(), "overnight",
                                  "the planetary k index is 4.3.", embed=box))
    assert result.posted and sent == [(None, box)]


def test_a_post_held_only_by_the_spacing_waits_its_turn(monkeypatch, cfg):
    """Nothing is silenced by the gap between posts: it queues, first come first
    served, and goes out when the gap is over."""
    cfg.update({"unprompted.max_per_day": 0, "unprompted.min_interval_minutes": 0,
                "unprompted.shared_gap_minutes": 10})
    clock = [1_000_000.0]
    monkeypatch.setattr(up.time, "time", lambda: clock[0])
    slept = []

    async def fake_sleep(s):
        slept.append(s)
        clock[0] += s
    monkeypatch.setattr("asyncio.sleep", fake_sleep)
    up._queue.clear()
    state, channel = _state(), _Channel()
    ctx = types.SimpleNamespace(bot_state=state)

    async def run():
        assert (await up.speak(ctx, channel, "quip", "first.")).posted
        a = await up.speak(ctx, channel, "monologue", "a thought.")
        b = await up.speak(ctx, channel, "proactive", "an opener.")
        assert a.queued and b.queued and "place 2" in b.reason
        # the proactive engine asking before it generates: allowed, it would only wait
        assert up.gate(state, "observation", waiting_ok=True)[0]
        assert not up.gate(state, "observation")[0]
        await up._drainer
    asyncio.run(run())
    assert [m.rsplit("** ", 1)[-1] for m in channel.sent] == ["first.", "a thought.", "an opener."]
    assert len(slept) == 2 and not up._queue



def test_send_guard_runs_when_a_queued_post_is_actually_delivered(monkeypatch, cfg):
    from contextlib import asynccontextmanager

    up._queue.clear()
    up._serving_now.clear()
    cfg.update({
        "unprompted.max_per_day": 0,
        "unprompted.min_interval_minutes": 0,
        "unprompted.shared_gap_minutes": 60,
    })
    state = _state(unprompted_last_sent=time.time())
    ctx = types.SimpleNamespace(bot_state=state)
    channel = _Channel()
    checks = []
    committed = []

    @asynccontextmanager
    async def guard(body):
        checks.append(body)
        yield True
        committed.append(body)

    queued = asyncio.run(
        up.speak(ctx, channel, "monologue", "queued thought.", send_guard=guard)
    )
    assert queued.queued is True
    assert checks == []

    monkeypatch.setattr(up, "shared_wait", lambda _state, _now=None: 0.0)
    state.unprompted_last_sent = 0.0
    asyncio.run(up._drain())
    assert checks == ["queued thought."]
    assert committed == ["queued thought."]
    assert channel.sent
    up._queue.clear()
    up._serving_now.clear()


def test_failed_discord_send_does_not_commit_the_send_guard(monkeypatch, cfg):
    from contextlib import asynccontextmanager

    cfg.update({
        "unprompted.max_per_day": 0,
        "unprompted.min_interval_minutes": 0,
    })
    state = _state()
    ctx = types.SimpleNamespace(bot_state=state)
    attempts = []
    committed = []

    class BrokenChannel(_Channel):
        async def send(self, text):
            attempts.append(text)
            raise RuntimeError("simulated Discord send failure")

    @asynccontextmanager
    async def guard(body):
        yield True
        committed.append(body)

    with pytest.raises(RuntimeError, match="simulated Discord send failure"):
        asyncio.run(
            up.speak(
                ctx,
                BrokenChannel(),
                "monologue",
                "never delivered.",
                send_guard=guard,
            )
        )

    assert attempts
    assert committed == []


def test_a_queued_post_that_fails_to_send_does_not_strand_the_rest(monkeypatch, cfg):
    """speak() raising inside the drainer ended it, and every post behind the
    failed one waited for something new to be queued."""
    up._queue.clear()
    up._serving_now.clear()
    monkeypatch.setattr(up, "shared_wait", lambda _state, _now=None: 0.0)
    sent = []

    async def fake_speak(_ctx, _channel, source, **_kw):
        if source == "monologue":
            raise RuntimeError("50013 Missing Permissions")
        sent.append(source)

    monkeypatch.setattr(up, "speak", fake_speak)
    ctx = types.SimpleNamespace(bot_state=_state())
    for source in ("monologue", "proactive"):
        up._queue.append({"source": source, "ctx": ctx, "channel": _Channel(), "kwargs": {},
                          "queued_at": time.time()})
    asyncio.run(up._drain())
    assert sent == ["proactive"] and not up._queue


def test_every_post_joins_one_list_of_her_recent_posts(monkeypatch, cfg):
    """What any source sends is kept in one list, oldest first, so the next
    post from a different source can see how the last ones opened."""
    state = _state(unprompted_recent=["it's funny how the light shifts."])
    _speak(monkeypatch, cfg, bluesky_on=False, text="the tank light is steady tonight.", state=state)
    _speak(monkeypatch, cfg, bluesky_on=False, manual=True, text="a manual one.", state=state)
    assert up.recent_posts(state) == ["it's funny how the light shifts.",
                                      "the tank light is steady tonight.", "a manual one."]
    for i in range(up.RECENT_POSTS + 3):
        up.said(state, f"post {i}.")
    assert len(up.recent_posts(state)) == up.RECENT_POSTS
    assert up.recent_posts(state)[-1] == f"post {up.RECENT_POSTS + 2}."


def test_her_recent_posts_survive_a_restart(tmp_path):
    from utils.infrastructure.system.bot_state import BotState
    path = tmp_path / "bot_state.json"
    s = BotState(state_file=str(path))
    up.said(s, "it's funny how the light shifts.")
    s.save()
    s.close()
    again = BotState(state_file=str(path))
    try:
        assert up.recent_posts(again) == ["it's funny how the light shifts."]
    finally:
        again.close()


def test_the_days_posts_are_spread_over_the_day(cfg):
    """Every one of a day's 32 posts was out by 15:12, and she was silent all
    evening. A post waits while the day is ahead of an even share of its limit."""
    from datetime import datetime
    cfg.update({"unprompted.max_per_day": 32, "unprompted.min_interval_minutes": 0,
                "unprompted.shared_gap_minutes": 0})
    morning = datetime(2026, 12, 6, 6, 0).timestamp()           # a quarter of the day
    state = _state()
    for _ in range(8 + up.PACE_SLACK):
        assert up.gate(state, "quip", morning)[0]
        up.record(state, morning, source="quip")
    ok, why = up.gate(state, "quip", morning)
    assert not ok and "ahead of the day's pace" in why and f"{8 + up.PACE_SLACK} of 32" in why
    assert up.gate(state, "quip", datetime(2026, 12, 6, 7, 0).timestamp())[0]
    evening = datetime(2026, 12, 6, 23, 30).timestamp()
    state.unprompted_count = 31
    assert up.gate(state, "quip", evening)[0]


@pytest.mark.parametrize("source", ["letter", "overnight", "correction"])
def test_a_post_with_an_hour_of_its_own_is_not_held_by_the_pace(cfg, source):
    """The Sunday letter has three hours in the week: held as "ahead of the day's
    pace" through all of them, two weeks running, it was never posted. The daily
    limit still holds it."""
    from datetime import datetime
    cfg.update({"unprompted.max_per_day": 32, "unprompted.min_interval_minutes": 0,
                "unprompted.shared_gap_minutes": 0})
    sunday = datetime(2026, 12, 20, 11, 5).timestamp()
    state = _state(unprompted_date="2026-12-20", unprompted_count=up.pace_room(32, sunday))
    assert "pace" in up.gate(state, "quip", sunday)[1]
    assert up.gate(state, source, sunday) == (True, "")
    state.unprompted_count = 32
    assert "daily limit" in up.gate(state, source, sunday)[1]


def test_the_pace_follows_the_posting_hours_when_they_are_kept(cfg):
    from datetime import datetime
    cfg.update({"unprompted.respect_quiet_hours": True, "unprompted.quiet_hour_start": 9,
                "unprompted.quiet_hour_end": 21})
    assert up.pace_room(12, datetime(2026, 12, 6, 9, 0).timestamp()) == up.PACE_SLACK
    assert up.pace_room(12, datetime(2026, 12, 6, 15, 0).timestamp()) == 6 + up.PACE_SLACK
    assert up.pace_room(12, datetime(2026, 12, 6, 21, 0).timestamp()) == 12
    assert up.pace_room(0) is None


def test_two_simultaneous_sends_cannot_spend_the_last_daily_post_twice(cfg):
    cfg.update({"unprompted.max_per_day": 1, "unprompted.min_interval_minutes": 0,
                "unprompted.shared_gap_minutes": 0})
    state = _state()
    ctx = types.SimpleNamespace(bot_state=state)

    class Slow(_Channel):
        async def send(self, text):
            await asyncio.sleep(0)
            self.sent.append(text)

    channel = Slow()

    async def run():
        return await asyncio.gather(
            up.speak(ctx, channel, "monologue", "a thought.", cross_post=False),
            up.speak(ctx, channel, "observation", "a conversation.", cross_post=False))

    results = asyncio.run(run())
    assert sum(r.posted for r in results) == state.unprompted_count == len(channel.sent) == 1
    assert "daily limit" in results[1].reason


def test_the_provided_clock_controls_the_whole_gate(cfg):
    from datetime import datetime
    cfg.update({"unprompted.respect_quiet_hours": True, "unprompted.quiet_hour_start": 9,
                "unprompted.quiet_hour_end": 21})
    assert up.gate(_state(), "quip", datetime(2026, 12, 5, 12).timestamp())[0]
    assert not up.gate(_state(), "quip", datetime(2026, 12, 5, 22).timestamp())[0]


def test_a_line_somebody_said_is_not_a_rabbit_hole(cfg):
    """"apparently" in a remembered line made it something she had been reading up on."""
    text = "ekco said the bridge is apparently older than the town. i keep thinking about that."
    assert "rabbit_hole" not in up._leans("opener", text, "personal_memory", "", 1)
    read = "i was reading about the bridge. it's older than the town."
    assert up._leans("opener", read, "idle_curiosity", "", 1).get("rabbit_hole")
    for source in up.FROM_THE_SERVER:
        assert "rabbit_hole" not in up._leans("opener", read, source, "", 1)
