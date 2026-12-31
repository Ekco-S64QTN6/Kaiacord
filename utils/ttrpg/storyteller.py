"""Prose for the game, from the model that writes her replies.

A player is waiting for it, usually between two lines of chat, and that model is the one
on the card. The chat model has to be loaded first and the replies model loaded back
after: some 7 seconds on the scene, and as many again on the next reply to anyone.

The model only tells. What happened is decided before it is asked, so a scene that could
not be written comes back as "" and the caller goes on without it.
"""
from __future__ import annotations

import asyncio
import uuid

from utils.infrastructure.logging.kaia_logger import log_error, log_warning
from utils.ttrpg.narration import finish_cleanly


async def tell(ctx, messages: list, *, task: str, num_predict: int, temperature: float = 0.85,
               timeout: float = 45.0) -> str:
    """The scene, ending on a whole sentence, or "" (and why, in the log)."""
    from utils.infrastructure.gpu.gpu_manager import GPUTaskPriority, chat_options, gpu_memory_manager
    from utils.infrastructure.gpu.stand_in import stand_in
    from utils.infrastructure.system.yaml_config import config
    model = config.replies_model
    while True:
        try:
            response = await gpu_memory_manager.run_with_gpu_guard(
                model_name=model, priority=GPUTaskPriority.CHAT,
                coro=lambda: asyncio.wait_for(ctx.ollama_client.chat(
                    model=model, messages=messages, keep_alive=-1,
                    options=chat_options(num_predict=num_predict, temperature=temperature)), timeout=timeout),
                task_id=f"{task}_{uuid.uuid4().hex[:8]}")
            text = finish_cleanly(response["message"]["content"].strip().replace("```", ""))
        except Exception as e:
            other = stand_in(model, e)
            if other != model:
                model = other
                continue
            log_error(f"[{task}] not written: {type(e).__name__}: {e}")
            return ""
        if not text:
            log_warning(f"[{task}] the model wrote nothing")
        return text
