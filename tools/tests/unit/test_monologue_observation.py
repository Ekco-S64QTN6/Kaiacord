"""The inner monologue observes her Discord server — and only that.

For a day and a half every thought she had was about one stranger from an
outside conversation: twenty consecutive `channel_observation` entries, all
opening "i wonder if bradzax". Three separate defects stacked up to produce it,
and each is pinned here.
"""
import asyncio

import pytest

from utils.core.kaia_monologue import InnerMonologue


@pytest.fixture(autouse=True)
def _own_thought_log(monkeypatch, tmp_path):
    """What she last thought about is read from her log: each test has its own."""
    monkeypatch.setattr(InnerMonologue, "LOG_PATH", tmp_path / "monologue.jsonl")


class _FakeOllama:
    """Records the prompt it was handed instead of generating."""

    def __init__(self):
        self.prompts = []

    async def chat(self, **kwargs):
        self.prompts.append(kwargs["messages"][0]["content"])
        return {"message": {"content": "i notice the room has gone quiet."}}


class _BotState:
    pass


def _turns(*rows):
    """rows of (name, text, when, external) -> channel_memory turn dicts."""
    out = []
    for name, text, when, external in rows:
        turn = {"role": "user", "content": f"{name}: {text}", "timestamp": when}
        if external:
            turn["external"] = external
        out.append(turn)
    return out


def _observe(monologue, channel_memory):
    monologue._last_generated = 0
    ollama = _FakeOllama()
    asyncio.run(monologue.generate_thought(
        channel_memory=channel_memory, bot_state=_BotState(),
        ollama_client=ollama, chat_model="test-model"))
    return ollama.prompts[0] if ollama.prompts else None


def test_outside_conversations_are_not_mistaken_for_her_discord_server():
    """`channel_memory` is shared, and outside conversations are seeded into it
    under a key from `conversation_channel_id`, a plain int (crc32 % 10**10) —
    indistinguishable from a channel by its key, with turns formatted exactly
    like Discord ones.
    """
    channel_memory = {
        "1462239450691145924": _turns(("Ekco", "the reindex finished", 1000.0, None)),
        "222746109": _turns(("bradzax", "kids today have no idea", 2000.0, "agents:moltbook")),
        "1592286285": _turns(("bradzax", "back in ninety eight", 3000.0, "agents:moltbook")),
    }
    prompt = _observe(InnerMonologue(), channel_memory)
    assert prompt is not None
    assert "bradzax" not in prompt.lower(), "an outside poster reached the monologue"
    assert "reindex finished" in prompt


def test_the_window_is_the_most_recent_across_channels():
    """The tail was taken from a dict-order concatenation with no sort.

    Whichever channel was inserted last supplied every one of the final eight
    lines regardless of when those messages arrived.
    """
    channel_memory = {
        "111111111111111111": _turns(("Ekco", "newest thing", 9000.0, None)),
        "222222222222222222": _turns(("Starkind", "ancient thing", 10.0, None)),
    }
    prompt = _observe(InnerMonologue(), channel_memory)
    newest, ancient = prompt.index("newest thing"), prompt.index("ancient thing")
    assert ancient < newest, "messages were not ordered by time"


def test_an_unchanged_window_is_not_observed_twice():
    """The guard compared message *count*, not content.

    An unchanged conversation whose count shifted by one was re-observed as
    though it were new, which is how the same stale window produced another
    thought about it every fifteen minutes.
    """
    monologue = InnerMonologue()
    window = {"111111111111111111": _turns(
        ("Ekco", "one", 1.0, None), ("Ekco", "two", 2.0, None))}
    assert _observe(monologue, window) is not None
    assert _observe(monologue, window) is None, "re-observed identical content"


def test_a_restart_does_not_bring_the_same_thought_again():
    """What she last thought about was kept in memory only, so each restart had
    her think, and post, the same thing about the same conversation."""
    window = {"111111111111111111": _turns(("Ekco", "one", 1.0, None), ("Ekco", "two", 2.0, None))}
    assert _observe(InnerMonologue(), window) is not None
    assert _observe(InnerMonologue(), window) is None, "thought about again after a restart"
    window["111111111111111111"] += _turns(("Ekco", "three", 3.0, None))
    assert _observe(InnerMonologue(), window) is not None, "a new message is worth a thought"


def test_a_thought_about_the_room_is_asked_for_one_kind_at_a_time():
    """Offered "what you know of it, like or dislike, or would want to find out", the model
    nearly always took the last, and her thoughts all began "i wonder"."""
    from utils.core.kaia_monologue import ROOM_KINDS
    monologue, asked = InnerMonologue(), []
    for n in range(40):
        prompt = _observe(monologue, {"111111111111111111": _turns(("Ekco", f"message {n}", float(n + 1), None))})
        kinds = [k for k in ROOM_KINDS if k in prompt]
        assert len(kinds) == 1, kinds
        asked += kinds
    assert set(asked) == set(ROOM_KINDS)
    assert all(a != b for a, b in zip(asked, asked[1:])), "the same kind twice running"


def test_a_damaged_thought_log_does_not_stop_her_thinking():
    InnerMonologue.LOG_PATH.write_text('{"window": \n[]\n{"thought": "older, with no window"}\n', encoding="utf-8")
    window = {"111111111111111111": _turns(("Ekco", "one", 1.0, None))}
    assert _observe(InnerMonologue(), window) is not None


def test_different_content_of_the_same_length_is_observed():
    """The other half of the same defect: equal counts were treated as 'no new
    activity', so a whole conversation could pass unnoticed."""
    monologue = InnerMonologue()
    first = {"111111111111111111": _turns(
        ("Ekco", "one", 1.0, None), ("Ekco", "two", 2.0, None))}
    second = {"111111111111111111": _turns(
        ("Ekco", "three", 3.0, None), ("Ekco", "four", 4.0, None))}
    assert _observe(monologue, first) is not None
    assert _observe(monologue, second) is not None, "same count, new content, skipped"


def test_typographic_punctuation_is_folded_to_plain_english():
    """`monologue_log.jsonl` read "bradzax\\u2019s".

    The model reaches for curly quotes, em dashes and a single-glyph ellipsis;
    nothing folded them, and `json.dumps` escapes any non-ASCII, so the log and
    anything echoing it showed escapes instead of English.
    """
    import json

    from utils.core.sanitizer import to_plain_english

    raw = "i wonder if bradzax’s “nostalgia” — late ’90s … is a defence"
    plain = to_plain_english(raw)

    assert "'" in plain and "’" not in plain
    assert '"' in plain and "“" not in plain
    assert "-" in plain and "—" not in plain
    assert "..." in plain and "…" not in plain
    # and it survives a JSON round trip without escapes
    assert "\\u" not in json.dumps(plain)


def test_normalisation_leaves_real_words_alone():
    """Deliberately narrow: folding accents would mangle somebody's name."""
    from utils.core.sanitizer import to_plain_english

    assert to_plain_english("café naïve Ekco") == "café naïve Ekco"
    assert to_plain_english("") == ""
    assert to_plain_english("plain ascii stays put") == "plain ascii stays put"


def test_the_monologue_normalises_what_it_stores():
    """The fold has to happen where the thought is made, not at each consumer."""
    import inspect

    from utils.core import kaia_monologue

    # Every thought, about the room or about her own day, is made in _generate.
    src = inspect.getsource(kaia_monologue.InnerMonologue._generate)
    assert "to_plain_english" in src, "the thought is stored unnormalised"




def test_legacy_untagged_outside_turns_are_still_excluded():
    """The `external` marker only covers turns seeded after it was added.

    Turns persisted before it carry no marker, which is how a thought about an
    outside poster ("i wonder if bradzax is intentionally trying to trigger
    reiwa") reached the log hours afterwards. Asking Discord whether the
    channel exists covers those; a crc32 conversation id can never resolve.
    """
    import asyncio

    from utils.core.kaia_monologue import InnerMonologue

    channel_memory = {
        # real snowflake, resolves
        "1462239450691145924": [
            {"role": "user", "content": "Ekco: the reindex finished",
             "timestamp": 1000.0}],
        # legacy outside thread: pseudo-id, and crucially NO external marker
        "1592286285": [
            {"role": "user", "content": "Reiwa: probably meant 1952",
             "timestamp": 2000.0}],
    }
    resolver = lambda cid: str(cid) == "1462239450691145924"

    captured = {}

    class _Fake:
        async def chat(self, **kwargs):
            captured["prompt"] = kwargs["messages"][0]["content"]
            return {"message": {"content": "i notice it is quiet."}}

    class _State:
        pass

    monologue = InnerMonologue()
    monologue._last_generated = 0
    asyncio.run(monologue.generate_thought(
        channel_memory=channel_memory, bot_state=_State(),
        ollama_client=_Fake(), chat_model="test-model",
        is_discord_channel=resolver))

    prompt = captured["prompt"]
    assert "reindex finished" in prompt
    assert "Reiwa" not in prompt, "an untagged outside turn still reached the monologue"




def test_monologue_skips_channel_when_discord_identity_check_raises():
    """A failed channel lookup must not turn legacy/private memory into a
    public observation prompt."""
    import asyncio

    from utils.core.kaia_monologue import InnerMonologue

    class FailingResolver:
        def __call__(self, _channel_id):
            raise RuntimeError("cache unavailable")

    class FakeOllama:
        def __init__(self):
            self.calls = 0

        async def chat(self, **_kwargs):
            self.calls += 1
            return {"message": {"content": "i notice the room is quiet."}}

    memory = {
        "1462239450691145924": [
            {"role": "user", "content": "Ekco: this should remain private",
             "timestamp": 2000.0},
        ],
    }
    client = FakeOllama()
    monologue = InnerMonologue()
    monologue._last_generated = 0

    result = asyncio.run(monologue.generate_thought(
        channel_memory=memory,
        bot_state=object(),
        ollama_client=client,
        chat_model="test-model",
        is_discord_channel=FailingResolver(),
    ))

    assert result is None
    assert client.calls == 0




def test_only_the_absence_checkin_goes_out_unlabelled(monkeypatch):
    """A target identifies whose memory an opener uses. Only absence changes the label."""
    from unittest.mock import AsyncMock
    from utils.core.kaia_proactive import SOURCE_WEIGHTS, ProactiveTrigger
    from utils.social import kaia_bluesky, kaia_social_responder

    post = AsyncMock(return_value=(True, "ok"))
    monkeypatch.setattr(kaia_bluesky, "post_to_bluesky", post)
    monkeypatch.setattr(kaia_social_responder, "load_persona_async", AsyncMock(return_value=""))

    async def dispatch(manager):
        manager.ctx.bot.get_channel.return_value = manager.ctx.bot.get_all_channels()[0]
        manager.ctx.ollama_client = None
        manager.proactive_engine.generate_opener = AsyncMock(return_value="been a while.")
        return await manager._dispatch_proactive(ProactiveTrigger(source, 7, "", target_user="Cara"))

    assert "absence" not in SOURCE_WEIGHTS
    for source in (*SOURCE_WEIGHTS, "absence"):
        ok, sent = _run(dispatch, {"unprompted.rotate": False, "bluesky.enabled": True,
                                   "unprompted.bluesky.proactive": True})
        assert ok and len(sent) == 1
        assert sent[0].endswith("been a while.") and ("**" in sent[0]) == (source != "absence")
    post.assert_not_awaited()


def test_every_broadcast_gate_field_survives_a_restart():
    """`BotState` names each persisted field in three places — the attribute,
    `load()` and `save()`. The monologue's own gate fields were once in none of
    them, so she aired a thought two minutes after every restart against a
    90-minute minimum. The shared unprompted gate is the one left; check it.
    """
    import inspect

    from utils.infrastructure.system.bot_state import BotState

    src = inspect.getsource(BotState)
    missing = [f"{f} ({src.count(f)} mention(s), needs 3)"
               for f in ("unprompted_last_sent", "unprompted_count", "unprompted_date")
               if src.count(f) < 3]
    assert not missing, f"broadcast gate fields not round-tripped: {missing}"


def test_the_unprompted_gate_actually_round_trips(tmp_path):
    """The source check above cannot see a typo'd key string. This writes the
    state, reads it back from disk, and compares — through the constructor
    argument, never the live memory/bot_state.json.
    """
    import json

    from utils.infrastructure.system.bot_state import BotState

    path = tmp_path / "bot_state.json"
    s = BotState(state_file=str(path))
    s.unprompted_last_sent = 1234.5
    s.unprompted_count = 4
    s.unprompted_date = "2026-09-21"
    s.save()
    # save() offloads the write to a single-worker executor; wait for it.
    s.close()

    raw = json.loads(path.read_text()) if path.exists() else {}
    assert raw.get("unprompted_last_sent") == 1234.5, f"not written to disk: {sorted(raw)[:12]}"
    assert raw.get("unprompted_count") == 4
    assert raw.get("unprompted_date") == "2026-09-21"


# ── Posting through the shared unprompted system ────────────────────────────
def _manager(config_values, sent):
    """A CoreTaskManager wired to a fake #kaia-opolis and a controlled config."""
    import types
    from unittest.mock import MagicMock

    from utils.core import unprompted
    from utils.core.background_tasks import CoreTaskManager

    class Channel:
        id = 7
        name = "kaia-opolis"

        async def send(self, text):
            sent.append(text)

        def typing(self):
            class _T:
                async def __aenter__(self): return None
                async def __aexit__(self, *a): return False
            return _T()

    manager = CoreTaskManager.__new__(CoreTaskManager)
    state = types.SimpleNamespace(unprompted_date="", unprompted_count=0,
                                  unprompted_last_sent=0.0, channel_memory={},
                                  is_generating=False, boot_complete=True)
    state.save = lambda: None
    state.append_channel_turns = lambda cid, turns, maxlen=None: \
        state.channel_memory.setdefault(cid, []).extend(turns) or True
    manager.ctx = types.SimpleNamespace(bot=MagicMock(), bot_state=state)
    manager.proactive_engine = MagicMock()
    manager.proactive_engine.has_recent_duplicate_opener.return_value = False

    class Cfg:
        max_memory_messages = 10

        @staticmethod
        def get(key, default=None):
            return config_values.get(key, default)

    channel = Channel()
    manager.ctx.bot.get_all_channels.return_value = [channel]
    return manager, channel, Cfg


def _run(coro_fn, config_values):
    import asyncio
    from unittest.mock import patch

    from utils.core import unprompted

    sent = []
    manager, channel, cfg = _manager(config_values, sent)
    with patch.object(unprompted, "_config", lambda: cfg), \
         patch("discord.utils.get", return_value=channel), \
         patch("asyncio.sleep", _instant):
        result = asyncio.run(coro_fn(manager))
    return result, sent


async def _instant(*_a, **_k):
    return None


def test_the_digest_is_what_gets_sent():
    """Three runs logged "Observation digest broadcast to chat" and none of
    them spoke the observation: the digest went to `generate_opener` as hidden
    context and the one-liner that came back was sent instead. The summary is
    the point of generating it, so the summary is what gets sent — under the
    Observation label, which it always wears."""
    digest = "I noticed they were arguing about AI regulation and online cults."
    ok, sent = _run(lambda m: m._broadcast_observation_digest(digest, 1.0),
                    {"unprompted.min_interval_minutes": 0})
    assert ok is True
    assert sent == [f"💭 **Observation:** {digest}"]


def test_the_monologue_and_the_digest_switch_independently():
    """Silencing a thought every fifteen minutes must not silence a few
    considered summaries a day, or the other way round."""
    cfg = {"unprompted.sources.monologue": False, "unprompted.min_interval_minutes": 0}
    ok, sent = _run(lambda m: m._broadcast_monologue("a thought."), cfg)
    assert ok is False and sent == []
    ok, sent = _run(lambda m: m._broadcast_observation_digest("a summary.", 1.0), cfg)
    assert ok is True and sent


def test_a_late_night_thought_is_not_withheld_unless_asked():
    """23:48 thoughts were generated, logged and silently dropped because the
    monologue obeyed a 09:00-22:00 window nobody had chosen for it. The window
    is one opt-in setting for everything unprompted now."""
    from datetime import datetime
    from unittest.mock import patch

    base = {"unprompted.sources.monologue": True, "unprompted.min_interval_minutes": 0,
            "unprompted.quiet_hour_start": 9, "unprompted.quiet_hour_end": 22}
    with patch("utils.core.unprompted.datetime") as dt:
        dt.now.return_value = datetime(2026, 9, 20, 23, 48)
        dt.fromtimestamp = datetime.fromtimestamp
        ok, _ = _run(lambda m: m._broadcast_monologue("a late thought."),
                     {**base, "unprompted.respect_quiet_hours": False})
        assert ok is True, "a thought at 23:48 was withheld"
        ok, _ = _run(lambda m: m._broadcast_monologue("a late thought."),
                     {**base, "unprompted.respect_quiet_hours": True})
        assert ok is False, "the opt-in posting hours no longer apply"


def test_the_opener_is_labelled_but_a_checkin_is_not():
    """An opener that arrives bare reads as a remark aimed at whoever spoke
    last. An absence check-in is the exception: it is addressed to a named
    person, so a musing label would misdescribe it — and keying that on
    `target_user` silenced the label on most openers, since three other
    sources set it to the person the thought is *about*."""
    import types
    from unittest.mock import AsyncMock, MagicMock

    def dispatch(trigger_type):
        async def go(manager):
            manager.ctx.bot.get_channel.return_value = _CHANNEL
            manager.proactive_engine.generate_opener = AsyncMock(return_value="been a while.")
            manager.ctx.ollama_client = MagicMock()
            trigger = types.SimpleNamespace(channel_id=7, trigger_type=trigger_type,
                                            context="", target_user="starkind",
                                            content_id="")
            from unittest.mock import patch
            with patch("utils.social.kaia_social_responder.load_persona_async",
                       AsyncMock(return_value="")):
                return await manager._dispatch_proactive(trigger)
        return go

    global _CHANNEL
    sent = []

    class _Ch:
        id = 7
        guild = object()

        async def send(self, text):
            sent.append(text)

        def typing(self):
            class _T:
                async def __aenter__(self): return None
                async def __aexit__(self, *a): return False
            return _T()

    _CHANNEL = _Ch()
    ok, _ = _run(dispatch("conversation_followup"), {"unprompted.min_interval_minutes": 0,
                                                     "unprompted.rotate": False})
    assert ok and sent[-1] == "☕ **Apropos of nothing:** been a while."
    ok, _ = _run(dispatch("absence"), {"unprompted.min_interval_minutes": 0})
    assert ok and sent[-1] == "been a while."


_CHANNEL = None


def test_a_failed_thought_is_retried_on_the_same_conversation():
    """The window was marked as thought about before the model was called, so
    one timeout meant that conversation was never thought about at all."""
    import asyncio
    from collections import deque

    from utils.core.kaia_monologue import InnerMonologue

    calls = {"n": 0}

    class Flaky:
        async def chat(self, **_):
            calls["n"] += 1
            if calls["n"] == 1:
                raise asyncio.TimeoutError()
            return {"message": {"content": "i notice ekco keeps coming back to the same bug."}}

    memory = {1: deque([{"role": "user", "content": "Ekco: the cron job failed again",
                         "timestamp": 1.0}])}
    mono = InnerMonologue()
    first = asyncio.run(mono.generate_thought(memory, None, Flaky(), "m"))
    second = asyncio.run(mono.generate_thought(memory, None, Flaky(), "m"))
    assert first is None and second and "bug" in second


def test_the_digest_may_only_quote_what_was_said():
    """The digest is posted as her observation of real people."""
    from utils.core.background_tasks import CoreTaskManager as M
    conv = "Ekco: i think the rover’s   wheels are toast\nStarkind: Nala knocked the plant over again"
    assert M._unverified_quotes('Ekco said "I think the rover\'s wheels are toast."', conv) == []
    assert M._unverified_quotes('Starkind said "Nala is a menace".', conv) == ["Nala is a menace"]
    assert M._unverified_quotes("They were on about rovers and cats.", conv) == []


def test_short_and_single_quoted_spans_are_validated():
    from utils.core.background_tasks import CoreTaskManager as M

    conversation = "Ekco: yes, that is correct."
    for digest, expected in (
        ('He answered "no".', ["no"]),
        ("He answered 'no'.", ["no"]),
        ("He answered ‘no’.", ["no"]),
        ('He answered "ok".', ["ok"]),
    ):
        assert M._unverified_quotes(digest, conversation) == expected


def test_single_quoted_contractions_do_not_split_the_quote():
    from utils.core.background_tasks import CoreTaskManager as M

    conversation = "Ekco: I don't know whether it worked."
    assert M._unverified_quotes("He said 'I don't know'.", conversation) == []


def test_valid_substring_quote_must_come_from_one_speaker_turn():
    from utils.core.background_tasks import CoreTaskManager as M

    conversation = (
        "Ekco: we should deploy after the review\\n"
        "Starkind: tomorrow is probably safer"
    )
    assert M._unverified_quotes('She quoted "deploy after the review".', conversation) == []
    assert M._unverified_quotes(
        'She fabricated "review Starkind: tomorrow is probably safer".',
        conversation,
    ) == ["review Starkind: tomorrow is probably safer"]


def test_the_monologue_attributes_only_what_the_speaker_typed(monkeypatch):
    import asyncio, time
    from types import SimpleNamespace
    from utils.core.kaia_monologue import InnerMonologue
    prompts = []

    async def chat(model, messages, options, keep_alive):
        prompts.append(messages[0]["content"])
        return {"message": {"content": "people keep quoting each other lately."}}

    async def guard(model_name, priority, coro, task_id):
        return await (coro() if callable(coro) else coro)
    from utils.infrastructure.gpu import gpu_manager
    monkeypatch.setattr(gpu_manager.gpu_memory_manager, "run_with_gpu_guard", guard)
    memory = {1: [{"role": "user", "timestamp": time.time(),
                   "content": "Ekco: [REPLYING_TO]\nBrad: the moon is made of cheese\n"
                              "[USER_MESSAGE]\nwhat do you make of this?"}]}
    asyncio.run(InnerMonologue().generate_thought(memory, None, SimpleNamespace(chat=chat), "m"))
    assert "Ekco: what do you make of this?" in prompts[0]
    assert "cheese" not in prompts[0]


def test_she_sees_a_whole_message_and_a_marked_cut_past_the_cap():
    """Cut at 120 characters, "...and interact with llm systems" reached the
    model as "...and interact with l". She posted it as a quote, then explained
    it as a user named "l"."""
    said = ("Both have good points, the question demands more research for sure, i prefer to punt "
            "on the question and interact with llm systems as I more could be going on under the "
            "hood than we currently understand and to be kind, polite, respectful")
    prompt = _observe(InnerMonologue(), {"111111111111111111": _turns(("Ekco", said, 1.0, None))})
    assert f"Ekco: {said}\n" in prompt

    long = " ".join([said] * 4)
    prompt = _observe(InnerMonologue(), {"111111111111111111": _turns(("Ekco", long, 2.0, None))})
    line = next(l for l in prompt.splitlines() if l.startswith("Ekco: "))[len("Ekco: "):]
    assert line.endswith("…") and long.startswith(line[:-1]) and long[len(line) - 1] == " "


def test_excerpt_never_ends_mid_word():
    from utils.core.sanitizer import excerpt
    assert excerpt("short enough", 50) == "short enough"
    assert excerpt("one two three four", 12) == "one two…"
    assert excerpt("x" * 40, 10) == "x" * 9 + "…"


def test_a_direct_message_never_reaches_a_thought():
    turns = _turns(("Starkind", "this is private, between us", 5.0, None))
    for t in turns:
        t["private"] = True
    prompt = _observe(InnerMonologue(), {"111111111111111111": turns})
    assert prompt is None or "between us" not in prompt



def test_a_fabricated_quote_gets_one_quote_free_retry_and_is_revalidated():
    import asyncio
    from utils.core.background_tasks import CoreTaskManager as M

    conversation = "Ekco: the rover is still losing its left wheel\nStarkind: the cat knocked over the plant"
    calls = []

    async def retry():
        calls.append("retry")
        return "i keep thinking about how both problems are really about things coming loose."

    recovered, did_retry, remaining = asyncio.run(M._recover_unverified_digest(
        'i keep thinking about "the rover is doomed" and the cat.', conversation, retry
    ))

    assert calls == ["retry"]
    assert did_retry is True
    assert remaining == []
    assert recovered == "i keep thinking about how both problems are really about things coming loose."
    assert M._unverified_quotes(recovered, conversation) == []


def test_a_quote_free_retry_that_still_fabricates_a_quote_is_rejected():
    import asyncio
    from utils.core.background_tasks import CoreTaskManager as M

    conversation = "Ekco: the rover is still losing its left wheel"
    calls = []

    async def retry():
        calls.append("retry")
        return 'i keep thinking about "mission control gave up".'

    recovered, did_retry, remaining = asyncio.run(M._recover_unverified_digest(
        'i keep thinking about "the rover is doomed".', conversation, retry
    ))

    assert calls == ["retry"]
    assert did_retry is True
    assert recovered is None
    assert remaining == ["mission control gave up"]


def test_a_valid_digest_does_not_spend_a_retry():
    import asyncio
    from utils.core.background_tasks import CoreTaskManager as M

    async def should_not_run():
        raise AssertionError("a valid digest must not be regenerated")

    result, did_retry, remaining = asyncio.run(M._recover_unverified_digest(
        "i keep thinking about the rover's loose wheel.", "Ekco: rover wheel is loose", should_not_run
    ))
    assert result == "i keep thinking about the rover's loose wheel."
    assert did_retry is False
    assert remaining == []



def test_observation_digest_is_suppressed_when_recent_proactive_opener_matches(
    tmp_path, monkeypatch
):
    import asyncio
    from unittest.mock import patch
    from utils.core import unprompted
    import utils.core.kaia_proactive as proactive
    from utils.core.kaia_proactive import ProactiveEngine

    digest = "I noticed the same failure pattern across the deployment logs today."
    monkeypatch.setattr(
        proactive, "DIVERSITY_LOG_PATH", str(tmp_path / "proactive_topics.json")
    )
    sent = []
    manager, channel, cfg = _manager(
        {"unprompted.min_interval_minutes": 0,
         "unprompted.shared_gap_minutes": 0}, sent
    )
    manager.proactive_engine = ProactiveEngine.__new__(ProactiveEngine)
    manager.proactive_engine.record_broadcast_sent(digest, channel.id, "proactive")

    with patch.object(unprompted, "_config", lambda: cfg):
        with patch("discord.utils.get", return_value=channel):
            with patch("asyncio.sleep", _instant):
                result = asyncio.run(
                    manager._broadcast_observation_digest(digest, 1.0)
                )

    assert result is False
    assert sent == []


def test_monologue_broadcast_records_signature_for_later_proactive_dispatch(
    tmp_path, monkeypatch
):
    import asyncio
    from unittest.mock import patch
    from utils.core import unprompted
    import utils.core.kaia_proactive as proactive
    from utils.core.kaia_proactive import ProactiveEngine

    thought = "The afternoon rain changed the way the station sounded outside."
    monkeypatch.setattr(
        proactive, "DIVERSITY_LOG_PATH", str(tmp_path / "proactive_topics.json")
    )
    sent = []
    manager, channel, cfg = _manager(
        {"unprompted.min_interval_minutes": 0,
         "unprompted.shared_gap_minutes": 0}, sent
    )
    manager.proactive_engine = ProactiveEngine.__new__(ProactiveEngine)

    with patch.object(unprompted, "_config", lambda: cfg):
        with patch("discord.utils.get", return_value=channel):
            with patch("asyncio.sleep", _instant):
                result = asyncio.run(manager._broadcast_monologue(thought))

    assert result is True
    assert manager.proactive_engine.has_recent_duplicate_opener(thought, channel.id)


def test_successful_cross_source_broadcasts_share_the_configured_dedupe_window(
    tmp_path, monkeypatch
):
    import asyncio
    from unittest.mock import patch
    from utils.core import unprompted
    import utils.core.kaia_proactive as proactive
    from utils.core.kaia_proactive import ProactiveEngine

    shared = "The server was quiet, and the radio carried a faint repeating tone."
    monkeypatch.setattr(
        proactive, "DIVERSITY_LOG_PATH", str(tmp_path / "proactive_topics.json")
    )
    sent = []
    manager, channel, cfg = _manager(
        {"unprompted.min_interval_minutes": 0,
         "unprompted.shared_gap_minutes": 0}, sent
    )
    manager.proactive_engine = ProactiveEngine.__new__(ProactiveEngine)

    async def run_broadcasts():
        with patch.object(unprompted, "_config", lambda: cfg):
            with patch("discord.utils.get", return_value=channel):
                with patch("asyncio.sleep", _instant):
                    first = await manager._broadcast_monologue(shared)
                    second = await manager._broadcast_observation_digest(shared, 2.0)
        return first, second

    first, second = asyncio.run(run_broadcasts())
    assert first is True
    assert second is False
    assert len(sent) == 1



def test_unterminated_quote_is_not_accepted_as_unvalidated_text():
    from utils.core.background_tasks import CoreTaskManager as M

    # The words after the opening delimiter were genuinely spoken, but an
    # unclosed quote is malformed and must not bypass quote-format validation.
    conversation = "Ekco: the system is safe"
    assert M._unverified_quotes(
        'He said "the system is safe', conversation
    ) == ["the system is safe"]
    assert M._unverified_quotes('He said "', conversation) == ["[unterminated quote]"]


def test_a_digest_with_no_names_still_stays_in_the_server(monkeypatch):
    from unittest.mock import AsyncMock
    from utils.social import kaia_bluesky
    from utils.core import unprompted
    monkeypatch.setattr(unprompted, "names_in", lambda *args: [])
    send = AsyncMock(return_value=(True, "ok"))
    monkeypatch.setattr(kaia_bluesky, "post_to_bluesky", send)
    ok, sent = _run(lambda m: m._broadcast_observation_digest("The greenhouse roof fell in.", 1.0),
                    {"bluesky.enabled": True, "unprompted.bluesky.observation": True})
    assert ok and sent
    send.assert_not_awaited()


@pytest.mark.parametrize("source,expected", [("channel_observation", 0), ("own_life", 1)])
def test_only_a_thought_from_her_own_day_can_leave_discord(monkeypatch, source, expected):
    from unittest.mock import AsyncMock
    from utils.social import kaia_bluesky
    from utils.core import unprompted
    monkeypatch.setattr(unprompted, "names_in", lambda *args: [])
    send = AsyncMock(return_value=(True, "ok"))
    monkeypatch.setattr(kaia_bluesky, "post_to_bluesky", send)

    async def broadcast(manager):
        manager.monologue = InnerMonologue()
        thought = await manager.monologue._keep("The greenhouse roof fell in.", 1_800_000_000, source)
        return await manager._broadcast_monologue(thought)

    ok, sent = _run(broadcast, {"bluesky.enabled": True, "unprompted.bluesky.monologue": True})
    assert ok and sent and send.await_count == expected


def test_a_bare_look_through_the_webcam_is_nothing_to_think_about(monkeypatch):
    """All that is kept of one is that it happened, so ten of them got the same
    thought: "the webcam makes me feel a little exposed."."""
    from utils.core import kaia_day, kaia_lately, kaia_surroundings
    look = kaia_day.Experience(1798786022.0, "look", "looked around the room through the webcam")
    played = kaia_day.Experience(1798786000.0, "set", "played records for 10 minutes")
    monkeypatch.setattr(kaia_surroundings, "ahead", lambda now: [])
    monkeypatch.setattr(kaia_surroundings, "weather", lambda now: None)
    monkeypatch.setattr(kaia_lately, "thought", lambda now, done: None)
    monkeypatch.setattr(kaia_day, "highlights", lambda *a, **k: [look])
    assert InnerMonologue()._own_life_pick(1798786100.0) is None
    monkeypatch.setattr(kaia_day, "highlights", lambda *a, **k: [look, played])
    assert InnerMonologue()._own_life_pick(1798786100.0)[0] == played.key
