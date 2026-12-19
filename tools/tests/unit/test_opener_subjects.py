"""What she opens with says who and what it is about, and is hers when it is hers."""
import asyncio
from unittest.mock import patch

from utils.core import beliefs_store, kaia_proactive as kp

CHANNEL = 7


def _opener(trigger, draft, active=""):
    seen = {}

    class Client:
        async def chat(self, **kw):
            seen["prompt"] = kw["messages"][-1]["content"]
            return {"message": {"content": draft}}

    async def guard(model_name, coro, task_id=None, priority=None):
        return await (coro() if callable(coro) else coro)

    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    with patch.object(kp.ProactiveEngine, "_load_diversity_log", lambda self: []), \
         patch("utils.infrastructure.gpu.gpu_manager.gpu_memory_manager.run_with_gpu_guard", guard):
        return asyncio.run(engine.generate_opener(trigger, Client(), "gemma3:12b", "persona")), seen["prompt"]


def test_a_private_thought_names_who_it_is_for():
    """"your phrasing lately has felt a little different" was for Ekco; the name
    had been taken off and Starkind asked "who's?"."""
    said, _ = _opener(kp.ProactiveTrigger(trigger_type="private_thought", channel_id=CHANNEL, target_user="Ekco",
                                          context="ekco has been formal lately"),
                      "your phrasing lately has felt a little different.")
    assert said.lower().startswith("ekco")


def test_a_follow_up_is_asked_whose_point_it_was_and_a_thought_of_hers_is_not():
    _, followup = _opener(kp.ProactiveTrigger(trigger_type="conversation_followup", channel_id=CHANNEL,
                                              target_user="Starkind", context="x"), "starkind's point about ice holds.")
    assert "Name Starkind and say what they said" in followup
    _, anchor = _opener(kp.ProactiveTrigger(trigger_type="anchor_callback", channel_id=CHANNEL, context="x"),
                        "levers get pulled, online or off.")
    assert "nobody said it to you" in anchor and "'s point" not in anchor
    assert "credit nobody" in anchor and "Nobody reading can see CONTEXT" in anchor


def test_an_ingestion_snippet_loses_its_frontmatter():
    whole = "--- title: 'Ice' summary: 'on glaciers' --- # Ice Glaciers move."
    assert kp._prose(whole) == "Ice Glaciers move."
    cut = "--- title: 'Ice' summary: 'how glaciers move slowly keywords: [a, b"
    assert kp._prose(cut) == "how glaciers move slowly"


def test_dreams_profiles_and_old_news_are_not_something_she_read():
    assert kp._something_read({"filename": "Book - Neuromancer by William Gibson.md", "snippet": "the sky"})
    for entry in ({"filename": "dream_20261201_x.md", "snippet": ""}, {"filename": "user_profile.md", "snippet": ""},
                  {"filename": "x.md", "snippet": "# Dream Reflection: x"},
                  {"filename": "news_brief_20260725.md", "snippet": "old"}):
        assert not kp._something_read(entry)


def test_a_belief_about_somebody_is_not_held_recalled_or_mused(tmp_path, monkeypatch):
    (tmp_path / "Ekco_177").mkdir()
    (tmp_path / "Grimrot_55").mkdir()
    monkeypatch.setattr(beliefs_store, "USER_LOGS", tmp_path)
    beliefs_store._people.cache_clear()
    about = beliefs_store.about_a_person
    assert about("The individual (Ekco) was attempting to exert control.")
    assert about("The user employed psychological tactics.")
    assert about("ekco pushes until something gives.")
    assert not about("control hides in defaults.")
    assert not about("the individual matters more than the platform.")
    assert not about("a person is more than their posts.")
    from utils.core import belief_recall
    held = [{"topic": "manipulation & control", "position": "The individual (Ekco) was attempting to exert control.",
             "confidence": 0.9, "aliases": ["manipulation and control"]}]
    assert belief_recall.relevant("what do you make of manipulation and control?", held) == []
    beliefs_store._people.cache_clear()


def test_the_person_it_is_about_is_spoken_to_when_they_are_the_one_there():
    from types import SimpleNamespace
    trigger = kp.ProactiveTrigger(trigger_type="conversation_followup", channel_id=CHANNEL, target_user="Starkind",
                                  context="x")
    for there, expected in (("Starkind", "put it to them as 'you'"), ("Cecily", "Name Starkind")):
        state = SimpleNamespace(channel_memory={CHANNEL: [{"role": "user", "content": f"{there}: hi"}]},
                                unprompted_recent=[])
        seen = {}

        class Client:
            async def chat(self, **kw):
                seen["prompt"] = kw["messages"][-1]["content"]
                return {"message": {"content": "starkind, the ice holds because it's thick."}}

        async def guard(model_name, coro, task_id=None, priority=None):
            return await (coro() if callable(coro) else coro)

        engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
        with patch.object(kp.ProactiveEngine, "_gather_cognitive_injections", lambda *a, **k: ""), \
             patch("utils.infrastructure.gpu.gpu_manager.gpu_memory_manager.run_with_gpu_guard", guard):
            asyncio.run(engine.generate_opener(trigger, Client(), "gemma3:12b", "persona", state))
        assert expected in seen["prompt"]


def test_she_says_nothing_more_to_somebody_who_has_not_answered(tmp_path, monkeypatch):
    from types import SimpleNamespace
    now = 1_800_000_000.0
    monkeypatch.setattr(kp, "DIVERSITY_LOG_PATH", str(tmp_path / "topics.json"))
    people = {"177": {"display_name": "Ekco", "last_seen": now - 7200, "last_posted": now - 9000},
              "519": {"display_name": "Tenno Henka", "last_seen": now - 7200}}
    state = SimpleNamespace(relationships=people, save=lambda: None)
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    for name in ("_get_belief_musing", "_get_mood_reflection", "_get_own_experience", "_get_overheard_digest"):
        monkeypatch.setattr(engine, name, lambda: None, raising=False)
    for name in ("_get_knowledge_source", "_get_dream_echo", "_get_private_thought", "_get_anchor_callback"):
        monkeypatch.setattr(engine, name, lambda state=None: None, raising=False)
    monkeypatch.setattr(engine, "_get_conversation_followup", lambda state: ("x", "conversation_followup", "said:1", "Ekco"))
    monkeypatch.setattr(engine, "_get_personal_memory", lambda state=None: ("y", "personal_memory", "said:2", "Tenno_Henka"))
    to = lambda: [c[4] for c in engine._gather_candidate_sources(state)]
    assert to() == ["Ekco", "Tenno_Henka"]
    trigger = kp.ProactiveTrigger("conversation_followup", CHANNEL, "x", "Ekco", "conversation_followup", "said:1")
    with patch.object(kp.time, "time", lambda: now - 3600):
        engine.record_sent(state, trigger, "ekco, about that tank.")
    assert to() == ["Tenno_Henka"]                    # they have not said a word since
    people["177"]["last_posted"] = now - 60           # a post in the server is a word, whoever it was for
    assert to() == ["Ekco", "Tenno_Henka"]
