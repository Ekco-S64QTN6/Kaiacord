"""Her identity journal is read into every reply as her own history: what it says
she did must come from what she did."""
import asyncio
import time
from types import SimpleNamespace

from utils.core import kaia_day


def _prompt_for(tmp_path, monkeypatch):
    """The prompt the identity journal's writer sends, and the entry it files."""
    from utils.core.kaia_dream import DreamEngine
    from utils.infrastructure.gpu import gpu_manager

    monkeypatch.chdir(tmp_path)
    sent = []

    class Client:
        async def chat(self, model, messages, options, keep_alive):
            sent.append(messages[-1]["content"])
            return {"message": {"content": "i care less about the frameworks than what they are for."}}

    class Manager:
        def __init__(self, model):
            pass

        def get_gpu_options(self, for_chat=True):
            return {}

    async def guard(model_name, coro, task_id=None, priority=None):
        return await coro()

    async def reflections():
        return "the reflections of the last nights."

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(gpu_manager, "OllamaGPUManager", Manager)
    monkeypatch.setattr(gpu_manager, "gpu_memory_manager", SimpleNamespace(run_with_gpu_guard=guard))
    engine = DreamEngine.__new__(DreamEngine)
    engine.chat_model = "m"
    engine.ollama_client = Client()
    engine._load_continuity = reflections
    engine._growth_log_path = lambda: tmp_path / "no_growth_log.jsonl"
    engine._log_growth_event_async = nothing
    asyncio.run(engine._update_identity_stream("persona"))
    assert len(sent) == 1
    return sent[0]


def test_the_journal_is_given_what_she_did(tmp_path, monkeypatch):
    now = time.time()
    kaia_day.record("book", "read on in Neuromancer by William Gibson, about 40% through", now=now - 3600)
    kaia_day.record("radio", "recorded E11 on 14410 kHz", now=now - 7200)
    kaia_day.record("radio", "recorded S06 on 5320 kHz", now=now - 5 * 86400)       # before the two days
    prompt = _prompt_for(tmp_path, monkeypatch)
    assert ("WHAT YOU DID IN THE LAST TWO DAYS (all of it; nothing else happened):\n"
            "- read on in Neuromancer by William Gibson, about 40% through\n"
            "- recorded E11 on 14410 kHz\n") in prompt
    assert "S06" not in prompt
    assert (tmp_path / "memory" / "identity_stream.md").read_text().endswith(
        "i care less about the frameworks than what they are for.")


def test_nothing_recorded_is_said_and_no_subject_is_suggested(tmp_path, monkeypatch):
    prompt = _prompt_for(tmp_path, monkeypatch)
    assert "WHAT YOU DID IN THE LAST TWO DAYS: nothing is recorded." in prompt
    # Told to fall back on "shifts in interest regarding systems or technical
    # curiosity", it wrote of looking over old notes she never opened.
    assert "technical curiosity" not in prompt
