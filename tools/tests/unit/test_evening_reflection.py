"""The evening reflection (utils/core/kaia_dream.py) is on everyone she talked with."""
import asyncio
from types import SimpleNamespace

import pytest

from utils.core.kaia_dream import DreamEngine


@pytest.fixture
def engine():
    return DreamEngine.__new__(DreamEngine)


def test_everyone_she_talked_with_is_in_the_evening(tmp_path, monkeypatch):
    from utils.infrastructure.gpu import gpu_manager
    from datetime import datetime
    from utils.core import kaia_dream
    monkeypatch.setattr(kaia_dream.time, "time", lambda: datetime(2026, 12, 18, 22, 10).timestamp())
    people = ["Ekco", "Starkind", "Lune", "Cecily", "Jimjam"]
    for n, name in enumerate(people):
        folder = tmp_path / "user_logs" / f"{name}_{n}"
        folder.mkdir(parents=True)
        (folder / "interactions_20261218.md").write_text("\n".join(
            [f"[2026-12-18 20:{m:02d}:00] {name}: {'a long story ' * 20}" for m in range(20)]
            + [f"[2026-12-18 21:00:00] {name}: last word from {name}"]), encoding="utf-8")
    # Maintenance rolled an old month up this evening: a file changed now, about June.
    (tmp_path / "user_logs" / "Ekco_0" / "interactions_202606_archive.md").write_text(
        "[2026-06-02 10:00:00] Ekco: an old summer\n", encoding="utf-8")
    sent = []

    class Client:
        async def chat(self, model, messages, options, keep_alive):
            sent.append(messages[0]["content"])
            return {"message": {"content": "a long evening."}}

    async def guard(model_name, coro, task_id=None, priority=None):
        return await coro()

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(gpu_manager, "OllamaGPUManager", lambda model: SimpleNamespace(get_gpu_options=lambda for_chat=True: {}))
    monkeypatch.setattr(gpu_manager, "gpu_memory_manager", SimpleNamespace(run_with_gpu_guard=guard))
    engine = DreamEngine.__new__(DreamEngine)
    engine.kb_dir, engine.chat_model, engine.ollama_client = tmp_path, "m", Client()
    engine._update_continuity = nothing
    asyncio.run(engine.evening_reflection("persona"))
    told = sent[0].split("TODAY'S CONVERSATIONS:")[1]
    assert all(f"last word from {name}" in told for name in people)
    assert "an old summer" not in told
    assert len(told) < 4100


def test_room_a_short_talk_leaves_goes_to_the_longer_ones():
    from utils.core.kaia_dream import fair_shares
    long = "\n".join(f"line {n}" for n in range(100))
    first, short, second = fair_shares([long, "hi", long], 202)
    assert short == "hi"
    assert all(len(t) >= 90 and t.endswith("line 99") and t.startswith("line ") for t in (first, second))
    assert len(first) + len(short) + len(second) <= 202
    assert fair_shares(["a", "b"], 4000) == ["a", "b"] and fair_shares([], 10) == []


def test_what_she_carries_to_the_next_night_ends_on_a_sentence(tmp_path):
    engine = DreamEngine.__new__(DreamEngine)
    engine.continuity_file = tmp_path / "kaia_continuity.md"
    engine._update_continuity_sync("i read it twice before it made sense. " * 12, "Neuromancer")
    kept = engine.continuity_file.read_text(encoding="utf-8")
    assert kept.endswith("made sense.") and 300 < len(kept) < 450


def test_any_part_of_a_short_file_can_be_dreamed_on(tmp_path):
    """A file under ten thousand bytes was read from its first line and cut at four
    thousand characters, so the rest of it never came up."""
    import random
    from utils.core.kaia_dream import DreamEngine
    engine = DreamEngine.__new__(DreamEngine)
    random.seed(7)
    day = tmp_path / "interactions_20261201.md"
    day.write_text("---\ntitle: a day\n---\n\n" + "".join(f"[line {i:03d}] {'word ' * 12}\n" for i in range(120)),
                   encoding="utf-8")
    assert 4000 < day.stat().st_size <= 10000
    drawn = [engine._extract_snippet(day) for _ in range(200)]
    assert all(d.startswith("[line ") and len(d) <= 4000 for d in drawn)
    assert {i for i in range(120) if any(f"[line {i:03d}]" in d for d in drawn)} == set(range(120))
    brief = tmp_path / "brief.md"
    brief.write_text("---\ntitle: short\n---\n\nall of it.\nevery line.\n", encoding="utf-8")
    assert engine._extract_snippet(brief) == "all of it. every line."


def test_a_note_from_chat_is_not_lost_under_a_dream_being_added(engine, tmp_path):
    """Chat and the night both append to the file: a dream that read it before a
    note was added wrote it back without the note."""
    import threading
    from utils.core.atomic_write import append_lock
    engine.continuity_file = tmp_path / "kaia_continuity.md"
    engine.continuity_file.write_text("what was there")
    with append_lock(engine.continuity_file):
        night = threading.Thread(target=engine._update_continuity_sync, args=("i read it twice.", "Neuromancer"))
        night.start()
        night.join(timeout=0.3)
        assert engine.continuity_file.read_text() == "what was there", "it waits its turn"
        with open(engine.continuity_file, "a") as f:
            f.write("\n\na note from chat")
    night.join(timeout=5)
    kept = engine.continuity_file.read_text()
    assert "a note from chat" in kept and "i read it twice." in kept


@pytest.mark.parametrize("days, rebuilt", [(6.99, True), (6.0, False)])
def test_the_self_model_is_rebuilt_on_the_seventh_night(engine, tmp_path, monkeypatch, days, rebuilt):
    """Written at the end of one night's dreams, it was minutes short of seven days
    a week later, and waited for the eighth night."""
    import os
    import time
    from utils.core import self_model
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "memory" / "kaia_self_model.md"
    path.parent.mkdir()
    path.write_text("i listen.")
    then = time.time() - days * 86400
    os.utime(path, (then, then))
    asked = []
    engine.kb_dir = engine.dreams_kb_dir = tmp_path
    for name in ("gather_logs", "gather_dreams", "gather_stream"):
        monkeypatch.setattr(self_model, name, lambda *a: asked.append(1) or "")
    asyncio.run(engine._maybe_regenerate_self_model("persona"))
    assert bool(asked) is rebuilt
