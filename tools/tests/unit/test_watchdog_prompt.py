"""A watchdog trip keeps the exact prompt that produced it."""
import asyncio
import json
from types import SimpleNamespace

import pytest


def test_a_flagged_turn_saves_the_messages_sent(tmp_path, monkeypatch):
    from utils.core import message_processor as mp
    monkeypatch.setattr(mp, "WATCHDOG_PROMPTS_DIR", str(tmp_path / "wd"))
    monkeypatch.setattr(mp, "WATCHDOG_PROMPTS_KEEP", 2)
    ctx = SimpleNamespace(channel_id=5, author_name="Ekco",
                          prompt_messages=[{"role": "system", "content": "persona"},
                                           {"role": "user", "content": "Ekco: do you like jazz?"}])
    for _ in range(3):
        mp._save_watchdog_prompt(ctx, "i don't like jazz", ["Belief conflict on topic 'jazz'"])
    saved = sorted(p for p in tmp_path.iterdir() if p.is_dir())[0].glob("*.json")
    files = list(saved)
    assert len(files) == 2
    record = json.loads(files[-1].read_text(encoding="utf-8"))
    assert record["messages"][1]["content"] == "Ekco: do you like jazz?"
    assert record["reasons"] == ["Belief conflict on topic 'jazz'"]


def test_a_picture_is_never_written_with_the_prompt(tmp_path, monkeypatch):
    """A frame from her webcam rode along in the message and was saved whole."""
    from utils.core import message_processor as mp
    monkeypatch.setattr(mp, "WATCHDOG_PROMPTS_DIR", str(tmp_path / "wd"))
    ctx = SimpleNamespace(channel_id=5, author_name="Ekco", prompt_messages=[
        {"role": "user", "content": "what do you see?", "images": ["aGVsbG8gZnJhbWU="]}])
    mp._save_watchdog_prompt(ctx, "a desk", ["reason"])
    text = next(tmp_path.rglob("*.json")).read_text(encoding="utf-8")
    assert "aGVsbG8gZnJhbWU=" not in text and "what do you see?" in text and "1 not kept" in text


@pytest.mark.parametrize("asked_in_private,no_persist,kept", [
    (True, True, False), (False, True, False), (True, False, False), (False, False, True)])
def test_what_is_private_or_a_draft_leaves_no_prompt_behind(tmp_path, monkeypatch, asked_in_private, no_persist, kept):
    from utils.core import beliefs_store, message_processor as mp, private_turn
    monkeypatch.setattr(beliefs_store, "load", lambda: [
        {"topic": "remote work", "confidence": 0.9, "position": "Offices are overrated."}])
    saved = []
    monkeypatch.setattr(mp, "_save_watchdog_prompt", lambda *a: saved.append(a))
    monkeypatch.setattr(mp, "telemetry_path", lambda p: str(tmp_path / "gen.jsonl"))
    proc = object.__new__(mp.MessageProcessor)
    proc.bot_state = SimpleNamespace(channel_memory={})
    pushed = "no, you're wrong about remote work"
    ctx = SimpleNamespace(channel_id=5, author_name="Ekco", own_words=pushed, sanitized_content=pushed, is_dm=False,
                          message=SimpleNamespace(no_persist=no_persist))

    async def turn():
        token = private_turn.enter(asked_in_private)
        try:
            return await proc._run_consistency_watchdog(ctx, "you're right, i take it back.")
        finally:
            private_turn.leave(token)
    assert asyncio.run(turn())                                      # noticed either way
    assert bool(saved) is kept and (tmp_path / "gen.jsonl").exists() is kept


def test_a_look_asked_for_in_private_is_private_inside_the_pipeline():
    """The nested message reset the flag, and the turn was handled as a public one."""
    from utils.core import message_processor as mp, private_turn
    proc = object.__new__(mp.MessageProcessor)
    proc._note_posted = lambda msg: None
    seen = []

    async def inner(msg):
        seen.append(private_turn.active())
    proc._process_internal = inner

    async def outer():
        token = private_turn.enter(True)
        await proc.process(SimpleNamespace(platform="look"))
        await proc.process(SimpleNamespace(platform="discord"))
        private_turn.leave(token)
        await proc.process(SimpleNamespace(platform="look"))
    asyncio.run(outer())
    assert seen == [True, False, False]

