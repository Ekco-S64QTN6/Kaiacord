"""Nobody is carried between the places she talks: a stranger from a feed is not
brought up in the server, and the server's people are not named on a feed."""
import json
import time
import types

import pytest

from utils.core import kaia_proactive as kp
from utils.core import unprompted as up
from utils.infrastructure.system.messaging import is_discord_channel_id
from utils.social.kaia_social_responder import mention_channel_id

SERVER = 1462239450691145924
LONG = "failures aren't caused by a single broken valve but by interactions nobody can trace in real time."


def _state(memory=None, people=None):
    return types.SimpleNamespace(all_channel_memory_snapshot=lambda: memory or {}, channel_memory=memory or {},
                                 relationships=people or {})


def _turn(who, text=LONG, **marks):
    return {"role": "user", "content": f"{who}: {text}", "timestamp": time.time(), **marks}


def test_a_platform_users_channel_is_never_taken_for_a_discord_one():
    assert is_discord_channel_id(SERVER) and is_discord_channel_id(str(SERVER))
    for who in ("gbwilliams1956.bsky.social", "ekcothewizard", "a"):
        assert not is_discord_channel_id(mention_channel_id("bluesky", who))
    assert not is_discord_channel_id(None)


def test_an_opener_does_not_follow_up_somebody_from_a_feed():
    """Four openers in one day quoted a Bluesky account to the Discord server:
    its turns were saved without the mark the filter looked for."""
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    feed = mention_channel_id("bluesky", "social_bluesky_gbwilliams1956.bsky.social")
    assert engine._get_conversation_followup(_state({feed: [_turn("gbwilliams1956.bsky.social")]})) is None
    found = engine._get_conversation_followup(_state({feed: [_turn("gbwilliams1956.bsky.social")],
                                                      SERVER: [_turn("Ekco")]}))
    assert found[3] == "Ekco"


def test_people_long_gone_are_not_brought_up(tmp_path, monkeypatch):
    now = time.time()
    people = {"1": {"display_name": "Jimjam", "last_seen": now - 70 * 86400, "last_posted": 0},
              "2": {"display_name": "Cecily", "last_seen": now - 40 * 86400, "last_posted": now - 3 * 86400}}
    state = _state(people=people)
    assert not kp.is_around(state, "Jimjam") and kp.is_around(state, "Cecily")      # posting is being around
    assert not kp.is_around(state, "Somebody Else")
    assert kp.is_around(_state(), "anyone")                                         # no record: nobody is judged
    (tmp_path / "memory").mkdir()
    anchor = {"theme": "pressure", "anchor_text": "always pushing.", "user_name": "Jimjam", "user_id": "1",
              "kind": "episode"}
    (tmp_path / "memory" / "anchors.json").write_text(json.dumps([anchor]))
    monkeypatch.chdir(tmp_path)
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    assert engine._get_anchor_callback(state) is None
    (tmp_path / "memory" / "anchors.json").write_text(json.dumps([dict(anchor, user_name="Cecily", user_id="2")]))
    assert engine._get_anchor_callback(state)[3] == "Cecily"
    for folder in ("Jimjam_1", "Cecily_2"):
        log = tmp_path / "knowledge_base" / "user_logs" / folder / "interactions_20261216.md"
        log.parent.mkdir(parents=True)
        log.write_text(f"[2026-12-16 10:00:00] {folder[:-2]}: the rig only gets sixty frames now, it's a shame\n")
    assert {engine._get_personal_memory(state)[3] for _ in range(12)} == {"Cecily"}


def test_someone_who_changed_their_name_is_one_person_everywhere(tmp_path, monkeypatch):
    """Their log folder keeps the first one: an opener named GnowmaticFlux, whom her
    notes know as GuardNGnowm, so what she knew of them was not found either."""
    import asyncio
    import sys
    from datetime import datetime
    from pathlib import Path
    from utils.core import beliefs_store, kaia_day, self_model
    from tools.maintenance import generate_user_profiles as profiles
    from utils.infrastructure.gpu import gpu_manager
    log = tmp_path / "knowledge_base" / "user_logs" / "GnowmaticFlux_7" / f"interactions_{datetime.now():%Y%m%d}.md"
    log.parent.mkdir(parents=True)
    log.write_text("[2026-12-16 10:00:00] GuardNGnowm: the rig only gets sixty frames now, it's a shame\n"
                   "[2026-12-16 10:00:09] Kaia: sixty is plenty for that one.\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    state = _state(people={"7": {"display_name": "GuardNGnowm", "last_seen": time.time(), "last_posted": 0}})
    context, _, _, whom = kp.ProactiveEngine.__new__(kp.ProactiveEngine)._get_personal_memory(state)
    assert whom == "GuardNGnowm" and "GnowmaticFlux" not in context
    assert kaia_day.source_title(str(log))[1] == ("GuardNGnowm",)
    assert self_model.gather_logs(log.parent.parent).startswith("[GuardNGnowm — ")
    monkeypatch.setattr(beliefs_store, "USER_LOGS", log.parent.parent)
    beliefs_store._people.cache_clear()
    assert beliefs_store.about_a_person("GuardNGnowm leans on certainty.")
    assert beliefs_store.about_a_person("GnowmaticFlux leans on certainty.")
    beliefs_store._people.cache_clear()

    asked = []

    class Client:
        async def chat(self, **kw):
            asked.append(kw["messages"][0]["content"])
            return {"message": {"content": "## A\n## B\n## C\n" + "they like an old rig. " * 20}}

    async def guard(model_name, coro, **_):
        return await coro()

    monkeypatch.setitem(sys.modules, "ollama", types.SimpleNamespace(AsyncClient=Client))
    monkeypatch.setattr(gpu_manager.gpu_memory_manager, "run_with_gpu_guard", guard)
    assert asyncio.run(profiles.generate_profile(Path(log.parent)))
    assert "you and GuardNGnowm have said" in asked[0] and "GnowmaticFlux" not in asked[0]
    assert "# INTERNAL MEMORY: GuardNGnowm\n" in (log.parent / "user_profile.md").read_text(encoding="utf-8")


@pytest.fixture
def names(monkeypatch):
    import utils.social.social_response_generator as srg
    monkeypatch.setattr(srg, "known_names", lambda base: ["Ekco", "Starkind", "Henka"])


@pytest.mark.parametrize("body,trigger,stays", [
    ("ekco's point about quantified stats got me thinking.", "belief_musing", True),
    ("henka, that joke you sent.", "", True),
    ("i keep circling back to how much we pour into firewalls.", "belief_musing", False),
    ("the ekcosystem of plugins is a mess.", "", False),                            # a whole word or nothing
    ("it's always someone hoping for things to fall apart.", "overheard", True),    # names nobody, came from them
    ("funny how loyalty gets built into old cartoons.", "conversation_followup", True),
])
def test_what_people_say_in_the_server_stays_there(names, body, trigger, stays):
    assert bool(up.keep_in_server(body, trigger, _state())) is stays


def test_someone_known_only_by_relationship_counts_and_a_feed_handle_does_not(names):
    people = {"5": {"display_name": "Marlow"}, "social_bluesky_vpeli": {"display_name": "vpeli.bsky.social"}}
    assert up.keep_in_server("marlow sold the truck.", "", _state(people=people))
    assert not up.keep_in_server("vpeli.bsky.social had a point.", "", _state(people=people))


def test_a_check_that_fails_keeps_the_post_home(monkeypatch):
    import utils.social.social_response_generator as srg

    def broken(base):
        raise OSError("disk")
    monkeypatch.setattr(srg, "known_names", broken)
    assert "failed" in up.keep_in_server("anything at all.", "", _state())


@pytest.mark.parametrize("reply,heard,sent", [
    ("it's the quiet failures that worry me. if ekco's worried about it, that's fair.", "outages again",
     "it's the quiet failures that worry me."),
    ("if ekco's worried, that's fair.", "outages again", "if a friend's worried, that's fair."),
    ("ekco built most of it, yes.", "did Ekco make you?", "ekco built most of it, yes."),     # they asked about them
    ("nobody told me that.", "hm", "nobody told me that."),
])
def test_a_reply_to_a_stranger_leaves_the_server_out(names, reply, heard, sent):
    assert up.without_server_names(reply, heard) == sent


def test_the_bluesky_reply_goes_through_it(names, monkeypatch):
    import asyncio
    from utils.social import kaia_social_responder as ksr

    async def engine(**kw):
        return "patch day is always loud. starkind said the same last night."
    monkeypatch.setattr(ksr, "mock_external_mention", engine)
    sent = asyncio.run(ksr._generate_response("patch day, ugh", "vpeli.bsky.social", "bluesky", None))
    assert sent == "patch day is always loud."
