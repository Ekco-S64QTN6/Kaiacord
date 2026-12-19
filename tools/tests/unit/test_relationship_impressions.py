"""A prose impression per person, rewritten from the events."""
import asyncio
import json
import time
from types import SimpleNamespace

from utils.core import relationship_impressions as ri
from utils.core import relationship_manager as rm


def _event(kind, summary, ago_days=1):
    return rm.RelationshipEvent(timestamp=time.time() - ago_days * 86400, event_type=kind,
                                summary=summary, emotional_weight=0.6)


def test_an_impression_is_written_from_new_events_and_injected(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "RELATIONSHIPS_DIR", str(tmp_path))
    rm.save_event("42", _event("positive", "the dns thing works", ago_days=4))
    rm.save_event("42", _event("repair", "it was 1999", ago_days=3))
    rm.save_event("42", _event("disagreement", 'they said "vim is worse"; you held "modal is the point"'))
    rm.save_event("99", _event("positive", "thanks", ago_days=200))     # inactive
    prompts = []

    systems = []

    async def chat(model, messages, options, keep_alive):
        systems.append(messages[0]["role"] == "system" and "Kaia" in messages[0]["content"])
        prompts.append(messages[-1]["content"])
        return {"message": {"content": "the one who argues with me properly, and means it kindly."}}

    async def guard(model_name, priority, coro, task_id):
        return await (coro() if callable(coro) else coro)
    from utils.infrastructure.gpu import gpu_manager
    monkeypatch.setattr(gpu_manager.gpu_memory_manager, "run_with_gpu_guard", guard)
    ctx = SimpleNamespace(
        config=SimpleNamespace(chat_model="m"), ollama_client=SimpleNamespace(chat=chat),
        bot_state=SimpleNamespace(relationships={"42": {"display_name": "Ekco"}},
                                  get_relationship_stage=lambda uid: "familiar"))
    assert asyncio.run(ri.refresh_all(ctx)) == 1
    assert "≠ disagreement" in prompts[0] and "Ekco" in prompts[0]
    assert systems[0], "written with her persona as the system prompt"
    assert "what you value" not in prompts[0]
    assert ri.impression_note("42", "Ekco") == \
        "[how you see Ekco: the one who argues with me properly, and means it kindly.]"
    # Nothing new since: not rewritten.
    assert asyncio.run(ri.refresh_all(ctx)) == 0
    assert json.loads((tmp_path / "42.impression.json").read_text())["events_used"] == 3
    assert rm.load_events("42")                    # the impression file is not read as events


def test_the_model_talking_about_the_task_is_not_an_impression():
    """Lune's stored impression on 25 Sept, verbatim."""
    from utils.core.relationship_impressions import _PREAMBLE
    assert _PREAMBLE.search("Okay, here's my characterization of Lune, as Kaia, based on the provided interactions: They are…")
    assert not _PREAMBLE.search("they're a sharp and direct friend, always pushing me to think harder.")


def test_an_impression_written_under_an_older_prompt_is_rewritten(monkeypatch):
    latest = 1_800_000_000.0
    monkeypatch.setattr(ri, "load", lambda uid: {"text": "x" * 30, "latest_event": latest})
    assert ri._needs_refresh("1", latest, latest + 1)            # no version: old prompt
    assert ri._needs_refresh("1", latest, latest + 90 * 86400)   # someone quiet since is put right too
    monkeypatch.setattr(ri, "load", lambda uid: {"text": "x" * 30, "latest_event": latest, "v": ri.PROMPT_VERSION})
    assert not ri._needs_refresh("1", latest, latest + 1)
    assert ri._needs_refresh("1", latest + 60, latest + 61) and not ri._needs_refresh("1", 0.0, latest)


def test_an_impression_in_the_banned_register_is_written_once_more(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "RELATIONSHIPS_DIR", str(tmp_path))
    for what in ("we fixed the dns thing", "and the router", "thanks for staying up"):
        rm.save_event("42", _event("positive", what))
    drafts = iter([
        "Ekco is incredibly insightful and i really appreciate their fundamental perspective.",
        "ekco and i mostly end up fixing things at two in the morning, usually dns.",
    ])

    async def chat(model, messages, options, keep_alive):
        return {"message": {"content": next(drafts)}}

    async def guard(model_name, priority, coro, task_id):
        return await (coro() if callable(coro) else coro)
    from utils.infrastructure.gpu import gpu_manager
    monkeypatch.setattr(gpu_manager.gpu_memory_manager, "run_with_gpu_guard", guard)
    ctx = SimpleNamespace(
        config=SimpleNamespace(chat_model="m"), ollama_client=SimpleNamespace(chat=chat),
        bot_state=SimpleNamespace(relationships={"42": {"display_name": "Ekco"}},
                                  get_relationship_stage=lambda uid: "familiar"))
    assert asyncio.run(ri.refresh_all(ctx)) == 1
    assert "fixing things at two in the morning" in ri.impression_note("42", "Ekco")


def test_an_impression_comes_from_what_was_said_not_from_what_she_dreamed(tmp_path, monkeypatch):
    from utils.core import kaia_episodes
    folder = tmp_path / "Lune_795189031674970132"
    folder.mkdir()
    (folder / "interactions_202610_archive.md").write_text("[2026-10-02 20:00:00] Lune: the old modem again\n")
    (folder / "interactions_20261103.md").write_text("".join(
        f"[2026-11-03 20:0{i}:00] Lune: question {i} about the router\n[2026-11-03 20:0{i}:30] Kaia: answer {i}.\n"
        for i in range(7)))
    monkeypatch.setattr(kaia_episodes, "LOGS", tmp_path)
    guess = _event("insight", "They probably didn't even register half the stuff they typed.")
    fixed = _event("repair", "it was 1999, not 1998", ago_days=3)
    turns, moments, latest = ri.evidence("795189031674970132", [fixed, guess])
    assert turns[0][2] == "the old modem again" and len(turns) == 15 and moments == [fixed] and latest == fixed.timestamp
    prompt = ri.build_prompt("Lune", turns, moments, "familiar")
    assert "Lune: question 6 about the router" in prompt and "You: answer 6." in prompt and "it was 1999" in prompt
    assert "didn't even register" not in prompt
    # A dream, or one kind word, is nobody to describe.
    assert ri.evidence("42", [guess]) == ri.evidence("42", [_event("positive", "thanks"), guess]) == ([], [], 0.0)


def test_a_dream_guess_is_not_shown_where_no_impression_is_written(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "RELATIONSHIPS_DIR", str(tmp_path))
    rm.save_event("42", _event("insight", "Their greeting is possibly a subtle test."))
    rm.save_event("42", _event("positive", "thanks, that fixed it"))
    assert [e.summary for e in rm.get_top_events("42")] == ["thanks, that fixed it"]


def test_an_old_impression_with_nothing_behind_it_is_cleared(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "RELATIONSHIPS_DIR", str(tmp_path))
    rm.save_event("42", _event("insight", "Their greeting is possibly a subtle test."))
    (tmp_path / "42.impression.json").write_text(json.dumps({"text": "they test me, i think, with every hello.", "v": 4}))
    ctx = SimpleNamespace(config=SimpleNamespace(chat_model="m"), ollama_client=None,
                          bot_state=SimpleNamespace(relationships={}, get_relationship_stage=lambda uid: "familiar"))
    assert asyncio.run(ri.refresh_all(ctx)) == 0 and ri.impression_note("42", "Ekco") == ""
