# VRAM Management System - RTX 3060 12GB

## Hardware Specs
- **GPU**: RTX 3060 12GB VRAM
- **CPU**: Ryzen 5 9600X  
- **RAM**: 32GB system RAM

## Model Specification

| Model | Purpose | Runs On | VRAM Impact |
|:------|:--------|:--------|:------------|
| **gemma3:12b** | Chat / Generation / Vision | GPU | 6.8 GiB weights; ~9.5 GiB loaded at 16,384 context (table below) |
| **nomic-embed-text-cpu** | RAG Embeddings | CPU (`num_gpu: 0`) | 0 GB |

Two models on the card at most, one at a time; intent is matched by regex, with no classifier model. The chat model is
`models.chat` (`gemma3:12b`). Her replies to people can go to another, `models.replies`: `kaia-lora`
is gemma3:12b with her persona LoRA merged in, the same size and context budget. Only one of the
two fits in 12 GB: other work (a quip, an opener, a night's dreams) evicts the replies model, and
once that work has been quiet for 30 s `prompt_prefix.after_model_use` loads it back with the
persona (about 5 s), so the background job pays the swap and the next reply does not. The
warm-up waits its turn behind the GPU semaphore like any other call: the guard reports the model
only after leaving its own context, so the task it starts does not count as already holding the GPU.

## VRAM Allocation Strategy

Kaia is optimized for continuous presence on a single 12GB GPU: one generation model is resident at a time and all auxiliary inference (embeddings, transcription) runs on the CPU. With `models.replies` unset the chat model never leaves; with it set, the two trade places as described above.

### 1. Residency Policy
- **Chat Model** (`gemma3:12b`): Stays loaded in VRAM permanently — *provided every request asks
  for the same runner*. Ollama keeps one runner per model and reloads it whenever a request's
  `num_ctx`, `num_gpu`, `num_thread` or `main_gpu` differ from the loaded one, so a single call
  that builds its own options evicts the chat runner and the next chat turn pays a full reload.
  Build options with `gpu_manager.chat_options(**overrides)` and override sampling
  (`temperature`, `num_predict`) only. Until September 2026 the inner monologue sent no
  `num_ctx`, and its journal entries show gemma3 reloading at 4,096 context every 15 minutes.
  `journalctl -u ollama | grep "n_ctx  "` lists every load with its context size.
  Send `keep_alive: -1` as well: this Ollama sets no `OLLAMA_KEEP_ALIVE`, so a request without it
  resets the loaded model to a five-minute expiry. Raw HTTP calls count too — the nightly metadata
  enrichment sent none and the model unloaded after every pass. `test_chat_model_calls.py` checks
  both the client calls and raw payloads.
- **Embedding Model** (`nomic-embed-text-cpu`): Runs on CPU via `ollama_additional_kwargs: {"num_gpu": 0}`. Zero VRAM usage.

### 2. Context Window Optimization
- **Default Window**: 16,384 tokens (`performance.max_context_tokens`).
  The per-turn budget subtracts `system_reserve_tokens` and `max_response_tokens` before
  splitting the remainder between RAG and history, so anything added to the system prompt
  comes directly out of retrieval headroom.
- **VRAM Impact**, measured from Ollama's own load lines and `nvidia-smi` — gemma3 keeps a
  full-length KV cache for its global layers and a 1,536-cell one for its sliding-window
  layers, and loads its vision encoder beside the text model:

  | `max_context_tokens` | Weights | KV cache (f16) | Vision encoder + buffers | `llama-server` total |
  |:--|:--|:--|:--|:--|
  | 16,384 | 6.8 GiB | 1.5 GiB | ~1.2 GiB | ~9.5 GiB |
  | 24,576 | 6.8 GiB | 2.0 GiB | ~1.2 GiB | 9.9 GiB (10,188 MiB measured) |
  | 32,768, `q8_0` KV + flash attention | 6.8 GiB | ~1.5 GiB (q8_0) | ~1.2 GiB | 9.5 GiB (9,732 MiB measured 10 Nov 2026) |

  All 49 layers stay on the GPU at either size. The desktop, a browser and Discord take
  roughly another 1.2 GiB of the 12, so at 24,576 the card sits within a few hundred MiB of
  full. The KV cache is the one large piece that can shrink without losing context:
  `OLLAMA_KV_CACHE_TYPE=q8_0` (with `OLLAMA_FLASH_ATTENTION=1`) in Ollama's service
  environment halves it, about 1 GiB back at 24,576.
- **The bot process itself must hold no GPU memory.** `clear_gpu_memory()` called
  `torch.cuda.synchronize()` and `empty_cache()` in a process that never uses CUDA, which
  *created* a 104 MiB context on every boot. It now returns unless this process has
  initialised CUDA. `nvidia-smi --query-compute-apps=pid,used_memory --format=csv` should show
  only `llama-server` for the bot's side. Ollama's scheduler *predicts* far more (16 GiB
  at 24,576) and logs "predicted to exceed available memory, evicting" — that is its
  estimate, not the allocation, and what it evicts is the CPU embedding runner.

### 3. GPU Semaphore Guard
The system uses a global `asyncio.Semaphore(1)` to prevent concurrent GPU access:
- All GPU-bound operations (chat, dream generation, dream consolidation, board replies,
  metadata enrichment) acquire the semaphore before calling Ollama.
- Every call carries a `GPUTaskPriority`, but it is only logged: the semaphore is first come,
  first served, so live chat does not jump ahead of queued `BACKGROUND` work. The number waiting
  (`gpu_queue_depth()`) is the queue size in `!sysmon` and on the dashboard.

**The semaphore does not span processes.** `gpu_semaphore = asyncio.Semaphore(1)` is a
module-level object, so a standalone tool — `consolidate_dreams.py`, `enrich_metadata.py`,
the news refresh subprocess — gets its *own* semaphore that
coordinates with nothing the bot is doing. Calling `run_with_gpu_guard` there serialises the tool
against itself and nothing more.

What actually keeps them from colliding is the Ollama daemon: both processes talk to one server,
which queues work per model rather than running it concurrently. So the failure mode is **latency,
not VRAM thrash or corruption** — a message arriving mid-batch waits for the in-flight generation
to finish, which for a 400-token metadata call is several seconds.

Practical consequence: a long batch is safe to run while she is up, but it will make her slower to
answer for as long as it runs. Stop it if someone is actually talking to her. Every batch tool in
this repository is resumable and idempotent for that reason.
- A `ContextVar` tracks re-entrancy to prevent deadlocks from nested GPU calls.
- The guard is managed through `GPUMemoryManager.run_with_gpu_guard()`.

### 4. Boot Sequence (Phase 1/2/3)
On startup, `on_ready()` runs a sequenced boot:
- **Phase 1**: `gemma3:12b` loaded exclusively via direct `ollama.generate()` under `_gpu_startup_lock`. Timeout: `timeouts.model_load_seconds` (default 300 s). A 5s recovery delay after Ollama cleanup ensures the daemon is ready.
- **Phase 1.5**: `IntentParser` (regex, no model) is attached to the message processor.
- **Phase 2**: Bot marked ready to serve messages.
- **Phase 3**: RAG init and knowledge refresh — background, non-blocking. There is no
  classifier to warm.

A source-level review of the current Phase 1 state machine, its recovery failure modes, and an offline fake-Ollama test plan is documented in [GPU bootstrap recovery review](gpu-bootstrap-recovery-review.md). It is review-only: `Kaiacord.py` remains untouched pending maintainer approval.

## Performance Monitoring

`stats_tracker` records every turn's response time, which the dashboard shows
alongside VRAM, and a message that takes longer than 30 s to handle logs a
`Slow response` warning (`timed_response` on `on_message`).

### Performance Indicators
| Metric | Healthy Range | Action on Degradation |
|:---|:---|:---|
| **Chat Latency** | < 10.0s | Check for background model updates or GPU temperature. |
| **RAG Retrieval** | < 2.0s | Verify vector index integrity or disk I/O speed. |
| **Memory Pressure** | < 11.5GB | Check `nvidia-smi` for another process holding VRAM; see `max_context_tokens` in `kaia.yaml`. |

## Graceful Shutdown & VRAM Teardown

If the application is stopped (either via `Ctrl+C` or the dashboard `[Q]uit` key), it triggers a specialized multi-tier teardown to ensure Ollama completely releases the 12GB VRAM lock:
1. **Asynchronous Teardown**: `dashboard_manager.py` utilizes `asyncio.shield` to forcibly finalize HTTP unloading requests during OS interrupt signals, before the event loop drops.
2. **Synchronous Fallback**: For hard-kills, `kill_orphaned_runners()` in `clear_gpu_memory.py` is called. It bypasses `asyncio` entirely, issuing blocking `urllib` POST requests with `keep_alive: 0` to immediately flush the Master Ollama daemon, followed by actively terminating `ollama runner` processes if they refuse to close.

## Troubleshooting VRAM Issues

### CUDA Out of Memory (OOM) (`cudaMalloc failed`)
If you encounter OOM errors (e.g., during model pre-warming or generation):
1. **Something else holds VRAM.** At 16,384 context the model takes ~9.5 GiB and the desktop about
   another 1.2, so a game or a second model leaves too little.
   `nvidia-smi --query-compute-apps=pid,used_memory --format=csv` shows who holds what.
   - *Fix*: free the card, or lower `performance.max_context_tokens` in `config/kaia.yaml` (the
     KV cache shrinks with it), or set `OLLAMA_KV_CACHE_TYPE=q8_0` as above.
2. **Restart Kaia**: `bash scripts/kaia-tools.sh` → restart, which waits for the old process to exit.
3. **Clear GPU Cache**: `venv/bin/python3 utils/infrastructure/gpu/clear_gpu_memory.py`.
4. **Fine-tuning** wants the card to itself: `finetune/02_check_hardware.py` refuses to start with
   less than 9.5 GB free, which is what it finds while the bot holds the model.

## Summary
✅ **Chat model always resident** for low latency.
✅ **Embeddings on CPU, no classifier model** — the GPU belongs to the chat model.
✅ **16,384-token context** by default (`performance.max_context_tokens`), measured against the 12 GB card.
✅ **Semaphore guard** prevents concurrent GPU access.
✅ Sequenced Phase 1/2/3 boot prevents VRAM contention at startup.
