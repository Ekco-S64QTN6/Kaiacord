# CLAUDE.md

Guidance for Claude Code and any other agent working in this repository. It is the only agent
directive (§14). Each rule is stated once, with the constraint that gives it its shape; the
incidents behind the rules are kept locally in `docs/reports/` (git-ignored).

If this file and the code disagree, the code wins: fix this file in the same change.

---

## 1. Project overview

**Kaiacord** is a self-hosted Discord bot: discord.py 2.7.1, Python 3.12, Ollama on one RTX 3060
(12 GB). Versions live in `requirements.txt`, not here.

- `discord.py >= 2.7` and `davey` are required: Discord refuses voice without DAVE encryption
  (close 4017). Keep `davey < 0.2` until discord.py drives its transition API; with 2.7.1, 0.2
  encrypts every frame under a key no listener holds, so a set plays to nobody and nothing is
  logged. A regenerated lock can move such a pin: read every line of its diff.

| Subsystem | Where | Summary |
|:--|:--|:--|
| **Kaia** | `utils/core/` | The persona. Injections in `message_processor.py`, output guards in `safety_pipeline.py` + `response_filter.py`, hybrid BM25 + vector RAG. |
| **Aethelgard** | `utils/ttrpg/` | Deterministic RPG. `utils/commands/rpg_handler.py` dispatches `!rpg`; domain actions are in `rpg_*_handler.py`. |
| **Art** | `utils/core/kaia_sheep.py`, `kaia_flock.py` | Electric Sheep genomes rendered by flam3 (external, GPL); `kaia_art.py` is the NumPy fallback and the Mandelbrot. |
| **Music** | `utils/audio/` | Live-coded Strudel sets in a real browser, and `!music records` (local library, two-deck mixer, playable booth). No LLM, no GPU (§7). |
| **Social** | `utils/social/` | Bluesky, X, Twitch chat and the AI agent boards, each behind a flag. |
| **Radio & sky** | `utils/radio/`, `utils/sky/` | EAMs, number stations, KiwiSDR listening, the local RTL-SDR scanner and KAIA//RX; ISS, NASA, space weather, the night sky. `!nightshift` is the panel. |
| **News** | `utils/news/` | Daily briefs from public feeds (publisher headline + its own summary, nothing generated), filed by `tools/maintenance/update_kaia_news.py`. |
| **Monitoring** | `utils/infrastructure/monitoring/`, `utils/admin/` | Curses dashboard; KAIA // OPS, a read-only browser dashboard in its own process (§9). |
| **Fine-tune** | `finetune/` | Persona LoRA trained on her logs, served as `kaia-lora` (§16). |

**Models:** `models.chat` is `gemma3:12b`, `models.replies` may be `kaia-lora`; `nomic-embed-text-cpu` embeds on
the CPU. There is no classifier model. Intent is matched by regex (`IntentParser.fast_parse`); do
not add a model pass without consuming its result.

**Configuration** resolves environment → `config/kaia.yaml` (the owner's overrides) →
`config/default_config.yaml` (defaults, where every option is documented). Config values are the
owner's choices: never revert or "fix" one.

**Standalone siblings** carry byte-identical copies of shared files: `../KaiaRX` (radio),
`../KaiaBooth` (records), `../KaiaStrudel` (Strudel sets), each listed in its `sync.json` (this file
included, as `docs/kaiacord/CLAUDE.md`). A change here goes there with `sync.py pull` in that repo,
then its tests, commit and push; work done there comes back with `sync.py push`. A shared file must
run without the bot: import Kaiacord-only subsystems inside `try` / `except ImportError`.

## 2. Running and validating code

```bash
venv/bin/python3 -m pytest -q -m "not ollama and not gpu and not slow and not network"   # the default
venv/bin/python3 -m pytest tools/tests/unit/test_response_filters.py -q                   # one file
venv/bin/python3 -m pytest tools/tests/unit/test_response_filters.py::test_harden_is_idempotent
KAIACORD_LOG_FILE=/tmp/x.log venv/bin/python3 -c "from utils.core.response_filter import BotSpeakFilter as B; print(B.harden('ekco, you\'re right.'))"
```

- **Use `venv/bin/python3`.** The system interpreter lacks the dependencies (pytest collects
  nothing; a wrong-interpreter boot half-works and fails hours later elsewhere). `Kaiacord.py`
  re-execs into the venv (`KAIA_NO_REEXEC=1` opts out); a bare `python3 -c` does not.
- **Import and call what you change.** Every `utils/` module imports quickly. `ast.parse` passes
  code with an undefined name waiting in it; running the path is the strongest check.
- **Never run `python Kaiacord.py` to test** — it connects to Discord with the live token.
- **Take the pass count from the run**, never from a doc. What matters is that nothing failed.
- Markers (`pytest.ini`, `--strict-markers`): `slow`, `gpu`, `ollama`, `network`, `integration`.
  Anything that reaches the Ollama daemon, even to embed, is `ollama`. The full `pytest -q` loads
  `gemma3:12b` and evicts the production model.
- **The bot runs from this checkout.** Before a suite or browser run, check no set is playing
  (`grep 'now playing\|set ended' logs/kaiacord.log | tail -2`). To prove a test fails on old code,
  use a scratch copy (`git archive HEAD | tar -x -C <scratch>`), never the live tree; if a file was
  ever swapped, clear its `__pycache__`.
- Lint and types: CI runs `ruff` for error rules only and a mypy ratchet on changed `utils/` files
  (`docs/04-development/quality-gate.md`). There is no formatter. Don't widen the rules or add a
  formatter, `pyproject.toml` or pre-commit hook without asking.

**CI is a selection, not the suite.** `unit-tests.yml` runs `.github/scripts/run_ci_tests.py`: the
hygiene baseline plus the tests for what the diff touched (by name, by importer, `RELATED_TESTS`),
and fails under 20% coverage of added `utils/` lines. Other workflows cover the TTRPG, records and
browser suites, `ruff` + the type ratchet, and `pip-audit`. Run the no-services suite locally before
pushing anything wider than one module; a test that reaches a module only indirectly needs a
`RELATED_TESTS` entry.
Install with `pip install -r requirements.txt -c requirements.lock`; after editing
`requirements.txt`, run `tools/maintenance/lock_requirements.py --write` and commit both.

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
attaches to the parent. Counts drift — compute them, don't quote them (`len(MONSTERS)`,
`len(CONSUMABLES)`, …).

## 4. Architecture rules

### Game state

- **Python owns deterministic state** — combat, stat maths, inventory, budgets. The model narrates;
  it never computes.
- **No model call per fight.** Fights go into the player's outing (`outing.py`); the dawn task
  tells each player's day once, in `discord.rpg_channel`. Outing records are bound to the player ID
  in their file name; a mismatch fails closed.
- **Balance follows `docs/ttrpg/aethelgard_system.md`.** Spine guardians are built with
  `spine_dungeon.scale_stair_guardian()`, never by mutating `MONSTERS`. Measure a balance change
  with `tools/simulation/progression_sim.py` before and after; scaling belongs in
  `scale_overworld_monster` / `scale_dungeon_mob`, where the simulator sees it.
- **A Spine death keeps progress** and must never call `dungeon.clear_dungeon()`.
- **Defence soft-cap** `min(10, raw) + max(0, raw - 10) // 2` and **DEF cap** `level * 1.5 + 12`
  are intentional.
- **Character and housing records** go through their loaders and journaled saves; a load checks
  the embedded `user_id` against the file name and fails closed on a mismatch. **A record id is
  never a path:** names come from `record_scan.safe_record_id`; a loader asked for a non-id answers
  "no such record", a writer raises.
- **Locks.** Read-modify-write on a sheet holds `session_manager.get_action_lock("user:<uid>")`
  and reloads under it — commands, buttons and background jobs alike (`_mutate_player_sheet`).
  Multi-character actions (`give`, `heal`) take each lock once, in sorted order.
  **Order: the housing transaction lock, then a sheet lock** — never the reverse (`load()` commits
  through `commit_character_housing_locked()`).
- **One logical action, one journal.** Character + housing/dungeon/Spine:
  `housing_transactions.commit_character_resource()`. Character + shared world:
  `world_state.mutate_world_state()` (recovery verifies the journal's owner). Combat:
  `combat_outcomes.commit_outcome()` — patch only the owner's encounter by stable monster ID, and
  never replay a whole channel session. World-only writes: `world_state.update_world_state(mutator)`
  with a synchronous no-I/O mutator, never load–mutate–save.
- **Quest completion** applies XP, Gil, items, recipe, the completion marker and
  `check_level_up()` before one save.
- **Bulk scans report partial data** (`load_all_report()`); a ranking needs a complete scan.
  Housing getters are read-only.

### Files and shared state

- **Atomic writes:** `utils/core/atomic_write.write_atomic()` for anything under `knowledge_base/`
  or `memory/`; never `Path.write_text`. A truncated corpus file raises nothing and indexes as a
  short document. `test_no_corpus_write_bypasses_the_atomic_helper` enforces it.
- **Appends to a user log** take the sidecar `flock` (`.<log>.append.lock`, never unlinked,
  dot-prefixed); "first write, add the header" is decided inside the lock. A tool that rewrites a
  log the bot appends to uses `atomic_write.rewrite_if_unchanged` and skips a file that moved.
- **Shared JSON state has one read-modify-write path, under a lock:** `beliefs_store.update()`;
  module locks for `anchors.json` and `memory/relationships/`. Snapshot live state under the lock
  on the caller's thread and hand only the snapshot to the `BotState` writer thread.

### Processes, threads and the loop

- **Blocking work off the event loop:** file I/O, PIL and CPU rendering go in `asyncio.to_thread()`.
- **Every child process has an owner and a cleanup path:** its own session, bounded
  `communicate()`, terminate the group, escalate to SIGKILL, and await it before returning or
  propagating cancellation. A timeout is not cleanup.
- **Shutdown is bounded** (`AsyncTaskRegistry.cancel_all(timeout)`, `BOT_SHUTDOWN_DEADLINE_S`);
  voice and radio stop first.
- **RSS is not what Python holds:** tell a leak (`diagnostics.memory_trace`) from fragmentation
  before fixing either.
- **A decay applied on read advances its own clock** (`kaia_desires._accrue` is the model).

### The GPU and the model

- **The GPU is Ollama's.** No CUDA, Numba or torch in the bot process. All Ollama calls go through
  `run_with_gpu_guard(model_name, coro, task_id=…, priority=…)` — keywords, and preferably a
  zero-argument factory as `coro`.
- **Every chat-model call sends the same runner options** — `gpu_manager.chat_options(**overrides)`,
  overriding sampling only — **and `keep_alive=-1`.** Ollama reloads the runner when `num_ctx`,
  `num_gpu`, `num_thread` or `main_gpu` differ, and without `keep_alive` resets it to a five-minute
  expiry. `journalctl -u ollama | grep "n_ctx  "` shows reloads. `test_chat_model_calls.py` enforces it.
- **The guard is process-local and first come, first served.** `GPUTaskPriority` is logged, not
  used to reorder. A standalone tool has its own semaphore; Ollama's queue serialises it against
  chat, so the cost is latency: run batches when nobody is talking, and make them resumable.

### Untrusted input

- **A user-supplied URL** is fetched through `is_safe_url` and `sanitizer.public_only_connector`
  (globally routable unicast only). The vision path disables redirects, revalidates each hop, caps
  10 MiB and 20 megapixels, four images a turn. Discord message links are resolved through the API.
- **`secrets` for security-relevant randomness** (rolls, loot, tokens); `random` for flavour.

## 5. Kaia cognitive pipeline

- Every injection in `message_processor.py` is a **pure-Python heuristic** wrapped in
  `try/except Exception: pass`, so a feature can never break the reply. Pre-initialise variables
  before a `try`. Don't state a count of injections or guards anywhere; none has stayed true.
- **Trace the real call path before editing** (§6): social, dream and monologue paths do not all
  run through `MessageProcessor`.
- **Read the user's words, not the turn.** `ctx.sanitized_content` is enriched (quoted reply,
  scraped page, linked message). A heuristic reads `sanitizer.user_authored_text()`, matches whole
  phrases on word boundaries, and is checked against real logs before it is trusted.
- **A reply to a line of hers is conversation** (`ctx.replies_to_her`), not "pointing" at it.
- **What is persisted is what the user typed** (`sanitizer.summarize_link_context`): enricher
  blocks become fixed citations (`[shared link: <host>]`, `[shared image]`), never a page title or
  file name. `sanitize_prompt`'s 2,000-character cap applies to the typed text only.
- **What she says she did, she did:** "adding this to my notes" writes the note
  (`kaia_notes.py`); "flagging this for review" records and posts a flag (`review_flags.py`). Only
  her own first-person act counts. Her commands come from the registry (`commands_note`).
- **Her own life is recorded, never invented.** What she does records an experience where it
  happens (`kaia_day.record`); whatever tells of her day reads that record.

### Notes beside the message

Guidance about the current turn goes beside the user message, where she reads it, not into the
system prompt:

- **Length has one owner:** `utils/core/turn_shape.py`. A passing remark gets "a line or two"; a
  question, a share or anything offering room (`_INVITATION`) gets nothing; a social check-in is a
  passing remark (`_CHECK_IN`). Never add length advice to another injection.
- **What she can't see or place** (`grounding_notes.py`): no picture loaded, a quote she can't
  attribute, when someone was last seen, a link that gave no page, her having no body. The CORE RULES
  block stays in the prompt too (without it she claims other model families).
- **A clipped follow-up** ("do me next", "huh?") is tied to what it follows (`followup_note.py`).
- **A belief is recalled only when the message is about it** (`belief_recall.py`) — narrow on purpose.
- **A note that reports no reading is not sent.**

### Private conversations

- A DM, and an invitation-only thread (`_in_private_thread`), is logged to
  `memory/dm_logs/<user id>.md` (`dm_log.py`), never to `knowledge_base/user_logs/`. Nothing from it
  may reach anything retrieval reads or anything that reads across channels.
- It updates no secondary state (relationships, open loops, beliefs, personalization,
  theory of mind, mood, desires, growth logs, afterthoughts, the proactive channel), and its text
  stays out of diagnostic logs (`private_turn.text(...)`). Memory phrases and `!snapshot` do
  nothing in a DM.

### Budget and generation

- **`optimize_context` is the only token budget.** Never add a post-assembly clamp: a
  words-to-tokens ratio is wrong for most turns and the error falls on her memory. If replies
  truncate, read `[TOKEN_DEBUG]` and change `max_response_tokens` or the system prompt. Anything
  added to the system prompt comes out of retrieval.
- **Temperature:** `base_temperature` (0.70) for conversation, `rag_temperature` (0.35) when the
  *source* is reference material; `is_grounded` must key on the source, not on retrieval method.
- **`generation.repeat_penalty`** applies to what she writes (`gpu_manager.voice_sampling`), never
  to JSON extraction or exact recall (`test_voice_sampling.py`).
- **Nothing in the persona changes from turn to turn, and nothing goes ahead of it**
  (`prompt_prefix.py`): the warm-up caches it. What follows the persona, and her shown history, is
  undashed (`undash`).
- **A prompt's example becomes the output.** Don't give example wording; a post that opens like
  her recent ones is redrafted (`repeats_opening`).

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
- **Never let a filter empty a good response.** An empty return costs a regeneration; when every
  attempt is rejected, `_generate_with_retries` defuses the best one and re-runs the whole pipeline
  on it. Ellipsis cadence below `ELLIPSIS_REJECT_AFFECT` is defused in place.
- **Detect by vocabulary, not shape** (grep her corpus for what a shape contains), so an unknown
  span is kept. Scan delimiters as balanced pairs.
- **Measure a pattern change** old against new over a month of real turns, and read every reply
  it changes.
- **Her recent replies are the next reply's template.** History is shown through
  `detemplate_history` (repeated lines, openers, grading sentences, stock fragments, litanies,
  musing paragraphs, greetings and address tags removed); what she sends goes through the matching
  send-side filters. The ordering lives in one place (`normalize_litany_paragraphs`).
  **A history-side rule is not finished until the logs match:** `tools/maintenance/clean_kaia_turns.py`
  applies the same filters to her turns (never a person's; it refuses while the bot runs), then reindex.
- **She addresses whoever is talking to her** (`correct_addressee`); pronouns come from
  `people.pronouns`, anyone else is they/them (`pronouns.settle`). Things she *did* are written to
  channel memory as `event` notes, never as her turn.

### Vision and files

- Images go inline to the chat model on the user message, from `ctx.message.attachments` and
  linked pictures (`image_links.vision_sources`), downscaled off the loop. The grounding text must
  match where the picture came from, and she is asked to name only what she can make out.
- Text attachments reach the prompt as an `[ATTACHED_FILE_CONTEXT]` block: scaffolding, never the
  user's words; file text can't end or forge a block; an unreadable file says `Contents unknown`.
- **Every PDF is parsed out of process** by `utils/core/pdf_worker.py` with address-space, CPU,
  wall-clock, page and text limits, one child at a time; a failure returns no text. Never fall back
  to parsing an untrusted PDF in the bot.

### Persona grounding facts

Ekco's **Lucky**, Starkind's **Nala** and **Marley** are living cats; Kaia's **Pixel** is a robotic
cat. She lives in a small apartment, with no server racks, remote access or readouts of her own
load; `knowledge_base/kaia_home.md` holds its standing facts. She is an AI based on a woman in her
late 30s and says so if asked ("Kaia" = Kaia Artificial Intelligence Agent). With no image attached
she says none is visible; a quote without a verified source is unverified.

## 6. LLM call paths

Check it against the real `ollama_client` calls before editing.

| Path | Entry point | Pipeline |
|:--|:--|:--|
| Discord chat | `MessageProcessor.process()` | Full pipeline: RAG, intent, injections, guards |
| Proactive opener | `kaia_proactive.generate_opener()` | Selective injections; `harden()`, contamination filter, style collapsers |
| Afterthought | `background_tasks.py` | Emotional arc + channel memory; full post-generation pipeline |
| Social responder | `kaia_social_responder.mock_external_mention()` | Through the pipeline (a `MockMessage` into `on_message`) |
| Quip, agent boards, webcam | `process_external_mention(platform=…)` | Through the pipeline |
| Overnight log, Sunday letter | `utils/radio/overnight.py`, `kaia_letter.py` | Through the pipeline over facts gathered in Python; a number no fact holds rejects the draft |
| Observation digest | `background_tasks._make_observation_digest_task()` | Direct call; the digest is posted verbatim |
| Dream engine | `kaia_dream.py` | Direct call: reflection, belief and anchor extraction |
| Inner monologue | `kaia_monologue.py` | Direct call |
| Her lab | `kaia_lab.nightly()` | Direct calls; nobody's words, ever |
| Episodes | `kaia_episodes.nightly()` | Direct call per person; each quote, number and name must be in that day's turns |

`utils/audio/` makes no model call.

## 7. Music, art and radio

**Strudel sets** (`strudel_engine.py` is the authority): a local server → headed Chromium via
Playwright → a PipeWire null sink → ffmpeg → `StrudelAudioSource` 20 ms frames.

- **The browser runs headed** (headless emits silence) and **patterns are applied by clicking a
  real button** (`evaluate()` is not a user gesture). Neither is a bug.
- `PULSE_SINK` is set in Chromium's environment only, never `os.environ`.
- **Tracks are arranged, not accumulated** (`tracks.check()`); levels are measured by
  `audition_tracks.py --calibrate`.
- **Kaia is the DJ without a model** (`dj.py`): choices read her state; a request must leave every
  genre balanced and audible.
- Strudel is AGPL-3.0: fetched, never vendored or copied into the tree.

**Records (`!music records`): read [`records-and-booth.md`](docs/03-architecture/records-and-booth.md)
and [`records-what-was-tried.md`](docs/03-architecture/records-what-was-tried.md) before touching the
mixer, set planning or the booth,** and add to the second when you learn something.

- No model, no VRAM, nothing slow on the voice thread — not even the mix (`CrossfadeSource.read()`
  runs on a renderer worker; discord.py reads only finished frames). Analysis runs in a niced
  separate process (`records_graph.py`) or worker threads.
- Two beats play together only when `mixcheck` measures them locking, on attacks, with a beat in
  both records for half the bars; otherwise an echo-out, never a bare cut. A lock is not a pairing
  (`library.kinds`/`clash`). Rebuild a `Next` with `dataclasses.replace`.
- Booth controls are real, bounded signal paths; the booth shows only the mixer's own state. Check
  booth changes with real pointer gestures in Chromium (`tools/tests/browser/`).
- Audio caches are keyed by `audio_identity.audio_signature`; changing it ships a migration.
- Judge a blend by rendering it through `Deck` and `CrossfadeSource`, then by ear.

**The voice thread** needs a frame every 20 ms; anything holding the GIL for tens of milliseconds
makes it late. Nothing that can wait runs under the music (`voice_busy.wait_until_quiet`, the RAG
sweep defers); `gc_quiet.settle()` freezes long-lived objects after boot. Find stalls with
`py-spy record --gil --native`. Records, a live set and the radio share one voice connection:
whichever starts stops the others with `stop(disconnect=False)`.

**Art.** `!art` is Electric Sheep, run as separate programs (flam3, GPL; genomes CC BY-NC, credited
on every post — keep the footer). Palettes go round the hue wheel. Her flock (`kaia_flock`) evolves
by 👍/👎 votes; a child's credit names its ancestors. The intent (`kaia_art_intent.decide`) picks
only from the renderer's menus, and an empty intent must draw what the seed always drew.

**Radio: read [`radio.md`](docs/03-architecture/radio.md) before touching `utils/radio/` or KAIA//RX.**
Kaia never transmits. Poll eam.watch and Priyom at most every `radio.poll_hours`, one request at a
time; an unexpected shape raises `FeedError`, never "no traffic"; nothing claims to decode an EAM.
Radio history lives in `memory/radio/`, never `knowledge_base/`; local frequencies are config, never
code. Whisper `large-v3`, CPU int8, English (smaller models and VAD hallucinated). The scanner's
watcher is a forked child that holds the one dongle; test it with the simulated dongle.

## 8. Social operations

- **No Project 1999 forum** (removed December 2026: the forum stopped allowing bots). Don't add
  one back.
- **A flag gates each integration, never credentials** (`bluesky.enabled`, `x_twitter.enabled`,
  `twitch.enabled`, `agent_boards.enabled`). Posting to a public feed needs a literal `True`
  (`is True`: a MagicMock is truthy).
- **X sessions are torn down only on evidence** (`is_x_auth_or_challenge_error`); a bare 403 is
  not. A locked account keeps its cookies and is never auto-relogged.
- The social tracker is shared across processes: every poll starts with `refresh_from_disk()`.

### Speaking unprompted

Everything she says unasked goes through `utils/core/unprompted.py` and one `unprompted:` block.
Sources (`unprompted.SOURCES`) decide what to say and when to try; `unprompted.gate` decides
whether it posts: the master switch, per-source switches, one shared daily limit, a gap per
source, spacing between any two posts, posting hours.

- Call `gate` **before generating** (a closed gate costs no model call); `speak` checks again. A
  post held only by spacing is queued (`queued=True` counts as handed off).
- `gate` returns its reason; log it. Descriptive labels are worn only when earned (`_leans`).
- **A reader has none of what prompted the post:** a quip's seed stands alone (`standing_lines`);
  an opener to a person names them (`addressed_to`).
- Her own posts have nobody to echo: `UNADDRESSED_PLATFORMS` skip the echo and addressee guards. A
  reply to an unprompted post is addressed to her.
- Broadcasts share delivery-time deduplication (`_guard_opener_broadcast`); a digest's quotations
  must match one speaker's turn or it is rejected.
- A broadcast gate's state is persisted in `BotState` (attribute, `load()` and `save()`).

### Commands

- `utils/commands/registry.py` is the one table of `!` commands; `!help` renders from it, and
  `dispatch_command` refuses an `owner_only` command before its handler runs. `@everyone` and role
  pings are off for everything she sends.
- **Every reply that carries a model's or a user's text goes in an embed** (`embed_style.box`),
  with quoted text through `clean`/`clean_block`; never a raw code block around it.
- **Every `!rpg` turn ends on a card with buttons** (`turn_buttons.py`); combat presses answer as
  the interaction response (`turn_buttons.reply`).
- `!help`, `!nightshift` and `!scanner` are button panels; a button runs the same handler as the
  typed command.

## 9. Logging

- Production logs to `logs/kaiacord.log`; pytest to `logs/kaiacord.test.log`. A bare
  `venv/bin/python3 -c` that reaches a logging path writes to the **production** log: export
  `KAIACORD_LOG_FILE` first.
- **Everything a test writes is redirected** through `telemetry_paths` (`telemetry_path()`,
  `corpus_dir()`, `persist_dir()`); `tools/tests/live_write_guard.py` fails any test that writes
  under `memory/`, `knowledge_base/` or `logs/` outside a `.test` path. An autouse fixture blocks
  live model unload and runner kills. A new persisting component is redirected first.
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
3. **A refusal reaches the person who asked**, and a CLI that declines exits non-zero.

Check both directions (everything referenced exists; everything that exists is referenced). A data
fix is finished after the next write cycle on the new code. A model's output is compared against
the facts it was given. Pair any claimed number with an independent measurement (estimated tokens
against `prompt_eval_count`, a log line against the message sent).

### KAIA // OPS

`tools/maintenance/kaia_admin.py` serves a read-only dashboard from its own process, never the
bot's (a log parse holds the GIL). Every card names its source and shows the rows behind it; how to
add one is in [`dashboard.md`](docs/02-user-guide/dashboard.md#kaia--ops).

## 10. Knowledge base

- **Layout is `knowledge_base/README.md`** — read it before adding a folder. A new top-level folder
  goes in `process_ingress.ALLOWED_FOLDERS` and `enrich_metadata.knowledge_dirs` or it half-works.
  A leading `_` or `.` means not indexed.
- **An exclusion has two ends:** the scan and `_prune_deleted_files` both use
  `RAGIndexerMixin._is_excluded_path` (directories: `_is_excluded_dir`).
- Ingest with `tools/maintenance/ebook_to_kb_md.py`, never raw pandoc. Names:
  `Book - <Title> by <Author>.md`, `<Topic> - <Title>.md`. Never fabricate chapter headings.
- **Write frontmatter through `frontmatter.dump_frontmatter`**, never an f-string. A parse failure
  is its own outcome, never "no frontmatter yet".
- **Corpus-wide tools default to a dry run** and need `--apply`; a cap applies to the eligible set,
  not the listing. `audit_knowledge_base.py` checks every known fault class, read-only.
- **`_ingress/` is staging**, excluded from the index: that is what lets `!download` and `!youtube`
  stay open to everyone. `!youtube` corrects misheard names only with evidence
  (`transcript_names.py`; the video's description is the reference).
- **Request a reindex with `rag_utils.request_reindex()`**, and check the boolean from
  `refresh_knowledge_base()` — `False` means don't announce success.

### The index

`memory/rag_storage/` holds a store per index (`knowledge`, `logs`, `dreams`, `user_profiles`) and
`file_manifest.json`.

- **Delete through `RAGIndexerMixin._delete_nodes`** (docstore too); `_reconcile_indices()` removes
  orphans on every refresh. Any index change drops that index's BM25 from `bm25_cache`.
- **The manifest advances only after every affected snapshot persists.** Replacement is staged:
  insert new nodes before deleting old ones; leftovers are `stale_nodes`, excluded from retrieval
  and retried. Ingestion history is ancillary and must not fail a file.
- Only `title` and `user_name` are embedded. Node type comes from the path (`is_profile_node`,
  `is_news_node`).
- **Retrieval decides what she can know.** Logs and profiles are scoped to the asker and anyone
  named (a question about the asker's own life reads only theirs), fast paths included; the top-k
  is not padded. Test a change by asking real questions the way chat does.
- `reindex_rag.py --clear` removes index artefacts only; `dream_history.json` and
  `kaia_continuity.md` share the folder and are not rebuildable.

### Dreams

- What a dream writes about people and beliefs is read back into replies, so it is held to her
  voice: impressions never grade or diagnose (`DIAGNOSIS`); a belief is her position, not a
  source's (`REPORTED_VIEW`), never about someone she knows, and is not evicted the night it forms
  (`PROBATION_SLOTS`).
- `kaia_dreams/` is retrieved as **her own reflection** and feeds the next night, so only
  reflections belong in it (`triage_dreams.py` quarantines the rest). `consolidate_dreams.py`
  writes one document per subject and **extends** an existing one; `reads_as_essay()` rejects the
  essay, review and meta shapes on every pass. Both run weekly (`dream_mode.auto_curate`).

## 11. Working practice

- **Do the stated goal directly.** No experiments, matrices or "did you mean all of it?" in place
  of what was asked; ask only for a missing thing only the owner has. A review is reading the code
  and judging it.
- **Report outcomes, briefly.** Work a whole area before reporting; skip recaps of work the owner
  watched.
- **Measure before optimising:** inference is ~91% of a turn.
- **Verify claims against the code;** fix the doc when they disagree. Segment the log before
  counting anything.
- **A test that runs a tool is a tool run:** exercise a script's imports via
  `importlib.util.spec_from_file_location` under any name but `__main__`.
- **A test pins the clock, never stubs what it guards, and is proved to fail on a copy first.**
- **`pkill -f <pattern>` kills your own shell:** find the PID first.
- **A regex sweep across files is a change you have not read:** parse and import every touched
  file, and commit unrelated work first.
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

**The reports are part of "done".** `docs/reports/` (git-ignored) holds `master_report.md`
(Part 1 status, Part 2 the roadmap with IDs), `audit_report.md` (*Next session*) and `history.md`
(newest at the bottom). The session that ships a change closes its roadmap row with date and hash,
fixes Part 1, trims *Next session* to what still waits, and adds a phase to `history.md`. An
"open" item that turns out built is a report bug. `docs/ROADMAP.md`, the public tracker, follows
the same decisions.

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
| `config/` | The owner's settings (§1) |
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

Parallel agent files drifted apart and from the code. **Don't create
`AGENTS.md`, `GEMINI.md` or a `.agents/` rules tree:** put it here, and keep this file under
40,000 characters by moving detail to the docs it belongs in.

## 15. Reference

| Topic | File |
|:--|:--|
| How a message is handled | `docs/03-architecture/how-she-works.md`, `intelligence-layer.md` |
| Modules | `docs/03-architecture/overview.md`, `utils-reference.md` |
| Retrieval, GPU | `docs/03-architecture/rag-system.md`, `gpu-management.md` |
| Testing, quality gate | `docs/04-development/testing.md`, `quality-gate.md`, `tools/tests/README.md` |
| Aethelgard | `docs/ttrpg/aethelgard_system.md` — **read before touching combat**; after editing it or the lore bible, run `tools/maintenance/sync_ttrpg_docs.py --apply` |
| Records and booth | `docs/03-architecture/records-and-booth.md`, `records-what-was-tried.md` |
| Radio, scanner, KAIA//RX | `docs/03-architecture/radio.md` |
| Fine-tuning | `docs/03-architecture/fine-tuning.md` |
| Corpus layout | `knowledge_base/README.md` |
| Tools, scripts | `tools/README.md`, `scripts/README.md` |
| Open work | `docs/ROADMAP.md`; locally `docs/reports/master_report.md` Part 2 |

Never link to `docs/reports/` (transcripts, telemetry) from a tracked file
(`test_nothing_tracked_links_into_the_git_ignored_reports_tree`).

## 16. Fine-tuning

`finetune/` trains a persona LoRA for `gemma3:12b` on her logs and exports a GGUF; nothing in
`utils/` imports it. It writes replies only (`models.replies`). **Read
[`fine-tuning.md`](docs/03-architecture/fine-tuning.md) before a run:** every run so far and why
it lost. `01_convert_logs.py` builds the dataset (dry run by default); `run_finetune.sh` refuses
to start unless `01f_check_dataset.py` passes.

- **The dataset is the fine-tune.** Every target passes `finetune/kaia_quality.py` (the live
  filters plus a gate on each register the persona bans), shared by the builder, the check and
  `05c`: add a rule there, once. `DATASET_REJECT` and `abstract()` are dataset-only and must not
  move to `persona_register.py`. Keep `fragment_litany` at three and `MAX_PERSON_SHARE` at 0.35
  unless re-measured.
- An example holds the message she answered and nothing else (`MERGE_GAP_S`); a turn that only
  cites unseen context or only points is not a prompt. Targets carry no names and no em dash.
- Review goes through `01g_review.py` (a person's decision replaces a model's). Never edit
  `dataset/*.jsonl` by hand but `crafted.jsonl`, each reply passing the gate unchanged.
- **Train under her real prompt:** `run_finetune.sh --serving` (`01h_serving_prompts.py`, then
  `03b_train_serving.py`; `serving.py` fits a 20,000-token prompt on the card).
- **Choose a checkpoint by replay, not eval loss:** `replay_turns.py --probes` on her real turns,
  stock and then `--model kaia-lora:candidate`. `run_finetune.sh` builds the candidate (from
  another checkpoint: `04_merge_export.py --adapter`); `ollama cp` it only after it beats stock.
- The Modelfile samples as `gemma3:12b` does, caps nothing, carries the vision projector, renders
  exactly what the trainer saw, and sets `num_ctx` to `performance.max_context_tokens`.
- Training and merging want the GPU to themselves: stop the bot. Only code, `Modelfile` and
  `requirements.txt` are tracked.
