"""Getting the model of her replies onto the GPU when she starts, and saying how it ended.

Start-up asks Ollama to load the model and watches `ollama ps` until it is
there. `StartupLoad.run` ends in one of five ways, told apart because each
wants something else done about it:

    ON_GPU        ready; `share` says how much of it, since a split model is slow
    ON_CPU        loaded into system memory, and still there after one more try
    NOT_LOADED    the request failed, or was still loading at the time limit
    UNKNOWN       Ollama did not say where the model is
    STUCK         on the CPU, and it could not be shown to have let go

Every request it starts is registered for shutdown, and is stopped and waited
for before any ending but ON_GPU, so no load goes on behind a finished
start-up. Cancelled, it stops its request and passes the cancellation on.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from enum import Enum
from typing import Awaitable, Callable, Optional

from utils.infrastructure.logging.kaia_logger import (log_action, log_debug, log_error, log_info, log_success,
                                                      log_warning)


class Ended(Enum):
    ON_GPU = "on the GPU"
    ON_CPU = "on the CPU"
    NOT_LOADED = "not loaded"
    UNKNOWN = "unknown"
    STUCK = "stuck on the CPU"


@dataclass
class Load:
    ended: Ended
    why: str = ""
    share: float = 1.0          # of the model, on the GPU
    seconds: float = 0.0


#: Seconds between two looks at `ollama ps`.
POLL_S = 2.0
#: One answer from `ollama ps`; it hangs when Ollama is deadlocked.
ASK_S = 10.0
#: In system memory this long and still loading: it is not on its way to the GPU.
ON_CPU_S = 60.0
#: Looks at `ollama ps` after the model answered, before its place is unknown.
ASKS_AFTER_ANSWER = 3
#: For an unloaded model to be gone from `ollama ps`, then for CUDA to settle.
UNLOAD_S = 15.0
SETTLE_S = 8.0
RETRY_S = 120.0
#: Before a load that failed is asked for again, once the index has been read.
AGAIN_S = 30.0


def _field(row, name: str, default=None):
    return row.get(name, default) if isinstance(row, dict) else getattr(row, name, default)


class StartupLoad:
    def __init__(self, client, model: str, options: dict, *, wait_s: float,
                 register: Callable[[str, asyncio.Task], None],
                 sleep: Callable[[float], Awaitable] = asyncio.sleep, clock: Callable[[], float] = time.monotonic):
        self.client = client
        self.model = model
        self.options = {**options, "num_predict": 1}      # the runner options of a chat turn, or it loads twice
        self.wait_s = wait_s
        self._register = register
        self._sleep = sleep
        self._clock = clock

    async def run(self) -> Load:
        """Load it, and once more when it lands in system memory."""
        load = await self._attempt(self.wait_s, "prewarm")
        if load.ended is not Ended.ON_CPU:
            return load
        log_warning(f"[Phase 1] {self.model} loaded into system memory; unloading it to try the GPU again.")
        kept = await self._unload()
        if kept:
            return Load(Ended.STUCK, kept, 0.0, load.seconds)
        await self._sleep(SETTLE_S)
        return await self._attempt(RETRY_S, "prewarm_retry")

    async def again(self) -> Load:
        """A load that failed, asked for once more after `AGAIN_S`; says how it ended.
        She is answering people by then, so this one waits its turn at the guard."""
        from utils.infrastructure.gpu.gpu_manager import GPUTaskPriority, gpu_memory_manager
        await self._sleep(AGAIN_S)
        try:
            load = await gpu_memory_manager.run_with_gpu_guard(
                model_name=self.model, coro=lambda: self._attempt(self.wait_s, "prewarm_again"),
                task_id="prewarm_again", priority=GPUTaskPriority.BACKGROUND)
        except Exception as e:
            load = Load(Ended.UNKNOWN, f"{type(e).__name__}: {e}", 0.0)
        report(self.model, load)
        return load

    # ── the parts ────────────────────────────────────────────────────

    async def _share(self) -> tuple[Optional[float], str]:
        """How much of the model is on the GPU (0.0 = all in system memory), or
        None with why: "" when it isn't loaded, else what went wrong asking."""
        try:
            listed = await asyncio.wait_for(self.client.ps(), timeout=ASK_S)
        except Exception as e:
            return None, f"{type(e).__name__}: {e}".rstrip(": ")
        for row in _field(listed, "models") or []:
            name = _field(row, "model") or _field(row, "name") or ""
            if name in (self.model, f"{self.model}:latest"):
                size, vram = _field(row, "size") or 0, _field(row, "size_vram") or 0
                return (min(1.0, vram / size) if size else float(vram > 0)), ""
        return None, ""

    async def _attempt(self, limit: float, name: str) -> Load:
        started = said = self._clock()
        task = asyncio.create_task(self.client.generate(model=self.model, prompt=".", options=self.options,
                                                        keep_alive=-1), name=f"{name}_{self.model}")
        self._register(task.get_name(), task)

        def ended(how: Ended, why: str = "", share: float = 0.0) -> Load:
            return Load(how, why, share, self._clock() - started)

        asks_left = ASKS_AFTER_ANSWER
        try:
            while True:
                await self._sleep(POLL_S)
                now = self._clock()
                share, trouble = await self._share()
                if share:
                    task.add_done_callback(self._answered)       # its one token may still be on the way
                    return ended(Ended.ON_GPU, share=share)
                if task.done():
                    if task.cancelled():
                        return ended(Ended.NOT_LOADED, "the request was cancelled")
                    if task.exception() is not None:
                        return ended(Ended.NOT_LOADED, f"{type(task.exception()).__name__}: {task.exception()}")
                    if share is not None:
                        return ended(Ended.ON_CPU)
                    asks_left -= 1
                    if asks_left <= 0:
                        return ended(Ended.UNKNOWN, trouble or "it answered, and `ollama ps` doesn't list it")
                elif share is not None and now - started > ON_CPU_S:
                    await self._stop(task)
                    return ended(Ended.ON_CPU)
                elif now - started >= limit:
                    await self._stop(task)
                    if trouble:
                        return ended(Ended.UNKNOWN, f"{trouble}, and no answer in {limit:.0f} s")
                    return ended(Ended.ON_CPU if share is not None else Ended.NOT_LOADED,
                                 f"it was still loading after {limit:.0f} s and was stopped")
                if trouble:
                    log_debug(f"[Phase 1] `ollama ps` didn't answer: {trouble}")
                if now - said > 20.0:
                    log_info(f"[Phase 1] Still waiting for {self.model} ({now - started:.0f} s)")
                    said = now
        except BaseException:
            await self._stop(task)
            raise

    def _answered(self, task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            log_warning(f"[Phase 1] {self.model} is on the GPU, but its first answer failed: "
                        f"{type(task.exception()).__name__}: {task.exception()}")

    @staticmethod
    async def _stop(task: asyncio.Task) -> None:
        """Cancelled, and over: closing the request is what stops Ollama loading for it."""
        if not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=5.0)
        if not task.done():
            log_warning(f"[Phase 1] {task.get_name()} didn't stop when it was cancelled")
        elif not task.cancelled():
            task.exception()                                      # looked at, so asyncio doesn't report it later

    async def _unload(self) -> str:
        """Unload it and see it gone. Returns why it can't be said to be, or ""."""
        try:
            await asyncio.wait_for(self.client.generate(model=self.model, options=self.options, keep_alive=0),
                                   timeout=UNLOAD_S)
        except Exception as e:
            return f"the unload failed ({type(e).__name__}: {e})"
        until = self._clock() + UNLOAD_S
        while True:
            share, trouble = await self._share()
            if share is None and not trouble:
                return ""
            if self._clock() >= until:
                return f"`ollama ps` didn't answer ({trouble})" if trouble else "it was still loaded after the unload"
            await self._sleep(POLL_S)


def report(model: str, load: Load) -> None:
    """How it ended, and what to do about it, in the log."""
    if load.ended is Ended.ON_GPU:
        if load.share < 0.99:
            log_warning(f"[Phase 1] Only {load.share:.0%} of {model} fits on the GPU, so replies will be slow. "
                        "`nvidia-smi` shows what else is using it.")
        else:
            log_success(f"[Phase 1] {model} is on the GPU ({load.seconds:.0f} s).")
    elif load.ended is Ended.ON_CPU:
        log_error(f"[Phase 1] {model} is running on the CPU, after a second try too: replies will be very slow. "
                  "Check `nvidia-smi`, then restart Ollama.")
    elif load.ended is Ended.STUCK:
        log_error(f"[Phase 1] {model} is on the CPU and wasn't tried on the GPU again: {load.why}. Restart Ollama.")
    elif load.ended is Ended.NOT_LOADED:
        log_error(f"[Phase 1] {model} didn't load: {load.why}. The next reply asks for it again; "
                  "`journalctl -u ollama` says more.")
    else:
        log_warning(f"[Phase 1] Can't tell where {model} is: {load.why}. Look with `ollama ps`.")


async def load_at_startup(client, model: str, options: dict, *, wait_s: float, registry) -> Load:
    """What start-up calls: load the model, say how it ended, and ask again
    later for one that failed. Raises only a cancellation."""
    loader = StartupLoad(client, model, options, wait_s=wait_s, register=registry.register)
    log_action(f"[Phase 1] Claiming GPU for {model}...")
    try:
        load = await loader.run()
    except Exception as e:
        load = Load(Ended.UNKNOWN, f"{type(e).__name__}: {e}", 0.0)
    report(model, load)
    if load.ended is Ended.NOT_LOADED:
        from utils.infrastructure.gpu.prewarm_recovery import schedule_prewarm_recovery_reload
        schedule_prewarm_recovery_reload(loader.again(), model_name=model, registry=registry)
    return load
