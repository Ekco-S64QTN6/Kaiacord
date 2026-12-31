# GPU and VRAM

How one 12 GB card serves Kaia: which model is resident, why every call sends the same options,
how calls are serialised, and what each setting costs in VRAM. Measured on the reference machine:
an RTX 3060 (12 GB), a Ryzen 5 9600X and 32 GB of RAM.

## Models

| Model | Purpose | Runs on | VRAM |
|:--|:--|:--|:--|
| **gemma3:12b** (`models.chat`) | What nobody is waiting for: dreams, posts, extractions, the tools | GPU | 6.8 GiB weights; ~9.5 GiB loaded (table below) |
| **kaia-lora** (`models.replies`) | What somebody is waiting for: her replies, pictures included, the game's scenes, a drawing's idea and her line about it | GPU | 6.9 GiB weights; 8.1 GiB loaded at 32,768 context |
| **nomic-embed-text-cpu** | Retrieval embeddings | CPU (`num_gpu: 0`) | 0 GB |

Intent is matched by regex, with no classifier model. `kaia-lora` is Gemma 4 12B with her persona LoRA merged in
([Fine-tuning](fine-tuning.md)); without one, `models.replies` is empty and `gemma3:12b` writes her replies too. She is told
which open model writes them (`model_digest.make_of` asks Ollama), so the prompt does not name last month's.

### Two models, one card

Only one of the two fits in 12 GB, so they trade places. A trade costs about 7 s, twice: once for the job that needs the
other model, once for whoever writes to her next. So the rule is who waits:

- **What someone waits for goes to the replies model,** which is on the card already. Measured on the game's scenes, the same
  prompts on both: 1.3–5 s on the replies model, 10 s for the first one on the chat model and 8 s to come back. The game asks
  through one function, `ttrpg/storyteller.tell`. Condensing a long channel belongs here too: it runs on the heels of a
  reply, and on the chat model it was behind most replies that had to wait for a swap. So does an opener: people answer it,
  and it is said in the voice they are answered in.
- **Extraction stays on the chat model.** A model trained on conversation answers a page of notes as if someone had spoken.
- Other work (a quip, a thought, a night's dreams) evicts the replies model. Once that work has been quiet for 30 s,
  `prompt_prefix.after_model_use` loads it back with the persona (about 5 s), so the background job pays for the swap and the
  next reply does not.
- A tool the bot runs in its own process (the news, enrichment, dream consolidation) is out of the guard's sight. When one
  ends, `prompt_prefix.after_a_tool` asks Ollama what is loaded and does the same. With neither model there, the card was
  freed on purpose and stays free.
- **A model that is gone** (the tag removed; it is built here and can't be pulled) is stood in for by the chat model, with an
  error in the log (`gpu/stand_in.py`). `health_check.py` lists it as missing. Any other failure is not: a second model
  would find the same full card.
- **The warm-up needs a user turn.** Gemma 3's template writes the system text inside the first user message, so a system
  message alone reaches that model as one token, caches nothing and clears what was cached. Every reply then reads its whole
  prompt (8.5 s for 9,300 tokens against 4.9 s). The warm-up checks the token count that came back and warns when it was not
  the persona.
- The warm-up waits behind the GPU semaphore like any other call. The guard reports the model only after leaving its own
  context, so the task it starts does not count as already holding the GPU.

### Where the models are kept

Ollama's service reads its own folder (`/var/lib/ollama` for a packaged install on Arch). To keep the models on another disk,
copy the folder, set `OLLAMA_MODELS` in a drop-in for the service (`systemctl edit ollama`), make sure the service's user can
read it and restart Ollama. `ollama list` must show the same models before the old folder goes.

## Allocation

One generation model is resident at a time, and everything else (embeddings, transcription) runs on the CPU. With
`models.replies` unset the chat model never leaves; with it set, the two trade places as described above. `models.pictures` can name a
third, for replies to a message with a picture in it, and it trades places the same way.

### 1. Residency
- **The chat model** stays loaded, *provided every request asks for the same runner*. Ollama keeps one runner per model and reloads it whenever a request's
  `num_ctx`, `num_gpu`, `num_thread` or `main_gpu` differ from the loaded one, so a single call
  that builds its own options evicts the chat runner and the next chat turn pays a full reload.
  Build options with `gpu_manager.chat_options(**overrides)` and override sampling
  (`temperature`, `num_predict`) only. `journalctl -u ollama | grep "n_ctx  "` lists every load
  with its context size, so an unexpected reload shows there.
  Send `keep_alive: -1` as well: with no `OLLAMA_KEEP_ALIVE` set, a request without it resets the
  loaded model to a five-minute expiry. Raw HTTP calls count too. `test_chat_model_calls.py`
  checks both the client calls and raw payloads.
- **The embedding model** (`nomic-embed-text-cpu`) runs on the CPU (`ollama_additional_kwargs: {"num_gpu": 0}`) and uses no
  VRAM.

### 2. The context window
- **Default window**: 16,384 tokens (`performance.max_context_tokens`).
  The per-turn budget subtracts `system_reserve_tokens` and `max_response_tokens` before
  splitting the remainder between RAG and history, so anything added to the system prompt
  comes directly out of retrieval headroom.
- **What it costs** on `gemma3:12b`, measured from Ollama's own load lines and `nvidia-smi`. It keeps a
  full-length KV cache for its global layers and a 1,536-cell one for its sliding-window layers,
  and loads its vision encoder beside the text model:

  | `max_context_tokens` | Weights | KV cache (f16) | Vision encoder + buffers | `llama-server` total |
  |:--|:--|:--|:--|:--|
  | 16,384 | 6.8 GiB | 1.5 GiB | ~1.2 GiB | ~9.5 GiB |
  | 24,576 | 6.8 GiB | 2.0 GiB | ~1.2 GiB | 9.9 GiB (10,188 MiB measured) |
  | 32,768, `q8_0` KV + flash attention | 6.8 GiB | ~1.5 GiB (q8_0) | ~1.2 GiB | 9.5 GiB (9,732 MiB measured 10 Nov 2026) |

  `kaia-lora` on Gemma 4 is smaller: 8,278 MiB in all at 32,768 with `q8_0`, of which the KV cache is 0.5 GiB. It has no
  vision encoder, only a small picture input of 120 MB.

  All 49 layers stay on the GPU at either size. The desktop, a browser and Discord take
  roughly another 1.2 GiB of the 12, so at 24,576 the card sits within a few hundred MiB of
  full. The KV cache is the one large piece that can shrink without losing context:
  `OLLAMA_KV_CACHE_TYPE=q8_0` (with `OLLAMA_FLASH_ATTENTION=1`) in Ollama's service
  environment halves it, about 1 GiB back at 24,576.
- **The bot process itself holds no GPU memory.** No CUDA, Numba or torch runs in it:
  `clear_gpu_memory()` returns unless this process has initialised CUDA, since calling into CUDA
  would create a context of its own. `nvidia-smi --query-compute-apps=pid,used_memory --format=csv`
  should show only `llama-server` for the bot's side. Ollama's scheduler *predicts* far more (16 GiB
  at 24,576) and logs "predicted to exceed available memory, evicting": that is its estimate, not
  the allocation, and what it evicts is the CPU embedding runner.

### 3. The GPU guard
One `asyncio.Semaphore(1)` keeps model calls inside the bot from running at once:
- All GPU-bound operations (chat, dream generation, dream consolidation, board replies,
  metadata enrichment) acquire the semaphore before calling Ollama.
- Every call carries a `GPUTaskPriority`, but it is only logged: the semaphore is first come,
  first served, so live chat does not jump ahead of queued `BACKGROUND` work. The number waiting
  (`gpu_queue_depth()`) is the queue size in `!sysmon` and on the dashboard.

**The semaphore does not span processes.** `gpu_semaphore` is a module-level object, so a
standalone tool (`consolidate_dreams.py`, `enrich_metadata.py`, the news refresh subprocess) gets
its *own* semaphore, which serialises the tool against itself and nothing more.

What actually keeps them from colliding is the Ollama daemon: both processes talk to one server,
which queues work per model rather than running it concurrently. So the failure mode is **latency,
not VRAM thrash or corruption**: a message arriving mid-batch waits for the generation in flight,
which for a 400-token metadata call is several seconds.

Practical consequence: a long batch is safe to run while she is up, but it will make her slower to
answer for as long as it runs. Stop it if someone is actually talking to her. Every batch tool in
this repository is resumable and idempotent for that reason.

A `ContextVar` tracks re-entrancy, so a guarded call inside another does not deadlock.

### 4. Boot sequence
On startup, `on_ready()` goes in order, so nothing competes for the card while the model loads:

- **Phase 1**: the model of her replies is loaded alone, under `_gpu_startup_lock`, for at most `timeouts.model_load_seconds` (300 s by
  default). It waits 5 seconds after the Ollama cleanup.
- **Phase 1.5**: `IntentParser` (regex, no model) is attached to the message processor.
- **Phase 2**: the bot is marked ready to serve messages.
- **Phase 3**: the index is loaded and refreshed in the background, and the persona is warmed into the model's cache.

Phase 1 in detail (`gpu/startup_load.py`): the model is asked for with `keep_alive=-1`, and `ollama ps` is read
every 2 seconds for up to `timeouts.model_load_seconds` plus 120. It ends in one of five ways, and the log says
which and what to do:

| Ended | When | Then |
|:--|:--|:--|
| **On the GPU** | It is listed with video memory. If only part of it fits, the log says how much | She is ready |
| **On the CPU** | Listed with none, once it has answered or after 60 seconds. It is unloaded, seen gone, given 8 seconds and asked for once more, for up to 120 | Reported when the second try ends there too: replies will be very slow |
| **Stuck on the CPU** | It could not be shown to have unloaded | Not tried again on top of the old one: restart Ollama |
| **Not loaded** | The request failed, or was still loading at the limit and was stopped | Asked for again 30 seconds later, behind the GPU guard (`gpu/prewarm_recovery.py`, cancelled at shutdown) |
| **Unknown** | `ollama ps` gave no answer | Nothing is unloaded on a guess: look with `ollama ps` |

Every request it makes is registered for shutdown, and none is still running when it reports anything but the
GPU. A Discord reconnect does not run Phase 1 again.

## Monitoring

`stats_tracker` records every turn's response time, which the dashboard shows
alongside VRAM, and a message that takes longer than 30 s to handle logs a
`Slow response` warning (`timed_response` on `on_message`).

| Metric | Healthy | When it is not |
|:---|:---|:---|
| **Chat latency** | under 10 s | Look for background work on the model, or a hot card |
| **Retrieval** | under 2 s | Check the vector index and the disk |
| **VRAM in use** | under 11.5 GB | `nvidia-smi` shows what else holds VRAM; see `max_context_tokens` in `kaia.yaml` |

## Shutdown

Stopping the bot (`Ctrl+C`, the service, or `[Q]uit` on the dashboard) unloads the models, in two steps:

1. `dashboard_manager.py` sends the unload requests under `asyncio.shield`, before the event loop closes.
2. After a hard kill, `kill_orphaned_runners()` in `clear_gpu_memory.py` does it without `asyncio`: blocking requests with
   `keep_alive: 0`, then it terminates runners that stay. A runner is recognised by the program it runs
   (`/usr/lib/ollama/llama-server`, or `ollama runner`), never by words in its arguments: a log search or a test run can
   mention both.

## Troubleshooting

### CUDA out of memory (`cudaMalloc failed`)

1. **Something else holds VRAM.** At 16,384 context `gemma3:12b` takes ~9.5 GiB and the desktop about
   another 1.2, so a game or a second model leaves too little.
   `nvidia-smi --query-compute-apps=pid,used_memory --format=csv` shows who holds what.
   - *Fix*: free the card, or lower `performance.max_context_tokens` in `config/kaia.yaml` (the
     KV cache shrinks with it), or set `OLLAMA_KV_CACHE_TYPE=q8_0` as above.
2. **Restart Kaia**: `bash scripts/kaia-tools.sh` → restart, which waits for the old process to exit.
3. **Clear what is left on the card**: `venv/bin/python3 utils/infrastructure/gpu/clear_gpu_memory.py`.
4. **Fine-tuning** wants the card to itself: `finetune/02_check_hardware.py` refuses to start with
   less than 9.5 GB free, which is what it finds while the bot holds the model.
