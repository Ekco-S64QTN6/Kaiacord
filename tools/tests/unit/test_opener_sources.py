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


def _log(tmp_path, *turns):
    folder = tmp_path / "knowledge_base" / "user_logs" / "Cara_177011971818782721"
    folder.mkdir(parents=True, exist_ok=True)
    day = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    (folder / f"interactions_{day.replace('-', '')}.md").write_text(
        "\n\n".join(f"[{day} 12:{n:02d}:00] {who}: {text}" for n, (who, text) in enumerate(turns)), encoding="utf-8")


def test_a_question_she_answered_comes_with_her_answer(engine, tmp_path):
    """"what was tonight? you asked me that last night and i never answered.", about one she had answered."""
    _log(tmp_path, ("Cara", "do you know what tonight is, by any chance"), ("Kaia", "new year's eve, yes."))
    assert "You answered: \"new year's eve, yes.\"" in engine._get_personal_memory()[0]
    memory = {HERE: [{"role": "user", "content": "Cara: " + "is the greenhouse meant to be this cold at night, " * 2,
                      "timestamp": time.time() - 60},
                     {"role": "assistant", "content": "no, check the heater.", "timestamp": time.time() - 50}]}
    state = SimpleNamespace(channel_memory=memory, all_channel_memory_snapshot=lambda: memory, relationships={})
    assert 'You answered: "no, check the heater."' in engine._get_conversation_followup(state)[0]
    memory[HERE][1]["unprompted"] = True                     # a post of hers, which answered nobody
    assert "said to the room, not to you" in engine._get_conversation_followup(state)[0]


def test_a_remark_on_a_picture_is_not_brought_up_without_it(engine, tmp_path):
    """"when your phone becomes jewish", over a photo, was brought up as a saying of theirs."""
    for came_with in ("[shared image]", "https://example.com/a", "[shared embed] [shared link: example.com]"):
        said = f"when your whole phone suddenly becomes a greenhouse overnight {came_with}"
        _log(tmp_path, ("Cara", said))
        assert engine._get_personal_memory() is None
        memory = {HERE: [{"role": "user", "content": f"Cara: {said} and then some more", "timestamp": time.time()}]}
        assert engine._get_conversation_followup(
            SimpleNamespace(channel_memory=memory, all_channel_memory_snapshot=lambda m=memory: m)) is None


BRIEF = """---
title: News Brief - 2026-12-31
summary: At least 28 dead after avalanche buries village. Trump
  designates site of race massacre as a national monument.
---
# NEWS_BRIEF: 2026-12-31

## GENERAL_NEWS
- At least 28 dead after avalanche buries village. More than 60 are missing in a remote valley. - *BBC News*
- Trump designates site of race massacre as a national monument. - *The Guardian*
"""
DIGEST = """---
title: 'Tech Digest: 2027-01-01'
---
## Key Tech & AI Updates
- **TRELLIS.3** — Highly discussed item (Score: 598 points) · [Source: Hacker News](https://example.com/)
- **Quantum vortexes can be modeled with soap bubbles** — The math of a soap film matches. · [Source: Ars](https://example.com/)
"""


def test_news_is_read_one_story_at_a_time(tmp_path):
    """Two headlines run together and cut off became "an avalanche bury site that trump designated"."""
    daily = tmp_path / "news" / "daily"
    daily.mkdir(parents=True)
    (daily / "news_brief_20261231.md").write_text(BRIEF, encoding="utf-8")
    (daily / "tech_digest_20270101.md").write_text(DIGEST, encoding="utf-8")
    told = {kp._fragment("news_brief_20261231.md", kb=str(tmp_path)) for _ in range(40)}
    assert told == {"At least 28 dead after avalanche buries village. More than 60 are missing in a remote valley.",
                    "Trump designates site of race massacre as a national monument."}
    assert kp._fragment("tech_digest_20270101.md", kb=str(tmp_path)) == \
        "Quantum vortexes can be modeled with soap bubbles — The math of a soap film matches."


def test_a_document_known_by_its_title_alone_is_not_talked_about(engine, tmp_path):
    kb = tmp_path / "knowledge_base"
    kb.mkdir()
    name = "Transcript - Why Everything Is Broken.md"
    (kb / name).write_text('---\ntitle: "Why Everything Is Broken"\nsummary: "Why Everything Is Broken, from Cara."\n---\nhello\n', encoding="utf-8")
    engine._load_diversity_log = lambda: []
    state = SimpleNamespace(recent_ingestions=[{"filename": name, "snippet": ""}])
    assert engine._get_knowledge_source(state) is None
    (kb / name).write_text('---\ntitle: "Why Everything Is Broken"\nsummary: "Why Everything Is Broken, from Cara. An engineer walks through nine outages '
                           'of the past year, and the forgotten scripts behind them."\n---\nhello\n', encoding="utf-8")
    context, _, used = engine._get_knowledge_source(state)
    assert '"An engineer walks through nine outages' in context and "Why Everything Is Broken" in context and used == name
