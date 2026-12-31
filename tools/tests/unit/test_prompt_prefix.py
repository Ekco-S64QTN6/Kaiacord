"""The persona stays first and unchanged, and is kept warm in the model's cache."""
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from utils.core import prompt_prefix as pp


def test_nothing_changes_inside_the_persona_turn_to_turn():
    src = Path("utils/core/message_processor.py").read_text(encoding="utf-8")
    assert '.replace("[CURRENT_TIME]"' not in src and "replace(\n            \"[CURRENT_TIME]\"" not in src
    assert 'f"[CURRENT_TIME]: {current_time_str}' in src, "the persona names it; the metadata block supplies it"


def test_the_warm_prompt_stops_inside_what_every_prompt_shares():
    persona = "x" * 1000
    messages = pp.warm_messages(persona)
    assert messages[0]["role"] == "system"
    assert persona.startswith(messages[0]["content"]) and len(messages[0]["content"]) == 1000 - pp.TRIM_CHARS


def test_the_warm_prompt_has_a_user_turn():
    """`kaia-lora`'s template writes the system text inside the first user message.
    Without one the warm-up reached the model as a single token, 239 times, and
    each cleared the cache it was there to fill."""
    messages = pp.warm_messages("x" * 1000)
    assert [m["role"] for m in messages] == ["system", "user"] and messages[1]["content"]
    template = Path("finetune/Modelfile").read_text(encoding="utf-8").split('TEMPLATE """')[1].split('"""')[0]
    assert "$system" in template.split('eq .Role "user"')[1].split("else if")[0], \
        "the template no longer writes the system text in the first user turn: check the warm-up against it"


def test_a_warm_up_the_template_swallowed_is_reported_not_counted(monkeypatch):
    said = []
    monkeypatch.setattr(pp, "log_warning", said.append)

    async def warm(tokens):
        client = AsyncMock()
        client.chat.return_value = {"prompt_eval_count": tokens, "message": {"content": ""}}
        with patch("utils.social.kaia_social_responder.load_persona_async", AsyncMock(return_value="p" * 22_000)):
            return await pp.warm(client, "kaia-lora")
    assert asyncio.run(warm(1)) is False and "1 tokens" in said[0]
    assert asyncio.run(warm(4374)) is True and len(said) == 1


def test_cold_is_told_from_warm_by_the_measured_rates():
    assert pp.looks_cold(17420, 14_785_000_000)          # a real turn, nothing reused
    assert not pp.looks_cold(10783, 6_430_000_000)       # the persona reused
    assert not pp.looks_cold(800, 800_000_000)           # too short to tell
    assert not pp.looks_cold(None, None)


def test_a_cold_turn_warms_once_and_not_again_soon(monkeypatch):
    async def scenario():
        monkeypatch.setattr(pp, "_last_warm", 0.0)
        monkeypatch.setattr(pp, "_warming", False)
        warm = AsyncMock(return_value=True)
        monkeypatch.setattr(pp, "warm", warm)
        cold = {"prompt_eval_count": 17000, "prompt_eval_duration": 15_000_000_000}
        warmish = {"prompt_eval_count": 17000, "prompt_eval_duration": 10_000_000_000}
        assert pp.note_turn(warmish, object(), "m", now=10_000.0) is None
        task = pp.note_turn(cold, object(), "m", now=10_000.0)
        assert task is not None
        await task
        monkeypatch.setattr(pp, "_last_warm", 10_000.0)
        assert pp.note_turn(cold, object(), "m", now=10_100.0) is None, "inside the gap"
        task = pp.note_turn(cold, object(), "m", now=10_000.0 + pp.MIN_GAP_S + 1)
        assert task is not None
        await task
    asyncio.run(scenario())


def test_a_failed_warm_up_is_not_an_error():
    async def scenario():
        client = AsyncMock()
        client.chat.side_effect = RuntimeError("model gone")
        with patch("utils.social.kaia_social_responder.load_persona_async", AsyncMock(return_value="p" * 500)):
            assert await pp.warm(client, "m") is False
        assert pp._warming is False
    asyncio.run(scenario())


def _replies_on(monkeypatch, replies="kaia-lora", chat="gemma3:12b"):
    from utils.infrastructure.system.yaml_config import config
    values = {"models.chat": chat, "models.replies": replies}
    monkeypatch.setattr(config, "get_path", lambda key, default=None: values.get(key, default))
    monkeypatch.setattr(pp, "_client", object())
    monkeypatch.setattr(pp, "RETURN_AFTER_S", 0.05)


def test_other_work_hands_the_card_back_to_the_replies_model_once_quiet(monkeypatch):
    """Only one model fits: a quip or a night's dreams on the chat model evicts the
    one people talk to, and the next reply paid the reload and a cold persona."""
    from utils.infrastructure.gpu.gpu_manager import ModelContextMonitor
    _replies_on(monkeypatch)
    monkeypatch.setattr(ModelContextMonitor, "_current_model", "gemma3:12b")
    warm = AsyncMock(return_value=True)
    monkeypatch.setattr(pp, "warm", warm)

    async def scenario():
        first = pp.after_model_use("gemma3:12b")
        await asyncio.sleep(0.02)
        assert pp.after_model_use("gemma3:12b") is first      # a batch: one wait, reset
        assert pp.after_model_use("nomic-embed-text-cpu") is None  # embeds on the CPU, evicts nothing
        await first
    asyncio.run(scenario())
    warm.assert_awaited_once()
    assert warm.await_args.args[1] == "kaia-lora"


def test_a_picture_answered_by_another_model_hands_the_card_back(monkeypatch):
    """Also when her replies are on the chat model: only the picture was not."""
    from utils.infrastructure.gpu.gpu_manager import ModelContextMonitor
    for replies, back in (("kaia-lora", "kaia-lora"), ("", "gemma3:12b")):
        _replies_on(monkeypatch, replies=replies)
        monkeypatch.setattr(pp, "_return_task", None)
        monkeypatch.setattr(ModelContextMonitor, "_current_model", "sees")
        warm = AsyncMock(return_value=True)
        monkeypatch.setattr(pp, "warm", warm)

        async def scenario():
            await pp.after_model_use("sees")
        asyncio.run(scenario())
        assert warm.await_args.args[1] == back


def test_no_swap_back_for_a_reply_one_model_or_a_reply_that_got_there_first(monkeypatch):
    from utils.infrastructure.gpu.gpu_manager import ModelContextMonitor
    warm = AsyncMock(return_value=True)
    monkeypatch.setattr(pp, "warm", warm)
    _replies_on(monkeypatch)
    assert pp.after_model_use("kaia-lora") is None                       # the replies model itself
    _replies_on(monkeypatch, replies="")
    assert pp.after_model_use("gemma3:12b") is None                      # replies are on the chat model
    _replies_on(monkeypatch)
    monkeypatch.setattr(pp, "_client", None)
    assert pp.after_model_use("gemma3:12b") is None                      # not started by the bot

    _replies_on(monkeypatch)
    monkeypatch.setattr(ModelContextMonitor, "_current_model", "kaia-lora")

    async def scenario():
        return await pp.after_model_use("gemma3:12b")
    assert asyncio.run(scenario()) is False                              # a reply already loaded it
    warm.assert_not_awaited()


def test_the_gpu_guard_reports_each_model_it_ran(monkeypatch):
    from utils.infrastructure.gpu import gpu_manager
    seen = []
    monkeypatch.setattr(pp, "after_model_use", lambda model: seen.append(model))

    async def job():
        return "done"
    assert asyncio.run(gpu_manager.run_with_gpu_guard("gemma3:12b", job, task_id="t")) == "done"
    assert seen == ["gemma3:12b"]


def test_the_swap_back_waits_its_turn_for_the_gpu(monkeypatch):
    """Started from inside the guard, the task inherited its "already holding the
    GPU" flag and ran beside whatever held the semaphore."""
    from utils.infrastructure.gpu import gpu_manager
    _replies_on(monkeypatch)
    monkeypatch.setattr(pp, "RETURN_AFTER_S", 0.0)
    monkeypatch.setattr(gpu_manager.ModelContextMonitor, "_current_model", None)
    inside = []

    async def warm(client, model):
        inside.append(gpu_manager.gpu_context_active.get())
        return True
    monkeypatch.setattr(pp, "warm", warm)

    async def scenario():
        async def job():
            return "done"
        await gpu_manager.run_with_gpu_guard("gemma3:12b", job, task_id="t")
        await pp._return_task
    asyncio.run(scenario())
    assert inside == [False]


def _loaded(*names):
    """An Ollama client that has these models in memory."""
    from types import SimpleNamespace
    return SimpleNamespace(ps=AsyncMock(return_value=SimpleNamespace(models=[SimpleNamespace(model=n) for n in names])))


def test_a_tool_that_took_the_card_hands_it_back(monkeypatch):
    """The news digest runs in a process of its own, where the guard can't see it: it left
    the chat model in memory, and whoever spoke next waited for a load."""
    from utils.infrastructure.gpu.gpu_manager import ModelContextMonitor
    _replies_on(monkeypatch)
    monkeypatch.setattr(ModelContextMonitor, "_current_model", "kaia-lora")          # what the guard still believes
    monkeypatch.setattr(pp, "_client", _loaded("gemma3:12b", "nomic-embed-text-cpu:latest"))
    warm = AsyncMock(return_value=True)
    monkeypatch.setattr(pp, "warm", warm)

    async def scenario():
        return await (await pp.after_a_tool())
    assert asyncio.run(scenario()) is True
    assert warm.await_args.args[1] == "kaia-lora"


@pytest.mark.swallows
def test_a_tool_that_left_the_card_alone_or_an_owner_who_freed_it_loads_nothing(monkeypatch):
    warm = AsyncMock(return_value=True)
    monkeypatch.setattr(pp, "warm", warm)
    _replies_on(monkeypatch)
    for client in (_loaded("kaia-lora:latest"), _loaded("nomic-embed-text-cpu:latest"), _loaded(), None, object()):
        monkeypatch.setattr(pp, "_client", client)
        assert asyncio.run(pp.after_a_tool()) is None, client
    _replies_on(monkeypatch, replies="")
    monkeypatch.setattr(pp, "_client", _loaded("gemma3:12b"))
    assert asyncio.run(pp.after_a_tool()) is None, "one model writes everything"
    warm.assert_not_awaited()


def test_each_tool_the_bot_runs_is_followed_by_the_check(monkeypatch, tmp_path):
    import sys
    from utils.core import ingress
    from utils.core.background_tasks import CoreTaskManager
    after = AsyncMock(return_value=None)
    monkeypatch.setattr(pp, "after_a_tool", after)

    async def news():
        child = await asyncio.create_subprocess_exec(sys.executable, "-c", "print('filed')", start_new_session=True,
                                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        return await CoreTaskManager.__new__(CoreTaskManager)._communicate_or_kill(child, "news", timeout=30)
    out, _ = asyncio.run(news())
    assert out.strip() == b"filed" and after.await_count == 1

    class Child:
        pid, returncode = 1, 0

        def communicate(self, timeout=None):
            return "filed", ""

    async def start(cmd):
        return Child()
    monkeypatch.setattr(ingress, "_start_child_owned", start)
    assert asyncio.run(ingress.run()).stdout == "filed" and after.await_count == 2


def test_a_stalled_model_probe_cannot_hold_up_a_finished_tool(monkeypatch):
    _replies_on(monkeypatch)
    monkeypatch.setattr(pp, "PROBE_TIMEOUT_S", 0.02, raising=False)
    stopped = asyncio.Event()

    async def hang():
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    client = _loaded()
    client.ps = hang
    monkeypatch.setattr(pp, "_client", client)
    assert asyncio.run(asyncio.wait_for(pp.after_a_tool(), timeout=0.5)) is None
    assert stopped.is_set() and pp._return_task is None
