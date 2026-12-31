# Tools

Standalone scripts for maintaining Kaia's corpus and index, diagnosing her,
and fetching what the optional subsystems need. None of them run inside the
bot; the nightly and weekly passes she runs herself call a few of these as
subprocesses. Most are also reachable from `bash scripts/kaia-tools.sh`.

Run everything with the project interpreter from the repo root:

```bash
venv/bin/python3 tools/<folder>/<script>.py --help
```

**Anything that writes across the corpus is a dry run by default** and needs
`--apply`. Tools that load the model send the shared runner options
(`gpu_manager.chat_options`) and `keep_alive=-1`, so they do not reload the
bot's model; they still queue behind her in Ollama, so run long batches when
nobody is talking to her.

## maintenance/

**Corpus health**

| Script | What it does |
|:--|:--|
| `audit_knowledge_base.py` | Read-only check for every fault class that has occurred; names the fix for each. `--check` exits non-zero. |
| `repair_frontmatter.py` | Repairs frontmatter that does not parse: stacked blocks, flow sequences holding block entries, a fence fused to the body. |
| `enrich_metadata.py` | Backfills `summary` and `keywords` with the model. Runs nightly. |
| `enrich_kb_metadata.py` | Normalises frontmatter on user logs, no model. |
| `retitle_documents.py` | Gives badly named documents a real topic and title. |
| `repair_kb_book_structure.py` | Repairs structure in already-converted books. |
| `sync_ttrpg_docs.py` | Rebuilds Kaia's copies of the Aethelgard documents from `docs/ttrpg/`. Dry run unless `--apply`; `--check` exits non-zero. |
| `triage_dreams.py` | Quarantines anything in `kaia_dreams/` that is not a reflection. |
| `consolidate_dreams.py` | Merges nightly reflections into one document per subject. |
| `compare_book_chunking.py` | Read-only: scores book retrieval at several chunk sizes on questions with known answers, before any rebuild. |

**User logs and profiles**

| Script | What it does |
|:--|:--|
| `compact_user_logs.py` | Takes what the bot itself put into transcripts back out; a person's words are never touched. |
| `rollup_user_logs.py` | Rolls closed months of daily transcripts into one archive each. |
| `build_user_folder_index.py` | Writes a README into each user folder. |
| `clean_hallucinations.py` | Reports contaminated phrasing; with `--apply` touches only Kaia's lines. |
| `generate_user_profiles.py` | Rebuilds each user's `user_profile.md` from their logs. |
| `prune_relationship_events.py` | Drops stored relationship events the current detector would not record. |
| `clean_kaia_turns.py` | Runs today's reply filters over Kaia's own past turns in `user_logs/`, channel memory and board posts (never a person's turns); dry run unless `--apply`, refuses while the bot runs. Reindex after. |

**Ingestion and news**

| Script | What it does |
|:--|:--|
| `ebook_to_kb_md.py` | EPUB / PDF / TXT / HTML to knowledge-base Markdown. |
| `youtube_to_kb_md.py` | A YouTube transcript to Markdown with timestamp anchors. |
| `transcript_names.py` | Corrects names speech recognition misheard in a transcript. |
| `process_ingress.py` | Files what `!download` and `!youtube` staged in `_ingress/`. Runs hourly. |
| `update_kaia_news.py` | Writes the daily brief from public news feeds (`utils/news/feeds.py`). |
| `ingest_manual_news.py` | Files a brief written by hand into `news/daily/`. |
| `scrape_tech_news.py` | Writes the daily tech digest. |

**Index, system and assets**

| Script | What it does |
|:--|:--|
| `reindex_rag.py` | `--trigger` asks the running bot to refresh; `--clear` rebuilds from scratch (bot stopped); `--prune-missing` lets go of a large part of the library that was removed on purpose (bot stopped). |
| `health_check.py` | That it runs in the project venv, packages (including `davey`), the GPU from `nvidia-smi`, Ollama models, token, config, permissions. |
| `fetch_music_assets.py` | Fetches Strudel and the samples `!music` needs. Run once after cloning. |
| `fetch_art_flock.py` | `!art` setup: `--build-flam3` builds flam3 into `~/.local/bin`, `--count N` fetches Electric Sheep genomes into `memory/art/flock/`, `--gate` preview-checks them. Run once after cloning. |
| `fetch_radio_assets.py` | Fetches kiwiclient for `!radio`. Run once. |
| `audition_tracks.py` | Plays each `!music` track and measures every part; `--calibrate` writes `levels.json`. |
| `records_graph.py` | Measures which records lock with which and walks hour-long sets through them (`memory/records/graph.json`, extended, never rebuilt). Sets heard to be good are kept; `--fresh` walks them all again. The bot runs it niced when a set starts with unmeasured records. |
| `record_stems.py` | Separates each record's voice and melody from its drums, once (`memory/records/stems/`, CPU, about an eighth of a record's length; needs torch and torchaudio). The bot runs it niced when a set starts with records not done; it waits while a set plays. `--compress` turns FLACs written by an older version into Opus and removes each once its copy has been compared with it. Dry run unless `--apply`. |
| `record_genres.py` | Gives the records filed only as "Electronic" or "Music" their genre (title, then MusicBrainz and Deezer), in the catalog and the file's tag. Dry run unless `--apply`; `--set "WORDS=GENRE"` by hand. Rebuild the sets after. |
| `beat_ticks.py` | Caches Essentia beat positions for each record, for the mixer's grids. |
| `band_notebook.py` | The local scanner's ledger as a notebook, one entry per frequency; `--write` updates the git-ignored `docs/reports/reference/local_band_notebook.md`, keeping its "My notes". Runs after every watch. |
| `ledger_repair.py` | Brings the scanner ledger up to how catches are judged now (`--clips`, …); dry run unless `--apply`. |
| `rx_preview.py` | KAIA//RX on a simulated RTL-SDR: the real scanner and dashboard, no dongle and no bot. |
| `fetch_street_names.py` | Builds the scanner's street list from OpenStreetMap into `memory/radio/streets.json`. |
| `uvk5.py` | Read-only Quansheng UV-K5 over its programming cable: find the port, firmware, EEPROM backup. Never transmits. |
| `check_md_anchors.py` | Validates in-page Markdown anchors against GitHub's slug rules. |
| `relocate_records.py` | After the music files were moved or renamed: finds each record again by its audio and carries the catalog, the graph, the planned blends and every cache to the new path. `--from DIR` brings in measurements made in another records folder. Dry run unless `--apply`; refuses while a set plays or a build runs. |
| `migrate_record_identity.py` | Carries the records caches over when the audio identity changes; dry run unless `--apply`. |
| `replay_turns.py` | Replays logged turns through the real prompt on the live model, one arm per prompt variant; `--probes` scores the fact probes; `--model` replays on another model (a candidate adapter against stock); `--remove-sandbox` deletes the private copy of her memory it works in. |
| `voice_check.py` | Runs the fact probes on the prompt as shipped and keeps the scores in `memory/voice_checks.jsonl` (no reply text); the bot runs it weekly (`voice_check.*`); `--show` lists the runs. |
| `dated_copies.py` | Makes today's dated copy of her memory, the logs and the training data on another disk (`backup.*`; the bot runs it daily); `--list` shows the copies there are. |
| `check_review_manifest.py` | Validates `docs/audits/repository-review-ledger.csv` against the tracked files. |
| `lock_requirements.py` | Checks `requirements.lock` against `requirements.txt`; `--write` regenerates it (pins one you did not mean to move: read the diff). |
| `type_ratchet.py`, `changed_line_coverage.py`, `dependency_audit_report.py` | What CI runs: mypy on changed files against their base, coverage of added lines, and the dependency audit's verdict. See [the quality gate](../docs/04-development/quality-gate.md). |
| `kaia_admin.py` | KAIA // OPS, the read-only admin dashboard on 127.0.0.1:47433, in its own process (`--detach`, `--no-window`). |
| `twitch_login.py` | Signs Kaia's Twitch account in for chat, once, with a device code (no password); the token goes to `memory/twitch/`, readable by its owner only. Needs `TWITCH_CLIENT_ID`. |
| `mem_report.py` | Reads `memory/diagnostics/mem_probe.jsonl`: RSS, what the heap trim gave back, and with `diagnostics.memory_trace` the lines Python's growth came from. |

## diagnostics/

| Script | What it does |
|:--|:--|
| `ask_index.py` | Asks the index a question the way a chat turn does and prints what comes back. Reads a copy of the index. |
| `check_indexing_health.py` | Manifest against the files on disk, judged by the indexer's own exclusion rules. |
| `jspace_probe.py` | Replays prompts through Ollama persona'd, bare and fine-tuned. Bot stopped. |
| `scanner_hardware_check.py` | The scanner's own code on the real RTL-SDR against NOAA Weather Radio: levels, crystal error, tuned audio, hopping, and that the dongle is released. Outside watch hours; writes to a temporary folder. |

## development/

| Script | What it does |
|:--|:--|
| `generate_self_model.py` | Kaia's first-person self-model, through the same module as the nightly refresh and `!selfmodel`. |
| `build_spine_layouts.py` | Regenerates `utils/ttrpg/spine_layouts.json`, the 77 Spine of the World floors. Random per run. |
| `art_gallery.py` | A fixed, versioned gallery of `!art` renders (prompt, seed and palette per case) as a labelled contact sheet; `--against DIR` puts each case before and after a change. `--fast` for quick checks. |

## social/

| Script | What it does |
|:--|:--|
| `export_x_cookies.py` | Writes `memory/x_cookies.json` for twikit from a browser session, a profile file, or two pasted cookies. |
| `smoke_test_x.py` | Logs into X and reads the account back. |

## farm/

The sheep farm: `farm_run.py` runs on a Raspberry Pi and draws one frame of a loop, `setup_node.sh` makes a Pi a node,
`check.py` runs here and says whether a node draws the same picture and how fast, and `long_loop.py` has the nodes
draw one long loop by themselves. [`farm/README.md`](farm/README.md) has the steps.

## lab/

Her own small computer, a Raspberry Pi nothing depends on: the program her key starts there, and the script that
sets up her account. [`lab/README.md`](lab/README.md) has the steps.

## simulation/

| Script | What it does |
|:--|:--|
| `progression_sim.py` | Plays characters from level 1 to 15 through the real combat engine, loot tables and prices; days per level, deaths, retreats and gil by source. Run before and after a balance change. |

## tests/

The test suite. See [`tests/README.md`](tests/README.md).
