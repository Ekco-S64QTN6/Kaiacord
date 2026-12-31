"""Her persona fine-tune writes replies; everything else stays on the chat model.

Served as the chat model, the adapter, trained only on replies, answered every
prompt as if someone had spoken to it: the Sunday letter came out as a reply to
its own notes, dream reflections as replies to the passage, beliefs from those.
"""
import asyncio
from types import SimpleNamespace

import pytest


class _Called(BaseException):
    """Stops the generation loop at its first model call (not an Exception: the loop catches those)."""


def _model_for(platform, monkeypatch, **message):
    from utils.core.message_processor import MessageProcessor
    from utils.infrastructure.gpu import gpu_manager

    class Manager:
        def __init__(self, model):
            pass

        def get_gpu_options(self, **kw):
            return {}

    async def guard(model_name, coro, task_id=None, priority=None):
        raise _Called(model_name)

    monkeypatch.setattr(gpu_manager, "OllamaGPUManager", Manager)
    monkeypatch.setattr(gpu_manager, "gpu_memory_manager", SimpleNamespace(run_with_gpu_guard=guard))
    mp = MessageProcessor.__new__(MessageProcessor)
    mp.config = SimpleNamespace(
        chat_model="gemma3:12b", replies_model="kaia-lora", pictures_model="sees", max_context_tokens=4096,
        generation_max_retry_attempts=1, generation_rag_temperature=0.35,
        generation_base_temperature=0.7, generation_temperature_scaling=0.15,
        chat_generation_timeout=5, get=lambda key, default=None: default)
    ctx = SimpleNamespace(message=SimpleNamespace(platform=platform), channel_id=1, raw_nodes=[], intent=None)
    with pytest.raises(_Called) as called:
        asyncio.run(mp._call_ollama_with_retries(ctx, [{"role": "system", "content": "kaia"}, {"role": "user", "content": "hi", **message}]))
    return called.value.args[0]


@pytest.mark.parametrize("platform", ["discord", "bluesky"])
def test_a_reply_is_written_by_the_replies_model(platform, monkeypatch):
    assert _model_for(platform, monkeypatch) == "kaia-lora"


@pytest.mark.parametrize("platform", ["broadcast", "overnight", "letter"])
def test_a_post_of_her_own_is_written_by_the_chat_model(platform, monkeypatch):
    assert _model_for(platform, monkeypatch) == "gemma3:12b"


def test_a_reply_about_a_picture_is_written_by_the_model_that_sees(monkeypatch):
    """`models.pictures` is for a replies model that sees badly."""
    assert _model_for("discord", monkeypatch, images=["aGk="]) == "sees"
    assert _model_for("discord", monkeypatch, images=[]) == "kaia-lora"
    assert _model_for("broadcast", monkeypatch, images=["aGk="]) == "gemma3:12b"


def test_the_replies_model_is_the_chat_model_unless_set(monkeypatch):
    from utils.infrastructure.system.yaml_config import config
    values = {"models.chat": "gemma3:12b", "models.replies": ""}
    monkeypatch.setattr(config, "get_path", lambda key, default=None: values.get(key, default))
    assert config.replies_model == "gemma3:12b"
    values["models.replies"] = "kaia-lora"
    assert (config.chat_model, config.replies_model) == ("gemma3:12b", "kaia-lora")
    assert config.pictures_model == "kaia-lora"
    values["models.pictures"] = "sees"
    assert config.pictures_model == "sees" and config.replies_model == "kaia-lora"


def test_a_reply_still_comes_when_her_own_model_is_gone(monkeypatch):
    """It is built here and can't be pulled back: a lost tag failed every attempt."""
    from utils.core.message_processor import MessageProcessor
    from utils.infrastructure.gpu import gpu_manager
    from utils.infrastructure.system.yaml_config import config
    named = {"models.chat": "gemma3:12b", "models.replies": "kaia-lora"}
    monkeypatch.setattr(config, "get_path", lambda key, default=None: named.get(key, default))
    asked = []

    class Missing(Exception):
        status_code = 404

    async def guard(model_name, coro, task_id=None, priority=None):
        asked.append(model_name)
        if len(asked) == 1:
            raise Missing(f"model '{model_name}' not found")
        raise _Called(model_name)

    monkeypatch.setattr(gpu_manager, "gpu_memory_manager", SimpleNamespace(run_with_gpu_guard=guard))
    mp = MessageProcessor.__new__(MessageProcessor)
    mp.config = SimpleNamespace(
        chat_model="gemma3:12b", replies_model="kaia-lora", pictures_model="kaia-lora", max_context_tokens=4096,
        generation_max_retry_attempts=3, generation_rag_temperature=0.35, generation_base_temperature=0.7,
        generation_temperature_scaling=0.15, chat_generation_timeout=5, get=lambda key, default=None: default)
    ctx = SimpleNamespace(message=SimpleNamespace(platform="discord"), channel_id=1, raw_nodes=[], intent=None)
    with pytest.raises(_Called):
        asyncio.run(mp._call_ollama_with_retries(ctx, [{"role": "user", "content": "hi"}]))
    assert asked == ["kaia-lora", "gemma3:12b"] and ctx.model == "gemma3:12b"


def test_condensing_a_channel_does_not_swap_the_model_under_the_next_reply(monkeypatch):
    from utils.core.message_processor import MessageProcessor
    from utils.infrastructure.gpu import gpu_manager
    asked = []

    async def guard(model_name, coro, task_id=None, priority=None):
        asked.append(model_name)
        return await coro()

    async def chat(**kwargs):
        asked.append(kwargs["model"])
        return {"message": {"content": "they talked about cats."}}

    kept = []
    monkeypatch.setattr(gpu_manager, "gpu_memory_manager", SimpleNamespace(run_with_gpu_guard=guard))
    mp = MessageProcessor.__new__(MessageProcessor)
    mp.config = SimpleNamespace(chat_model="gemma3:12b", replies_model="kaia-lora")
    mp.ollama_client = SimpleNamespace(chat=chat)
    turns = [{"role": "user", "content": f"line {i}"} for i in range(30)]
    mp.bot_state = SimpleNamespace(channel_memory_snapshot=lambda cid: turns,
                                   apply_channel_history_summary=lambda cid, old, new: kept.append(new) or True)
    asyncio.run(mp._summarize_history(7, {}))
    assert asked == ["kaia-lora", "kaia-lora"] and "cats" in kept[0]["content"]
