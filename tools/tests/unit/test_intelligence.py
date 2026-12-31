"""Intelligence layer: state persistence and intent parsing.

The previous version computed the right conditions and then called
`log_error()` instead of asserting, so both tests passed no matter what. It
also skipped the whole module when Ollama was unavailable — including the
state-persistence half, which never needed Ollama — and wrote its fixtures to
`./test_storage/` in the repo root.
"""
import os

import pytest

from utils.core.kaia_intelligence import (
    PersonalizationEngine,
    PersistentStateManager,
    IntentParser,
)

needs_ollama = pytest.mark.skipif(
    os.environ.get("KAIACORD_TEST_MODE") == "1",
    reason="requires a running Ollama daemon",
)


# ── State persistence (no external services) ─────────────────────────

def test_state_round_trips_user_profiles(tmp_path):
    personalization = PersonalizationEngine()
    manager = PersistentStateManager(state_dir=str(tmp_path / "state"))

    personalization.user_profiles["123"] = {
        "technicality": 0.2,
    }
    personalization.dirty_profiles.add("123")     # what learn_from_interaction does
    manager.save_state(personalization)

    restored = PersonalizationEngine()
    assert manager.load_state(restored) is True
    assert restored.user_profiles["123"]["technicality"] == 0.2


def test_only_changed_profiles_are_rewritten(tmp_path):
    """Every fifteen minutes the save rewrote every profile whether or not
    anything had changed; and a dirty id evicted from the LRU raised KeyError,
    aborted the save and was never cleared, so every later save failed too."""
    import os
    personalization = PersonalizationEngine()
    manager = PersistentStateManager(state_dir=str(tmp_path / "state"))
    personalization.user_profiles["123"] = {"technicality": 0.5}
    personalization.dirty_profiles.update({"123", "evicted"})
    manager.save_state(personalization)
    path = os.path.join(manager.profiles_dir, "123.json")
    assert os.path.exists(path) and not personalization.dirty_profiles

    before = os.stat(path).st_mtime_ns
    manager.save_state(personalization)
    assert os.stat(path).st_mtime_ns == before, "an unchanged profile was rewritten"


def test_load_state_reports_failure_on_empty_dir(tmp_path):
    """A missing state directory must be reported, not silently treated as a
    successful load of empty state."""
    manager = PersistentStateManager(state_dir=str(tmp_path / "nothing-here"))
    assert manager.load_state(PersonalizationEngine()) is False


def test_saved_state_stays_inside_the_configured_dir(tmp_path):
    """Guards against the state manager writing to a hardcoded path."""
    state_dir = tmp_path / "state"
    manager = PersistentStateManager(state_dir=str(state_dir))
    personalization = PersonalizationEngine()
    personalization.user_profiles["9"] = {"technicality": 0.1}
    personalization.dirty_profiles.add("9")
    manager.save_state(personalization)
    assert state_dir.exists()
    assert any(state_dir.rglob("*.json"))


# ── Intent parsing ───────────────────────────────────────────────────

def test_fast_parse_recognises_a_greeting():
    """The fast path is pure pattern matching — no model call, so no marker."""
    intent = IntentParser().fast_parse("hi kaia")
    assert intent is not None
    assert intent.suggested_strategy == "SOCIAL_GREETING"


def test_fast_parse_handles_a_technical_query_without_the_llm():
    """The fast path classifies this outright at confidence 1.0, so the turn
    never pays for an intent round-trip. Asserting it keeps that saving from
    being lost silently."""
    intent = IntentParser().fast_parse("how do I fix a CUDA error in pytorch?")
    assert intent is not None
    assert intent.suggested_strategy == "DIAGNOSTIC_DEEP_DIVE"
    assert intent.confidence == 1.0


@needs_ollama
@pytest.mark.ollama
def test_there_is_no_llm_second_pass():
    """`parse_intent` ran gemma2:2b on every ambiguous message and its verdict
    was never read — `ctx.intent` only ever came from `fast_parse`. The model
    was pulled, warmed and held ~1.6 GB of host RAM to answer 135 times in one
    production log, into the void. Classification is regex now."""
    parser = IntentParser()
    assert not hasattr(parser, "parse_intent")
    assert not hasattr(parser, "_analyze_with_llm")
    assert not hasattr(parser, "pre_warm")
    assert not hasattr(parser, "classification_model")
    # the regex path is the classifier, and still works
    assert parser.fast_parse("hi kaia").suggested_strategy == "SOCIAL_GREETING"


def test_a_linked_page_does_not_teach_technicality():
    """Traits are learned from the user's own words, not the enrichment."""
    import asyncio
    eng = PersonalizationEngine()
    page = "\n\n[LINKED_WEB_CONTENT]\nthe system logs show code errors in the architecture " * 5
    for _ in range(20):
        asyncio.run(eng.learn_from_interaction("42", "lol nice one" + page, "ha, thanks"))
    assert eng.user_profiles["42"]["technicality"] < 0.5


def test_a_profile_changed_during_a_save_is_still_dirty(tmp_path, monkeypatch):
    import json
    from utils.core import atomic_write
    engine = PersonalizationEngine()
    manager = PersistentStateManager(state_dir=str(tmp_path))
    engine.user_profiles["7"] = {"technicality": 0.5}
    engine.dirty_profiles.add("7")
    write = atomic_write.write_atomic

    def while_writing(path, payload):
        write(path, payload)
        engine.user_profiles["7"]["technicality"] = 0.8
        engine.user_profiles["8"] = {"technicality": 0.2}
        engine.dirty_profiles.update(("7", "8"))

    with monkeypatch.context() as patcher:
        patcher.setattr(atomic_write, "write_atomic", while_writing)
        manager.save_state(engine)
    assert engine.dirty_profiles == {"7", "8"}
    manager.save_state(engine)
    assert not engine.dirty_profiles
    for uid in ("7", "8"):
        assert json.loads((tmp_path / "profiles" / f"{uid}.json").read_text()) == engine.user_profiles[uid]


def test_a_regular_technical_speaker_can_move_from_plain_to_technical_language():
    import asyncio
    engine = PersonalizationEngine()

    async def learn():
        for _ in range(40):
            await engine.learn_from_interaction("7", "hello", "hey")
        for _ in range(40):
            await engine.learn_from_interaction("7", "Can you read the code and logs?", "yes")
        return await engine.get_user_traits("7")

    traits = asyncio.run(learn())
    assert "Technical depth is welcome" in engine.adapt_prompt("persona", traits)


def test_a_damaged_profile_cannot_break_the_next_reply(tmp_path):
    import asyncio
    engine = PersonalizationEngine()
    manager = PersistentStateManager(state_dir=str(tmp_path))
    (tmp_path / "profiles" / "7.json").write_text('{"technicality": "very"}')
    (tmp_path / "profiles" / "8.json").write_text('{"technicality": 0.8}')
    assert manager.load_state(engine)
    assert engine.adapt_prompt("persona", asyncio.run(engine.get_user_traits("7"))) == "persona"
    assert "Technical depth" in engine.adapt_prompt("persona", asyncio.run(engine.get_user_traits("8")))
    asyncio.run(engine.learn_from_interaction("8", "error logs", "ok"))


def test_failed_profile_writes_are_retried(tmp_path, monkeypatch):
    from utils.core import atomic_write
    engine = PersonalizationEngine()
    manager = PersistentStateManager(state_dir=str(tmp_path))
    engine.user_profiles["7"] = {"technicality": 0.7}
    engine.dirty_profiles.add("7")

    def fail(*args):
        raise OSError("disk full")

    with monkeypatch.context() as patcher:
        patcher.setattr(atomic_write, "write_atomic", fail)
        manager.save_state(engine)
    assert engine.dirty_profiles == {"7"}
    manager.save_state(engine)
    assert not engine.dirty_profiles and (tmp_path / "profiles" / "7.json").exists()


# ── More people than memory holds ────────────────────────────────────

def _saved(manager, uid, value, when):
    path = os.path.join(manager.profiles_dir, f"{uid}.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write('{"technicality": %s}' % value)
    os.utime(path, (when, when))


def test_a_start_loads_the_newest_people_and_reads_the_others_when_they_speak(tmp_path):
    import asyncio
    manager = PersistentStateManager(state_dir=str(tmp_path / "state"))
    for n in range(6):
        _saved(manager, f"u{n}", 0.1 * n, 1000 + n)
    people = PersonalizationEngine(max_profiles=3)
    assert manager.load_state(people) is True
    assert list(people.user_profiles) == ["u3", "u4", "u5"], "the oldest is the first to go"
    assert asyncio.run(people.get_user_traits("u1"))["technicality"] == 0.1
    assert list(people.user_profiles) == ["u4", "u5", "u1"]
    assert asyncio.run(people.get_user_traits("nobody")) == people._DEFAULT_TRAITS


def test_what_was_learned_of_somebody_is_not_let_go_before_it_is_saved(tmp_path):
    manager = PersistentStateManager(state_dir=str(tmp_path / "state"))
    people = PersonalizationEngine(max_profiles=2)
    for n in range(4):
        people.user_profiles[f"u{n}"] = {"technicality": 0.9}
        people.dirty_profiles.add(f"u{n}")
        people._trim_locked()
    assert len(people.user_profiles) == 4
    manager.save_state(people)
    assert len(people.user_profiles) == 2 and not people.dirty_profiles
    assert len(os.listdir(manager.profiles_dir)) == 4
