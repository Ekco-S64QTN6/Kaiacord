# CLAUDE.md

Guidance for Claude Code and any other agent working in this repository. It is the only agent
directive (§14). Each rule is stated once, with the constraint that gives it its shape. How things
work is in the docs (§15); the incidents behind the rules are kept locally in `docs/reports/`
(git-ignored).

If this file and the code disagree, the code wins: fix this file in the same change.

---

## 1. Project overview

**Kaiacord** is a self-hosted Discord bot: discord.py 2.7.1, Python 3.12, Ollama on one RTX 3060
(12 GB).

| Subsystem | Where | Summary |
|:--|:--|:--|
| **Kaia** | `utils/core/` | The persona. Injections in `message_processor.py`, output guards in `safety_pipeline.py` + `response_filter.py`, hybrid BM25 + vector RAG. |
| **Aethelgard** | `utils/ttrpg/` | Deterministic RPG. `utils/commands/rpg_handler.py` dispatches `!rpg`; domain actions are in `rpg_*_handler.py`. |
| **Art** | `utils/core/kaia_sheep.py`, `kaia_flock.py` | Electric Sheep genomes rendered by flam3 (external, GPL); `kaia_art.py` is the NumPy fallback and the Mandelbrot. |
| **Music** | `utils/audio/` | Live-coded Strudel sets in a real browser, and `!music records` (local library, two-deck mixer, playable booth). No LLM, no GPU. |
| **Social** | `utils/social/` | Bluesky, X, Twitch chat and the AI agent boards, each behind a flag. |
| **Radio & sky** | `utils/radio/`, `utils/sky/` | EAMs, number stations, KiwiSDR, the local RTL-SDR scanner and KAIA//RX; ISS, NASA, space weather, the night sky. |
| **News** | `utils/news/` | Daily briefs from public feeds: publisher headline plus its own summary, nothing generated. (The short `news_summary_*` beside a brief, for `!news`, is condensed by the model.) |
| **Monitoring** | `utils/infrastructure/monitoring/`, `utils/admin/` | Curses dashboard; KAIA // OPS, a read-only browser dashboard in its own process. |
| **Fine-tune** | `finetune/` | Persona LoRA trained on her logs, served as `kaia-lora` (§16). |

- **Models:** `models.replies` is `kaia-lora` (Gemma 4), `models.chat` for the rest `gemma3:12b`;
  `nomic-embed-text-cpu` embeds on the CPU. There is no classifier model. Intent is matched by regex
  (`IntentParser.fast_parse`); do not add a model pass without consuming its result.
- **Configuration** resolves environment → `config/kaia.yaml` (the owner's overrides) →
  `config/default_config.yaml` (defaults, where every option is documented). Config values are the
  owner's choices: never revert or "fix" one. An option nothing reads, or one read but not
  documented, fails `test_config_options.py`.
- **Voice needs `davey`, kept `< 0.2`:** with discord.py 2.7.1, 0.2 plays to nobody and logs
  nothing. Read every line of a regenerated lock's diff.
- **Standalone siblings** `../KaiaRX` (radio), `../KaiaBooth` (records) and `../KaiaStrudel` (Strudel
  sets) carry byte-identical copies of the files listed in each one's `sync.json`, this one included.
  A change here goes there with `sync.py pull` in that repo, then its tests, commit and push; work
  done there comes back with `sync.py push`. A shared file must run without the bot: import
  Kaiacord-only subsystems inside `try` / `except ImportError`.

## 2. Running and validating code

```bash
venv/bin/python3 -m pytest -q -m "not ollama and not gpu and not slow and not network"   # the default
venv/bin/python3 -m pytest tools/tests/unit/test_response_filters.py::test_harden_is_idempotent
KAIACORD_LOG_FILE=/tmp/x.log venv/bin/python3 -c "from utils.core.response_filter import BotSpeakFilter as B; print(B.harden('ekco, you\'re right.'))"
```

- **Use `venv/bin/python3`.** The system interpreter lacks the dependencies: pytest collects nothing,
  and a wrong-interpreter boot half-works and fails hours later.
- **Never run `python Kaiacord.py` to test:** it connects to Discord with the live token.
- **Import and call what you change.** `ast.parse` passes code with an undefined name waiting in it;
  running the path is the strongest check.
- **Take the pass count from the run**, never from a doc.
- Markers are declared in `pytest.ini`: `slow`, `gpu`, `ollama`, `network`, `integration`, `swallows`.
  Anything that reaches the Ollama daemon, even to embed, is `ollama`. A bare `pytest -q` loads
  `gemma3:12b` and evicts her own model.
- **The bot runs from this checkout.** Before a suite or browser run, check no set is playing
  (`grep 'now playing\|set ended' logs/kaiacord.log | tail -2`). To prove a test fails on old code,
  use a scratch copy (`git archive HEAD | tar -x -C <scratch>`), never the live tree; if a file was
  ever swapped, clear its `__pycache__`.
- **CI is a selection, not the suite** (`.github/scripts/run_ci_tests.py`; [testing.md](docs/04-development/testing.md)).
  Run the no-services suite locally before pushing anything wider than one module. A test that
  reaches a module only indirectly needs a `RELATED_TESTS` entry.
- Lint is `ruff`, error rules only, with a mypy ratchet. Don't widen the rules or add a formatter,
  `pyproject.toml` or pre-commit hook without asking.
- Install with `pip install -r requirements.txt -c requirements.lock`; after editing
  `requirements.txt`, run `tools/maintenance/lock_requirements.py --write` and commit both.

### A feature that fails says so

A feature that quietly does nothing looks exactly like one with nothing to do, and its tests pass.

- **No bare `except Exception: pass` around a feature.** Write
  `except Exception as _lost: swallowed(_lost)` (`utils/infrastructure/logging/swallowed.py`): the
  reply is still safe and the first failure of each kind is a warning. A silent handler is for
  cleanup only: closing, cancelling, editing a message that may be gone.
- **A swallowed or logged `NameError`, `AttributeError`, `TypeError` or `ImportError` fails the
  test it happened in** (`conftest.py`). Fix the code or the fake; mark a test `swallows` only when
  the failure is its subject. A `MagicMock` answers anything, so give a fake the real shape.
- **"Nothing to do" and "could not do it" are different results.** A tool that did not write its
  file exits non-zero; a caller logs success only on evidence.
- **When a check cannot tell, it takes the safe side:** private, not posted, not deleted.

## 3. Registry integrity (TTRPG)

Registry files hold big data dicts **and** helper functions; bulk edits have truncated them and
deleted helpers. After any bulk edit to a registry, run all five:

```bash
F=utils/ttrpg/equipment_registry.py
grep -n "^def " $F                                                     # 1. helpers present
grep -c "^}" $F                                                        # 2. dict closures intact
venv/bin/python3 -c "import ast,io;ast.parse(io.open('$F').read())"   # 3. syntax
tail -20 $F                                                            # 4. no truncation
timeout 10 venv/bin/python3 -c "exec(open('$F').read()); print(len(WEAPONS))"   # 5. counts
```

`equipment_registry.py` must export `get_equipment` and `get_caravan_stock`. Item properties sit
at 8-space indent; one at 4 spaces (`"droppable_only": True` is the usual offender) silently
attaches to the parent. Compute counts, never quote them.

## 4. Architecture rules

### Game state

[The system document](docs/ttrpg/aethelgard_system.md) holds the rules, balance and journals: read
it before touching combat.

- **Python owns deterministic state** — combat, stat maths, inventory, budgets. The model narrates,
  and never per fight: fights go into the player's outing (`outing.py`), told once at dawn.
- **Balance:** guardians are built with `spine_dungeon.scale_stair_guardian()`, never by mutating
  `MONSTERS`; scaling belongs in `scale_overworld_monster` / `scale_dungeon_mob`, where the simulator
  sees it. Measure a change with `tools/simulation/progression_sim.py` before and after. The defence
  soft-cap `min(10, raw) + max(0, raw - 10) // 2` and cap `level * 1.5 + 12` are intentional. A Spine
  death keeps progress and never calls `dungeon.clear_dungeon()`.
- **Records** go through their loaders and journaled saves; a load checks the embedded owner against
  the file name and fails closed. **A record id is never a path** (`record_scan.safe_record_id`).
- **Locks.** Read-modify-write on a sheet holds `session_manager.get_action_lock("user:<uid>")` and
  reloads under it — commands, buttons and background jobs alike. Multi-character actions take each
  lock once, in sorted order. **Order: the housing transaction lock, then a sheet lock**, never the
  reverse.
- **One logical action, one journal:** `housing_transactions.commit_character_resource()`,
  `world_state.mutate_world_state()`, `combat_outcomes.commit_outcome()`; world-only writes use
  `world_state.update_world_state(mutator)` with a synchronous no-I/O mutator. Never replay a whole
  channel session.
- **Quest completion** applies everything and `check_level_up()` before one save. A ranking needs a
  complete scan (`load_all_report()`).

### Files and shared state

- **Atomic writes:** `utils/core/atomic_write.write_atomic()` for anything under `knowledge_base/`
  or `memory/`; never `Path.write_text`. A truncated corpus file indexes as a short document.
- **Appends to a user log** take the sidecar `flock` (`.<log>.append.lock`, never unlinked); "first
  write, add the header" is decided inside the lock. A tool that rewrites a log the bot appends to
  uses `atomic_write.rewrite_if_unchanged` and skips a file that moved.
- **Chat logs have one reader,** `chat_turns.py`: talk is dated by its stamps, never by a file's
  mtime. Whose a log folder is comes from `rag_utils.log_owner`.
- **Shared JSON state has one read-modify-write path, under a lock** (`beliefs_store.update()`).
  Snapshot live state under the lock on the caller's thread and hand only the snapshot to a writer.

### Processes, threads and the loop

- **Blocking work off the event loop:** file I/O, PIL and CPU rendering go in `asyncio.to_thread()`.
- **Every child process has an owner and a cleanup path:** its own session, bounded
  `communicate()`, terminate the group, escalate to SIGKILL, and await it before returning or
  propagating cancellation. A timeout is not cleanup.
- **Shutdown is bounded;** voice and radio stop first.
- **RSS is not what Python holds:** tell a leak (`diagnostics.memory_trace`) from fragmentation first.
- **A decay applied on read advances its own clock** (`kaia_desires._accrue`). **A daily job is
  timed by the wall clock** (`background_tasks.seconds_until`), never a 24-hour sleep, which drifts.

### The GPU and the model ([detail](docs/03-architecture/gpu-management.md))

- **The GPU is Ollama's.** No CUDA, Numba or torch in the bot process. All Ollama calls go through
  `run_with_gpu_guard(model_name, coro, task_id=…, priority=…)` — keywords, and preferably a
  zero-argument factory as `coro`.
- **Every chat-model call sends the same runner options** — `gpu_manager.chat_options(**overrides)`,
  overriding sampling only — **and `keep_alive=-1`.** Anything else reloads the runner.
- **The guard is process-local and first come, first served.** `GPUTaskPriority` is logged, not used
  to reorder. A batch in another process queues in Ollama against chat: run it when nobody is
  talking, and make it resumable.

### Untrusted input

- **A user-supplied URL** is fetched through `is_safe_url` and `sanitizer.public_only_connector`. The
  vision path revalidates each redirect and caps size, pixels and count. Discord message links are
  resolved through the API.
- **Every PDF is parsed out of process** by `utils/core/pdf_worker.py`; never fall back to parsing an
  untrusted one in the bot.
- **`secrets` for security-relevant randomness** (rolls, loot, tokens); `random` for flavour.

## 5. Kaia cognitive pipeline

[intelligence-layer.md](docs/03-architecture/intelligence-layer.md) describes each stage.

- Every injection in `message_processor.py` is a **pure-Python heuristic** wrapped in `try` /
  `swallowed` (§2), so a feature can never break the reply. Pre-initialise variables before a `try`.
  Don't state a count of injections or guards anywhere.
- **Trace the real call path before editing** (§6): social, dream and monologue paths do not all
  run through `MessageProcessor`.
- **Read the user's words, not the turn.** `ctx.sanitized_content` is enriched (quoted reply,
  scraped page, linked message). A heuristic reads `sanitizer.user_authored_text()`, matches whole
  phrases on word boundaries, and is checked against real logs before it is trusted.
- **What is persisted is what the user typed** (`sanitizer.summarize_link_context`): enricher
  blocks become fixed citations, never a page title or file name.
- **What she says she did, she did:** "adding this to my notes" writes the note
  (`kaia_notes.py`); "flagging this for review" records and posts a flag (`review_flags.py`). Only
  her own first-person act counts. Her commands come from the registry.
- **What came of people talking is marked `from_talk`** (anchors, beliefs, growth events, openers)
  and never reaches a public feed; unmarked counts as talk.
- **A reply names its subject:** nothing infers it from the last line in the room.
- **Her own life is recorded, never invented.** What she does records an experience where it
  happens (`kaia_day.record`); whatever tells of her day reads that record.
- **Guidance about the current turn goes beside the user message**, where she reads it, not into
  the system prompt (the notes and their owners are listed in the doc). **Length has one owner,**
  `turn_shape.py`: never add length advice elsewhere. A note that reports no reading is not sent.

### Private conversations

- A DM, and an invitation-only thread (`_in_private_thread`), is logged to
  `memory/dm_logs/<user id>.md`, never to `knowledge_base/user_logs/`. Nothing from it may reach
  anything retrieval reads or anything that reads across channels.
- It updates no secondary state (relationships, open loops, beliefs, mood, desires, growth logs,
  the proactive channel), and its text stays out of diagnostic logs: **a guard's log line that quotes
  a reply wraps it** in `private_turn.text(...)`.

### Budget and generation

- **`optimize_context` is the only token budget.** Never add a post-assembly clamp. If replies
  truncate, read `[TOKEN_DEBUG]` and change `max_response_tokens` or the system prompt; anything
  added to the system prompt comes out of retrieval.
- **Temperature:** `base_temperature` for conversation, `rag_temperature` for reference material or
  what someone told her; `is_grounded` keys on the source, not the method.
- **`generation.repeat_penalty`** applies to what she writes (`gpu_manager.voice_sampling`), never
  to JSON extraction or exact recall.
- **Nothing in the persona changes from turn to turn, and nothing goes ahead of it**
  (`prompt_prefix.py`): the warm-up caches it.
- **A prompt's example becomes the output.** Don't give example wording, not even of what not to say.

### Output guards

> [!IMPORTANT]
> **Her roleplay is wanted.** Scenes, in-character crises, fictional telemetry and sci-fi framing
> are on purpose. No pattern, persona rule or filter may police them, and they are not a finding in
> a log review. **Before adding a guard or making one catch more, have a real user report** of the
> behaviour being wrong; a suspicious log line is not one. Making a guard remove *less* needs no
> report, and damage a guard did (a fragment, an emptied reply), confirmed in what was sent, is
> fixed on sight in the guard and in the log. The one owner exception: a line that is only a
> bracketed narration ("(a faint smile)") is removed (`strip_address_tag`).

- **Pick the shape:** `mode="clause"` for a prefix on real content (keep the substance),
  `mode="sentence"` when the whole sentence is the artefact. A guard that cuts inside a sentence
  calls `response_filter.excision_broke_grammar(before, after)` and keeps the original when it
  returns True. A leak pattern matches the diagnostic form (bracket, underscore), not English.
- **Never let a filter empty a good response.** When every attempt is rejected,
  `_generate_with_retries` defuses the best one and re-runs the whole pipeline on it.
- **Detect by vocabulary, not shape** (grep her corpus for what a shape contains), so an unknown
  span is kept. Scan delimiters as balanced pairs.
- **Measure a pattern change** old against new over a month of real turns, and read every reply
  it changes.
- **Her recent replies are the next reply's template,** so history is shown through
  `detemplate_history` and what she sends goes through the matching send-side filters. **A
  history-side rule is not finished until the logs match:** `tools/maintenance/clean_kaia_turns.py`
  applies the same filters to her turns (never a person's; it refuses while the bot runs), then reindex.
- **She addresses whoever is talking to her** (`correct_addressee`); pronouns come from
  `people.pronouns`, anyone else is they/them. Things she *did* are written to channel memory as
  `event` notes, never as her turn.

### Persona grounding facts

Ekco's **Lucky**, Starkind's **Nala** and **Marley** are living cats; Kaia's **Pixel** is a robotic
cat. She lives in a small apartment, with no server racks, remote access or readouts of her own
load; `knowledge_base/kaia_home.md` holds its standing facts. She is an AI based on a woman in her
late 30s and says so if asked ("Kaia" = Kaia Artificial Intelligence Agent). With no image attached
she says none is visible; a quote without a verified source is unverified.

## 6. LLM call paths

| Path | Entry point | Pipeline |
|:--|:--|:--|
| Discord chat | `MessageProcessor.process()` | Full pipeline: RAG, intent, injections, guards |
| Proactive opener | `kaia_proactive.generate_opener()` | Selective injections; `harden()`, contamination filter, style collapsers |
| Afterthought | `background_tasks.py` | Emotional arc + channel memory; full post-generation pipeline |
| Social replies, Twitch chat | `kaia_social_responder.mock_external_mention()`, `kaia_twitch.py` | Through the pipeline (a `MockMessage` into `on_message`) |
| Quip, agent boards, webcam | `process_external_mention(platform=…)` | Through the pipeline |
| Overnight log, Sunday letter | `utils/radio/overnight.py`, `kaia_letter.py` | Through the pipeline over facts gathered in Python; a number no fact holds rejects the draft |
| Observation digest | `background_tasks._make_observation_digest_task()` | Direct call; the digest is posted verbatim |
| Dream engine | `kaia_dream.py` | Direct call: reflection, belief and anchor extraction |
| Inner monologue | `kaia_monologue.py` | Direct call |
| Her lab | `kaia_lab.nightly()` | Direct calls; nobody's words, ever |
| Episodes | `kaia_episodes.nightly()` | Direct call per person; each quote, number and name must be in that day's turns |

## 7. Music, art and radio

**Read first:** [records-and-booth.md](docs/03-architecture/records-and-booth.md) and
[records-what-was-tried.md](docs/03-architecture/records-what-was-tried.md) before touching the
mixer, set planning or the booth (add to the second when you learn something);
[radio.md](docs/03-architecture/radio.md) before `utils/radio/` or KAIA//RX.

- **The voice thread needs a frame every 20 ms;** anything holding the GIL for tens of milliseconds
  makes it late. Nothing that can wait runs under the music (`voice_busy.wait_until_quiet`). Find
  stalls with `py-spy record --gil --native`. Records, a live set and the radio share one voice
  connection: whichever starts stops the others with `stop(disconnect=False)`.
- **Strudel:** the browser runs headed (headless emits silence) and patterns are applied by clicking
  a real button. Neither is a bug. `PULSE_SINK` is set in Chromium's environment only. Tracks are
  arranged, not accumulated (`tracks.check()`). Strudel is AGPL-3.0: fetched, never vendored.
- **Records:** no model, no VRAM, nothing slow on the voice thread, not even the mix. Two beats play
  together only when `mixcheck` measures them locking; otherwise an echo-out, never a bare cut. A
  lock is not a pairing. Audio caches are keyed by `audio_identity.audio_signature`; changing it
  ships a migration. Judge a blend by rendering it through `Deck` and `CrossfadeSource`, then by ear.
- **The avatar engine** (`assets/kaia-avatar/`) is the same in five repositories: change all or none.
- **The booth shows only the mixer's own state,** and every control is a real, bounded signal path.
  Check booth changes with real pointer gestures in Chromium (`tools/tests/browser/`).
- **Art:** flam3 and the genomes are separate works (GPL; CC BY-NC, credited on every post: keep the
  footer). An empty intent must draw what the seed always drew.
- **Radio: Kaia never transmits.** She is a guest on other people's servers: at most one poll every
  `radio.poll_hours`, one request at a time. An unexpected shape raises `FeedError`, never "no
  traffic"; nothing claims to decode an EAM. History lives in `memory/radio/`; local frequencies are
  config, never code. Whisper stays `large-v3` on the CPU. Test the scanner with the simulated dongle.

## 8. Social operations

- **No Project 1999 forum:** it stopped allowing bots. Don't add one back.
- **A flag gates each integration, never credentials.** Posting to a public feed needs a literal
  `True` (`is True`: a MagicMock is truthy).
- **X sessions are torn down only on evidence** (`is_x_auth_or_challenge_error`); a bare 403 is not.
  A locked account keeps its cookies and is never auto-relogged.
- Every poll starts with the social tracker's `refresh_from_disk()`: processes share it.

### Speaking unprompted

Everything she says unasked goes through `utils/core/unprompted.py` and one `unprompted:` block.
Sources decide what to say and when to try; `unprompted.gate` decides whether it posts.

- Call `gate` **before generating** (a closed gate costs no model call) and log the reason it gives;
  `speak` checks again. A post with an hour of its own (`SCHEDULED`: the overnight log, the letter) is
  not held by the day's pace, only by the daily limit.
- **Said is when sent:** what a post changes (a topic used, a note kept) is written in `on_sent`,
  a platform reply's record after `was_sent`.
- **A reader has none of what prompted the post:** a quip's seed stands alone; an opener to a person
  names them. Descriptive labels are worn only when earned.
- Her own posts have nobody to echo: `UNADDRESSED_PLATFORMS` skip the echo and addressee guards.
- Broadcasts share delivery-time deduplication (`_guard_opener_broadcast`); a digest's quotations
  must match one speaker's turn. A broadcast gate's state is persisted in `BotState`.

### Commands

- `utils/commands/registry.py` is the one table of `!` commands; `!help` renders from it, and
  `dispatch_command` refuses an `owner_only` command before its handler runs. `@everyone` and role
  pings are off for everything she sends.
- **Every reply that carries a model's or a user's text goes in an embed** (`embed_style.box`),
  with quoted text through `clean`/`clean_block`; never a raw code block around it.
- **Every `!rpg` turn ends on a card with buttons** (`turn_buttons.py`). A button runs the same
  handler as the typed command. A command that comes to nothing says so, and gives its cooldown back.

## 9. Logging

- Production logs to `logs/kaiacord.log`; pytest to `logs/kaiacord.test.log`. A bare
  `venv/bin/python3 -c` that reaches a logging path writes to the **production** log: export
  `KAIACORD_LOG_FILE` first.
- **Everything a test writes is redirected** through `telemetry_paths`, and
  `tools/tests/live_write_guard.py` fails a test that writes live state. A new persisting component
  is redirected first.
- Elevate cognitive actions (monologue, dreams, belief shifts, anchors, mood) to `log_info` /
  `log_warning` so they reach the dashboard.
- **Never interpolate a document into a log line:** `log_sanitize.summarize_payload("label", text)`.
  Tracebacks pass through whole.
- When auditing, separate production from test runs first: a boot logs `Unified logging system
  initialized`, then `Ensuring all models are flushed from VRAM`; drop segments with `MagicMock`
  or `test-model`.

### Check the payload, not the line

A log line is the feature's opinion of itself. Every feature writes something you can open — a
file, a row, a clip, a message, an embed, a draft. **A review or a fix is finished only when that
artefact has been opened and checked against what it should hold.**

1. **Log success where the outcome lands,** and return what succeeded, not what was tried.
2. **A guard logs what it produced,** not what it intended.
3. **A refusal reaches the person who asked.**

Check both directions (everything referenced exists; everything that exists is referenced). A data
fix is finished after the next write cycle on the new code. Pair any claimed number with an
independent measurement (estimated tokens against `prompt_eval_count`, a log line against the
message sent).

**KAIA // OPS** (`tools/maintenance/kaia_admin.py`) reads from its own process, never the bot's.
Every card names its source and shows the rows behind it ([how to add one](docs/02-user-guide/dashboard.md#kaia--ops)).

## 10. Knowledge base

- **Layout is `knowledge_base/README.md`** — read it before adding a folder: it has to be added in
  more than one place. A leading `_` or `.` means not indexed. An exclusion has two ends: the scan
  and `_prune_deleted_files` both use `RAGIndexerMixin._is_excluded_path`.
- Ingest with `tools/maintenance/ebook_to_kb_md.py`, never raw pandoc. Names:
  `Book - <Title> by <Author>.md`, `<Topic> - <Title>.md`. Never fabricate chapter headings.
- **Frontmatter has one reader and one writer,** `frontmatter.parse_frontmatter` and
  `dump_frontmatter`: never a regex, a split or an f-string. Change a field as a parsed value. A
  parse failure is its own outcome, never "no frontmatter yet".
- **Corpus-wide tools default to a dry run** and need `--apply`; a cap applies to the eligible set,
  not the listing. `audit_knowledge_base.py` checks every known fault class, read-only.
- **`_ingress/` is staging**, excluded from the index: that is what lets `!download` and `!youtube`
  stay open to everyone. `!youtube` corrects misheard names only with evidence.
- **Request a reindex with `rag_utils.request_reindex()`**, and check the boolean from
  `refresh_knowledge_base()` — `False` means don't announce success.

### The index ([detail](docs/03-architecture/rag-system.md))

- **Delete through `RAGIndexerMixin._delete_nodes`** (docstore too). Any index change drops that
  index's BM25 from `bm25_cache`.
- **The manifest advances only after every affected snapshot persists.** Replacement is staged: new
  nodes go in before old ones come out; leftovers are `stale_nodes`, never retrieved.
- Node type comes from the path. Only `title` and `user_name` are embedded.
- **Retrieval decides what she can know.** Logs and profiles are scoped to the asker and anyone
  named, fast paths included; the top-k is not padded. Test a change by asking real questions the
  way chat does (`tools/diagnostics/ask_index.py`).
- `reindex_rag.py --clear` removes index artefacts only; `dream_history.json` and
  `kaia_continuity.md` share the folder and are not rebuildable.

### Dreams

- What a dream writes about people and beliefs is read back into replies, so it is held to her
  voice: impressions never grade or diagnose (`DIAGNOSIS`); a belief is her position, not a
  source's (`REPORTED_VIEW`) nor a question, and never about someone she knows.
- `kaia_dreams/` is retrieved as **her own reflection** and feeds the next night, so only
  reflections belong in it (`triage_dreams.py` quarantines the rest). `consolidate_dreams.py`
  writes one document per subject and **extends** an existing one.

## 11. Working practice

- **Do the stated goal directly.** No experiments, matrices or "did you mean all of it?" in place
  of what was asked; ask only for a missing thing only the owner has. A review is reading the code
  and judging it.
- **Report outcomes, briefly.** Work a whole area before reporting; skip recaps of work the owner
  watched.
- **Measure before optimising:** inference is ~91% of a turn.
- **A test that runs a tool is a tool run:** import a script via
  `importlib.util.spec_from_file_location` under any name but `__main__`.
- **A test pins the clock, never stubs what it guards, and is proved to fail on a copy first.**
- **`pkill -f <pattern>` kills your own shell:** find the PID first.
- **A regex sweep across files is a change you have not read:** parse and import every touched
  file, and commit unrelated work first. Before removing something as unused, look for it in the
  siblings too (§1).
- **A comment states the rule; the report states the incident.** No dated anecdotes, transcript
  excerpts, tuning histories or decision IDs (K7, Q11…) in code or config comments; IDs live in
  the roadmap. Config comments never assert what an option is currently set to.
- **Preserve content when cleaning** — check retention (word counts) after any text transform.
- **Don't stack prompt instructions;** fix the prompt's architecture instead.
- **If the owner says a fix did not work,** re-verify the active call path before blaming a restart.
- **Scope containment:** asked to update one file, change only that file.
- **The whole codebase is yours to fix** — earlier agents' code, stashes and stray files included.
  A roadmap item an agent marked "Yes" is a recommendation: build what the owner decided or
  reported, and ask before a new user-facing feature.

**The reports are part of "done".** `docs/ROADMAP.md` is the only list of open work. `docs/reports/`
(git-ignored) holds `master_report.md` (where each part stands), `audit_report.md` (*Next session*),
`history.md` (newest at the bottom) and `reference/closed-items.md` (what was built or declined: look
there before proposing something again). The session that ships a change takes its row off the roadmap,
fixes the status line, trims *Next session*, and adds a phase to `history.md`. An "open" item that turns
out built is a report bug.

**The review ledger** (`docs/audits/repository-review-ledger.csv`): run
`tools/maintenance/check_review_manifest.py` after adding, removing or changing tracked files. A
changed blob returns to `not_reviewed`; a file is never marked reviewed for having been opened.

## 12. Files with live data

| Path | What it holds |
|:--|:--|
| `.env` | Tokens and keys; never put a value in a log, commit or reply |
| `memory/` | Live state: change it with the bot stopped, or via its owning module |
| `Kaiacord.py` | The orchestrator: read it whole before changing it |
| `knowledge_base/kaia_persona.md` | Her baseline, read every turn: replay real turns before and after a change |
| `knowledge_base/user_logs/` | Real messages. Corrections go to Kaia's turns; a person's words stay as written |

`.claude/settings.json` has no permission rules. `user_profile.md` has one writer, `generate_user_profiles.py`.

## 13. Commits

- Format `[area] Brief description`; areas: `ttrpg`, `fishing`, `combat`, `housing`, `alchemy`,
  `core`, `docs`, `config`, `kaia`, `art`, `music`, `infra`, `social`.
- One logical change per commit, but no tiny ones: fold a one-line fix or its test into the related
  unpushed commit. Don't mix balance changes with bug fixes.
- **Commit on `main` and push to `origin main`.** If the owner asks for PRs, use a branch and merge
  only when every required check passed on the exact head SHA.
- **Add files by name.** Never `git commit -a`; in `config/`, stage only your own hunks.

## 14. Why one file

**Don't create `AGENTS.md`, `GEMINI.md` or a `.agents/` rules tree:** put it here, and keep this file under
34,000 characters (`test_docs_current.py` checks): a rule belongs here, how something works belongs
in the docs.

## 15. Reference

| Topic | File |
|:--|:--|
| How a message is handled | `docs/03-architecture/how-she-works.md`, `intelligence-layer.md` |
| Modules | `docs/03-architecture/overview.md`, `utils-reference.md` |
| Retrieval, GPU | `docs/03-architecture/rag-system.md`, `gpu-management.md` |
| Testing, quality gate | `docs/04-development/testing.md`, `quality-gate.md`, `tools/tests/README.md` |
| Aethelgard | `docs/ttrpg/aethelgard_system.md`; after editing it or the lore bible, run `tools/maintenance/sync_ttrpg_docs.py --apply` |
| Records, radio, fine-tuning | §7, §16 |
| Strudel sets, art, her avatar | `docs/03-architecture/strudel-sets.md`, `art.md`, `avatar.md` |
| Corpus layout | `knowledge_base/README.md` |
| Tools, scripts | `tools/README.md`, `scripts/README.md` |
| Open work | `docs/ROADMAP.md` |

Never link to `docs/reports/` (transcripts, telemetry) from a tracked file.

## 16. Fine-tuning

`finetune/` trains a persona LoRA (Gemma 4) on her logs and exports a GGUF; nothing in
`utils/` imports it, and it writes replies only (`models.replies`). **Read
[fine-tuning.md](docs/03-architecture/fine-tuning.md) before a run:** every run so far and why it lost.

- **The dataset is the fine-tune.** Every target passes `finetune/kaia_quality.py`: add a rule
  there, once. `DATASET_REJECT` and `abstract()` are dataset-only and must not move to
  `persona_register.py`. Keep `fragment_litany` at three and `MAX_PERSON_SHARE` at 0.35 unless
  re-measured.
- Review goes through `01g_review.py` (a person's decision replaces a model's). Never edit
  `dataset/*.jsonl` by hand but `crafted.jsonl`, each reply passing the gate unchanged.
- **Train under her real prompt** (`run_finetune.sh --serving`), and **choose a checkpoint by
  replay, not eval loss:** `replay_turns.py --probes` on her real turns, stock and then
  `--model kaia-lora:candidate`; `ollama cp` it only after it beats stock.
- Training and merging want the GPU to themselves: stop the bot. Only code, the
  Modelfiles and the requirements are tracked.
