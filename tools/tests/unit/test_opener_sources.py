"""Where an opener starts from: the room it goes to, whether it may leave the server,
and what she still has of it when somebody answers."""
import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from utils.core import kaia_proactive as kp

HERE, THERE = 5_000_000_001, 5_000_000_002


@pytest.fixture
def engine(tmp_path, monkeypatch):
    (tmp_path / "memory").mkdir()
    monkeypatch.chdir(tmp_path)
    e = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    e._broadcast_ids = lambda: set()
    return e


def test_somebody_on_another_platform_is_not_missed_here(engine):
    away = time.time() - 60 * 86400
    state = SimpleNamespace(channel_last_activity={HERE: time.time()}, relationships={
        "social_twitch_somebody": {"interaction_count": 28, "last_seen": away, "display_name": "somebody"}})
    assert engine._check_absence(state) is None
    state.relationships["177011971818782721"] = {"interaction_count": 28, "last_seen": away, "display_name": "Cara"}
    assert engine._check_absence(state).target_user == "Cara"


def test_a_follow_up_goes_to_the_room_it_was_said_in(engine, monkeypatch):
    said = "Cara: the greenhouse heater keeps tripping the breaker and i can't work out why it does"
    memory = {THERE: [{"role": "user", "content": said, "timestamp": time.time() - 3600}]}
    state = SimpleNamespace(channel_memory=memory, all_channel_memory_snapshot=lambda: memory,
                            channel_last_activity={HERE: time.time(), THERE: time.time() - 3600}, relationships={})
    monkeypatch.setattr(engine, "_is_rate_limited", lambda s: False, raising=False)
    monkeypatch.setattr("utils.core.kaia_desires.desire_engine.wants_to_initiate", lambda: True)
    monkeypatch.setattr(engine, "_gather_candidate_sources", lambda s: [
        ("conversation_followup", 10, *(lambda c: (c[0], c[2], c[3]))(engine._get_conversation_followup(s)))], raising=False)
    trigger = asyncio.run(engine.evaluate_triggers(state))
    assert (trigger.channel_id, trigger.target_user, trigger.from_talk) == (THERE, "Cara", True)


def test_what_came_of_talk_stays_in_the_server(engine, tmp_path):
    anchors = [{"anchor_text": "a thought from a book", "from_talk": False}, {"anchor_text": "a thought from a chat", "from_talk": True},
               {"anchor_text": "one from before that was kept"}]
    (tmp_path / "memory" / "anchors.json").write_text(json.dumps(anchors), encoding="utf-8")
    talk = [engine._from_talk("anchor_callback", kp._content_id("anchor", a["anchor_text"])) for a in anchors]
    assert talk == [False, True, True], "one that doesn't say where it came from is taken to be"
    assert engine._from_talk("own_experience", "own:book:1") is False
    assert engine._from_talk("overheard", "obs_digest:1") is True


def test_an_answer_to_an_opener_finds_what_the_opener_was_about(engine, monkeypatch):
    monkeypatch.setattr(kp, "DIVERSITY_LOG_PATH", "memory/proactive_topics.json")
    trigger = kp.ProactiveTrigger(
        trigger_type="personal_memory", channel_id=HERE, target_user="Cara", content_id="said:1",
        context='2 days ago they said: "is it the north gate?".\nMention it casually.')
    engine.record_sent(None, trigger, "that north gate question of yours stuck with me.")
    assert kp.what_started("north gate question of yours stuck with me", HERE) == '2 days ago they said: "is it the north gate?".'
    assert kp.what_started("north gate question of yours stuck with me", THERE) == ""
    assert kp.what_started("something else she said today", HERE) == "" == kp.what_started("ok", HERE)
