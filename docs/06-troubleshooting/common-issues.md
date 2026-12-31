# Troubleshooting

Common problems, what causes them and what to do, grouped by area. Start with the log: everything
the bot logs is in `logs/kaiacord.log`, and `venv/bin/python3 tools/maintenance/health_check.py`
checks the environment end to end.

## Starting up

### Where the startup messages are

Each boot begins with `Unified logging system initialized` in `logs/kaiacord.log` (test runs log to
`logs/kaiacord.test.log` instead).

```bash
tail -f logs/kaiacord.log
grep -n "Unified logging system initialized" logs/kaiacord.log
```

A crash before logging started is in the process's own output: `journalctl --user -u kaiacord`
when she runs as the user service, or `logs/kaiacord_startup.log` for a headless start from
`bash scripts/kaia-tools.sh`.

### The boot hangs at "[Phase 1] Claiming GPU"

**Cause:** the model load outran `timeouts.model_load_seconds` (300 s by default): a cold disk
cache, or Ollama still recovering after being killed.

**Fix:** if loads are simply slow on your disk, raise the timeout in `config/kaia.yaml`:

```yaml
timeouts:
  model_load_seconds: 420.0
```

The next `[Phase 1]` line says how the load ended (on the GPU, on the CPU, not loaded, unknown) and why;
[the table](../03-architecture/gpu-management.md#4-boot-sequence) says what each means. If it still fails,
restart Ollama (`sudo systemctl restart ollama`), wait a few seconds, then start the bot.

### "Model not found" or "Failed to load model"

**Cause:** a model is not pulled, or Ollama is not running.

```bash
ollama list                                         # what is installed
ollama pull gemma3:12b                              # these two are the whole set
ollama pull nomic-embed-text
ollama cp nomic-embed-text nomic-embed-text-cpu     # a local name; pulling it directly fails
sudo systemctl start ollama                         # if Ollama is not running
```

If `models.replies` names a fine-tuned model (`kaia-lora`) that is not in `ollama list`, clear the
setting or build the model ([Fine-tuning](../03-architecture/fine-tuning.md)).

### Import errors

**Symptom:** `ModuleNotFoundError` for `utils`, or a package such as `bs4` failing deep inside one
subsystem.

**Cause:** the wrong interpreter. `Kaiacord.py` re-launches itself in the venv, but a tool run with
the system `python3` does not, and a package installed with the system `pip` lands outside the venv.

```bash
venv/bin/pip install -r requirements.txt -c requirements.lock
venv/bin/python3 tools/maintenance/health_check.py   # says if it is not running in the venv
```

### The dashboard crashes or shows garbled text

**Cause:** the terminal does not support curses fully.

```bash
KAIA_DASHBOARD=simple venv/bin/python3 Kaiacord.py   # the simple dashboard
venv/bin/python3 Kaiacord.py --no-gui                # or none
export TERM=xterm-256color                           # or a terminal type curses knows
```

## The GPU

### CUDA out of memory

**Cause:** another application (a game, a video editor, a second model, a fine-tuning run) holds
VRAM that her model needs: `gemma3:12b` takes about 9.5 GiB at the default 16,384-token context,
before the desktop's share.

```bash
nvidia-smi --query-compute-apps=pid,used_memory --format=csv     # who holds what
ollama stop gemma3:12b                                           # unload it; `ollama ps` has the name
```

Lower `performance.max_context_tokens` in `config/kaia.yaml` to shrink the KV cache, or set
`OLLAMA_KV_CACHE_TYPE=q8_0` with `OLLAMA_FLASH_ATTENTION=1` in Ollama's service environment, which
halves it without losing context ([GPU and VRAM](../03-architecture/gpu-management.md)). A
fine-tune needs the card to itself: stop the bot first.

### Slow replies

A normal turn is 10–20 s, nearly all of it inference; the log warns `Slow response` past 30 s.

- **Queued behind other model work.** Model calls go one at a time, first come first served: a
  dream, a board reply or a batch tool running beside her makes a chat turn wait. The dashboard and
  `!sysmon` show the queue.
- **The model was reloaded.** A call with different runner options makes Ollama reload it:
  `journalctl -u ollama | grep "n_ctx  "` lists every load.
- **Not on the GPU, or VRAM pressure.** `nvidia-smi` should show the GPU busy during a reply and
  only `llama-server` holding memory for her.

## Chat and memory

### She does not respond

```bash
grep "gateway connected as" logs/kaiacord.log | tail -1   # did she connect?
```

Check the Discord token in `.env`, and in the Discord Developer Portal that the bot has Send
Messages, Read Message History and the Message Content intent.

If she answers every message **twice**, two bots are running on one token. Stop them and start one,
through the service or `bash scripts/kaia-tools.sh`, which waits for the old process to exit.

### She cannot find something that is in her files

```bash
venv/bin/python3 tools/diagnostics/check_indexing_health.py   # manifest against disk
venv/bin/python3 tools/maintenance/reindex_rag.py --trigger   # ask the running bot to reindex
venv/bin/python3 tools/diagnostics/ask_index.py "your question here"   # what a chat turn retrieves
```

If the right document is in the index but not in the answer, the question's wording routed it
elsewhere; `!explain` after her reply shows what she was given. A file in `_ingress/`, `_quarantine/`
or a dot-directory is not indexed on purpose ([Retrieval](../03-architecture/rag-system.md)).

For a complete reset of the index artefacts, stop the bot and run
`venv/bin/python3 tools/maintenance/reindex_rag.py --clear`.

### She repeats invented anecdotes, tools or files

**Cause:** contaminated lines in her own past turns, which retrieval and her shown history feed back
to her.

```bash
venv/bin/python3 tools/maintenance/clean_hallucinations.py           # report only
venv/bin/python3 tools/maintenance/clean_hallucinations.py --apply   # her lines only; a person's are never touched
venv/bin/python3 tools/maintenance/audit_knowledge_base.py           # the rest of the corpus
venv/bin/python3 tools/maintenance/reindex_rag.py --trigger
```

Her roleplay is not contamination: scenes and in-character framing are wanted.

## Social

### X: login fails, a Cloudflare challenge, or posts fail

**Cause:** an expired session or a challenge. The session is dropped only on evidence of one (a bare
403 is not); a locked account keeps its cookies and is never logged in again automatically.

```bash
grep -E "X (post|client|session)|Cloudflare" logs/kaiacord.log | tail
venv/bin/python3 tools/social/export_x_cookies.py   # after logging into X in a browser
```

`export_x_cookies.py` also takes `--cookie-file` (a browser profile's cookie database) or
`--manual <auth_token> <ct0>`; see [X credentials](../07-security/x-twikit-credentials.md). Restart
the bot afterwards.

### Twitch: she does not join the chat

A `[twitch] not starting:` line in the log names what is missing: `no TWITCH_CLIENT_ID` (set it in
`.env`), `no token` (run `venv/bin/python3 tools/maintenance/twitch_login.py`), or Twitch's refusal
of the token or channel. [Social integrations](../02-user-guide/social-media.md#twitch-chat) covers the
setup.

## Radio

### Scanner: "is the RTL-SDR busy or unplugged?"

**Cause:** something else holds the dongle, usually a hand-run survey or `rtl_fm`. The bot cannot see
a lock held outside its own process, so its watch fails and backs off for 15 minutes.

**Fix:** stop the other process before `radio.local.hours` or a configured net begins; `lsusb`
confirms the dongle is still attached.

## Music

### Music stutters or goes choppy

**Cause:** discord.py's voice thread has to send a frame every 20 ms, and anything in the bot that
holds Python's GIL for tens of milliseconds delays it. A records set logs each late frame
(`[records] voice thread N ms between frames`) and sums them when it ends.

**Checks:** read the set-end line. If it reports late frames, look at what the log shows at those
times. To find the holder, sample with `py-spy record --gil --native` while a 20 ms ticker thread
logs its lateness; vector search, gen-2 garbage collection and the boot's index load have each been
the cause. Frames on time are not proof that it sounds right: a deck whose decoder is behind plays
silence on time (`starved`).

### Two records do not line up, or one is mixed in badly

Note which two and when. The journal (`memory/records/transitions.jsonl`) has the plan and what the
check measured; `Verdict.kick_bars` in it is how many bars had both beats in them, and a lock with
few of those is not evidence. To judge one properly, render it through the mixer and measure what
comes out: see [What was tried](../03-architecture/records-what-was-tried.md#how-to-measure-a-blend),
which also lists the causes found so far.

### The booth feels slow

Usually it is drawing in software: the window runs in a child process and falls back to software
only when the GPU one dies within 15 s (`app_window._supervise`). `WEBKIT_DISABLE_DMABUF_RENDERER=1`
forces software rendering, at about 7 frames a second. Measure in WebKit; Chromium is not a fair
comparison.

### The DJ booth does not open

The booth is served on `127.0.0.1:47431` (`music.dj_dashboard_port`) and opened when a records set
starts: in its own GTK window, else `music.dj_browser`, else an installed Chromium, Brave, Chrome or
Edge, else Playwright's Chromium. If no window appears, open that address in any browser, or run
`!music booth`. `music.dj_dashboard: false` turns the window off. PHONES and CUE play through the
booth window's own audio: if nothing is heard, click anywhere in the window first (the browser
allows sound only after a click).

## Getting help

1. Read the log: `tail -f logs/kaiacord.log`.
2. Run the health check: `venv/bin/python3 tools/maintenance/health_check.py`.
3. Read the [architecture overview](../03-architecture/overview.md) and the page for the subsystem.
4. Open a GitHub issue with the relevant log lines (never a token or a `.env` value).
