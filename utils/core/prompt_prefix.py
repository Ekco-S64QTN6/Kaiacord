"""Keeps the start of her prompt in the model's cache.

Every reply reprocessed its whole prompt, about 16,000 tokens and 12 of the 22
seconds of a turn, though the persona at the front of it never changes.
gemma3 has sliding-window attention, so llama-server can only resume from a
context checkpoint, and it writes those at the end of a prompt, never partway
through. A request that is the persona and next to nothing else leaves a
checkpoint where every later prompt can pick up. Measured on a 10,783-token
prompt: 9.7 s, then 6.4 s on each turn after one of these, other calls in
between or not.

The request needs a user turn. `kaia-lora`'s template writes the system text
inside the first user message, as its trainer did, so a system message on its
own renders to nothing: the model read one token, kept no persona, and threw
away the checkpoints it had.

Two things keep it working. Nothing in the persona changes from turn to turn:
the time went in at token 1,231 and cost the whole prefix, so it lives in the
metadata block now. And the warm-up is repeated when a turn comes back cold, as
one does after the model is reloaded or the cache rolls over.

When her replies are on another model than the rest of her work
(`models.replies`), only one of the two fits on the card, and every quip, opener
or thought evicts the one people talk to. After such work has been quiet for
`RETURN_AFTER_S`, the replies model is loaded back with the persona, so the swap
is paid by the background job and not by the next reply.
"""
from __future__ import annotations

import asyncio
import time
import uuid

from utils.infrastructure.logging.kaia_logger import log_debug, log_warning

#: Cut from the end of the persona, so the checkpoint falls inside what every
#: prompt shares: one written just past the shared text cannot be resumed from.
TRIM_CHARS = 200
#: English runs about five characters a token here. A warm-up that came back as
#: fewer tokens than this allows was not the persona.
CHARS_PER_TOKEN_MOST = 12
#: Per token of a prompt nothing was reused for: 0.85–0.90 ms. A 16,000-token
#: turn that picked up the persona averages about 0.63.
COLD_S_PER_TOKEN = 0.00075
#: Too short to tell, and not worth a warm-up: a monologue, a short task.
MIN_TOKENS = 6000
MIN_GAP_S = 600

#: Quiet this long after other work before the replies model is loaded back:
#: a batch (a night's dreams) runs as one and swaps back once.
RETURN_AFTER_S = 30.0
# Tool completion must not depend on Ollama responding to the residency probe.
PROBE_TIMEOUT_S = 3.0

_last_warm = 0.0
_warming = False
_client = None            # set by keep_replies_resident(), at boot
_return_task = None
_other_used_at = 0.0


def _field(response, key: str):
    """A field of an Ollama response, which is a dict or an object."""
    return response.get(key) if hasattr(response, "get") else getattr(response, key, None)


def warm_messages(persona: str) -> list:
    return [{"role": "system", "content": persona[:-TRIM_CHARS]}, {"role": "user", "content": "."}]


def looks_cold(prompt_eval_count, prompt_eval_duration_ns) -> bool:
    if not prompt_eval_count or not prompt_eval_duration_ns or prompt_eval_count < MIN_TOKENS:
        return False
    return prompt_eval_duration_ns / 1e9 / prompt_eval_count > COLD_S_PER_TOKEN


async def warm(ollama_client, chat_model: str) -> bool:
    """One request that is the persona alone. Never raises: a missed warm-up costs
    one slow turn, not a reply."""
    global _last_warm, _warming
    if _warming:
        return False
    _warming = True
    _last_warm = time.time()
    try:
        from utils.infrastructure.gpu.gpu_manager import GPUTaskPriority, chat_options, gpu_memory_manager
        from utils.social.kaia_social_responder import load_persona_async
        persona = await load_persona_async()
        if not persona or len(persona) <= TRIM_CHARS:
            return False
        response = await gpu_memory_manager.run_with_gpu_guard(
            model_name=chat_model, priority=GPUTaskPriority.BACKGROUND,
            coro=lambda: asyncio.wait_for(
                ollama_client.chat(model=chat_model, messages=warm_messages(persona),
                                   options=chat_options(num_predict=1, temperature=0.0), keep_alive=-1),
                timeout=120),
            task_id=f"prefix_warm_{uuid.uuid4().hex[:8]}")
        read = _field(response, "prompt_eval_count")
        if isinstance(read, int) and read < len(persona) // CHARS_PER_TOKEN_MOST:
            log_warning(f"[prompt_prefix] the warm-up for {chat_model} reached the model as {read} tokens, not the "
                        f"persona: its template drops what was sent, and every reply reads its whole prompt")
            return False
        log_debug(f"[prompt_prefix] persona warmed into the model's cache ({read} tokens)")
        return True
    except Exception as e:
        log_debug(f"[prompt_prefix] warm-up skipped: {type(e).__name__}: {e}")
        return False
    finally:
        _warming = False


def keep_replies_resident(ollama_client) -> None:
    """At boot: after other work evicts the replies model, load it back (see
    `after_model_use`)."""
    global _client
    _client = ollama_client


def after_model_use(model_name: str, now=None):
    """Called by the GPU guard after each model call. Returns the task that will
    load the replies model back, if one is waiting."""
    global _return_task, _other_used_at
    if _client is None or not model_name or "embed" in model_name:
        return None
    from utils.infrastructure.system.yaml_config import config
    replies = config.replies_model
    if model_name == replies or replies == config.chat_model:
        return None
    _other_used_at = time.time() if now is None else now
    if _return_task is not None and not _return_task.done():
        return _return_task
    from utils.infrastructure.monitoring.async_task_registry import task_registry
    _return_task = asyncio.create_task(_return_when_quiet(replies))
    task_registry.register(f"replies_back_{uuid.uuid4().hex[:6]}", _return_task)
    return _return_task


async def after_a_tool():
    """After a tool the bot ran in a process of its own (the news, enrichment, dream
    consolidation): it uses the card where the GPU guard can't see it, and left the
    replies model unloaded until something else happened to bring it back. Asks Ollama
    what is loaded. With neither model there the owner has freed the card, and it is
    left free. Returns the task that will load the replies model, if any; never raises."""
    if _client is None:
        return None
    try:
        from utils.infrastructure.gpu.gpu_manager import ModelContextMonitor
        from utils.infrastructure.system.yaml_config import config
        replies, chat = (str(m).removesuffix(":latest") for m in (config.replies_model, config.chat_model))
        if replies == chat:
            return None
        status = await asyncio.wait_for(_client.ps(), timeout=PROBE_TIMEOUT_S)
        loaded = {str(_field(m, "model")).removesuffix(":latest") for m in _field(status, "models") or ()}
        if replies in loaded or chat not in loaded:
            return None
        await ModelContextMonitor.set_model(config.chat_model)      # what is there, not what the guard last saw
        return after_model_use(config.chat_model)
    except Exception as e:
        log_debug(f"[prompt_prefix] could not ask what is loaded: {type(e).__name__}: {e}")
        return None


async def _return_when_quiet(model: str) -> bool:
    while (wait := _other_used_at + RETURN_AFTER_S - time.time()) > 0:
        await asyncio.sleep(wait)
    from utils.infrastructure.gpu.gpu_manager import ModelContextMonitor
    if ModelContextMonitor._current_model == model:      # a reply got there first
        return False
    log_debug(f"[prompt_prefix] other work done; loading {model} back for replies")
    return await warm(_client, model)


def note_turn(response, ollama_client, chat_model: str, now=None):
    """After a generation: if nothing was reused, warm again for the next turn.
    Returns the task it started, if any."""
    if not looks_cold(_field(response, "prompt_eval_count"), _field(response, "prompt_eval_duration")):
        return None
    now = time.time() if now is None else now
    if _warming or now - _last_warm < MIN_GAP_S:
        return None
    from utils.infrastructure.monitoring.async_task_registry import task_registry
    task = asyncio.create_task(warm(ollama_client, chat_model))
    task_registry.register(f"prefix_warm_{uuid.uuid4().hex[:6]}", task)
    return task
