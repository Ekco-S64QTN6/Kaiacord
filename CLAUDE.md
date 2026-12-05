# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> **This is the canonical agent directive.** It is the only one. `AGENTS.md` and `GEMINI.md` used
> to exist alongside it and were removed in September 2026 — see [§14](#14-why-one-file).

---

## 1. Project Overview

**Kaiacord** is a self-hosted Discord bot: `discord.py 2.7.1`, Python 3.12, Ollama for local
inference on a single RTX 3060 12 GB.

`discord.py >= 2.7` and `davey` are both **required, not optional**. Discord enforced its DAVE
end-to-end-encryption protocol for all non-stage voice on 2 March 2026; a client without it is
refused at the handshake with close code 4017 and can never join a voice channel. 2.6.4 has no
DAVE support at all, so `!music` fails with five retries and "Not connected to voice" whatever
the bot does. This file said 2.6.4 until September 2026 — check `requirements.txt`, not here. `davey`
stays below 0.2 until a discord.py calls its `prepare_transition`/`execute_transition`: with 2.7.1, 0.2 encrypts every
frame under a key no listener holds, so a set plays and nobody hears it, with nothing logged (28 Nov – 2 Dec; the lock had
moved it). A lock regenerated without a pin moves such versions: read every line of its diff, and change only what you meant to.

| Subsystem | Where | Summary |
|:--|:--|:--|
| **Kaia** | `utils/core/` | AI persona. Behavioural injections in `message_processor.py`, post-generation safety pipeline in `safety_pipeline.py` + `response_filter.py`, hybrid BM25 + vector RAG. |
| **Aethelgard TTRPG** | `utils/ttrpg/` | Deterministic turn-based RPG, 77-floor mega-dungeon. `utils/commands/rpg_handler.py` is the public `!rpg` command dispatcher; `utils/ttrpg/rpg_core_handler.py` is the compatibility/dependency-adapter and remaining orchestration layer; domain actions are split into dedicated `rpg_*_handler.py` modules. |
| **Fractal art** | `utils/core/kaia_sheep.py` | Electric Sheep genomes rendered by flam3 (external, GPL); `kaia_art.py` is the NumPy fallback and the Mandelbrot renderer. |
| **Music** | `utils/audio/` | Live-coded sets in a voice channel, driving Strudel in a real browser; `!music records` mixes the local library with a playable DJ booth. No LLM, no GPU — see [§7](#7-music-engine). |
| **Social & forum** | `utils/social/` | Project 1999 forum client, moderation queue, Bluesky/X, each behind its own enable flag. |
| **Monitoring** | `utils/infrastructure/monitoring/`, `utils/admin/` | Curses dashboard (`btop_dashboard_v2.py`); KAIA // OPS, the read-only browser dashboard in its own process — see [§9](#kaia--ops). |
| **News** | `utils/news/` | Daily briefs filed into `knowledge_base/news/`. The generator (`tools/maintenance/update_kaia_news.py`) writes each from public feeds (`utils/news/feeds.py`): a publisher's headline and the opening of its own summary, named, nothing generated and no key. (Gemini with Google Search wrote them until 1 December 2026, when Google ended search for keys without billing.) `brief.py` reads what was filed. |
| **Radio** | `utils/radio/` | `!skyking` (military EAMs from eam.watch), `!numbers` (number-station schedule from Priyom), `!radio` (scheduled KiwiSDR recording, CPU transcription, live listening in voice), `!scanner` (a local RTL-SDR's nightly waterfall watch and frequency ledger; `!scanner dash` is KAIA//RX, its receiver dashboard). Feeds polled every `radio.poll_hours` (6); history in `memory/radio/`. `!nightshift` is a button panel over all of it. See §7. |
| **Sky** | `utils/sky/` | `!iss`, `!nasa`, `!earth`, `!spaceweather`, `!rocks`, `!launch`, `!quake`, `!sky`. Public feeds fetched on request and cached per feed; passes and the night sky computed locally (Skyfield). Every radio/sky box ends with the theme's small print from `utils/commands/nightshift.py`. |
| **LoRA fine-tune** | `finetune/` | Numbered pipeline (`01_convert_logs.py` → `05c_evaluate_persona.py`), driven by `scripts/run_finetune.sh`. Trains a persona adapter on her own logs and exports GGUF for Ollama; `models.chat: kaia-lora` serves it — see [§16](#16-fine-tuning). |

Models: the chat model is `models.chat`, `gemma3:12b` or `kaia-lora` (gemma3:12b with her LoRA merged in, §16), on the GPU;
`nomic-embed-text-cpu` (CPU embeddings). **There is no classifier
model.** Intent is matched by regex in `IntentParser.fast_parse`. A `gemma2:2b` second pass used
to run on every ambiguous message and its verdict was never read — `ctx.intent` only ever came
from the fast path — so the dispatch, the model, its warm-up and its config were removed in
September 2026. Do not re-add a classification model without also consuming its result.

Configuration resolves **environment variables → `config/kaia.yaml` (your overrides) →
`config/default_config.yaml` (defaults)**. Edit `kaia.yaml`; leave the defaults file alone.

**Three subsystems also run standalone**, in sibling repos that carry byte-identical copies of
their files: `../KaiaRX` (the radio: `utils/radio/`, KAIA//RX), `../KaiaBooth` (records and the
DJ booth), `../KaiaStrudel` (live Strudel sets). Each has a `sync.json` listing the shared paths
and a `sync.py`: work done there comes here with `sync.py push` (then run this suite and commit
here), and changes made here go there with `sync.py pull`, run in that repo. So a shared file
must keep working without the bot: an optional Kaiacord-only subsystem is imported inside a
`try` (or `except ImportError`), as the music already does for the radio and Kaia's mood. Their
CLAUDE.md files say which files are shared and which are theirs.

---

## 2. Running and Validating Code

Use the virtualenv interpreter. It has the project's dependencies; the system interpreter does
not.

```bash
venv/bin/python3 -m pytest -q                                            # whole suite; pytest.ini sets testpaths
venv/bin/python3 -m pytest -q -m "not ollama and not gpu and not slow and not network"   # no external services
venv/bin/python3 -m pytest tools/tests/unit -q -m "not ollama and not gpu and not slow and not network" # isolated unit tests
venv/bin/python3 -m pytest tools/tests/unit/test_response_filters.py -q  # one file
venv/bin/python3 -m pytest tools/tests/unit/test_response_filters.py::test_harden_is_idempotent   # one test
venv/bin/python3 -c "from utils.core.message_processor import MessageProcessor"
venv/bin/python3 -c "import ast, io; ast.parse(io.open('utils/core/message_processor.py').read())"
```

**Take the baseline from the suite, not from here.** The pass count moves every phase, and this
number has been stale in three files at once — CLAUDE.md, README and CONTRIBUTING each asserted a
different one. Run it and read the tail; what matters is that nothing *failed*, not that the count
matches a doc.

The no-external-services invocation is the default. It excludes tests marked `ollama`, `gpu`,
`slow` and `network`; do not record a fixed count because the suite changes as coverage grows.
A test that touches the Ollama daemon, even only to embed, is marked `ollama`. The full `pytest -q`
additionally loads `gemma3:12b`, which evicts the production model from VRAM.
Markers are declared in `pytest.ini` under `--strict-markers`, so a typo'd marker is an error
rather than a silently ignored one: `slow`, `gpu`, `ollama`, `network`, `integration`.

**There is no formatter, and the linter is narrow.** CI runs `ruff` for error rules only
(`ruff.toml`: syntax, undefined names) and a mypy ratchet that stops a changed `utils/` file
gaining type errors; neither tool is in `requirements.txt` or the venv, and nothing rewrites a
file. `docs/04-development/quality-gate.md` has the commands and the baseline. Don't widen the
rule set, add a formatter, `pyproject.toml` or a pre-commit hook without asking. Validation is
still the test suite plus exercising the code you changed.

**CI is focused, not the suite.** `.github/workflows/` runs on GitHub Actions with fake
credentials (`DISCORD_TOKEN`, `GEMINI_API_KEY` sentinels) and `OLLAMA_HOST` pointed at a dead port,
so a mis-marked test fails fast instead of loading a model:

| Workflow | Runs |
|:--|:--|
| `unit-tests.yml` | every push to `main`: `.github/scripts/run_ci_tests.py` — `compileall` over `utils/` and `tools/`, the hygiene baseline (`test_suite_hygiene`, `test_chat_model_calls`, `test_no_shadowed_imports`, `test_no_undefined_globals`), plus the tests for what the diff touched (`test_<stem>.py`, every test file that imports the changed module — skipped for one imported by more than `MAX_IMPORTERS` — `RELATED_TESTS`, all of `tools/tests/unit/ttrpg/` for a `utils/ttrpg/` change) |
| `ttrpg-tests.yml` | Full `tools/tests/unit/ttrpg/` suite when `utils/ttrpg/**`, `tools/tests/unit/ttrpg/**`, or the workflow file changes; also supports manual dispatch |
| `records-audio-tests.yml` | the records, identity, cache, skill, intent, set and mixer suites when a records module or its tests change |
| `records-browser-tests.yml` | the booth and KAIA//RX pages driven in Chromium (`tools/tests/browser/`) when either page or its server changes |
| `quality.yml` | every push to `main`: `ruff check .` (error rules), then `tools/maintenance/type_ratchet.py` |
| `dependency-audit.yml` | weekly and on a `requirements.txt`/`requirements.lock` change: `pip-audit` of the lock; blocking on a pull request, a report otherwise |

`unit-tests.yml` also collects coverage from the tests it selected and fails when under 20% of
the statements a change adds to `utils/*.py` ran (`tools/maintenance/changed_line_coverage.py`).

A green check is therefore not a green suite: run the full no-external-services invocation
locally before pushing anything wider than one module. Tests named by behaviour are found by
what they import; a test that reaches a module only indirectly still needs a `RELATED_TESTS`
entry. Until 6 Nov only the file name was matched, and three `kaia_rag_query` tests failed on main
for a week with every check green. CI
installs `pytest` and `pytest-asyncio` itself; neither is in `requirements.txt`. Dependencies install as
`pip install -r requirements.txt -c requirements.lock`; after editing `requirements.txt`, rerun
`tools/maintenance/lock_requirements.py --write` and commit both, or CI fails on the stale lock.

> [!NOTE]
> **Correction (Sept 2026).** Earlier agent docs claimed that importing anything from `utils/`
> would "hang indefinitely" and that agents must restrict themselves to `ast.parse` and `exec()`.
> **That is not true.** Importing `utils.core.message_processor`, `utils.ttrpg.combat_engine`, and
> every other module completes normally, on both the venv and system interpreter. The claim pushed
> agents away from the fastest and strongest verification method available — actually importing the
> code and calling it — toward weaker substitutes.
>
> The real constraint is narrower: use `venv/bin/python3`, because the system interpreter lacks
> the dependencies (`python3 -m pytest` collects zero tests rather than hanging). Wrapping
> commands in `timeout` is still good hygiene, not a workaround for a hang.

> **Why this matters more than it looks (Sept 12, 2026).** A system update moved `/usr/bin/python`
> from 3.12 to 3.14, and the bot was started as `python Kaiacord.py` without the venv active. It
> *ran* — a stray set of packages under `~/.local/lib/python3.14` was enough to boot it — and then
> failed hours later inside two unrelated subsystems: `No module named 'bs4'` in forum scraping,
> and `cannot import name 'genai' from 'google'` in news. Neither traceback pointed anywhere near
> the cause, and reinstalling `beautifulsoup4` "fixed" one of them by landing in that same stray
> directory, which hid the real fault for another day.
>
> `Kaiacord.py` now re-execs into `venv/bin/python` when started under anything else
> (`KAIA_NO_REEXEC=1` opts out), and `kaia-tools.sh` says so loudly when it falls back to the
> system interpreter. The guard means a wrong-interpreter launch can no longer half-work — but the
> rule stands for anything you run by hand, because nothing re-execs a bare `python3 -c`.

**Do not** run `python Kaiacord.py` to test a change — that starts a real Discord client against
the live token. Import the module and call the function instead.

Operational entry points — health checks, RAG re-indexing, knowledge-base ingestion — are behind
`bash scripts/kaia-tools.sh`. The README's *Operations* section lists the direct invocations.

### Verify behaviour, not just syntax

The strongest check is exercising the code path with real inputs:

```bash
venv/bin/python3 -c "
from utils.core.response_filter import BotSpeakFilter as B
print(repr(B.harden(\"ekco,\n\nyou're right; the cron job was the culprit.\")))"
```

---

## 3. Registry Integrity (TTRPG)

Registry files hold large data dicts **and** critical helper functions in the same file. Bulk
edits have previously truncated files and silently deleted helpers, causing outages.

**After any bulk edit to a registry, run all five:**

```bash
F=utils/ttrpg/equipment_registry.py
grep -n "^def " $F                                     # 1. helpers still present
grep -c "^}" $F                                        # 2. dict closures intact
venv/bin/python3 -c "import ast,io;ast.parse(io.open('$F').read())"   # 3. syntax
tail -20 $F                                            # 4. no truncation
timeout 10 venv/bin/python3 -c "exec(open('$F').read()); print(len(WEAPONS))"  # 5. counts
```

`equipment_registry.py` must always export `get_equipment` and `get_caravan_stock`.

**8-space indent rule:** item properties live at 8-space indent inside their sub-dict. A
property at 4-space indent (`"droppable_only": True` is the recurring offender) silently
attaches to the wrong parent and corrupts data without raising.

### Current counts — verify, don't trust

These drift every phase, and stale numbers in agent docs have misled agents before. Compute them:

```bash
timeout 10 venv/bin/python3 -c "
exec(open('utils/ttrpg/monster_registry.py').read()); print('monsters', len(MONSTERS))"
timeout 10 venv/bin/python3 -c "
exec(open('utils/ttrpg/equipment_registry.py').read())
print('gear', sum(len(d) for d in (WEAPONS,ARMOR,HEADGEAR,BOOTS,ACCESSORIES)), '+ consumables', len(CONSUMABLES))"
```

Verified 2026-11-10: **369 monsters**, **395 gear + 58 consumables = 453 items**, 248 fish (`len(FISH)`),
13 quests (`len(QUESTS)`), 5 base classes with 10 advanced ones.

---

## 4. Architecture Rules

- **Python owns deterministic state.** Combat resolution, stat maths, inventory, and budgets are
  plain Python. The LLM narrates outcomes; it never computes them.
- **No LLM call per fight.** Fights and forest events are recorded in the player's outing
  (`utils/ttrpg/outing.py`). Closing an outing (back to town, death, leaving or clearing a
  dungeon) only merges it into the player's daily record (`outings/daily/`); at midnight, before
  hunts reset, the dawn task rolls up any still-open outing and tells the player's day once. A
  call per kill held every hunt behind up to 45 s of typing indicator. The report goes to
  #aethelgard (`discord.rpg_channel`) so everyone can follow the day, never through a button's
  follow-up; an untold day waits in `outings/untold/` with its text until the post succeeds, and
  the boot tells whatever is still waiting. Open outing records are bound to the
  player ID in their filename; daily and untold records are bound to the ID in their dated filename.
  A mismatch is preserved and fails closed before merge, finalization, or posting. Legacy records
  without an embedded `uid` adopt the filename owner.
- **Forest-event rates and procedural boss scaling follow the system manual.** Keep
  `encounter_tables.EVENT_CHANCE` aligned with the location base percentages in
  `docs/ttrpg/aethelgard_system.md`; world-state and weather bonuses remain additive at roll time.
  Procedural dungeon bosses use the linear `0.45x (L1) → 1.0x (L15)` multiplier in
  `dungeon.boss_level_multiplier()`, followed by the existing per-level caps. Do not casually
  rewrite the boss ATK cap table: its level-10 entry is intentionally non-monotonic and currently
  does not bind for registry bosses.
- **Measure a balance change by playing it.** `tools/simulation/progression_sim.py` plays 25
  characters from level 1 to 15 through the real combat engine, loot tables and prices, and prints
  days per level, retreats, deaths and gil by source; run it before and after and compare by level
  (`docs/ttrpg/aethelgard_system.md`, *Power curve*). Monster scaling lives in
  `encounter_tables.scale_overworld_monster` and `dungeon.scale_dungeon_mob`, which the simulator
  calls too: scaling done inline at a call site is scaling it cannot see.
- **Spine stair guardians are floor-scaled encounter instances.** Build them with
  `spine_dungeon.scale_stair_guardian()`; do not mutate `monster_registry.MONSTERS`. Keep the
  floor HP/ATK/DEF curve and milestone Resonance Ward in sync with
  `docs/ttrpg/aethelgard_system.md`. The ward is an encounter-only field consumed by
  `combat_engine.py`; ordinary monsters and story bosses outside the Spine keep their own rules.
- **A Spine death keeps progress.** Beaten guardians (and so the Resonance Lift's stops) live on
  the sheet; dying restocks the floor and ends the run. It must never call `dungeon.clear_dungeon()`,
  which deletes the *regular* dungeon's save (`test_outing.py` pins both).
- **Defence soft-cap** `min(10, raw) + max(0, raw - 10) // 2` and **global DEF cap**
  `level * 1.5 + 12` are intentional. Do not remove or bypass.
- **Character and housing records** go through their per-player loaders and journaled save
  paths, never direct writes. Single-record loads verify the embedded `user_id` matches the
  requested filename owner; legacy records without an ID adopt the filename as the source of truth.
  A mismatch or non-object record fails closed before it can be read into gameplay or saved.
  Character read-modify-write sequences use per-user async locks. Owner-only `!rpg give` and
  `!rpg heal` are marked self-serialized so the dispatcher does not pre-hold only the caller
  lock; their helper acquires the unique caller and target `user:<uid>` locks in sorted UID order.
  A self-target takes that one lock once. Any new multi-character mutation must preserve this
  global order and keep the complete reload/mutate/save operation inside the locks.
- **A record id is never a path.** Every per-player or per-channel file name is built with
  `record_scan.safe_record_id` (letters, digits, `_`, `-`; at most 64): `!rpg visit` once passed typed text
  to `housing._housing_path`, and `../../x` read any `.json` the bot could open. A loader that is asked for
  something that is not an id answers "no such record" (`load_housing` returns `None`); a writer raises.
  New character names are one word of 2-24 characters (`NAME_PATTERN`), so a name cannot carry a mention or
  markup into every card that repeats it.
- **Anything that sells, fights or mutates a sheet from a button takes the player's action lock** and reloads
  the sheet under it. The caravan shop (`_caravan_purchase`) names itself as the merchant
  (`process_purchase(..., merchant="caravan")`): the merchant defaults to the sheet's location, and a player in
  town was being sold from Hemlock's shelves, which hold none of the caravan's stock. `!rpg raid` is a combat
  action (`serialize_combat_action`) and refuses a second fight: every Bandit Captain pays in full.
- **Atomic writes everywhere**: `utils/core/atomic_write.write_atomic()`. Do not call
  `Path.write_text` on anything under `knowledge_base/` or `memory/`. The rule dates from a
  half-written registry that caused an outage, and it was being followed where people remembered
  it: a September 2026 sweep found **35 bare `write_text` calls across 21 modules** that rewrite
  the corpus in place, including the nightly metadata enrichment, the hourly ingress filer and
  the dream engine. An interrupted rewrite there raises nothing anywhere — it leaves a truncated
  document that is indexed on the next sweep, retrievable, and indistinguishable from a file that
  was simply short. The temporary is written beside its destination because `os.replace` is only
  atomic within a filesystem. The helper fsyncs the temporary file before replacement and the
  parent directory after replacement, so a successful return confirms both file contents and the
  renamed directory entry were synced. A sync failure is reported, even though a replacement may
  already be visible. `test_no_corpus_write_bypasses_the_atomic_helper` enforces it now,
  because two grew back after that sweep — including the forum Off-Topic listing, rewritten on
  every scrape.
- **Background subprocesses must have an owner and a cleanup path.** Scheduled maintenance
  children start in their own process session. Bound `communicate()`, keep the pipe-reading task
  shielded across timeout handling, terminate the process group, escalate to SIGKILL when needed,
  and await the child before returning or propagating task cancellation. Short system utilities
  such as those behind `!sysmon` must also be killed and reaped on timeout or cancellation. A
  timeout is not cleanup: returning while a child keeps running creates overlapping jobs and
  orphaned workers.
- **Blocking work off the event loop.** File I/O, PIL, and CPU rendering must be wrapped in
  `asyncio.to_thread()`. This is not theoretical — vision image preparation was found running
  full-resolution PIL decode and base64 synchronously on the loop, stalling every other
  coroutine.
- **Shared JSON state has one read-modify-write path, under a lock.** `memory/beliefs.json`
  goes through `beliefs_store.update()`; `anchors.json` and `memory/relationships/` hold a
  module lock around load-change-save. Each was being rewritten from two threads (the dream
  engine and a chat turn), and whichever read first put its stale copy back last. Snapshot
  live maps/deques on the caller's thread under the state lock, then hand only the detached
  snapshot to the single BotState writer thread. It performs JSON serialization and the atomic
  disk write there, keeping the event loop free without letting the writer iterate live state.
  `write_atomic` names its temporary per process *and* thread for the same reason.
- **Background RPG character mutations use the same per-player action lock as commands and views.**
  Discover IDs with `character_manager.load_all()` if needed, but never carry those detached
  snapshots into a save. Use `_mutate_player_sheet(uid, mutation)`: it acquires
  `session_manager.get_action_lock("user:<uid>")`, reloads the current character, applies a
  synchronous mutation, and saves only when changed. The character manager's own file lock
  protects one read or one write at a time; it does not make a read-modify-write atomic.
- **Global character rankings require a complete scan.** The Wealthy title is never awarded
  from a partial character population or malformed Gil/bank balance. Reuse the shared
  character_manager scan report and withhold the cached winner if any record is unreadable.
- **Bulk RPG scans report partial data.** Use character_manager.load_all_report() or
  housing.load_all_housing_report() when completeness matters; each returns readable records
  plus per-file failures (owner ID, exact path, and reason). Compatibility list helpers still
  return readable records but emit a deduplicated path-specific warning. A bulk scan must never
  silently treat a skipped corrupt file as an empty population or report the result as complete.
  Leaderboards and recipient lists should label partial results; dawn/background jobs should skip
  only the unreadable record and report the affected path for repair.
- **Housing getters are read-only.** housing.load_housing() never applies daily resets or writes.
  housing.apply_daily_housing_reset(home, today=...) is an in-memory idempotent transition only.
  character_manager.load() applies it under the per-character lock and commits changed home state
  with the character snapshot through housing_transactions.commit_character_housing(). The
  House Moogle's queued delivery counter and recipient mailbox are committed in that same journal.
  progression.check_and_reset_hunts() mutates only the character sheet; do not use it as a
  backdoor housing writer.
- **Quest completion commits payout and progression together.** Apply XP, Gil, item/mail, recipe,
  completed-quest marker, and `check_level_up()` before the single character save. The completion
  marker and level/stat-choice milestones must be durable in the same save as the rewards; never
  save quest rewards and completion first and then save the level-up separately.
- **RPG lock order: the housing transaction lock, then a player's sheet lock** (`character_manager.load()`
  and `commit_character_resource()` both). `save()` takes the sheet lock, so a commit holding the
  transaction lock and a `load()` holding the sheet lock while it committed the daily housing reset
  deadlocked each other — and then every `load()` in the game, since each one takes the transaction lock
  (`test_character_load_lock_order.py`). Never take the transaction lock while holding a sheet lock;
  `load()` commits through `commit_character_housing_locked()`.
- **RPG multi-file writes use the resource's recovery journal.** Character + housing, dungeon or
  Spine snapshots go through `housing_transactions.commit_character_resource()`; character +
  shared pond/town updates go through `world_state.mutate_world_state()`; combat rewards and
  encounter mutations go through `combat_outcomes.commit_outcome()`. Do not split one logical
  action into independent character/resource saves. The shared world-state journal is single-owner:
  recovery must verify its non-empty `user_id` matches `character_sheet.user_id` before writing
  either snapshot; a mismatch must fail closed and preserve the journal. Channel sessions are
  shared by every player
  in that channel: never persist or replay a stale whole-session snapshot as one player's recovery
  payload. Patch only the owned encounter by owner ID + stable monster ID, and deduplicate
  combat-log entries by outcome ID. Ordinary flee and Smoke Bomb use pending combat outcomes;
  smoke-bomb recovery removes only the monster IDs captured by that player's escape. Fishing
  monster hooks use stable cast receipts plus per-character consumed-cast IDs, so retries debit bait
  once without respawning a resolved encounter. Pond purification, town donations, blockade cache
  rewards, and cross-file event claims use `world_state.mutate_world_state()`; the Bandit Captain's
  blockade clear is replayed by its pending combat outcome.
- **Every async world-only write uses `world_state.update_world_state(mutator)`.** It acquires the
  transaction lock before recovering pending work, loading a fresh snapshot, applying a synchronous
  no-I/O mutator, and committing the atomic JSON replacement. Never do
  `load_world_state(); mutate; save_world_state()`, and do not pass a snapshot created before the
  lock to `async_save_world_state()`: serializing the final write does not prevent stale-key loss.
  `load_world_state()` is read-only, returns deep copies, and fails closed on corrupt/unreadable JSON;
  expired modifiers are normalized in its returned copy and are persisted by the next explicit
  transaction. Synchronous `save_world_state()` is for isolated
  tests/bootstrap only. The hunt entry stamina debit is an intentional one-way reservation before
  encounter generation, not a refundable two-file write. Fault-inject each write boundary and test
  repeated recovery.
- **A tool that rewrites a log the bot appends to takes `atomic_write.append_lock(path)`, re-reads, and writes
  only if the file is unchanged.** Metadata enrichment held a file for the length of a model call and then
  wrote its old copy back over the turns appended meanwhile; `enrich_metadata` and `compact_user_logs` now skip
  a file that moved and leave it for the next pass (`atomic_write.rewrite_if_unchanged` does all of it).
- **Appends to a user log are serialised by a sidecar `flock`.** `append_atomic` and the RAG
  interaction logger (`_write_interaction_to_disk`) both lock `.<log name>.append.lock` beside the
  log and decide "first write, add the header" inside the lock — two worker threads each carried
  a stale `is_new` and wrote two frontmatter blocks. The lock file is never unlinked (writers
  would lock different inodes) and is dot-prefixed so corpus walkers skip it. The social tracker
  and the radio ledger cross processes the same way: `memory/social_tracker.lock`, and SQLite
  in WAL mode so KAIA // OPS and KAIA//RX read while the scanner commits.
- **GPU is reserved for Ollama.** No CUDA, Numba, or PyCUDA for non-LLM work. CPU + NumPy only.
  All Ollama calls go through `gpu_memory_manager` with an appropriate `GPUTaskPriority`
  (`grep -rc run_with_gpu_guard utils/` for current call sites). The signature is
  `run_with_gpu_guard(model_name, coro, task_id=…, priority=…)` — pass `task_id` and `priority`
  by keyword; the Moltbook verifier passed them positionally and every solve failed. `coro` may
  be a zero-argument factory, which is preferable: nothing is created until the permit is held. The bot process itself holds
  no CUDA context: a `torch.cuda` call in it creates one, ~100 MiB on a card the model already
  fills, and `clear_gpu_memory()` was doing exactly that on every boot.
- **Every call to the chat model sends the same runner options.** Ollama keeps one runner per
  model and reloads it whenever a request's `num_ctx`, `num_gpu`, `num_thread` or `main_gpu`
  differ from the loaded one. Build options with `gpu_manager.chat_options(**overrides)` — it
  returns the shared runner options, and overrides are for sampling (`temperature`,
  `num_predict`) only. Six call sites built their own dicts, and the monologue, sending no
  `num_ctx` at all, reloaded gemma3 at 4,096 context every 15 minutes; the next chat turn paid a
  full reload back. `journalctl -u ollama | grep "n_ctx  "` shows every reload and its size.
  Send `keep_alive=-1` too: this Ollama sets no `OLLAMA_KEEP_ALIVE`, so a request without it
  resets the loaded model to a five-minute expiry. Nine maintenance tools omitted it, and dream
  consolidation also sent no `num_ctx` — a 4,096 reload at 05:00, then back to 32,768 on the next
  message. `test_chat_model_calls.py` enforces both.
- **That guard is process-local.** `gpu_semaphore` is a module-level `asyncio.Semaphore(1)`, so a
  standalone tool gets its own and coordinates with nothing the bot is doing. What keeps a batch
  job from colliding with live chat is the Ollama daemon queueing per model — so the cost is
  **latency, not corruption**: a message arriving mid-batch waits for the in-flight generation.
  Run long batches when nobody is talking to her, and keep every one of them resumable.
  `GPUTaskPriority` does not reorder anything, inside the bot or out: `run_with_gpu_guard` only
  logs it, and the semaphore serves callers first come, first served. A chat turn queued behind a
  dream or an overnight write waits for both. `gpu_queue_depth()` is how many are waiting.
- **A decay applied on read must advance its own clock.** `kaia_mood._apply_decay` decayed mood
  over the span since the last *interaction* and never moved that mark, so every reader between
  two interactions — the prompt injection, the proactive opener, `update()` itself — applied the
  same span again. Arousal fell twice as fast as its 6-hour half-life and energy overshot its
  regeneration ceiling: her mood depended on how often something asked. `bot_state`'s engagement
  decay had the same shape. `kaia_desires._accrue` is the correct one to copy.
- **RSS is not what Python holds.** glibc keeps freed memory mapped after big transient allocations:
  Whisper released and collected still left 1,995 MB of RSS, and `malloc_trim(0)` gave 1,879 MB of it
  back. The 15-minute memory audit (`mem_probe`) trims and logs what came back; with
  `diagnostics.memory_trace` it also runs `tracemalloc` and names the lines Python's growth came from
  (`tools/maintenance/mem_report.py`). Tell a leak (traced total grows) from fragmentation (RSS grows,
  traced doesn't) before fixing either. A cache keyed by `id()` must drop its entry with the object
  (`weakref.finalize`), or it outlives it — and a recycled id serves the old value.
- **An HTTP fetch of a URL a user supplied goes through `is_safe_url` and
  `sanitizer.public_only_connector`** (the link enricher, `!download`, and inline vision image
  fetches). The vision path disables automatic redirects, revalidates each target, uses the
  connector at connect time, caps downloads to 10 MiB and source images to 20 megapixels, and
  processes at most four images per turn. The connector admits globally routable unicast only
  (`_is_public_ip`: `is_global and not is_multicast`). The older test — not private, loopback,
  link-local, reserved — passed CGNAT space (100.64.0.0/10) and multicast. Discord message links,
  `ptb.` and `canary.` included, are resolved through the API by the enricher and never scraped.
- **Shutdown has a real upper bound and still saves what matters.** `AsyncTaskRegistry.cancel_all(timeout)`
  uses `asyncio.wait(..., timeout=...)`, not `wait_for(gather(...))`: a task that catches `CancelledError`
  made `wait_for` wait past its timeout. Voice and radio stop first, as tracked tasks sharing one
  `timeouts.shutdown_task_cancel_seconds` budget. The parent waits for the bot thread itself, up to
  `dashboard_manager.BOT_SHUTDOWN_DEADLINE_S`; the screen closing is not the bot having stopped, and for months the
  wait was released by it, three seconds before the exit. `force_exit` stops the log worker first, or the last
  second of lines is lost.
  One that overruns is cancelled and shutdown carries on: none of them touch the index, Ollama or the GPU, and
  `scanner.shutdown()` waits up to 80 s for a last transcription. A *background* task still running after the
  registry's deadline does hold back the resource teardown (index save, model unload, AppContext), since it
  may be using them. `force_clear()` is emergency-only.
- **`secrets` for security-relevant randomness** (combat rolls, loot, tokens). `random` is fine
  for flavour (dream shuffling, world-event variety).

---

## 5. Kaia Cognitive Pipeline

- Every behavioural injection in `message_processor.py` is a **pure Python heuristic** — no LLM
  calls. The count is deliberately not stated: they are numbered `7`, `8`, `8a`, `8a1`, `8b2`
  in the source, there is no clean total, and "28 features" and "11 safety layers" are both
  numbers that have been asserted in docs and been wrong ([§14](#14-why-one-file)). Each is wrapped in `try/except Exception: pass` so a non-critical feature can never
  break the response path. This is mandatory for new injections.
- **Pre-initialise variables before `try` blocks.** A production `UnboundLocalError` came from a
  local bound in only one branch of an `if/else` and read unconditionally afterwards.
- **Trace the actual call path before editing.** Several paths bypass `MessageProcessor`
  entirely — see [§6](#6-llm-call-paths). Modifying `message_processor.py` will not change forum,
  social, dream, or monologue behaviour.

### Heuristics read the user's words, not the turn

`ctx.sanitized_content` is the *enriched* message: quoted reply context before
`[USER_MESSAGE]`, then any scraped page, embed or linked message. A keyword heuristic run over
it attributes all of that to the speaker. Relationship events did — most of 190 stored
repair/friction events were a fetched article, a forum thread dump, or "actually" in passing,
and repair is the heaviest-weighted line in her relationship notes. Use
`sanitizer.user_authored_text()`, match whole phrases on word boundaries, and check the
result against real data (`memory/relationships/`, `knowledge_base/user_logs/`) before
trusting it. The same audit found the curiosity scanner reading the user's *forum* folder and
quoting Kaia's own lines back as theirs, and memory anchors injecting "you remember None".

**A Discord reply to a line of hers is conversation, never "pointing".** `pointed_at` is for a message of someone
else's, a link or a card handed to her with a few words. Until 2 Dec "Hey" in reply to her own "hey ekco." counted: intent
and retrieval were read from her quoted line (24k characters of noise) and the prompt asked for "your take on it", so she
gave 84 to 372 words on whatever was in the window. `ctx.replies_to_her` (`ContextEnricher.replies_to_her`, by id; an
embed-only card of hers does not count) keeps the turn's own words in charge; "hey" or "?" under her line has its own
note. Probe: `hey_under_hello` (`reply_to` in `replay_turns.py`).

**What is persisted is what the user typed.** Channel history, the user log and the fine-tune
corpus all store `sanitizer.summarize_link_context(ctx.sanitized_content)`: the `[REPLYING_TO]`
prefix is dropped and each enricher block becomes a fixed citation — `[shared link: <host>]`,
`[shared embed]`, `[shared Discord message]`; a picture, file or sticker is `[shared image]`,
`[shared file]`, `[sticker]` (`sanitizer.attachment_citations`), never its filename. A quoted or
linked message is shown to her with its embeds: every command of hers answers in one, and a reply
to it otherwise quoted her as "Kaia:" and nothing else. A page's title is not kept either: it is text the
page controls, and history read back as conversation is where an injected instruction would
land. The full enriched message still goes to generation for that turn only.

The 2000-character cap in `sanitize_prompt` applies to what the user typed. Enricher blocks
carry their own caps (`url_max_content_length`); cutting the whole string cut the page.

**What she says she did, she did.** "i'm adding this to my notes as `x.txt`" writes the note
(`kaia_notes.py`); "i'm flagging that for review" / "i am logging this incident" records a row in
`memory/review_flags.jsonl` and posts it to #kaia-opolis (`review_flags.py`, at most
`MAX_POSTS_PER_DAY`; "for future reference" is recorded, not posted; never from a DM). Only her own act
counts — "would be flagged", "do you want me to log it" are left alone.

**What her commands are comes from the registry** (`commands_note`): a turn naming a `!` command or asking what her
commands are carries the registry's lines for them. Asked about `!help` she had called it an internal diagnostic tool.
The open loop in her "returning" dossier is the speaker's own plan (`open_loops.find`: "i" as its subject, not a
question, not pasted text); the old patterns kept "want to see it? yes or no?" as Starkind's intention.

### Length has one owner, and it reads the turn

**How much a reply should be is read from the speaker's own words, in one place**
(`utils/core/turn_shape.py`), and the note goes beside the message. The median reply to a message of
twelve words or fewer went from 40 words in early September to 69 in early November, and nothing in
the prompt was reading the message for its size: length advice came from the hour ("willing to go
longer" at night), from the average of the speaker's last five messages, and from how long the
conversation had run, each appended on its own. A passing remark in plain text now gets "a line or
two"; a question, a shared link or picture, and anything that offers room (a request for her view,
"continue", a scene's "open direction", forty words or more) gets no note. Replayed on real turns
against the live model with real retrieval, 24 asides went from a median of 52 words to 16 with her
voice intact. The same note on short questions was tried and dropped: 3 of 12 replies came back
capitalised or in assistant phrasing, and scene questions went flat. Do not add length advice to another injection; the hour's note is
tone only. The conversational-fatigue note ("your responses should be getting shorter" from
a session's fifteenth message) was removed on Ekco's word, 21 Nov: it was on 41 of 85 replies on 18 Nov, the day
Starkind said she seemed off. A new cue that should offer room goes in `_INVITATION`, checked against her logs first; a social check-in
("how are you kaia?", 407 words on 25 Nov) is a passing remark whatever its punctuation (`_CHECK_IN`). Ekco reversed his 12 Nov removal on 13 Nov: replies had become long again (a forwarded post she could not read drew 448 words), and "a line or two" on passing remarks had worked before.

**What she can't see or can't place, she is told beside the message** (`utils/core/grounding_notes.py`). Asked
about a picture that never reached her, she described a sunset three times in three; asked who said an invented line,
she named Charles Simic, Heraclitus and a Snow Crash character. The CORE RULES block forbade both, and without that
block she also claimed to run on Claude and Gemini, so it stays; but a rule at the end of an eleven-thousand-token
system prompt is not what she reads. The note goes on the user message when no picture loaded for the turn (a failed
load keeps the vision note, Q40; a picture among the last six user turns is the one meant, so no note) or when a
quoted line she is asked to attribute is in nothing she was given. Replayed
(`tools/maintenance/replay_turns.py --probes`, three seeds): 0/3 to 3/3 on both, Gibson and Shakespeare still named.
A note that only said "never guess a name" made her forget Hamlet; keep the escape for lines everyone knows.
Asked when someone last spoke ("when was the last message from Jimjam?": "about an hour ago", 25 Nov; it was
6 Oct), the note gives the date she has (`last_seen_note`, from `BotState.last_seen_by_name`), for a name she knows only.
A link that answers with only a browser check (a `share.google` link: "If you're having trouble accessing Google
Search…") counts as a page that would not load (`context_enricher._is_shell_page`); handed the notice as the page,
she described what it "categorises" (14 Nov).

**A clipped follow-up is tied to the question it follows** (`utils/core/followup_note.py`). Cecily asked what was
distinctive about someone's way of talking, then said "do me next", and she analysed herself (12 Nov). Replayed, the
model misread it on every seed, with the persona alone and on the code of 8 Nov; with no system prompt it read it
right. Saying who "me" is did nothing (0/4), nor did the previous question alone (0/5); a note carrying both, beside
the message, was read right five seeds of five. It is written only for a few words that hand the last question to the
speaker ("do me next", "what about me?", "my turn") after a question of their own.

**A belief is recalled when the message is about it** (`utils/core/belief_recall.py`): one of its
phrases whole (topic, a part of the topic, an alias of two words or more), or several distinctive
words with one from its topic. The old test was any one shared word, read from the *enriched*
message. On 354 real turns it put "you have a formed opinion on…" into 28% of prompts, nearly all
wrongly ("open direction" recalled her view on AI and open source), 410 of 497 aliases were phrases a
word-set intersection could never match, and every false recall counted as a use, which is what
protects a belief from eviction: the ones with the most ordinary topic words had 400 to 668 uses.
Recall is narrow on purpose (about 2% of turns); her reflections also arrive through retrieval.

**A note that reports no reading is not sent.** The theory-of-mind line said "seems neutral, energy
moderate, likely intent: casual_chat" on most turns; it now names only what was read. The last file
she ingested is mentioned only when the speaker's words touch its title, not on every turn to every
person. The identity stream is shown in whole entries (`recent_entries`), not a character slice that
began mid-word.

### Direct messages stay private

A DM is answered, but it is logged to `memory/dm_logs/<user id>.md` (`utils/core/dm_log.py`), never to
`knowledge_base/user_logs/`, which retrieval serves to every public reply and the proactive engine
quotes into the busiest channel. DM turns in channel memory carry `"private": True`, and anything
that reads across channels (the monologue) must skip them. Nothing from a DM may be written
anywhere retrieval reads — her notes (`knowledge_base/kaia_notes/`) were, until September 2026.

That boundary also covers secondary state: a DM must not update relationship events or stages,
open-loop callbacks, conversation-belief arguments, grounded-claim checks, learned public
personalization, the theory-of-mind state later injected into replies, global mood/desire inputs,
continuity/growth logs, or the delayed-afterthought queue. The DM's own transcript and private
channel-memory turns are the only conversational memory writes. It must not mark its DM channel
as the server's last active channel or proactive destination. Aggregate operational counters may
still count a message, but they must not retain the content or channel identity of the DM.

**An invitation-only thread is kept as a DM is** (`_in_private_thread`): its turns set `ctx.is_dm`, so they
go to the author's DM log and are held to everything above, and a watched channel does not log its private
threads. She still needs her name there. A role-restricted *channel* is not covered: a channel's name is
not its audience, and whether the configured channels are restricted is a fact of the live server.
A pasted message link into a private thread is read only for someone invited to it or holding
`manage_threads` (`_requester_can_read`): a thread's permissions are its parent's.

**A DM's text stays out of the diagnostic logs too.** `utils/core/private_turn.py` is a context variable set for
the length of a DM or private-thread turn (`_run_intelligence_pipeline`); the security replay file, the
hallucination log, the consistency watchdog's prompts and the generation-failure line write
`private_turn.text(...)` or nothing. Memory phrases ("kaia remember …", "kaia who do you know"), `!snapshot`
and the engagement meter do nothing in a DM. A forwarded Discord message is read through its
`message_snapshots` (`context_enricher._forwarded_text`) and, like every block of outside text, has the
runtime's own markers neutralised before it reaches the prompt.

### Token budget

The context window is `performance.max_context_tokens` (16,384 by default). `optimize_context()`
in `context_optimizer.py` reserves `system_reserve_tokens` + `max_response_tokens` + the user
message, then splits the remainder between RAG and history. **Anything you add to the system prompt comes out of retrieval.**

Two blocks are expensive enough to be switchable:

| Key | Cost when on |
|:--|:--|
| `features.self_model_injection` | ~900 tokens/turn |
| `features.constitution_injection` | ~2,400 tokens/turn |

Persona (`knowledge_base/kaia_persona.md`) is never truncated, so additions there are permanent
per-turn cost. Keep new rules terse.

### Generation temperature

`base_temperature` 0.70 for conversation, `rag_temperature` 0.35 for document-grounded work.
The `is_grounded` predicate that selects between them must key on the *source* being reference
material — an earlier version matched any `retrieval_method in (vector, bm25, hybrid)`, which is
true for nearly every turn and silently ran all conversation at 0.35, producing flat and
sycophantic prose.

### The prompt's first tokens

**Nothing in the persona may change from turn to turn** (`prompt_prefix.py`). The time was substituted
1,231 tokens in, so no reply could reuse the prefix; it is in the metadata block now. gemma3's sliding-window
attention can only resume from a context checkpoint, which llama-server writes at the end of a prompt, so a
request that is the persona alone (the warm-up) leaves one later prompts can pick up from. **In production
that does not hold** (6 Nov): 254 of 258 turns over 6,000 tokens ran cold (median 0.82 ms a token against the
0.75 `COLD_S_PER_TOKEN` line), and the journal since 4 Nov has 433 `forcing full prompt re-processing` against
87 `restored context checkpoint` — about one restored turn per warm-up (105 logged), each warm-up a ~10k-token
background prefill that queues ahead of the next chat turn. The single-prompt measurement (13.7 s → 10.2 s)
was real; across real traffic the cache rolls over. A cause found 8 Nov: the identity stream was *prepended*, so every
real prompt opened on it and never on the persona the warm-up caches. It goes after the persona now; nothing may be put
ahead of the persona (the self-model and constitution still are, and are off). Measure I5 again before dropping the warm-up.
What follows the persona is undashed (`undash`), and so is her shown history: the persona forbids the em dash, and from
3 Nov it was in 45-64% of her replies, copied from a prompt full of them. Her replies themselves are not filtered for it.
`[TOKEN_DEBUG]` logs `prompt_s`.

### Repeat penalty

**What she writes is sampled with `generation.repeat_penalty` (`gpu_manager.voice_sampling`).** Ollama's runner logs
`repeat_penalty = 1.000` on every generation unless asked, which is off, and nothing else held a stock phrase or a run of
fragments back. 144 replayed turns, persona only, 48 at each value (2 Nov):

| Penalty | "a reminder that" | "a …" litany | "the …" run | short-sentence share | words |
|:--|:--|:--|:--|:--|:--|
| 1.00 | 31% | 12% | 6% | 0.61 | 118 |
| 1.05 | 15% | 4% | 6% | 0.60 | 112 |
| 1.10 | 4% | 0% | 2% | 0.54 | 110 |

This is a sampling option, so it does not reload the runner (`journalctl -u ollama | grep "n_ctx  "` showed none across the
run). Keep it off JSON extraction and exact recall (`test_voice_sampling.py`): at 1.10 a requested pattern of dots came out
uneven and code ran longer, and the months and a repeat-after-me stayed right. The persona is not the carrier: a one-line
system prompt gave the same short-sentence share (0.71 against 0.67), and swapping out "if you can say it in one sentence,
do so" changed nothing (0.70 both). Guards stay the last resort for what sampling lets through.

**A prompt's example is the output.** Every proactive opener opened on its hint's "Example tone" word for word ("randomly
remembered that conversation…", "been sitting with this thought…"), and all 14 digests in a log opened "I noticed they were",
the prompt's own example. The examples are gone, and a post that opens like two of her last five is drafted once more
(`repeats_opening`: the monologue, the digest, the quip and, since 21 Nov, the proactive opener, where "it's funny" opened 26 of
her last 50 posts in #kaia-opolis). Five of eight impressions read "<name> is a whirlwind", written minutes apart
with no sight of each other: `relationship_impressions.stock_image` redrafts one that calls someone what another is already
called.

### Output filters

> [!IMPORTANT]
> **Her roleplay is not a bug, and no guard gets to police it.** Kaia plays
> scenes with users on purpose — in-character crises, fictional telemetry
> ("resource consumption has reached 45%", "operating at the edge of
> stability"), sci-fi framing. That is wanted behaviour. Do not add a pattern,
> a persona rule or a filter to suppress it, and do not report it as a finding
> when reviewing logs.
>
> The §5 grounding rules below are about her asserting hardware facts as her own
> in ordinary conversation. A guard cannot tell that apart from a scene, and
> every attempt has cost more than it caught — guards in this file have deleted
> publication titles, stranded sentence fragments, emptied good responses and
> eaten one-word replies. **Before adding a guard or making one catch more, have
> a real user report of the behaviour being wrong.** A log line you find
> suspicious is not that.
>
> The converse is not restricted: damage a guard *did* — a fragment, a deleted
> title, an emptied reply — confirmed in what was actually sent (the user log,
> the channel), is fixed on sight, in the guard and in the log (see the rules
> below). Making a guard remove less never needs a report.
>
> One exception, Ekco's (8 Nov): **a line that is only a bracketed narration** —
> "(a faint smile)", "(returning focus to the lake)", "(solely addressing
> starkind)" — is removed from what she sends and is shown (`strip_address_tag`).
> A bracket inline, an asterisk span, or one with "i"/"you" in it is not touched.


`response_filter.py` guards run in two modes and the distinction matters:

- `mode="clause"` — the offence is a *prefix* on real content (`"you're right; <substance>"`).
  Excise the clause, keep the substance.
- `mode="sentence"` — the whole sentence is the artefact (bot-speak, prompt echo). Drop it.

Using sentence mode on concessional prefixes deleted entire valid answers and forced
regenerations; using clause mode on mid-sentence patterns left grammar rubble
(`"the and i'll investigate."`). When adding a pattern, decide which shape it is.

**Whichever mode you pick, check what the excision leaves behind.** This is the failure that
keeps recurring, in both modes: clause mode strands the half of the sentence that depended on
what it removed, and a *substring* excision inside a clause takes the grammar with it, because
the removed span is usually the subject. Four guards shipped it, two of them in more than one shape:

| Guard | Wrote | Shipped |
|:--|:--|:--|
| `APOLOGY_GUARD` | `starkind, you're right to point that out.` | `starkind,  to point that out.` |
| `PROMPT_ECHO_GUARD` | `the "dead internet theory" is… concerning.` | `the is… concerning.` |
| `DIRECTIVE_LEAK_GUARD` | `the system warning is unhelpful on its own.` | `theis unhelpful on its own.` |
| `SYCOPHANCY_GUARD` | `it's a complicated issue, and your observation is astute.` | `it's a complicated issue, and .` |
| `APOLOGY_GUARD` | `i apologize for the unwarranted accusation.` | `the unwarranted accusation.` |
| `SYCOPHANCY_GUARD` | `your observation … is astute and technically sound.` | `and technically sound.` |

The `PROMPT_ECHO` one was queued to the Project 1999 forum for review before anyone noticed.
Every one of them logged **"Trimmed offending clause, kept substance"** or the equivalent while
doing it, which is why they lasted — see [§9](#9-logging).

Rules that follow:

- Any guard that excises inside a sentence must call
  `response_filter.excision_broke_grammar(before, after)` and keep the original when it returns
  True. Shipping the offence beats shipping a sentence with a hole in it. It checks an article
  stranded by what followed it, a linking verb stranded by its complement, a quotation emptied or
  left open (`than simply saying "you're right."` shipped as `than simply saying "`: quoted, the
  phrase is mentioned, not said), and a token in the output that was not in the input —
  an excision can only remove tokens, so a new one means the cut fused its neighbours
  (`the core directive: understanding` → `theunderstanding`, which has no stranded article in it).
- **A leak pattern must match the diagnostic form, not the English.** `DIRECTIVE_LEAK_PATTERNS`
  made the bracket and the underscore optional on five of nine entries, so `core directive`,
  `system warning`, `safeguard block`, `obs digest` and `could not be scraped` matched ordinary
  speech — and she discusses her own plumbing constantly, which is the conversation the guard
  fires in. Over her whole log corpus the old list altered 5 lines of 62,564 and every one was a
  false positive; the form that requires a bracket, an underscore or a sentence boundary alters
  0. The guard had never once fired in production, so nothing was lost by narrowing it.
- `strip_prompt_echo` declines outright when the span is the subject of its sentence. Quoting
  someone's term to refer to the thing is how you refer to a thing, and was never the fault that
  guard was written for.
- **A pattern must not swallow the word the fragment checks key on.** `i\s+apologi[sz]e\s+for`
  consumed the `for`, so the dangling-tail check — which already treats a tail opening on `for`
  as the rest of the offence — never saw one. Match up to the boundary and leave the connector
  in the tail with a lookahead. The same goes for the praised noun: `that's an astute` stopping
  before `observation` stranded it.
- **A pattern that stops at a verb strands its object.** `thank you for correcting` excised from
  "thank you for correcting me again, cecily." shipped "me again, cecily." to Cecily — no stranded
  article, no fused word, so `excision_broke_grammar` passed it. `_DANGLING_TAIL` now treats a tail
  opening on an object-only pronoun (me, us, him, them) as the rest of the offence; "it" and "her"
  can open a real clause and are not in it.
- **Fragments that shipped are repaired in the log they landed in.** Kaia's turns in
  `knowledge_base/user_logs/` may be corrected (§12), and a fragment left there is retrievable. Scan
  for the known shapes (a sentence opening on "me", "the is", ", and .", a cut clause standing
  alone), read each hit, and repair only the damage — her clipped cadence ("insightful. and
  practical.") is style, not rubble. Where the cut words are unknown, make the smallest change that
  reads ("the is" → "that is"); never invent them.
- Punctuation is not survival. `tail.strip()` on a bare `"."` is truthy, so the trailing-connector
  repair never ran when the offence reached the end of the sentence.
- **Measure a pattern change old against new, over a month of real turns, and read every reply
  it changes.** Pair each user turn with her reply from `knowledge_base/user_logs/`, run the
  committed filter and the edited one, and diff. That is how the October fixes found that
  "processing capabilities" also described language models, that a bare "that's astute" after a
  comma stranded its subject, and that "and worth expanding on" passed as a clause because an
  -ing form counted as a verb.
- **Normalise before comparing words.** The echo guard missed "you’re one of the most beautiful
  things…" handed straight back, because a curly apostrophe split "you’re" into "you" + "re", and
  "re" was a word she had brought. Names are address, not content: her vocative ("…, starkind.")
  made a verbatim echo look original.

**Her recent replies are the next reply's template.** History goes into every prompt, so a line she
repeats becomes an example, each copy one more. On 3 Oct "it's a reminder that even in the digital
realm, there's still room for quiet …" went from nothing to 28 of 58 replies in a morning, most
opening "a <adjective> <noun>, starkind. a <noun phrase>." `detemplate_history` shows her own turns
without lines she has used twice in the window (and without that grading opener); the logs are not
touched. `strip_repeated_lines` drops the same from what she sends, with any fragment left hanging.
The six-word key cannot see a short line, and the cadence that followed was all short lines: from 7 Oct
"a quiet <noun>." was in 46% of her replies (7% before), and the grading opener came back without the name
(`_GRADING_OPENER` had required ", starkind." — names were no longer prompted for, and were taken out of her
history, so the opener passed both filters). A short verbless line is now keyed on its first words
(`_frag_key`: "a quiet", "it's a quiet"; an "a …" line up to ten words) when it is made of her stock vocabulary (`_stock_fragment`:
`_STOCK_ADJ`, `_ABSTRACT`) — "a woman, it seems." and "an m6.86 flare." describe a picture and report a reading,
and a bracketed stage direction is hers. The same note copied out of the prompt, "(speaking exclusively to
starkind)", headed every reply by 16 Oct, and reworded ("(solely addressing starkind)") 61 replies on 3–4 Nov;
`strip_address_tag` takes it out of what she sends and what she is shown. An opening she reuses is keyed on its
first three words (`_opener_key`): "it's funny how …" opened 27 of 33 replies to Starkind on 8 Nov, each copied from
the last. A verdict ("it's striking, isn't it?", "that's… remarkably precise.", "it's a refinement, then.") is one
key whatever its adjective (`VERDICT_KEY`, by vocabulary: "it's a pdf." answers): replies opening on "it's" went from
6% in early September to 36% on 16–20 Nov, and Starkind called the preamble repetitive (18 Nov). Her shown turns lose
an opening at two uses in the window, what she sends at three of her last six (`strip_repeated_opening`), with any
sentence that only continued it (after a verdict, only an "and …" tail), and never when what remains could not stand. Her paragraphs fragmented too — 2.3 a reply of ~32 words in early September, 5.4 of ~19 by mid-October —
and `reflow_paragraphs` joins short prose paragraphs back together. From 16 Oct the cadence came back as
litanies — "a pattern identified. a tendency observed. a habit acknowledged." — in 38% of replies (none before
October); `collapse_litany` keeps the first two of a run of three or more "a …" fragments made of her stock
vocabulary, leaving verse, lists and anything ending on a likely finite verb ("a quiet machine hums.") alone.
Reflow runs first, so a run split across short paragraphs is seen whole; the order lives in one place,
`normalize_litany_paragraphs`, which the live path, `detemplate_history` and `clean_kaia_turns.py` all call.
From 18 Oct the grading came back as a whole sentence — "the assessment is accurate. a keen observation.",
"the logic is compelling.", "the proposal is… provocative." — in 21% of her replies on 23 Oct;
`_GRADED_SENTENCE` drops an opening sentence whose subject is something said (`_GRADED_NOUN`) and whose
predicate is a grade (`_GRADE`), with the fragments that continue it, in what she sends and what she is
shown (`_without_openers`). Both halves are vocabulary: "it's striking." alone is her reaction to a picture,
and "the light's good" describes a room. A reply that is *only* the address tag is suppressed (`strip_address_tag` returns empty) rather than sent
back as the leak — the one deliberate exception to the rule below. `reflow_paragraphs` changes no word (lists, headings, code,
quotes and stage directions keep their lines) and runs in what she sends and in her history. **A history-side rule is
not finished until the logs match it:** her logged turns are retrieved and her recent ones are the template, so
`tools/maintenance/clean_kaia_turns.py` runs the same filters over her turns in `user_logs/`, channel memory and
her board posts (a person's turns are never touched; it refuses while the bot runs), then reindex.
From 30 Nov her long replies were five to eight paragraphs of "i keep thinking about…", "it's funny how…", "i keep
wondering if…" (three or more in 19% of replies, under 1% before). A shown window with `MUSING_REPEATS` of them loses them
(`without_musing`; a reply's first paragraph and any other paragraph stay): 8 turns of 1 Dec replayed, 24 replies a side,
0.92 such paragraphs a reply down to 0.04 and a median of 170 words to 113. A bare grade ("a crucial refinement.") has the
verdict's opener key.
On 2 Nov a half-sentence copied from a quip, "the thing about those old…", stood in ten replies in a morning (five words:
under the six-word key, and no stock vocabulary), and "the cycles of decline. the patterns of collapse." runs reached 38%
of her replies (under 2% before mid-October). `detemplate_history` drops any short line she has used twice in the window
(`_short_line_key`) and collapses a run of three or more short verbless "the …" sentences (`_the_fragment`), in what she is
shown only: "the echoes resonate." is a clause the auxiliary check cannot see, so nothing here touches what she sends.
**She addresses whoever is talking to her** (`correct_addressee`): every name she uses to address someone
in the channel is put right to the message's author unless they brought the other person up, all of the
author's names counting (GuardNGnowm is GnowmaticFlux's nickname), and her past turns are shown without the
names she addressed people by (`without_greeting_lines`). Tenno got "acknowledged, starkind." copied from her
replies to Starkind. Pronouns come from `people.pronouns`; anyone else is they/them (`pronouns.py`). Told so in the prompt she still wrote
"he" in a third of a week's thoughts about Starkind, so her thoughts, impressions and openers go through `pronouns.settle`.
What she *did* — `kaia_expression.remember`'s "[i played records…]", "[i made a piece…]" — is written into
channel memory marked `event`, and the prompt shows it as a note (`events_as_notes`), never as her turn:
read back as one, it was copied onto the end of an unrelated reply to Starkind (`strip_event_echo`).

**Detect by vocabulary, not by shape — and measure what the marker is actually used for.**
The stage-direction guard classified a span as roleplay if it was multi-word, lowercase and
digit-free. Two things were wrong. The lowercase test was dead (`content.lower()` ran before
`word.islower()`, which can then never be False), so *every* multi-word span matched. And the
premise was never checked: across 618 marked spans in her own output, **not one** was a stage
direction — they are publication titles (`*The Washington Post*`), transliterations
(`*nigi-mitama*`), emphasis (`*what it costs*`), code (`(*args, **kwargs)`) and data (`(50-48)`).
The guard had nothing to catch and was deleting all of it, including the clause a sentence was
built on. Before writing a shape rule, grep the corpus for what the shape actually contains; then
make the rule a membership test against a named vocabulary, so an unrecognised span is kept.

**A delimiter has two halves.** `\([^)]+?\)` cannot cross an inner `)`, so on
`(actions (within actions))` it matches to the *inner* bracket and ships `nested ) should be
fine.` Scan balanced pairs with a stack and leave an unbalanced run alone. The same class of bug
ate the `*` opening an italic span (a leading-divider strip using `[\s\*]*`) and stripped the
markers off `**kwargs` (an "empty pair" pattern that matched any `**`). Assert the property, not
the case: *the filter must not increase the imbalance of its input*.

**A defuse must not cut a clause.** `defuse_ellipsis_affect` turned every ellipsis it did not recognise into
a full stop, so "it's just… a signal" shipped as "it's just. a signal." — 3–8% of her replies from September,
and her self-model ("guardngnowm is. persistent"), which is injected whole. After a word no sentence ends on
(`NEVER_FINAL`: articles, possessives, "it's"/"that's", "just") the ellipsis is now a space;
`repair_cut_ellipsis` undoes the old damage. Keep that list narrow: "scared of.", "what i'm here for.",
"inevitable, almost.", "anything but.", "not quite." are real endings, and a first, wider list fused them.

**Never let a filter empty a good response.** Ellipsis cadence below `ELLIPSIS_REJECT_AFFECT` (4
copula-ellipsis hits) is defused in place, never regenerated: three occur in usable reflective replies.
An empty return triggers a full regeneration,
which costs a whole inference round-trip — and if every attempt is rejected she says nothing at
all. That happened: three contemplative replies to a question about her own code were each
rejected for ellipsis-affect drift, 35 s of inference discarded, silence delivered. Exhaustion is
now recoverable — `_generate_with_retries` retains rejected attempts, defuses the cadence with
`EmergencyContaminationFilter.defuse_ellipsis_affect`, and **re-runs the full pipeline** on the
result. Salvaged text is used only if it passes on its own merits; the guards are unchanged.

**`optimize_context` is the only budget. Do not add a second one.** A post-assembly clamp
(`_clamp_to_context_window`) was added in September 2026 because four turns overran the response
reserve and one reply shrank to 21 tokens. It was removed the same month after five bug-fixes,
having spent its whole life cutting history that fit. Every variant of it was wrong in the same
way and none of them were wrong by a little:

| Ratio | Effect |
|:--|:--|
| 2.05 hardcoded | scored the system prompt alone over budget, drained every history turn |
| 1.75 "observed maximum" | overshot by a median of **2,620** tokens; cut history on 30 of 42 turns in one day, when the largest real prompt that day was 15,127 against a 15,360 budget |
| bounded p90 of measured `prompt_eval_count` | still overshot by a median of **1,159** tokens across its last 11 firings; every one of those prompts fit |

The lesson is not "calibrate harder" — the last version *was* calibrated on real counts from the
generation it was budgeting for, and still cut memory it did not need to. A words-to-tokens ratio
is per-turn and content-dependent, so any single number used as a *bound* is wrong for most turns
by construction, and the error falls entirely on her memory. `prompt_eval_count` is still logged
as `[TOKEN_DEBUG]`, which is where to look if reply truncation reappears; the fix then is
`max_response_tokens` or the system prompt's size, not a second budget downstream of the first.

### Vision

Images go inline to `gemma3:12b` as base64 on the `user` message. Three things about that path:

- **It keys off `ctx.message.attachments`, plus on Discord the pictures a message links**
  (`image_links.vision_sources`: a URL whose path ends in an image extension, an `image`/`gifv`
  embed's still). The link scraper skips those URLs, which it used to report as a page that
  "wouldn't load". Any other platform that wants Kaia to see a picture has to populate the list. The forum did not, so `MockMessage.attachments` was always
  empty and she answered image posts blind — a photograph in thread 443378 drew *"those symbols
  again? what are you trying to do?"*. `MockAttachment` supplies the `.filename`/`.url` the branch
  reads, and guesses an extension for `attachment.php?attachmentid=…`, which has none and would
  otherwise fail the suffix test in silence.
- **Downscale before encoding, and do it off the loop.** gemma3's vision encoder works at 896×896;
  a 4032×3024 phone photo is ~49 MB of base64 for no added detail, and the PIL decode was running
  synchronously on the event loop, stalling every other coroutine.
- **The grounding block must match where the picture came from.** It said "The user attached an
  image from their physical environment", which for a public thread invites her to discuss a
  stranger's screenshot as their living room. It varies by platform now.

Certainty is the failure mode, not error. Three confirmed misreads in two days — an origami swan
called a bat, a kintsugi bowl called a globe, a bus emergency hammer called a yellow bulldozer —
each stated with full confidence, and that is what stopped the operator trusting the answer. The
prompt asks her to name only what she can make out and to hedge rather than commit.

### Files

Text attachments are read by `ContextEnricher.resolve_file_attachments()` and reach the prompt as an
`[ATTACHED_FILE_CONTEXT]` block (header line `File: <name> (<size>)`, then the text, up to
`FILE_PROMPT_CHARS`). Discord turns any paste over its message limit into `message.txt`, so this is
the common case. Until 30 Oct no non-image attachment was read at all: asked to "summarize this
file", she summarised whatever RAG retrieved — an Oct 16 news brief, under a made-up `[file: …]`
header. Rules that keep it safe, each with a test in `test_context_enricher_files.py`:

- **The block is scaffolding, never the user's words.** `ATTACHED_FILE_CONTEXT` is in
  `RUNTIME_SCAFFOLDING`; the user log and channel history keep only `[shared file]`. Without the
  marker there, `sanitize_prompt` also cut the file at 2,000 characters with the typed text.
- **File text cannot end or forge a block.** `RUNTIME_SCAFFOLDING` ends a block at the next line
  opening with `[` (log timestamps, INI sections), which would leak the rest of the file into the
  transcript and the fine-tune corpus; such lines are indented by a space, and pipeline markers
  inside the text (`[USER_MESSAGE]` …) are defused.
- **What cannot be read says so.** A PDF, archive, binary, or oversized file arrives as
  `Contents unknown: …` — a fact, not an instruction, so she has nothing to guess from.
- **Every PDF is parsed out of process, through one parser** (`utils/core/pdf_worker.py`): a linked
  PDF, `!download`, the RAG indexer and the dream's snippet all run pypdf in a disposable child with
  address-space, CPU and wall-clock ceilings and capped bytes, pages and text, one child at a time
  per bot process (`PDF_MAX_CONCURRENT_WORKERS`). Each caller sets its own budget: a chat link 256 MiB,
  3 s CPU and a one-second wait for the slot; the corpus 512 MiB and up to 60 s; `!download` 768 MiB;
  the dream waits up to ten minutes. A timeout, resource kill, unsupported platform or parser error
  returns no text, and an indexing pass leaves the last good index; never fall back to parsing an
  untrusted PDF in the bot process. Async callers use `run_cancellable_in_thread`, which kills and
  reaps the child on cancellation. Real `RLIMIT_AS`/`RLIMIT_CPU`/timeout behaviour is exercised in
  `test_pdf_worker.py` and `test_context_enricher_links.py`.
- **"summarize this file" after the file** finds it on the replied-to message, or on the author's
  own last 5 messages within 15 minutes. Images are not handled here; they stay on the vision path.

### Persona grounding facts

- Ekco's **Lucky**, Starkind's **Nala** and **Marley** are living biological cats. Kaia's
  **Pixel** is a vintage-modded robotic cat. Never apply hardware jargon ("sensor readings",
  "thermal equilibrium", "battery swap") to biological pets.
- Kaia lives in a small apartment. She has no server racks, datacenter, remote access to user
  machines, or readouts of her own processing load.
- "Kaia" = "Kaia Artificial Intelligence Agent" (recursive).
- If asked about an image with no attachment present, say no image is visible.
- If asked for a quote's source with no verified RAG document, say the source is unverified.

---

## 6. LLM Call Paths

Not everything goes through `MessageProcessor`, and **the rows below have been wrong before** —
three of them still claimed "bypasses `MessageProcessor`" months after those paths were unified,
and one named a function that does not exist. Trace the real `ollama_client` call before editing,
and fix this table when it disagrees with the code.

| Path | Entry point | Pipeline |
|:--|:--|:--|
| **Discord chat** | `MessageProcessor.process()` | Full cognitive pipeline, RAG, intent classification, full safety pipeline |
| **Proactive opener** | `kaia_proactive.py` → `generate_opener()` | Selective injections; `harden()` + contamination filter + style collapsers |
| **Afterthought** | `background_tasks.py` | Emotional arc + channel memory; full post-generation pipeline |
| **Forum auto-post** | `background_tasks.py` → `_make_forum_auto_post_task()` | **Through the pipeline**: `forum_drafting.draft_forum_reply()` → `process_external_mention()`. The thread is seeded into `channel_memory` as conversation history — under an **int** key, because that is what `ctx.channel_id` is. It was `str()`-wrapped until Sept 18, so no forum draft ever had history and every one was generated cold. Images in the post pass as `image_urls` and reach the vision model through the same `MockMessage.attachments` path Discord uses. `!forum reply <id>` drafts through the same function; its old direct-to-Ollama version had never worked. |
| **Forum tech support** | `background_tasks.py` → `_make_forum_tech_support_task()` | Direct call, BM25/hybrid grounded, mandatory disclaimer footer |
| **Social responder** | `kaia_social_responder.py` → `mock_external_mention()` | **Through the pipeline**: builds a `MockMessage` and hands it to the normal `on_message` handler |
| **Quip / social thread** | `social_response_generator.py` | **Through the pipeline** via `process_external_mention(platform="broadcast")` |
| **Observation digest** | `background_tasks.py` → `_make_observation_digest_task()` | Direct call to summarise; the digest text is then spoken verbatim, not re-generated |
| **Dream engine** | `kaia_dream.py` | Direct call, dream summary + belief extraction |
| **Inner monologue** | `kaia_monologue.py` | Direct call, background thought generation |
| **Overnight log** | `utils/radio/overnight.py` via the radio task | **Through the pipeline** via `process_external_mention(platform="overnight")`, framed as the quip is, over facts gathered in Python; a draft with a number no fact contains is rejected, one retelling her last notes is redrafted; posted through `unprompted.speak` |

`utils/audio/` is deliberately **not** in this table: the music engine makes no LLM call at all.

---

## 7. Music Engine

`!music` puts Kaia in a voice channel performing a live-coded set. Each genre is an arranged
track in `strudel_patterns.py`, played by `tracks.py` — **no model is involved and no VRAM is
used**, so it is safe to run alongside inference.

```
local HTTP server (assets/strudel/)
    -> Chromium via Playwright, audio routed to a PipeWire null sink
        -> ffmpeg captures the sink monitor as s16le
            -> StrudelAudioSource hands 20 ms frames to discord.py
```

Two behaviours here look like bugs and are not — the module docstring in `strudel_engine.py` is
the authority, but they are the ones most likely to be "fixed" by mistake:

- **The browser runs headed.** Headless Chromium opens an audio stream and emits pure silence:
  routing looks perfect, the sink-input is present, uncorked and at full volume, and the capture
  is 0.0 RMS. Only headed mode makes sound. The window is parked off-screen unless
  `music.show_window` is set.
- **Patterns are applied by clicking a real button.** `evaluate()` through Playwright is not a
  user gesture: it returns true, logs `[cyclist] start`, reports a running AudioContext, and
  produces nothing.

`PULSE_SINK` is set in Chromium's launch environment only (`_browser_environment`), never in
`os.environ`: set on the bot's process, every child it started afterwards inherited the
music-only null sink, so anything of theirs that played sound went nowhere audible. Every child process the music engine starts is reaped on
every exit path: `close_capture` and `Deck.close` terminate, wait, kill and wait again (a `kill()`
alone leaves a zombie), close the pipe, and a capture restart racing a shutdown is serialised by
`StrudelAudioSource._capture_lock`. A records start that fails after its threads exist
tears them down and leaves the voice channel before re-raising — so only one start runs per guild
(`records.AlreadyStarting`): two overlapping starts share one voice client, and the one that failed
would disconnect it under the one that played.

**A track is arranged, not accumulated.** Every part is in the program from bar one; a
`.mask("<…>")` and per-bar automation sequences (`lpf`, `gain`, roll speed) decide what sounds in
each bar of the form (intro → groove → build → drop → break → build → drop → outro). Sequences are
rotated to an anchor on Strudel's own clock, so a re-render — a DJ request, the next pass — keeps
the song's position. Rules `tracks.check()` and the tests enforce, each learned from silence:

- **No event longer than a bar** (`<a b>/2`, `.slow(2)` on a trigger). It is locked to absolute
  cycles, and one that starts in a masked bar never sounds. Spell it out: `<a a b b>`.
- **Sample URLs go in single quotes.** Strudel parses a double-quoted string as mini-notation, so
  `samples("github:…")` is an eval error — and the REPL swallows it and keeps playing the *old*
  program. The engine now collects `[eval] error` from the console and `play()` returns False.
- **Levels are measured, not guessed.** `audition_tracks.py --calibrate` solos every part, measures
  gated RMS against a per-role target (`ROLE_DB`) and writes `utils/audio/levels.json`, applied as
  `.postgain`. Re-run it for any genre whose parts you change; a part it reports SILENT is broken.
- **Soundfonts and Dirt-Samples load on first use**, which drops the first bar. `warmup_program()`
  plays every sample once, inaudibly, when the engine starts.

**Kaia is the DJ, without a model.** `utils/audio/dj.py` is where she is in the set: with no
genre asked for she picks one from her mood and the hour and says why, her arousal nudges the
tempo a few percent either way, and `!music darker | faster | drop | more bass …` becomes an
edit to the lanes that are playing — the same `set_param` / `live` operations the script uses —
answered in her voice. Every decision reads her *state*; none of it calls a model, so §7's
"no VRAM" still holds. A new request must leave the program balanced and audible on every genre:
`test_every_request_edits_every_genre_cleanly` covers the text, and `audition_tracks.py`
(play it, measure it) covers the sound. When a set ends, `kaia_expression.remember` writes it
into the channel's history and the growth log, so she knows she played and for whom.

**`!music records` mixes the local library; the full reference is
[`docs/03-architecture/records-and-booth.md`](docs/03-architecture/records-and-booth.md) — read it before
touching `records.py`, `beatgrid.py`, `steadygrid.py`, `setlist.py`, `library.py`, the mix judge or the booth — and
[`records-what-was-tried.md`](docs/03-architecture/records-what-was-tried.md): every complaint since October, its
measured cause, what fixed it and what was tried and does not work. Add to it when you learn something.** The rules
that are easy to break:

- **No model, no VRAM.** The next record is plain Python and the mix is NumPy inside the audio source.
- **Nothing slow on the voice thread — not even the mix.** `CrossfadeSource.read()` runs on a renderer
  worker; discord.py reads `BufferedRecordsSource`, which only dequeues finished 20 ms frames and never
  waits, logs or touches disk. The pair graph is measured in a niced separate process
  (`tools/maintenance/records_graph.py`), never in the bot.
- **The booth's hand controls are real signal paths, each bounded.** PFL is its own decoder and EQ tap,
  pre-fader, never the program's frames or Discord's audio; cues live in `memory/records/cues.json` by
  audio identity; loops (1/2/4/8 beats), slip rolls, the jog bend (±8%, 10 s hold) and the pitch fader
  are decoded or allocated on the request thread and swapped at a frame boundary under
  `CrossfadeSource._lock`; the renderer only indexes prepared PCM. Booth changes are checked with real
  pointer gestures in Chromium (`tools/tests/browser/`), never direct POSTs.
- **One voice at a time, and a record is left where it changes**: the presence band changes hands with
  the mids (`presence`), the outgoing is gone a `tail` after the swap, and an end-of-record blend goes at
  the outro or last breakdown (`songmap`), else near the end, further back only as the last resort.
- **A voice or a melody is on or off, never half heard** (`stems`, separated once by `record_stems.py` on the CPU): old
  voice out between lines at the swap, then the new one at full on a line of its own; two melodies overlap only where
  their notes agree (`stems.arrange`, per pair). A part turned off is proved by separating the deck's output: ffmpeg's
  `aformat`/`pan` mix a four-channel file's channels silently, and "off" was 3 dB. Booth: VOCAL and MELODY per deck.
- **Two beats play together only when `mixcheck` measures them locking**; otherwise an echo-out, never a
  bare cut. It lines up **attacks** (`attack_envelope`), never low-band energy, which sits more than 15 ms from them in a
  third of pairs; a bar with a beat in one record only is **no evidence** (`shared_needed`: both in half the bars), since
  counting silence as agreement is what made her wait for a record's empty tail; `belongs` puts it on the right beat and
  `tempo_error` tunes the tempo before the small shift. A 16-beat blend is a switch: only for a record that was asked
  for. Anything that rebuilds a `Next` uses `dataclasses.replace` (its `source` decides whether a pick
  may be swapped).
- **A lock is not a pairing.** A band's record never steps into a club record unless one of them is a remix
  (`library.kinds`/`clash`; the set builder and the live pick both use it), and that reads the catalog's genre:
  after adding records run `tools/maintenance/record_genres.py`, then rebuild the sets. "Electronic" is what the
  analysis files when it found nothing, which is how Modest Mouse came to sit between two dance records.
- **A fixed-tempo record is gridded whole** (`steadygrid`: 348 of 564); ticks are repaired (`even_ticks`,
  `tick_lattice`) and used only for the rest. Never a line through the ticks by number (0.3% out), never a bar one from
  the first strong beat where the record's changes say otherwise.
- **The mids are where a mix is heard**: up at `MID_HOLD` (−9 dB) through the ride, handed over equal-power in 16
  beats. At −14 dB and 4 beats a 64-beat blend was hats and then a switch.
- **Music does not start into a load** (`voice_busy.loading`): `!music` waits with a progress line and a booth load bar.
  Anything new that holds the GIL for long at boot or between sets says so with `loading_step`/`loading_done`.
- **Judge a blend by rendering it** through `Deck` and `CrossfadeSource` and measuring the attacks that come out, in a
  scratch clone, niced, with no set playing — then by ear. No check's own report is evidence of itself.
- **Stretch with rubberband, not `atempo`**; key shifts keep formants. Levels are LUFS, raised only as far
  as true peak allows.
- **Check a mix change on click tracks through the real `CrossfadeSource`**, and a booth change by driving
  it headless (Playwright) against a real session — not by reading the HTML.
- **The booth shows only the mixer's own state.** If the mix did not do it, the screen does not show it.
- **The booth draws on one thread, and a hand on the platter waits behind every frame.** No canvas blur per frame
  (`layer`/`stamp`), no DOM write without a change, sends throttled while a control moves, never debounced; the window
  (`app_window`) draws on the GPU, software only as its fallback — software was 7 fps and 130 ms a click.
- **Musical judgment sits on measured feasibility, never in place of it.** Phrase profiles (`songmap`)
  are evidence, not labels, and claim no phrase without a counted bar one; `musical_plan` reorders
  measured locks and never invents an edge; a listener's direction (`records_intent`: more/less bass,
  darker/brighter, build/drop, calmer/harder) steers a later pick only, once, for 15 minutes;
  `dj_skills` may name only moves the engine really makes. The blend rides it compiles must match
  `kaia_hands` (`test_blend_rides_match_the_kaia_hands_moves_they_replaced`). A lock is not a good
  transition: taste is judged by listening, not by a test.
- **Every audio-derived cache is keyed by `audio_identity.audio_signature`** (a BLAKE2 of the whole
  payload, tags excluded), not path or mtime. Changing what the identity is invalidates every cache
  keyed by it — the graph's measured pairs (hours of CPU) and the beat ticks (Essentia, run from
  `.venv/essentia`) — so it ships with a migration
  (`tools/maintenance/migrate_record_identity.py`).
- **None of it runs in the 20 ms callback:** profiles, hashing and planning are on worker threads or
  `records_graph.py`'s process.
- The rules in full: [records-and-booth.md](docs/03-architecture/records-and-booth.md), *Engineering
  rules for the booth and the DJ*.

Records, a live set and the radio share one voice connection: whichever starts stops the others
without disconnecting (`stop(disconnect=False)`), or the incoming one would lose the channel it was
handed.

**The voice thread stalls on anything that holds the GIL for tens of milliseconds.** Measured with a
20 ms ticker in-process: llama_index's vector query built a fresh array of every candidate embedding
per search (~100 ms, every reply), and a full gen-2 collection walked the docstores (~230 ms).
`install_fast_vector_query` scores every top-k query — filtered ones included — from a cached matrix,
and `gc_quiet.settle()` collects and freezes long-lived objects after the indices load and before any
voice playback. To find the next one, sample with `py-spy record --gil --native` while a ticker
thread logs its lateness; `faulthandler.dump_traceback_later` from a ticker crashes the process.

**`!art` draws in the whole spectrum.** Electric Sheep's flam3 palettes wander the colour wheel; ours were
two- and three-hue gradients, and a flame came out in two or three colours. Every palette is now a trip round the
hue wheel (`_spectrum_lut`: start, direction, saturation are what make them different), the colour coordinate is
mapped through its own quantiles after warm-up so the points use the whole palette, and a saturation lift
(`SAT_LIFT`) keeps hue where arcs of different colours average to grey. `test_every_palette_goes_round_the_colour_wheel`.

**`!art` is Electric Sheep, not an imitation of it.** The NumPy renderer drew 2–4 random transforms with a
hue-wheel palette and every piece looked alike; no tuning of it got close. `kaia_sheep` uses the real thing:
flock genomes (`memory/art/flock/`, git-ignored, fetched by `tools/maintenance/fetch_art_flock.py`) and flam3
run as separate programs (GPL; nothing copied into this MIT repo). Things that cost time to find:
a *transition* sheep's file is two `<flame>`s with no root element (`split_flames`); `scale` is pixels per unit,
so it scales with the width (`resize`); the genomes ask for 4× supersampling and 1000 motion-blur samples,
which make a loop ~4× slower for nothing visible, so loops use supersample 2 and `temporal_samples=1`; a cross
of two sheep can wash out to pale fog, so crosses are rare (15%) and pass a strict preview. Recolouring maps
each palette entry by brightness rank onto the picture's ramp, keeping the sheep's light and shade. The
licence (CC BY-NC, credit and sheep number on every post) is why the credit is in the footer: keep it.

**Her flock evolves by votes** (`kaia_flock`), as Electric Sheep's does. Every child she breeds or mutates
(`!art breed`, `!art mutate`, and the 15% cross in her own pick) is kept as `kaia.<n>` in `memory/art/kaia_flock/`
with its parents, depth and the Electric Sheep it descends from — a child is a derivative, so its credit names
those. 👍 / 👎 under a posted sheep is a vote (`memory/art/votes.json`, once per person, a morph counts for both
ends): votes weight every pick and every unnamed parent, and a sheep at `CULL_AT` is never used again.
`!art morph a b` is the screensaver's transition: flam3-genome `sequence` over the pair with `loops=0` is the
interpolation alone, both ends at the first's size. `!art help` and `!help`'s art section share one text
(`ART_HELP`, `FLOCK_HELP`).

**`!art` is decided before it is drawn.** `kaia_art_intent.decide` turns a prompt, her mood or an
attached image into an `ArtIntent` — palette (or a colour ramp from the image), symmetry, lead
shapes, complexity, title. Her own choice comes from one short model call that picks *from the
renderer's menus* and returns JSON; Python drops anything off-menu, and a lexicon and her mood
fill whatever she left open. The renderer still draws the geometry from the seed, and an empty
intent must draw exactly what the seed always drew (`test_an_unsteered_seed_renders_what_it_always_did`).
The piece is remembered the same way a set is.

**Radio is receive-only and a guest on other people's servers; the full reference is
[`docs/03-architecture/radio.md`](docs/03-architecture/radio.md) — read it before touching `utils/radio/`,
KAIA//RX or the avatar engine.** The rules that are easy to break:

- **Kaia never transmits** (Ekco's decision); any PTT line an interface offers stays unused.
- Poll eam.watch and Priyom at most every `radio.poll_hours`, one request at a time, with the identifying
  User-Agent in `utils/radio/fetch.py`, through `public_only_connector`. An unexpected shape raises
  `FeedError`; it never becomes an empty list ("no traffic"). Nothing may claim to decode an EAM.
- **Radio history lives in `memory/radio/`, never in `knowledge_base/`.** Local repeaters and nets are
  deployment facts in config, never in code or tracked docs.
- Whisper `large-v3` on CPU in int8, English, `transcribe_speech` passes only. Smaller models, raw audio
  and the VAD filter all hallucinated on HF/FM audio; don't switch without re-running the comparison.
- **The scanner's watcher runs in a forked child** (fds 1/2 on /dev/null, default SIGTERM restored before `PR_SET_PDEATHSIG`: the bot's inherited handler swallowed both), drives
  librtlsdr through ctypes, and holds the one dongle. A wedged read ends the watcher, never the handle.
- Test scanner coverage with the simulated dongle (`test_local_scanner.py`), and look at a KAIA//RX
  change with `tools/maintenance/rx_preview.py`, not the bot.

**Nothing that can wait runs under the music** (`utils/audio/voice_busy.py`). The voice thread needs a frame
every 20 ms and anything in this process holding the GIL makes it late; a records set started into the dream
cycle came back 60–170 ms late fifteen times in five minutes. The dream (and inside it, between reflections, the
self-model and profile refreshes), dream curation, the evening reflection, metadata enrichment and the corpus
audit `wait_until_quiet` — past their window if need be; the RAG sweep defers and keeps its trigger,
and any other refresh (the boot refresh, the news refresh) is left as that trigger while she plays
(`refresh_knowledge_base`) — both ran into a set started 30 s after boot on 24 Oct; the
scanner's nightly sweep pauses (a tuned channel, a net, an asked-for scan or a listen-along do not) and new
shortwave listens wait. The night is spread out relative to `dream_mode.schedule_start_hour`: enrichment at
−1:30, the dream (never within 20 minutes of a boot), curation at +4, the corpus audit at +5.

Strudel is AGPL-3.0 and is **not vendored**. `tools/maintenance/fetch_music_assets.py` fetches it
as its own unmodified bundle at install time (needs `ffmpeg` and `pactl`), and this project only
drives it, so the copyleft does not reach Kaiacord. Do not copy Strudel source into the tree.

---

## 8. Forum & Social Operations

- **Moderation queue**: all auto-generated forum posts and support replies go to `#kaia-opolis`
  as drafts with Accept/Reject buttons before submission.
- **Zero-hallucination support**: technical replies must be BM25/hybrid grounded in
  `knowledge_base/wiki/` and `knowledge_base/troubleshooting/`, hallucination-checked, and end
  with the disclaimer footer.
- **Capped scraping**: 6-hour interval, 2–3 drafts per run; profile scrapes limited to 20 post
  pages / 10 thread pages, cached 4 h (history) and 1 h (profile).
- **A flag gates each integration, never credentials.** `bluesky.enabled`, `x_twitter.enabled`
  and `forum.enabled` decide whether their subsystem runs; `.env` values alone do nothing, and
  the mention poller is not started when both social flags are off. Read `config/kaia.yaml` for
  what is currently set — this file does not track it.
- **X sessions are torn down only on evidence** (`kaia_twitter.is_x_auth_or_challenge_error`). A
  401, a Cloudflare challenge, or a Twikit auth exception type invalidates the cached client and
  cookie file (`invalidate_x_session`, under the client lifecycle lock); a bare 403 does not — an
  endpoint can deny one call on a valid session. A locked or suspended account
  (`is_x_manual_recovery_error`) keeps its cookies and is never auto-relogged: a login loop on a
  locked account is how it stays locked. Repeated failed half-open probes on the circuit breaker
  (`half_open_failures`) escalate to an invalidation. Browser cookie recovery reads one profile
  at a time (never `auth_token` from one browser with `ct0` from another), copying the SQLite
  database with its WAL sidecars first.
- **The social tracker is shared across processes.** `social_tracker` appends JSONL events under
  an `flock` and compacts into a generation-numbered snapshot; every polling pass starts with
  `refresh_from_disk()`, so a reply made by another process counts against duplicates and
  per-thread limits. Old plain-ID logs still load.
- **`forum.tech_support_enabled` needs grounding work before it is turned on.** It answered
  strangers without staying grounded in the wiki, and confidently wrong EQ advice is worse than
  silence.

### Speaking unprompted

Everything she says without being asked goes through **one system**,
`utils/core/unprompted.py`, configured by one `unprompted:` block. Five sources feed it:

| Source | Decides when to try | Posts to |
|:--|:--|:--|
| `proactive` | every 30 min, then the desire gate (`desires:`) | most recent channel |
| `quip` | the channel has been quiet `performance.idle_quip_timeout_minutes` | most recent channel |
| `observation` | `observation.min_new_turns` new messages watched | `#kaia-opolis` |
| `monologue` | a thought every 15 minutes | `#kaia-opolis` |
| `overnight` | once a morning (`radio.overnight_time`) | `#kaia-opolis` |

A source decides *what* to say and *when to try*. Whether it posts is decided once, for all
five, by `unprompted.gate`: the master switch, `unprompted.sources.<name>`, **one daily limit
shared by all five, a minimum gap per source**, a short spacing between any two posts, and one
set of posting hours. The gap was shared until September 2026, and the monologue — trying every
15 minutes, landing between quips and openers — was held 31 times against 10 posts. A post held
*only* by the spacing (or by another post already waiting) is queued, first come first served,
and sent by `unprompted._drain`; `speak` returns `queued=True`, and callers treat that as handed
off. A caller checking before it generates passes `waiting_ok=True`, since a post that would
only wait is worth writing. The monologue has its own daily limit (`per_source`) so it cannot
take the day. `unprompted.speak` then
labels the post, sends it, appends it to channel memory, spends the allowance and cross-posts it
to the feeds listed under `unprompted.bluesky` / `unprompted.x`. A source switched off still runs
— the monologue still thinks, the digest is still written — nobody sees it. A manual `!quip`
skips the gate and spends nothing.

**Check the gate before generating, not only before sending.** The proactive engine, the quip
and the digest all call `unprompted.gate` first, so a closed gate costs no model call; `speak`
checks again because other sources may have posted in between.

**Labels rotate, but only honestly.** Nine labels live under `unprompted.labels`. Each source
may wear only the ones in `KIND_LABELS`. The descriptive ones — Unspooling, Down the rabbit
hole, Long thought, Train of thought — are worn only when the post earns them (a revised
belief, something she read, length, a thought built on what someone said), 80% of the time
when it does. Otherwise a post rotates among its home label and the ambient ones, away from
the last label used in that channel. An observation is always an Observation. Tune the cues
against `utils/core/unprompted._leans`, and keep `test_descriptive_labels_are_only_worn_when_earned`
passing: "Unspooling" on a post that questions nothing stops meaning anything.

**Nobody reading a post has what is in front of her.** Her posts answered things nobody could see: "yeah, it's definitely
closer to 95%" (a quip seeded with a line of hers that had been an answer), "your phrasing lately has felt different" (a
private thought for Ekco, the name taken off by a guard; Starkind asked "who's?", 3 Dec), and 3 of 6 replayed follow-ups
never said what they were about. So: a quip's seed is a reflection or a line of hers that stands alone
(`standing_lines`, the last 45 days, nobody else's words), both framings say what the reader lacks (`_UNSEEN`), and an
opener written to one person says who (`addressed_to`, after the filters). An opener is asked whose point it was only in
the `conversation_followup` hint: asked of every source, she credited Starkind with her own beliefs. A thought of hers
with no person attached (a global anchor) is offered as hers; "something someone said" got one invented. What she has
read is the `knowledge` index only (`_something_read`): dream files and frontmatter had become "my niece was telling me".
A long post is one text, whole sentences; the feed splits it (Bluesky, 300 characters, at sentences).

**A post of her own has nobody to echo.** `message_processor.UNADDRESSED_PLATFORMS` (the quip, the overnight log):
the "message" there is her own thought or the facts she was given, so `strip_echoed_query`, `strip_restatements`,
`correct_addressee` and `correct_vocative_name` do not run. They were cutting the sentences that used the facts,
and addressing strangers as "kaia".

**A reply to an unprompted post is addressed to her.** `speak` marks the post `unprompted: True` in
channel memory, and the reply context names no recipient for it. It used to fall back to the last
person who spoke before the post, quoted it as "Kaia (replying to Ekco)", and she answered
GuardNGnowm as ekco.

**Automated broadcasts share recent-message deduplication.** Proactive openers,
observation digests and monologue broadcasts use
`CoreTaskManager._guard_opener_broadcast` around the actual Discord send. The check,
send and history write are serialized; a message enters `proactive_topics.json` only after
Discord accepts it. A post waiting in `unprompted._drain` keeps the same guard and is checked
when it reaches the front of the queue, not when it is first enqueued. The history is bounded to
50 entries, channel-aware and compared over one hour. Signatures use the first 16 lowercase
lexical words across sentence boundaries; punctuation is discarded, exact signatures match, and
longer signatures fuzzy-match at 0.88 or higher. Legacy entries without a channel ID are compared
conservatively across channels.

**Observation-digest quotations must be grounded.** Every straight/curly single/double-quoted
span must match text from one speaker turn. An unmatched opening delimiter is invalid even if
the remaining words appear in the source. `_recover_unverified_digest()` gets one quote-free
corrective generation and validates that replacement again; a digest still containing
unsupported or unterminated quotes is rejected before persistence or broadcast.

**An absence check-in is addressed to a person.** It goes out unlabelled and is never
cross-posted, and it names them: `harden` strips a leading name from any reply, which sent "been quiet without you
around." to the channel addressed to nobody, so `kaia_proactive.addressed_to` runs after the filters. Key that on `trigger_type == "absence"`, not on `target_user` being set —
`conversation_followup`, `personal_memory` and `anchor_callback` populate that field with the
person the thought is *about*. `last_seen` is when someone spoke *to her*; absence also reads `last_posted`
(`mark_posted`, any server post she can see): Tenno had posted six times in the three days before she told the
channel they hadn't been around (28 Nov).

**Posting to a public feed needs a literal `true`.** `cross_posts` compares with `is True`:
a MagicMock config answers every key with something truthy, and a test reached the real Bluesky
posting function that way. Observations and proactive openers often name or quote people from
the server, which is why the default cross-posts quips only.

**A broadcast gate has to be persisted or a restart resets it.** `BotState` names every saved
field in three places — the attribute, `load()` and `save()` — and the monologue's gate fields
were once in none of them, so she aired a thought two minutes after every restart against a
90-minute minimum. The shared gate's `unprompted_date` / `_count` / `_last_sent` are in all three.

**Name the limit in the skip line.** `gate` returns the reason — `daily limit 16/16`,
`12 min left of the 45 min gap`, `outside the posting hours` — and every caller logs it.
"Rate limited" alone reads like a fault when it is the cap working as written.

**The desire gate must not be able to silence her.** `observe_exchange` pins the intellectual
need at 0.0 on any active server, which caps pressure at 0.16 — so a threshold above that means
she never speaks first, and at 0.55 she did so once in 102 evaluations. Both the threshold and
the gate itself are configurable (`desires.initiate_threshold`, `desires.gate_enabled`).

### Who may do what

`Bot(allowed_mentions=...)` turns `@everyone` and role pings off for everything she sends, whatever a user got
the model to write or named a character; people she answers may still be pinged. `dispatch_command` refuses an
`owner_only` command for a non-owner before the handler runs, so a new owner command whose handler forgets its
own check is still closed (handlers keep theirs). The forum draft-review buttons answer to the owner only.

### Command replies

Every `!` command answers in the embed box `!help` uses — `utils/commands/embed_style.py`
(`box`, `add_field`, `notice`). Text quoted from a user, a document or a scrape goes through
`clean` (one line) or `clean_block` (keeps line breaks) first. A reply built as a code block
around such text is one fence away from breaking: `!explain 1` on a query that contained a
pasted ```` ```ansi ```` block closed the block early and rendered the rest as escape codes.
`test_command_handlers_reply_in_the_box_not_raw_code_blocks` keeps new ones out.

The rule is wider than `!` commands: **anything posted to Discord that carries a model's or a
user's text goes in an embed.** Message content stops at 2,000 characters; an embed description
takes 4,096. The forum review drafts sat in the message text inside a fence, and a quote reply
passed the limit: the send failed, nothing recorded the attempt, and the next scrape drafted the
same reply. A button that later edits such a message changes only the status line
(`kaia_forum.draft_review_embed`), and an edit that runs before bookkeeping must not be able to
throw past it — Reject's did, and the rejected reply came back.

**Every `!rpg` turn ends on a card with buttons** (`utils/ttrpg/turn_buttons.py`). A typed
command or a button press is one turn; what it sends through `msg.channel.send` or `send` is
recorded, and if its last card has no view, the turn's earlier buttons move down to it or the
buttons for where the player is (the fight, Hunt Again + Status in the wild, Status in town) are
added. A forest event's card used to arrive bare. A button that calls a handler directly goes
through `turn_buttons.run`; a card a view sends itself takes `turn_buttons.buttons_for`.
The combat buttons (Attack, Flee, the dungeon's Attack) are not deferred: inside `turn_buttons.answering` the first
card goes out as the press's response (`turn_buttons.reply`) and later ones as follow-ups, one round trip to Discord where
defer-then-follow-up was two; a press still unanswered after `ANSWER_WITHIN` (2 s) is deferred before Discord's 3 s limit.

`!help`, `!nightshift` and `!scanner` are button panels (`discord.ui.View`). `!help` is a landing page with a button per section that swaps the page in place; owner-only commands are only in its Admin section, and what a press shows is decided by the presser's ownership, not the invoker's. A button runs the same handler
the typed command does, with a message-shaped stand-in for the click (`nightshift._Click`), so a
feature has one code path whether it is clicked or typed.

---

## 9. Logging

- Production telemetry is `logs/kaiacord.log`. **Test runs go to `logs/kaiacord.test.log`** —
  `UnifiedLogger._resolve_log_file()` detects pytest. Do not remove this: mock artifacts in the
  shared log were previously indistinguishable from production incidents and cost real
  debugging time.
- **The split only covers pytest.** `_resolve_log_file()` detects the test runner, not you. A
  bare `venv/bin/python3 -c` that imports a guard and calls it writes straight into the
  production log — and a filter exercised over corpus text emits a hundred plausible WARNING
  lines with real user text in them, timestamped today. Export `KAIACORD_LOG_FILE` before any
  ad-hoc run that touches a logging code path. If you forget, segment by timestamp and delete
  your own burst; the file is a record someone reads back as evidence.
- **No test reaches live teardown.** An autouse fixture in `tools/tests/conftest.py` replaces
  `OllamaGPUManager.unload_all_models`, `force_clear_gpu` and `kill_orphaned_runners` with recorders, and
  a test that calls one fails the run like a live write. Two shutdown tests called the real
  `async_shutdown()` and were harmless only because it used to return early; when it stopped doing that,
  a `pytest` run unloaded the live model and killed the shell it ran in (6 Nov).
- **Everything a test writes must be redirected, and four things needed it.** `telemetry_paths`
  holds all four: `telemetry_path()` for `memory/*.jsonl`, `corpus_dir()` for
  `knowledge_base/`, the logger's own split, and `persist_dir()` for `memory/rag_storage`. The
  last was missing until Sept 19, so every `pytest` run opened the **live** RAG index and wrote
  `{}` over the running bot's `file_manifest.json` — 1,094 entries replaced with two bytes,
  eight times in one day. `reindex_rag.py` refuses to touch that directory while the bot is
  running; the suite had no such guard. If you add a component that persists anything, redirect
  it here first. The TTRPG world state was not: every run saved the test's `test_storm` /
  `atk_mod: -5` over `memory/ttrpg/world_state.json`, and every player fought at -5 until the
  next dawn tick; it goes through `telemetry_path()` now, and so does `bot_state.json`, whose module-level instance every test
  shared: until 2 Nov a `pytest` run wrote test state over her channel memory and relationships, harmless only because
  a running bot saves over it. `tools/tests/live_write_guard.py` now holds the whole suite to this: an audit hook sees
  every write under `memory/`, `knowledge_base/` and `logs/`, and a run with one outside a `.test` path fails and names
  the test.
- Elevate core cognitive actions (monologue, dream summaries, belief shifts, anchor formation),
  scraper operations, and mood changes to `log_info`/`log_warning` so they surface in the
  dashboard.
- When auditing the log, **separate production runs from test runs first**. Segment by the
  "Unified logging system initialized" boot marker and discard segments containing `MagicMock`,
  `test-model`, or `(case test)`.
- **Check that a boot marker is a boot.** `generate_user_profiles.py` called `replace_all_logging()`
  at import scope and the bot imports `generate_profile` from it nightly, so the marker fired
  mid-run: 6 of 23 in one log, five at the identical point in the profile refresh. The call now
  sits under the `__main__` guard and `test_no_tool_reconfigures_logging_at_import_scope` keeps
  it there, but logs written before that still carry the false markers. A real boot is followed
  by `Ensuring all models are flushed from VRAM`; a spurious one is wedged between two lines of
  whatever was running. Segmenting on the marker alone splits one 1,439-line segment into a
  77-line tail that reads as clean.
- **Never interpolate a document into a log message.** `UnifiedLogger.log()` compacts multi-line
  payloads, but the right fix is at the call site: use
  `log_sanitize.summarize_payload("label", text)`, which reports size instead of content. A
  150-character slice is not a workaround — it lands mid-document and carries its newlines, which
  is how the constitution came to appear in full 771 times in one log.
- Tracebacks are deliberately exempt from compaction; their line structure is the information.
  Pass them through as-is.
- Consecutive repeats of the same message *shape* are collapsed with a suppressed-count tally, so
  a varying number in the text no longer defeats deduplication.

### Telemetry that lies

**Do not trust a success line. Check what was actually transmitted.** This is the single most
productive check in this codebase. Every one of these was found in September 2026, and every one
had misled someone:

- `"Observation digest broadcast to chat"` fired after sending an unrelated one-liner the opener
  generator had produced *from* the digest. The digest itself had never once been spoken.
- `"Proactive trigger evaluation: no active triggers"` covered five distinct exits, four of which
  never consulted a trigger source. 101 of 102 evaluations said it.
- `"Batch persistence complete for: …"` named every index it *attempted*, including ones that had
  logged `"Failed to persist"` one line above.
- `RAGPersistenceMixin.persist()` cleared `persist_needed` even when every write threw, so the
  retry never happened and the index changes were lost silently.
- `_dispatch_proactive` returned `False` with no log at all when the channel id did not resolve.
  `"Proactive message sent"` appeared once in the entire log.
- `[ELLIPSIS_COLLAPSE]` could not match a lone `…`, so it fired on 0 responses ever.
- `"desire gate closed (pressure 0.04 < 0.12)"` printed the class default `INITIATE_THRESHOLD`,
  while the gate compared against `desires.initiate_threshold` from config. They agreed only
  because nobody had changed the setting. Anything reporting the gate reads
  `desire_engine.initiate_threshold()`.
- `[APOLOGY_GUARD] Trimmed offending clause, kept substance` logged eight times in one day while
  emitting `'starkind,  to point that out.'` and `'lune,  to call me out.'` The dangling-tail
  repair ran only when the excised clause had *nothing* in front of it, so every sentence with a
  name, an "and", or a preceding clause shipped the fragment — announced as substance kept.
  `SYCOPHANCY_GUARD`, `PROMPT_ECHO_GUARD` and `DIRECTIVE_LEAK_GUARD` each did the same thing in
  their own way ([§5](#5-kaia-cognitive-pipeline)).
- `[CONTEXT_CLAMP] Dropped N history turn(s)` was accurate about what it did and silent about
  whether it should have. Paired against the `prompt_eval_count` that followed each one, the
  estimate ran a median of 2,620 tokens high and cut history on 30 turns that would have fit —
  and after being recalibrated on real counts it still ran 1,159 high. It also logged at WARNING,
  which the dashboard promotes into a ten-line ALERTS pane, so 189 routine lines evicted every
  real alert. The guard is gone ([§5](#5-kaia-cognitive-pipeline)); the lesson is that a line
  reporting an action taken is not evidence the action was warranted.
- `reindex_rag.py --clear` under a live bot correctly refuses to `rmtree` a directory the bot
  holds open, and reported that through `log_error` — which in a standalone script reaches
  neither stdout nor `logs/kaiacord.log`. It printed nothing and exited **0**, so a no-op was
  indistinguishable from a rebuild.
- `"Saved 0 entries to ./memory/rag_storage/file_manifest.json"` in `kaiacord.test.log` was a
  faithful report of the test suite writing over the live index. Nothing was wrong with the log
  line; nobody was reading it.

Three patterns, not one:

1. **Success is logged where the attempt happens, not where the outcome lands.** Make an outcome
   line reachable only when that outcome occurred, and return what succeeded rather than what was
   tried.
2. **A guard reports what it intended rather than what it produced.** When a guard rewrites text,
   log the result. Four separate guards shipped grammar rubble while announcing "kept substance".
3. **A refusal that reports only to the log.** A CLI that declines the job has to say so where the
   person who typed it will see it, and exit non-zero.

### Check the payload, not the line

The blind spot behind every entry above, and it lasted months: a feature was judged by its log
line, and the log line was written by the same code that was wrong. **Every feature writes
something you can open** — a file, a database row, an audio clip, a Discord message, an embed, a
model draft. That artefact is the evidence; the line is the feature's opinion of itself. A review
or a fix is not finished until you have opened the artefact and checked it against what it
should hold.

September 2026's radio work alone produced six more, each logged as success:

| Line | What the artefact held |
|:--|:--|
| `[radio] kept 1 of 1 from E07` | seven minutes of static — nobody had listened to a clip |
| `[scanner] voice on 462.2750 MHz` | a Norwegian subtitle credit Whisper made up on a bare carrier |
| a number-station transcript | `3, 4, 4, 0, 0, 0, 0, 0…` — hallucinated digits, posted as copy |
| `written from 5 facts gathered in Python` | a write-up turning "recorded S11a" into "S11a will pass" |
| `merged 26` ledger rows | undone within minutes: the bot, still on the old code, re-created them |
| a reclassified catch | the row said *no clip*; the clip was still on disk |

The routine, for any feature you touch or review:

- **Find its artefacts** — every file, row, message or clip it writes — and open real ones from
  production, not a test fixture. For audio, measure or listen; for text, read it; for a
  database, reconcile the counts against the rows (hits against events, files against references).
- **Check both directions.** Everything referenced exists, and everything that exists is
  referenced: orphans are where a half-finished path leaves its evidence.
- **A data fix is not done until the next write cycle.** A running process on the old code writes
  the old shape straight back. Fix the code, restart, let it write, then look again.
- **A docstring is telemetry too.** "Combat reads them by key" was true, and the character sheet
  still showed the unenhanced figures. Follow every consumer of a value, and find readers by
  the module name as well as the function name: `import x as _y` hides from a grep for `x(`.
- **A model's output is a payload.** Anything a model writes from facts gets compared against
  the facts it was given, not trusted because the prompt said "use only these".

**Two sweeps worth repeating.** Enumerate every bracketed guard tag in `utils/` and count its
occurrences in the production log — a tag with zero hits is either well-calibrated or dead code,
and telling those apart means exercising the guard directly. And pair any claimed number against
an independent measurement: estimated tokens against `prompt_eval_count`, a log line against the
message actually sent, a guard's verdict against its own return value.


### KAIA // OPS

`tools/maintenance/kaia_admin.py` (`d` in `kaia-tools.sh`) serves a read-only dashboard on 127.0.0.1:47433 from
its own process — never the bot's: a full log parse takes half a second of GIL, and the voice thread needs a frame
every 20 ms. `utils/admin/logscan.py` parses the log into dated events (lines carry a time of day only; dates are
walked back from the file's mtime across midnights, and the live file is followed by byte offset);
`utils/admin/sources.py` reads `memory/`, `knowledge_base/`, Ollama, the journal and `/proc`, each reader cached on
its files' mtimes and returning the files it read. Rules: every card names its source in its footer and has a
TABLE of the rows behind it; nothing is drawn that was not read (desires have no history, so there is no desire
line); a guard count is *lines tagged*, not replies. SQLite is opened `mode=ro`. The only thing it runs is the
read-only checks in `server.CHECKS`, when clicked; `test_answering_requests_writes_nothing` holds it read-only. A new
reader goes in `sources.py` and `server.READERS`, with a test on a synthetic tree. Check a page change by driving
it headless (Playwright) against the real data.
---

## 10. Knowledge Base

- Ingest with `tools/maintenance/ebook_to_kb_md.py` (EPUB/PDF/TXT/HTML), reachable from
  `kaia-tools.sh` → Documents & Ingestion. Never drop raw `pandoc` output into the tree — it
  carries fenced divs, empty anchors, style spans, and Calibre frontmatter that degrade
  retrieval.
- **Layout is documented in `knowledge_base/README.md`** — read it before adding a folder. The
  top level was flattened from sixteen folders to twelve in September 2026 (`corrupt_files` +
  `quarantine` → `_quarantine`, `snapshots` + `system_logs` → `runtime`, `blogs` and
  `deep_dive_reports` → `documents`, `documents/tech_updates` → `news/tech_updates`); `kaia_notes/`
  (her own notes, deliberately not an ingress destination) later made thirteen. A new folder
  has to be named in `process_ingress.ALLOWED_FOLDERS` and
  `enrich_metadata.knowledge_dirs` or it half-works silently — a sidecar naming a folder absent
  from the allow-list is discarded and the file is filed as a document instead. That is not
  hypothetical: `_classify_folder` returned `"Books"` against an allow-list holding `"books"`, so
  every long PDF `!download` fetched lost its folder hint.
- **A leading underscore means not indexed** (`_ingress`, `_quarantine`), and so does a leading
  dot. The dot rule replaced a named exclusion for `.test` alone, which had left
  `.compacted_backup` (474 files, the raw forum histories compaction had just replaced) and
  `.dream_archive` being walked into the index — handing her the summary *and* everything it
  summarised.
- **An exclusion has two ends, and both must use `RAGIndexerMixin._is_excluded_path`.** The scan
  decides what gets *added*; `_prune_deleted_files` decides what gets *removed*, and it only ever
  removed entries whose file had vanished from disk. So adding the dot rule to the scan alone left
  475 `.compacted_backup` entries in `file_manifest.json` — blocked from being re-added, never
  removed, still retrievable. A new exclusion takes effect on the next sweep only because both
  ends now call the same predicate. Note the prune runs **in the live bot**, so a rule added here
  reaches the index at her next restart, not on a `--trigger`.
- Naming: `books/` uses `Book - <Title> by <Author>.md`; `documents/` uses `<Topic> - <Title>.md`.
- Frontmatter schema: `title`, `category`, `document_type`, `summary`, `keywords`. A hand-written
  summary substantially outperforms the auto-extracted fallback.
- `tools/maintenance/repair_kb_book_structure.py` repairs already-converted files (dry run by
  default).
- **Do not fabricate chapter headings.** Several books have no chapter markers in their text; a
  heading at a guessed position attaches a chapter name to the wrong passage and retrieves worse
  than no heading at all.
- **Every caller must check the boolean result of `refresh_knowledge_base()`.** It returns
  `True` only when the sweep, index snapshots, and manifest have persisted; `False` means the
  caller must not announce success and should leave or queue a maintenance retry. CLI tools fail
  nonzero, while bot commands and background tasks report that the refresh remains queued.
- **Request a RAG refresh with `rag_utils.request_reindex()`**, never by touching a path. The
  bot watches `knowledge_base/.trigger_reindex` (`reindex_trigger_path()`). The maintenance
  loop atomically claims that file as `.processing`, consumes it only after a completed sweep,
  restores it after failure/deferral, and leaves a newly-created trigger alone. A crashed process
  leaves a recoverable claim for the next maintenance tick; a trigger in the wrong path is still
  silently never seen.
- `knowledge_base/_ingress/` is a **staging area**, excluded from RAG indexing. `!download` and
  `!youtube` write there with a `.meta.json` sidecar; `tools/maintenance/process_ingress.py` (hourly, and from
  `kaia-tools.sh` → Documents & Ingestion) normalises, adds frontmatter and provenance, and files
  each document into an allow-listed folder. Do not index `_ingress` — that exclusion is what
  makes it safe for `!download` and `!youtube` to be open to every user.
- A sidecar carrying `"preformatted": true` is filed **without normalisation**. `!youtube` emits
  finished Markdown with timestamp anchors; running the reflow over it would destroy them.
- **`!youtube` corrects misheard names before staging** (`tools/maintenance/transcript_names.py`,
  also a dry-run CLI for transcripts already filed). Auto-captions give "house ATT treaties" for
  House Atreides, and names are what retrieval keys on. The model only supplies a glossary;
  Python applies a pair only if the misheard form is in the excerpt, is a phrase or a non-word,
  and the correction is capitalised and *sounds like* it. Without the sound test gemma3 answered
  confidently and wrongly — "simx" (cymek) became "thinking machines" sixteen times. What was
  changed is recorded in the sidecar's `name_corrections` and `memory/transcript_name_corrections.jsonl`.
  **The video's description is the reference** (`fetch_description`): the model is shown it, and
  a correction to a name it spells is trusted. Sounding alike was not enough — over 433 recorded
  pairs (Sept–Nov) the model swapped real names for others ("richard nixon" → "Jack Nicholson",
  "south africa" → "South America", "kosen" → "Jason" for the host Costin). So a pair is refused
  when what was heard is already real words *or names the corpus spells* (`corpus_names`: the
  English list has no proper nouns), when it adds, deletes or truncates words, and, unless the
  description spells the correction, when it opens on a different sound. People on the
  description's labelled cast/host/guest lines are also matched to the captions without the model
  (`reference_corrections`). Precision over recall: "hurricane helen" stays as captioned.
- **Write frontmatter through `utils.core.frontmatter.dump_frontmatter`, never by string
  formatting.** Every corpus
  writer that built a block with an f-string has produced invalid YAML:
  `f"keywords: [{', '.join(keywords)}]"` turns a block-style list into a flow sequence full
  of `- ` entries that no parser will take, and an interpolated summary breaks on the first
  quote or colon it contains. That one line left **1,074 of 6,741 files — 16% of the
  corpus — unparseable**, and nothing noticed for months because the indexer reads
  frontmatter with line regexes rather than a parser. Retrieval kept working; enrichment
  skipped every one of them for good. `tools/maintenance/repair_frontmatter.py` fixes the
  two known shapes and declines anything less regular.
  `test_no_corpus_writer_builds_frontmatter_with_an_f_string` keeps new ones out; it flags an
  f-string that opens with a frontmatter key and interpolates on that line, unless every value
  goes through an escaper. The values here are scraped thread titles, Discord display names
  and book titles — a quote, a colon or a comma in any of them is routine.
- **Broken frontmatter is not absent frontmatter.** `parse_frontmatter` returned the whole
  file as the body on a YAML error, so the caller prepended a *second* block on top of the
  first — 60 files in one pass. A parse failure has to be its own outcome, named in the
  output, not folded into "this file has no metadata yet".
- **`tools/maintenance/audit_knowledge_base.py` checks every fault class that has actually
  occurred** — duplicates, thin pages, disambiguation stubs, baked-in U+FFFD, missing or empty
  frontmatter, a frontmatter fence fused to the body, and anything in `kaia_dreams/` that is not
  a reflection. Read-only, names the tool that fixes each finding, and `--check` exits non-zero.
  Run it after anything that writes across the corpus; that is cheaper than the sweep it replaces.
  Note the two scopes: `NOT_CORPUS` skips `forum_posts` because the *quality* checks do not
  apply to scraped threads, but forum drafting reads those threads directly (they are *not* in
  the RAG index), so `MECHANICAL_ONLY` runs the integrity checks over it. Excluding it outright
  hid 4,516 files from every check — 17 files carrying baked-in U+FFFD among them.
- **A cap must be applied to the eligible set, not to the listing.** `enrich_metadata` capped the
  whole corpus listing in directory order — books first, all already enriched — so a nightly
  `--limit 40` spent its entire budget skipping them and never reached the 369 news files with no
  frontmatter at all. It logged a completed pass every night and moved nothing.
- Maintenance tools that write across the corpus must default to a dry run and require `--apply`.
  `enrich_kb_metadata.py` had no argument parsing at all, so probing it with `--help` rewrote
  frontmatter on 124 files.

### The index

`memory/rag_storage/` holds one llama_index store per index type (`knowledge`, `logs`,
`dreams`, `user_profiles`) plus `file_manifest.json`. Rules that were each broken in a way
retrieval never reported:

- **Delete through `RAGIndexerMixin._delete_nodes`.** `VectorStoreIndex.delete_nodes` defaults
  to `delete_from_docstore=False`: the vector goes, the node stays in the docstore that BM25 is
  built from and the manifest is rebuilt from at boot. By September 2026, 70% of the knowledge
  docstore was old versions and removed files, and 3,852 nodes were superseded persona text.
  `_reconcile_indices()` runs on every refresh and removes any node with no embedding, no
  source file, a deleted or excluded file, or persona text; a second pass should find nothing.
- **The file manifest only advances after every affected index snapshot persists.** It is
  global across index types. Saving new file mtimes/nodes after one snapshot failed made the
  file appear current on restart even though its new vectors were absent from the on-disk index;
  the next scan then skipped it forever. A partial snapshot write must leave the old manifest
  intact so the failed index can be rebuilt.
- **Document replacement is staged:** parse and insert all new nodes before deleting last-good
  nodes. If deletion partially fails, keep the replacement, record remaining old IDs as
  `stale_nodes`, and retry them on later sweeps. The marker is stored in both the manifest and
  node metadata, so it survives a crash between index-snapshot and manifest commits as well as
  restart and deleted-file pruning. Partial new inserts that cannot be rolled back are marked
  stale and force a full source rebuild. The retrieval scorer, whole-document fallback, recent
  highlights and event scan must exclude stale nodes; internal marker keys are excluded from
  prompt/embedding metadata. Never roll back new content after old-node deletion has begun.
- **Ingestion history is ancillary.** A failure in `bot_state.add_ingestion()` must not turn a
  successful index update into a failed file result; otherwise refresh can save the global
  manifest without saving the changed index snapshot.
- **Any index change drops that index's BM25 retriever from `bm25_cache`.** BM25 lives in
  memory only, rebuilt from the docstore on the next query; a stale entry would keep serving
  removed nodes. (It was a pickle whose freshness check was file mtimes, which a deletion never
  changes — and which, it turned out, had never once been written.)
- **Directory and file exclusions are separate predicates.** `_is_excluded_dir` for walking,
  `_is_excluded_path` for files. Asking the file rule about a forum user's folder excluded the
  whole folder, so their `user_profile.md` was indexed once and never refreshed.
- **Log tails are byte offsets**, with a hash of the indexed prefix. Character offsets against a
  byte size re-indexed turns on any file with a curly quote, and a log rewritten in place
  (a corrected turn, enrichment adding frontmatter) is now re-indexed whole.
- **Only `title` and `user_name` are embedded** (`EMBED_METADATA_KEYS`). Every other metadata
  key — absolute path, offsets, epoch timestamps, scores — was prepended to the text of every
  vector.
- **Not indexed:** the persona (injected whole), `news_summary_*` (a dateless condensed copy of
  the day's brief, kept for `!news`), forum threads and post histories, and anything without a
  source file. `RelevanceFeedback` used to insert synthetic Q/A copies of her own answers; it
  no longer writes.
- **News and dreams are dated by their filename.** `timestamp` was the file mtime, and
  enrichment rewrites old briefs, so recency could not tell February from yesterday.
- **The top-k is not filled with padding** (`kaia_rag_query.without_padding`). Every chunk scores 0.8 or better on cosine
  alone, and fusion ranks rather than scores, so the best keyword hit came first however little it matched: "how many e's
  are in strawberry" brought supermarket hacks, "yes." the Hitchhiker's Guide. On an ordinary turn a document only one of the
  two searches found is dropped; a question keeps the nearest two by meaning and a keyword hit on its topic
  (`SimpleBM25Retriever.on_topic`). A person's own name in their message is not searched for in the knowledge index: the same
  three files came back on 90 of 260 real turns. Measure a change on real turns (what was served, old against new, read) and
  on known-answer questions (`compare_book_chunking.QUESTIONS`) both: 3 Dec, 7.9 chunks a turn to 5.7, 80 of 100 right to 84.
- **People are found by the name they go by** (`names_people_go_by`): the folder keeps the name someone first had, so
  "who is guardngnowm?" and "tell me about tenno" reached nothing of theirs.
- **Retrieval, not just indexing, decides what she can know.** Chat always passed
  `include_news=False`, and the scorer drops every news node then — the corpus written
  every day was never retrieved. News is included when the turn asks about it; a turn
  asking for what is *current* is also offered the newest briefs on its topic
  (`_latest_news_candidates`; with no topic, "anything interesting in the news today?", at the pool's best
  score, since a timeless transcript outranked the day's brief), and one that names its period ("in June") is not decayed by age.
  And four words or fewer meant casual, which searches only profiles and logs, so "who wrote
  Neuromancer?" never reached the book — `_is_short_question` keeps real short questions out of
  that bucket. Check a change here by asking the index real questions, not by reading scores.
  Ask them the way chat does — as a user, with `strict_identity` — because that is where
  scoping bites: "who is starkind" is identity-scoped, and scoped to the asker alone it reached
  nothing Starkind had said. Logs and profiles are scoped to the asker *and anyone the question
  names*, matched against the `user_logs/` folder names. A question about the asker's own life ("what's my dog called?",
  `asks_about_self`) reads their own logs and nobody else's, however old: it had answered from everyone's. Whole-document summaries and manifest-title fast
  paths apply that same scope before returning; they must reject another person's `user_logs/`
  path unless that person's ID was named in the request. Every error question is a diagnostic,
  and diagnostics searched chat logs only, so no troubleshooting guide was ever retrieved.
- **A summarise request reads the file it names, or says it can't.** `_get_summarization_nodes` matches
  the name against the manifest; a file named outright that the index has not reached yet is read from
  disk, and a named file that does not exist becomes a `missing_document` node ("DOCUMENT NOT FOUND"),
  never the nearest title by word overlap — "Linux Update October 2026.md", four minutes old, was
  summarised from "Linux Threat Hunting" under its name. Reference words are stripped on word boundaries
  ("doc" was cut out of "Doctorow").
- **A node's type is only as good as the test that assigned it, and path tests go most-specific
  first.** A profile lives at `user_logs/<user>/user_profile.md`, so the `user_logs` test typed
  all 241 profile nodes as logs; a dream about a brief is named `…_news_brief_…`, so 116 dream
  nodes were news. Old nodes keep their old type until their file changes, so readers use
  `rag_utils.is_profile_node` / `is_news_node`, which go by the path. `"news" in path` is not a
  news test: it dropped every dream about a brief and every document with *news* in its title.
- **`reindex_rag.py --clear` removes only the index artefacts.** `dream_history.json` and
  `kaia_continuity.md` live in the same directory and are not rebuilt from anything.

### Dreams

**What a dream writes about people and beliefs is read back into replies, so it is held to her voice.** The extraction
copies her own sentences out of the reflection rather than paraphrasing them: the reflections are in her voice and the
paraphrase was in the analyst register (10 Nov, about 21 analyst words per 1,000 against 8). Relationship impressions are
written with her persona as the system prompt and asked what the two of them do, never what she values in them; that
wording made every impression a grade of the person, injected on every turn with them. A
belief must be a position the reflection takes, not a source's ("the author believes…" is refused,
`REPORTED_VIEW`); one reflection sets at most `NEW_BELIEF_CONFIDENCE`, and the same view reached again firms
it up — the model had answered 0.9 for 94 of 100. A relationship insight is what passed between them, never a
diagnosis (`DIAGNOSIS`: "likely driven by a desire for control", "on the edge of a meltdown"). A global anchor
(no resolvable person) about an unnamed "he"/"she" is not kept: it is recalled in anyone's conversation.
An anchor whose text names one person she knows is theirs, whatever the model put in its user field,
and retrieval never recalls a global anchor naming someone else to the person she is talking to; an
anchor written as a report of a source ("The author is struck by…") is not kept.
A belief is never about somebody she knows (`beliefs_store.about_a_person`): "The individual (Ekco) was attempting to exert
control" was recalled in front of everyone and posted as a musing.
A full belief store keeps what she just thought (`beliefs_store.evict_weakest`): a new belief starts at
`NEW_BELIEF_CONFIDENCE` and every older one scores higher, so the weakest was always the one just written. From 23 Oct
each new belief evicted itself and "New Belief Formed" was logged anyway. For `PROTECT_NEW_S` a belief is not up for
eviction; after that one she reached only once fades unless she recalls it or reaches it again. At most `PROBATION_SLOTS` (20)
are inside that week: with every new belief protected and nine formed a night, the only ones left to evict were her
oldest and most recalled (64 of 100 lost, 2–9 Nov), so past the slots a new belief displaces the weakest new one.

`knowledge_base/kaia_dreams/` is its own RAG index, and `context_optimizer` labels what is
retrieved from it **INTERNAL REFLECTION (DREAM)** — as something Kaia thought — except an
`## Original Fragment`, which is what she read and goes in as recorded knowledge. That is decided
per chunk: chunking splits a dream file, and until 28 Sept only a chunk holding *both* halves was
recognised, so 78% of dream chunks, her reflections included, went in as reference material. Two
consequences follow, and both had already gone wrong by September 2026:

- **Only reflections belong in it.** 868 of 2,399 files were cleaned chat transcripts and scraped
  prose written there by an older pipeline, one of them an American Express advertisement,
  retrievable as a thing Kaia dreamt about credit cards. `tools/maintenance/triage_dreams.py`
  sorts the folder (deterministic, no model) and quarantines the rest.
- **`kaia_dreams` is itself a valid dream source** (`dream_source_type = 'prior_dream'`), so
  anything wrong in there teaches the next night. 250 reflections are reflections on earlier
  dreams; that is how transcript-shaped files came to produce `User:`-prefixed fragments inside a
  reflection about a novel whose own file has no such prefixes.

One file per night is right for *writing* a dream and wrong for retrieving one — forty-two
separate reflections on *Do Androids Dream* retrieve as three fragments chosen by similarity.
`tools/maintenance/consolidate_dreams.py` groups them (by book, by person, by topic, all in
Python) and writes one document per subject. It **extends** an existing document rather than
replacing it; without that, a weekly run would overwrite a 229-reflection synthesis with one built
from the week's seven. Both tools run weekly from `_make_dream_curation_task`
(`dream_mode.auto_curate`).

The synthesis is the fragile half, and it fails in three distinct ways. `reads_as_essay()`
rejects all three and retries; **it runs on every pass, not only on merges** — a group of twenty
reflections or fewer is a single pass and reached no merge, which is how one document went out
unchecked.

| Shape | What it looks like |
|:--|:--|
| essay | `**1. Key Themes & Recurring Ideas:**` and bullets analysing "the narrator" |
| review | *"That's excellent! It flows beautifully… I'd love for you to focus on lost authenticity in the next iteration."* |
| meta | talking about "these passages" and "the prompt to merge" instead of performing it |

The review shape is the one to watch for: it is fluent, first-person and has no bullets, so it
passes every structural test. `knowledge_base/books/Book - Neuromancer by William Gibson.md` was forty-three nights of reflection replaced
by a critique of a draft. **"the user" is deliberately not treated as third person** — she uses it
constantly and correctly about the people in her logs, and an earlier rule rejected the very
reflection it existed to protect.

Two accounting rules that are easy to get wrong:

- Consolidation **extends** an existing document rather than replacing it, but only carries the
  prior count forward when the run archives what it consumed. Re-running a group without
  `--archive` counted the same sources twice and recorded 84 reflections against a group of 42.
- Titles are canonicalised against the real filenames in `knowledge_base/books/`. The engine
  truncates a source stem to 30 characters and a dream-about-a-dream spends 22 of those on the
  parent's timestamp, so one book arrived under three keys and 250 files under the key
  `dream 20`.

---

## 11. Working Practice

**Measure before optimising.** Numbers from this codebase that changed decisions:

- `harden()` costs ~1 ms against ~14,900 ms of inference — filter micro-optimisation is noise.
- RAG retrieval is ~0.65 s (p50); inference is ~91% of turn latency.
- Prompt size costs ~0.65 s per 1,000 tokens.
- Response length p99 is 265 tokens, max 852 — reserving 2,048 wasted ~1,200 tokens of RAG
  budget every turn.

**Verify claims against the code.** Several long-standing statements in the old agent docs were
simply false (see [§2](#2-running-and-validating-code)). If a doc and the code disagree, the code
wins, and the doc should be fixed. The §6 call-path table was wrong in four rows at once, so
check it rather than trusting it.

**Segment the log before counting anything.** A decision brief once reported the hallucination
detector had "fired 42 times in the current production log". All 368 entries were unit-test
fixtures; it has never fired on real input. `grep -c` over `logs/kaiacord.log` without splitting
production from test runs (see [§9](#9-logging)) has now produced a wrong conclusion twice.

**Exercise the code, do not just parse it.** `ast.parse` passes happily on a `NameError` waiting
to happen — a config read added to `kaia_proactive` referenced a `config` that module never
imported, and only calling the function found it. Three separate defects this September were
caught by running the changed path and none by reading it. The global-name case is now caught
statically (`test_no_undefined_globals`, CI baseline): `run_caravan_arrival` called
`update_world_state` unimported from 4 to 9 Nov, so no caravan was ever reachable.

**A test that runs a tool is a tool run.** `test_tools_runnable` checked that every script in
`tools/` can start, by invoking `python <tool> --help`. Sixteen of them had no argparse, so the
argument was ignored and the script simply **ran** — `sanitize_logs`, `kb_cleanse_user_logs`,
`repair_kb` and `precision_repair_kb` (since removed, `447bec3`) all rewrote `knowledge_base/user_logs/` in place. The suite
stripped the identity frontmatter off eight forum profiles, twice, while claiming to be a
read-only check, and the repair had to be run again afterwards. Exercise a script's *import block*
with `importlib.util.spec_from_file_location` + `exec_module` under any name but `__main__`;
anything guarded by `if __name__ == "__main__":` then stays unexecuted.

**A test that reads the clock must pin it.** Two unprompted-gate tests recorded at `time.time()`
and checked 70 minutes later; from about 22:50 that is tomorrow, the daily count resets, and the
suite failed every late evening for a reason that had nothing to do with the code. Anchor to a
fixed time of day (midday), or pass `now` in.

**A test must not stub the thing it guards.** The unequip lock test replaced the handler with a
stub to observe the lock, so a deadlock inside the real handler — the one failure a lock test
exists for — could never show. Run the real path, with a timeout if a hang is the risk.

**An enforcement test is only as wide as what it scans.** `test_no_corpus_write_bypasses_the_atomic_helper`
judged a `write_text` on the four lines above it and did not know `USER_LOGS_DIR`;
`test_every_writer_of_user_profile_consults_the_identity_registry` read `tools/` and never
`utils/`. Both passed while the forum client broke both rules four times. When a rule's test
passes, check that it would have seen the code you are looking at — make it fail on a copy first.

**`pkill -f <pattern>` matches your own shell.** The command line that runs it contains the
pattern, so it kills the tool call it was issued from (exit 144, the rest of the command lost).
Find the PID first (`ps -eo pid,args | awk '/[s]urvey/ {print $1}'` — the bracket keeps awk from
matching itself) and kill that.

**A regex across many files is a change you have not read.** Converting 35 `write_text` calls in
21 modules to the atomic helper looked mechanical. The pattern matched the receiver greedily, so
it swallowed each line's leading indentation, and it turned
`other.with_suffix(other.suffix + ".error")` into `other.suffix +write_atomic(".error")`. Twenty
files stopped parsing. `ast.parse` over the tree caught it, `git checkout` undid it — and took an
uncommitted feature with it, which is the second lesson. If you must sweep:

- anchor the pattern at line start and keep the indentation in its own group
- restrict the receiver to what you expect (a dotted name), not `.+?`
- parse every touched file before moving on, and import the ones that are modules
- commit the unrelated work first

**A comment states the rule; the report states the incident.** Comments in this codebase had
become an incident log — dated anecdotes, transcript excerpts, the tuning history of individual
thresholds, internal phase and ticket numbers. That material goes stale where nobody updates it
and makes the code harder to read. Say what the guard or option *is* and which constraint gives
it its shape; the story of what went wrong belongs in `docs/reports/`, where
`reference/comment-provenance.md` holds what was removed. The same applies to config comments
and to this file: neither should assert what an option is currently set to, because the file
itself is right there.

**Preserve content when cleaning.** Any transform that removes text should be checked for
retention. A page-number stripper compiled with `re.IGNORECASE` silently deleted prose lines;
word-count comparison caught it.

**The reports are part of "done".** A change is not finished when it is committed; it is
finished when `docs/reports/` says so. In the same session as the commit, before telling the
user it's done:

- **`master_report.md` Part 2:** move the item's row from the open table to *Closed* with the date
  and commit hash, and delete its detail section. A roadmap item that shipped and still reads as
  open is the most expensive line in this repo — the next session re-verifies it from scratch.
- **`master_report.md` Part 1:** in the subsystem's section, rewrite *Works* and *Known issues* to
  match. Search the whole file for the item's ID and for the problem's wording; the same issue is
  often listed in two places.
- **`audit_report.md`:** mark reviewed files ✓ with the commit; update *Next session* so it lists
  only what is still actually waiting.
- **`history.md`:** a phase at the bottom saying what changed, with hashes.

The converse is the reading rule: **trust the reports for anything dated and hashed.** An item
closed with a commit hash does not need re-checking. An item listed as open that you find already
built is a report bug — fix the report in the same breath, name it in `history.md`, and don't
spend a session proving it again. On 26 Sept a "known issue" (`!download` unsearchable for an
hour, BM25 in a pickle) had been fixed two days earlier and re-investigated anyway, because
Part 1 was never updated when the roadmap closed it.

**The repository review ledger** (`docs/audits/repository-review-ledger.csv`, for the #366 file-by-file
audit) holds one row per tracked file with its git blob. Run `tools/maintenance/check_review_manifest.py`
after a commit that adds, removes or changes tracked files: a changed blob goes back to `not_reviewed`
unless that blob was itself reviewed, and a file is never marked reviewed for having been opened, listed
or passed in CI. A passing check proves inventory, not correctness.

**Scope containment.** If asked to update a specific file (e.g. a report), do not modify other
files. Document proposed fixes in the report; apply them only when asked.

**Don't stack prompt instructions.** Adding another negative constraint on top of a contradictory
one causes instruction leakage into output. Fix the prompt architecture instead.

**Take correction seriously.** If the user says a fix did not work, re-verify the active call
path before assuming the bot needs restarting.

---

## 12. Do Not Touch

| Path | Why |
|:--|:--|
| `.env` | Tokens and API keys |
| `memory/` | Live runtime state; never commit |
| `Kaiacord.py` | Orchestrator; read fully before any change |
| `knowledge_base/kaia_persona.md` | Changes alter Kaia's entire behavioural baseline |
| `config/` | Downstream effects across all subsystems |
| `knowledge_base/user_logs/` | Real user messages. Kaia's turns may be corrected; **user turns never** |

This table is enforced, not just stated. `.claude/settings.json` is committed and carries the same list: `.env` and any `secrets/` are `deny`, and `Kaiacord.py`, `config/**`, `memory/**`, `kaia_persona.md` and `user_logs/**` are `ask`. A permission prompt on one of those is the rule working. Local-only overrides go in `.claude/settings.local.json`, which is git-ignored.

**`user_profile.md` has more than one writer.** `compact_forum_profiles.py` and
`generate_user_profiles.py` both rebuild it from a fixed key list, and neither consulted
`kaia_identities.registry`. Making one of them identity-aware on Sept 18 was undone at 03:41 the
next morning by the other, which replaced Kaia's own self-reference document with a third-person
personality profile assembled from her own posts. Anything that writes this file has to ask the
registry who the account belongs to first; `test_every_writer_of_user_profile_consults_the_identity_registry`
enforces it.

It has now been stripped three times — twice by a second writer, once by the *test suite* running
tools that have no argparse. `compact_forum_profiles.py --repair-identity --apply` restores it
from the registry in seconds and touches nothing else, so run that whenever
`test_identity_and_profiles` fails rather than hunting for the cause first.

---

## 13. Commits

- Format: `[area] Brief description` — e.g. `[ttrpg] Add missing owlbear stat block`
- Areas: `ttrpg`, `fishing`, `combat`, `housing`, `alchemy`, `core`, `docs`, `config`, `kaia`,
  `art`, `music`, `infra`, `social`
- One logical change per commit; don't mix balance changes with bug fixes.
- **Default: commit on `main` and push straight to `origin main`.** This remains the normal
  workflow while the `main-protection` ruleset is disabled. An explicit owner request to prepare
  PRs overrides that default: create a feature branch and pull request, run the required checks,
  and verify that every required workflow passed on the exact PR head SHA before merging. If a
  fix changes the head, re-check the new SHA; never merge while a required check is pending or failing.
- Add files by name. `git commit -a` swept Ekco's uncommitted `config/kaia.yaml` into a pushed
  commit (21 Nov); `config/` and `memory/` are never committed by an agent.

---

## 14. Why One File

`AGENTS.md`, `GEMINI.md`, and `CLAUDE.md` were maintained as parallel documents. They drifted, and
by September 2026 they disagreed with each other and with the code:

- Both claimed importing from `utils/` "hangs indefinitely". It does not — verified on the venv
  and system interpreters. The claim steered agents away from the strongest verification method
  they had.
- Both specified Python 3.14+; the project venv runs 3.12.
- `AGENTS.md` gave two different monster counts in the same file (366 and 369; the real number
  was 369) and two different safety-pipeline layer counts.

They were collapsed into pointers, and then into this single file. Duplicated instructions rot
independently. **Do not create `AGENTS.md`, `GEMINI.md`, or a `.agents/` rules tree again** — put
it here.

---

## 15. Reference

| Topic | File |
|:--|:--|
| Architecture | `docs/03-architecture/overview.md` |
| RAG system | `docs/03-architecture/rag-system.md` |
| GPU management | `docs/03-architecture/gpu-management.md` |
| Testing | `docs/04-development/testing.md`, `tools/tests/README.md` |
| TTRPG spec | `docs/ttrpg/aethelgard_system.md` — **read before touching combat**; after editing it or the lore bible, `tools/maintenance/sync_ttrpg_docs.py --apply` (she answers from copies git ignores) |
| TTRPG balance | `docs/ttrpg/aethelgard_system.md` (Balance targets) · open work: `docs/ROADMAP.md` |
| Records & DJ booth | `docs/03-architecture/records-and-booth.md`, and `records-what-was-tried.md` beside it — **read both before touching the mixer or booth** |
| Radio, scanner, KAIA//RX | `docs/03-architecture/radio.md` — **read before touching `utils/radio/`** |
| Corpus layout | `knowledge_base/README.md` — **read before adding a folder** ([§10](#10-knowledge-base)) |
| Shell tooling | `scripts/README.md` — what `kaia-tools.sh` exposes |
| Contributing | `CONTRIBUTING.md` — PR and issue workflow for outside contributors |

> `docs/reports/` is **git-ignored** — it contains transcript excerpts and runtime telemetry. It
> exists in a working checkout but not on GitHub, so do not link it from tracked documentation.
> It holds three reports. `master_report.md` is the source of truth: Part 1 is where each
> subsystem stands, Part 2 is the roadmap, the only list of unbuilt work (anything you find and do
> not fix goes there, with an ID). `audit_report.md` is verification: the file-by-file review
> checklist and what to do next session. `history.md` is the chronological log. Updating all
> three is part of finishing any change — see *The reports are part of "done"* in §11.

---

## 16. Fine-Tuning

`finetune/` trains a persona LoRA for `gemma3:12b` on her own logs and exports a GGUF for Ollama.
Nothing in `utils/` imports it; the bot serves its merged model when `models.chat` names `kaia-lora`, and
`gemma3:12b` is the way back. `01_convert_logs.py` builds the dataset from
`knowledge_base/user_logs/` (dry run by default, `--apply` to write); `scripts/run_finetune.sh`
then trains, and refuses to start unless `01f_check_dataset.py` passes.

**The dataset is the fine-tune.** Kaia's logged turns are the base model's own output under the
persona prompt, tics included, so training on them unselected teaches the base model's register
back to itself. Every target goes through `finetune/kaia_quality.py`: the live filters, then a
gate on each register the persona bans (grading the user, the analyst's vocabulary, operational
talk, echoing the message, replies to a link or picture the log does not hold). The gate is shared
by the builder, the check and `05c`, so add a rule there, once. `01g_review.py` records a
person's keep/drop/rewrite per target and every rebuild honours it. Never edit
`dataset/*.jsonl` by hand: a rebuild would undo it and the check would fail on it.

Two rules added 31 Oct, each measured before it went in — keep both:

- **`fragment_litany`** (`kaia_quality.litany`): a target with three or more stock fragments
  anywhere in it is dropped. A fragment is the runtime's own `_frag_key` definition (verbless
  `a/an/the …` from her stock adjectives and abstract nouns), so it is a vocabulary rule like the
  rest, and plain terse speech ("cheap tip, bad angle, long night.") is kept. The runtime
  collapse only catches three *in a row*; a "yes." between them broke the run, and 31% of the
  late-October targets the gate kept were this register. Do not lower the threshold to 2 without
  re-reading what it drops — at 2 it took 22% of all targets, most of them ordinary replies.
- **`MAX_PERSON_SHARE`** (`01_convert_logs.py`, 0.35): no one person is more than that share of
  the *train* targets. Starkind was 49%. Whole windows are dropped in a stable hash order, windows
  holding a reviewed target last, so a rebuild drops the same ones. `targets_by_person` in
  `build_report.json` counts train targets only, after the cap.

Added 3 Dec, after reading the targets the gate kept:

- **An example holds the message she answered and nothing else.** A watched channel logs everything a person says; lines
  more than `MERGE_GAP_S` (120 s) before the reply are not part of it (519 of 7,929 pairs held older talk). A turn that cites
  a picture, file or page (`[shared …]`), or only points ("Kaia,", "thoughts kaia?"), is unseen context, not a prompt.
- **A target names nobody and has no em dash.** The example's turns carry no names, and 237 of 1,432 targets addressed
  someone by one; `speaker_names` and `without_names` take them out with the runtime's own vocative rule.
- **Registers that belong to the dataset only** live in `kaia_quality.DATASET_REJECT` and `abstract()`: they decide what is
  worth learning from, and must not move to `persona_register.py`, which the agent boards use at runtime.

**Three adapters, judged on her real turns** (3–4 Dec). `replay_turns.py --probes --seeds 7,8 --per-kind 10` replays 63
real turns twice through her full prompt and retrieval; the stock model was replayed on the same turns:

| Adapter | Targets | r / alpha / lr | Probes | Interventions | Banned registers | Em dash | p90 words |
|:--|:--|:--|:--|:--|:--|:--|:--|
| stock gemma3:12b | | | 32/42 | 22 | 42 | 32 | 121 |
| v1 (stock 33/42 on its turns) | 847, the gate's | 32 / 64 / 2e-4, eval-best | 27/42 | 14 | 27 | 10 | 115 |
| v2 | 182, a reading's | 16 / 16 / 1e-4, eval-best | 34/42 | 17 | 35 | 21 | 83 |
| v3, epoch 2 of 3 (**served**) | the same 182 | 16 / 32 / 2e-4 | 33/42 | 13 | 31 | 11 | 80 |
| v3, epoch 3 | the same 182 | 16 / 32 / 2e-4 | 31/42 | 12 | 24 | 11 | 78 |

- **The data decides whether she stays grounded; the strength decides how much of her voice shows.** v1 trained on
  everything the gate kept, half of it the butler and analyst voice in plain words, and it accepted false premises,
  attributed an invented quote and made Pixel a real cat. On clean targets the same strength kept her grounding.
- **Choose a checkpoint by replay, not by eval loss.** Held-out loss was lowest at epoch 1; the voice was better at
  epoch 2, and at epoch 3 grounding slipped. `03_train.py --epochs 3` keeps every checkpoint and
  `04_merge_export.py --adapter <checkpoint>` merges one. `run_finetune.sh` builds `kaia-lora:candidate`; serving it is
  `ollama cp kaia-lora:candidate kaia-lora` after it has beaten the stock model in replay. The served adapter and its
  record are in `finetune/output/kaia_lora_adapter/` (`run.json` says which checkpoint and why).
- **A model's reading of the targets is recorded as such.** No vocabulary rule names the butler voice in plain words;
  `review.jsonl` carries a model's keep/drop with `"by"` set, and `01g_review.py` still offers those targets to a person,
  whose decision replaces it. The 182 behind the served adapter were kept by Claude from 634 read.
- **The served model differs from stock in its weights only.** The Modelfile samples as `gemma3:12b` does and caps
  nothing: a `num_predict` there cut every caller that sets none (a dream synthesis, a summary), and a repeat penalty there
  reached JSON extraction. It exports the vision projector (`mmproj.gguf`) beside the model with a second `FROM`: a
  text-only merge answers every picture blind. `context_optimizer.ratio_model` gives `kaia-lora` gemma3:12b's budget.
- **She writes lowercase, and so does what she copies.** Asked to copy a quote "verbatim" the adapter lowercased it, and the
  self-check, which finds names by their capitals, rejected every contradiction; it now takes the quote's spelling from
  the passage. Dream extraction, belief verdicts, `!art` menus, transcript name corrections and the digest's quote check
  were run on the adapter and do not depend on case.

Only `*.py`, `Modelfile` and the directory skeletons are tracked. `dataset/`, `output/`,
`checkpoints/`, `llama.cpp/` and every `.gguf`/`.safetensors` are git-ignored — the corpus is real
user messages.

Three constraints that are easy to break and silent when broken:

- **The Modelfile TEMPLATE must render what the trainer saw.** Training renders with the
  tokenizer's Gemma 3 template (system joined into the first user turn); the served model must
  get the same text. A template that dropped one newline per user turn was measured one token
  short per turn against the trainer's rendering. Check a template change the same way: a
  template-only model `FROM gemma2:2b`, `num_gpu: 0`, and `prompt_eval_count` from `/api/chat`
  against the raw expected string through `/api/generate` with `raw: true`.

- **`num_ctx` in the Modelfile should equal `performance.max_context_tokens`.** The bot sends
  `num_ctx` on every call, so the Modelfile value is only the fallback for a request that omits
  it — `ollama run`, or a call site built without `chat_options`. Such a request at a different
  size reloads the model, and at 2,048 it discards the oldest ~14k tokens of a real prompt —
  persona, constitution, retrieved context, in that order — with no error. If the model OOMs at
  load, lower both together.
- **The adapter needs her prompt; the `SYSTEM` line is not a substitute.** Replayed with only the short `SYSTEM` it was
  trained against in place of the persona (5,476 prompt tokens against 9,759), v2 fell from 34 to 31 probes, and asked what
  model it runs on it named Mistral. Shrinking the injection would be a change to measure like any other, not the plan.

Validation is `replay_turns.py` with the probes against the stock model (above); `05c_evaluate_persona.py` (a count,
under the short prompt) and `05b_test_ollama.py` (samples to read) are quick first looks. Training and the merge both want the GPU to themselves — see
[§4](#4-architecture-rules) on `gpu_semaphore` being process-local.
