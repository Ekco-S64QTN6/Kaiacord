"""The evening reflection (utils/core/kaia_dream.py) is on everyone she talked with."""
import asyncio
from types import SimpleNamespace

from utils.core.kaia_dream import DreamEngine


def test_everyone_she_talked_with_is_in_the_evening(tmp_path, monkeypatch):
    from utils.infrastructure.gpu import gpu_manager
    people = ["Ekco", "Starkind", "Lune", "Cecily", "Jimjam"]
    for n, name in enumerate(people):
        folder = tmp_path / "user_logs" / f"{name}_{n}"
        folder.mkdir(parents=True)
        (folder / "interactions_20261218.md").write_text("\n".join(
            [f"[2026-12-18 20:{m:02d}:00] {name}: {'a long story ' * 20}" for m in range(20)]
            + [f"[2026-12-18 21:00:00] {name}: last word from {name}"]), encoding="utf-8")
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
