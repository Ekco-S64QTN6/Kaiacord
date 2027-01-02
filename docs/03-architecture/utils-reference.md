# `utils/` reference

Every module under `utils/`, by package, with what it is for. [Architecture overview](overview.md)
shows how they fit together.

## Core (`utils/core/`)

| Module | Purpose |
|--------|---------|
| `kaia_rag.py` | RAG facade — delegates to query, indexer, persistence, and retriever modules |
| `kaia_rag_query.py` | Routing by intent, hybrid BM25+vector retrieval, scoring, and scoping to the asker and the people a turn names |
| `kaia_rag_indexer.py` | Document ingestion, chunking, node typing, and parallel background updates |
| `kaia_rag_persistence.py` | Atomic persistence of the llama_index stores |
| `kaia_rag_retriever.py` | `SimpleBM25Retriever`, `HybridRetriever` (RRF), the RAG lock decorators, and vector search from a cached matrix (filtered queries included), which keeps a search from holding the GIL ~100 ms |
| `rag_utils.py` | Node text/metadata helpers, `is_news_node` / `is_profile_node`, speaker from a log path, `request_reindex` |
| `rag_executor.py` | The thread pool retrieval runs in, off the event loop |
| `kaia_intelligence.py` | Intelligence facade — coordinates intent matching, budgeting and enrichment |
| `intent_classifier.py` | Intent detection by regex (`IntentParser.fast_parse`); no model |
| `context_optimizer.py` | The one context budget, and the labels retrieved chunks carry into the prompt |
| `context_enricher.py` | Reply context, embeds, attachments and fetched pages in labelled blocks; attached files, forwarded messages |
| `pdf_worker.py` | The one PDF parser: a disposable child with memory, CPU, time, page and text limits, one at a time, for links, `!download`, the indexer and the dream |
| `message_context.py` | `MessageContext`, the state one turn carries through the pipeline |
| `hallucination_detector.py` | Canonical detector for AI structural leaks and fabrications |
| `message_processor.py` | The on_message pipeline: intent, retrieval, behavioural injections, generation with retries and salvage |
| `response_filter.py` | BotSpeakFilter, boilerplate filtering, and response cleaning |
| `persona_register.py` | The registers her persona bans, by vocabulary — shared by the fine-tune's dataset gate and the agent boards |
| `safety_pipeline.py` | Post-generation safety pipeline and dogtag replay. The steps are numbered in the source. |
| `sanitizer.py` | Input sanitising, and `user_authored_text()` — what the user typed, without quotes or fetched pages |
| `code_blocks.py` | Keeps code she writes out of the prose filters |
| `atomic_write.py` | `write_atomic()`, the one way to write anything under `knowledge_base/` or `memory/` |
| `ingress.py` | Files staged documents from `knowledge_base/_ingress/` into the corpus |
| `frontmatter.py` | The one writer for YAML frontmatter blocks. Every corpus writer that built one with an f-string eventually produced invalid YAML. |
| `timezone_helper.py` | 4-clock Newsroom Wall timezone engine (12-hour AM/PM format, IANA safety) |
| `background_tasks.py` | Integrated news refresh coordination, bounded transient retry, afterthoughts, dawn/presence loops, source-checked observation digests, and timeout/cancellation cleanup for maintenance subprocess trees |
| `kaia_art.py` | Fractal flame renderer (CPU-only, NumPy/SciPy) |
| `kaia_art_intent.py` | What she decides to make before a fractal is drawn |
| `kaia_expression.py` | A set she played or a piece she made, remembered as something she did (marked `event`: a note in her prompt, not a turn of hers) |
| `pronouns.py` | `people.pronouns`, and they/them for anyone not listed: a line in the prompts, and `settle()`, which puts a guessed he or she right in what she writes to herself and in her openers; `correct()` does it for a reply about one member of the server, and touches nothing when it could mean somebody else. `people.accounts` (read by `BotState.known_here_as`) says which logins elsewhere are someone in the server |
| `stance_harness.py` | `!stance`: pressure scenarios through the real pipeline |
| `kaia_reactions.py` | Non-verbal emoji reactions — 11 mood-biased pools of emoji, graded so the heaviest is not as likely as the mildest |
| `kaia_sheep.py` | `!art`: real Electric Sheep flock genomes rendered by flam3 (an external GPL program); `kaia_art.py` is the NumPy fallback |
| `kaia_flock.py` | Her own flock: the sheep she breeds and mutates, their lineage, and the 👍/👎 votes that steer picks and culls |
| `kaia_farm.py` | The sheep farm: frames of a loop or a morph handed to other machines over ssh while this one draws too (off unless `art.farm.hosts`; a node's side is `tools/farm/`) |
| `prompt_prefix.py` | Keeps the start of her prompt unchanged turn to turn so the model can reuse its cache; warms the persona into the replies model at boot and loads that model back 30 s after other work, a tool run in its own process included |
| `link_readers.py` | What a shared link says: X and Bluesky posts and YouTube pages, whose own HTML is empty without a browser, and the article out of any other page |
| `html_worker.py`, `html_document.py` | Web pages read in a disposable child with time and memory limits, for links and `!download`; what `!download` keeps of a page |
| `image_links.py` | Pictures shared as links (an image URL, an `image`/`gifv` embed) sent to vision with uploads |
| `commands_note.py` | What her `!` commands are, from the registry, when a turn names one |
| `review_flags.py` | "i'm flagging that for review" recorded in `memory/review_flags.jsonl` and posted to `#kaia-opolis` |
| `open_loops.py` | Something a person said they are about to do, for her to ask after when they return |
| `unknown_subject.py` | Tells her, as a fact about the turn, when nothing she has mentions what she is asked about |
| `growth_log.py` | Serialised appends and bounded rotation for the shared growth ledger, under one interprocess lock |

## Inner life (`utils/core/`)

| Module | Purpose |
|--------|---------|
| `kaia_dream.py` | Dream Engine for nightly associative memory processing |
| `kaia_mood.py` | Persistent emotional state vector (valence/arousal/energy) with 6h decay |
| `kaia_feelings.py` | What happens to her moves her mood: a fixed valence/arousal amount per kind of experience, overridable in `mood.events` |
| `kaia_day.py` | Her day: one line per real experience (a set, a piece and its votes, a recording, a dream's source, the book, something she looked up, a correction), written where it happens; read by "how are you" or "status kaia" (with what her schedulers will do next: tonight's reading, the letter when due), her thoughts, openers and the letter |
| `kaia_reading.py` | The book she is reading: one at a time, in order, two passages a night in the dream cycle; her place in `memory/reading.json`. `note` goes beside a question about it: how far in, and what last night's part left her with |
| `kaia_curiosity.py` | Curiosity she follows up: one dream source a night is the library passage (keyword search, `on_topic`) that answers her strongest open thread. Only the question in it is looked up, never one about herself, and a passage has to hold two of its rarer words; her day records it and the thread closes |
| `history_summary.py` | The note that stands for the older half of a channel's talk: who said what, by name, with her as "you" |
| `spoken.py` | What somebody typed, or nothing when the message is a paste: only that is quoted back at them |
| `kaia_lab.py` | Her own small computer, a Raspberry Pi nothing depends on (off unless `lab.enabled`): after the dreams she decides on something to make and works on it a night at a time, choosing each step from the menu the Pi gives, then leaves herself a note; her day records what really ran. Setup: `tools/lab/README.md` |
| `post_answers.py` | Which of her unprompted posts people answer: each post's message ids and kind, and a Discord reply to one with its delay (`memory/post_answers.jsonl`; no names, nothing from a DM); read by KAIA // OPS |
| `kaia_surroundings.py` | The weather at her window (Open-Meteo, hourly) and what is coming up (ISS pass, meteor shower, a station she has recorded); read from cache on a turn |
| `kaia_episodes.py` | Nightly, a few concrete things that happened with each person she talked with in public, checked against that day's turns and kept as person-bound anchors |
| `kaia_letter.py` | Her Sunday letter: the week from her day, drafted through the pipeline; a number no fact holds rejects the draft |
| `kaia_desires.py` | Needs vector (social/intellectual/creative/rest) driving whether she initiates. An event meets a share of what is left of a need, and a passage of her nightly book counts as one for the intellectual need; `needs_now` brings the saved file up to the moment |
| `kaia_home.py` | Her apartment kept straight: the section of `knowledge_base/kaia_home.md` (the tank, Pixel, the sign, the coffee, the desk, the bar) a message mentions goes beside it as a note |
| `kaia_monologue.py` | Private thought stream: channel observations (what she likes about a thing, holds about it, or would find out, one kind at a time), and about one in three about her own life: her day (`kaia_day`), what is coming up, then a change in what she's been into (`kaia_lately`). The conversation a thought was on is logged with it, so a restart does not repeat it |
| `kaia_proactive.py` | Autonomous conversation initiation (10-source trigger engine, gated by `kaia_desires`); opener deduplication uses the first 16 punctuation-normalized lexical words over a one-hour, channel-aware window, and what an opener was about is not raised again for about two weeks |
| `unprompted.py` | The one gate, label picker and sender for everything she says unasked (daily cap, gap, quiet hours, Bluesky cross-post). `keep_in_server` holds a post back from the public feeds when it names someone from the server or starts from something said there; `without_server_names` does the same for a reply to a stranger |
| `kaia_presence.py` | Mood-aware Discord status driven by emotional arc |
| `kaia_webcam.py` | Her webcam: one picture of the room, looked at through her own pipeline; the occasional glance posted in words, skipped when the room is dark or unchanged |
| `memory_anchors.py` | Dream-extracted thematic anchors and nightly episodes (100-cap) for cross-session callbacks; recalled ones kept as they age, faded ones offered as fragments |
| `beliefs_store.py` | The single reader/writer of `memory/beliefs.json` (dream engine and chat share one lock); `about_a_person` keeps claims about people out of it, `not_a_position` notes about her, cut-off sentences and questions; a new belief on a full subject (`SUBJECT_FULL`) replaces one on that subject |
| `relationship_manager.py` | Per-user relationship event store and staging (100-event cap) |
| `curiosity_scanner.py` | Unresolved mention detection and follow-up generation |
| `open_threads.py` | Ideas she has wondered about on several days (not about people), fed back to the monologue and to turns that touch them; one she has looked into closes until she wonders again on new days |
| `conversation_arc.py` | Where a conversation is: a fresh start, well along, or an explicit goodbye |
| `kaia_tastes.py` | Her real favourites — most-reflected books, sets and the artists on her records, pieces made, and what changed lately — for turns that ask |
| `kaia_lately.py` | What she's been into lately: her last two weeks against everything before (artists played more or for the first time, more or less art and music than usual, the book, what she looked up); for her tastes and, one change a fortnight, her monologue |
| `voice_checks.py` | Her voice measured weekly: one row of fact-probe scores and reply lengths per run, with model, digest and persona hash (`memory/voice_checks.jsonl`, no reply text); when the next run is due; read by KAIA // OPS |
| `dated_copies.py` | Dated copies on another disk of what no repository holds (her memory, the logs, the training data, the adapters): a file that didn't change is stored once, new ones are read back (off unless `backup.enabled`; `tools/maintenance/dated_copies.py`) |
| `kaia_notes.py` | Writes `knowledge_base/kaia_notes/<name>.md` when a reply says she is keeping a note |
| `sky_facts.py` | Live space-weather, launch, asteroid, quake and ISS readings for turns that ask about them |
| `architecture_claims.py` | Notices a user stating how she works, and adds a soft note |
| `conversation_beliefs.py` | Beliefs a conversation can change: an argued point, raised on two days, gets a nightly review, bounded in Python |
| `growth_recall.py` | Her own past shifts, recalled when a conversation touches them |
| `relationship_impressions.py` | How she sees each person, in prose |
| `self_claims.py`, `self_correction.py` | A self-model that can be wrong, and correcting herself when a source says she was |
| `kaia_telemetry.py` | Real numbers about herself, offered only at extremes |
| `dm_log.py` | Direct messages logged to `memory/dm_logs/`, never to the shared user logs |
| `private_turn.py` | Whether the turn being generated is a DM or private thread, so its text stays out of the diagnostic logs |
| `turn_shape.py` | How long a reply should be, read from the speaker's own words; the one owner of length |
| `answered_line.py` | Which line of hers a Discord reply answers when she has said other things since: for the prompt, for retrieval, and kept with the turn |
| `asked_before.py` | Asked the same small thing again ("status kaia", "nice mix"), she is not shown her last answer to it, and a check-in is shown only the conversation they are in; channel memory and the logs keep it all |
| `her_set.py` | Told her set is good, she is told which record is on and which came before it, and the logs are not searched |
| `whos_who.py` | A line that talks about Kaia as "she" or by name is put to her as "you", in the prompt only |
| `grounding_notes.py`, `followup_note.py` | Notes beside the message for what she cannot see or place, for a question about whether she has a body (a scene gets none), and for a clipped follow-up: one that hands the last question to the speaker, or says they did not follow her last line |
| `told_note.py` | Asked about the speaker's own life, or somebody else's, the lines that person said nearest it are put beside the question, turned round to speak to them ("your uncle"); the latest last; with none, she is sent to the rest of what she was given, and says so if it isn't there |
| `meant_document.py` | Which document a message speaks of by its kind ("that transcript") as hers to have read, and the note that she has it |
| `belief_recall.py` | Which of her beliefs a message actually touches |
| `self_model.py`, `written_style.py` | What her self-model is written from; the cleaning for everything she writes to herself |
| `chat_turns.py` | The one reader of the chat logs: each turn with its time, its speaker and whether it was said to her |
| `recap.py` | What a request to be caught up covers: whether it is about the chat, which hours, whose logs, and the talk itself |
| `rag_persistence_lock.py` | The thread- and process-safe lock every writer of one `persist_dir` shares |

## Infrastructure (`utils/infrastructure/`)

| Module | Purpose |
|--------|---------|
| `system/app_context.py` | **AppContext**: Central container for system singletons and dependencies |
| `system/bot_state.py` | Persistent state; snapshots live containers on the caller thread, then serializes and atomically writes the detached snapshot on its single worker |
| `system/yaml_config.py` | Hierarchical configuration management |
| `system/messaging.py` | Discord message utilities and chunking guard ($\le 1990$ chars) |
| `system/rate_limiter.py` | Per-user interaction rate limiting |
| `system/dashboard_manager.py` | Run modes, the phased boot, the dashboard process and ordered shutdown |
| `system/shutdown_fixed.py` | Clean shutdown: tasks, model unload, RAG persist, clients |
| `system/external_mention.py` | `process_external_mention`: social, board and broadcast turns through the Discord pipeline |
| `system/maintenance_tasks.py` | RAG maintenance and memory audit loops |
| `system/self_healing.py`, `system/performance_optimizer.py` | A model call retried with fallback options; the slow-response warning |
| `system/kaia_sysmon.py` | The data behind `!sysmon`; async utility commands have bounded timeouts and kill/reap cleanup on cancellation |
| `system/gc_quiet.py` | `settle()`: one collection, then long-lived objects frozen out of gen-2 GC, and 1 ms turns between threads — after the indices load and before voice playback. `no_collection()`: around the making of an index |
| `circuit_breaker.py` | Stop calling a service that keeps failing, and try again later |
| `logging/kaia_logger.py` | Structured logging |
| `logging/unified_logging.py` | The logger behind it; sends test runs to `logs/kaiacord.test.log` |
| `logging/swallowed.py` | `swallowed(exc)`: what a wrapped feature's handler calls, so a failure is a warning once and counted after |
| `logging/log_sanitize.py` | `summarize_payload`: report a document's size, never its text |
| `monitoring/telemetry_paths.py` | Where telemetry, corpus writes and the RAG store go, redirected under pytest |
| `monitoring/retrieval_trace.py` | In-memory ring buffer of recent RAG retrievals, so `!explain N` can look past the single cached one |
| `monitoring/btop_dashboard_v2.py` | Live curses monitoring dashboard |
| `monitoring/async_task_registry.py`| Background task lifecycle tracking. Register fire-and-forget tasks here: asyncio holds tasks weakly, so a bare `create_task` can be collected mid-run |
| `monitoring/watchdog.py` | Event loop health monitor |
| `monitoring/stats_tracker.py` | Thread-safe pipeline statistics counter |
| `monitoring/stats_poller.py` | Background poller for the GPU (`nvidia-smi`), the loaded models and cognitive telemetry (helpers in `stats_helpers.py`) |
| `monitoring/async_lock_metrics.py` | Process-local lock-registry size, lifetime peak, and contention measurements for RPG `!sysmon` |
| `monitoring/mem_probe.py` | The 15-minute memory audit: RSS, a heap trim and what it returned, optional tracemalloc growth sites |
| `system/app_window.py` | The DJ booth and KAIA//RX opened as desktop windows rather than browser tabs |
| `system/kaia_avatar.py` | Serves the shared Kaia avatar engine and portraits to both dashboards |

## GPU (`utils/infrastructure/gpu/`)

| Module | Purpose |
|--------|---------|
| `gpu_manager.py` | Ollama GPU options. `chat_options(**overrides)` is how every chat-model call builds its options — the runner options must match or Ollama reloads the model |
| `gpu_manager.py` → `gpu_memory_manager` | `run_with_gpu_guard`: one semaphore for model calls, first come first served; the priority is logged, not used to reorder |
| `model_client.py` | The bot's connection to Ollama. It asks every model for the answer alone: one that can think (Gemma 4) does so otherwise, before each line |
| `clear_gpu_memory.py` | Unloads models and stops orphaned runners at shutdown |
| `startup_load.py` | Loads the model of her replies at start-up and says how it ended: on the GPU, on the CPU, stuck there, not loaded, unknown |
| `prewarm_recovery.py` | The delayed reload after a failed boot warm-up, registered so shutdown can cancel it |

## Commands (`utils/commands/`)

| Module | Purpose |
|--------|---------|
| `registry.py` | Central command dispatcher |
| `scores_handler.py` | `!scores` / `!stats` gamified analytics & affinity leaderboards |
| `art_handler.py` | `!art` fractal flame generation |
| `fishing_handler.py` | Fishing commands & interactive fishing UI |
| `rpg_handler.py` | RPG command router |
| `help_handler.py` | `!help`: a button panel, a page per section, command cards |
| `look_handler.py` | `!look` (owner only): a picture from the webcam and what she sees in it |
| `news_handler.py` | `!news` category brief dispatch |
| `dream_handler.py` | `!dream` commands |
| `memory_handler.py` | `!memory` commands |
| `social_handler.py` | `!quip` and Bluesky/X social posting |
| `audit_handler.py` | `!audit` and `!flag` moderation audit handlers |
| `snapshot_handler.py` | `!snapshot` — saves the channel's recent conversation as a retrievable snapshot |
| `selfmodel_handler.py` | `!selfmodel` regeneration |
| `enrich_handler.py` | `!enrich` — metadata enrichment of the knowledge base |
| `reindex_handler.py` | `!reindex` background knowledge refresh |
| `sysmon_handler.py` | `!sysmon` monitoring |
| `explain_handler.py` | `!explain` RAG retrieval diagnostics |
| `download_handler.py` | `!download` — stages URLs into `knowledge_base/_ingress/` |
| `youtube_handler.py` | `!youtube` — stages video transcripts into `knowledge_base/_ingress/` |
| `music_handler.py` | `!music` — start, stop, genre switches; routes requests to the active records or Strudel session without cross-targeting |
| `boards_handler.py` | `!boards` — her agent-board registrations and recent activity; `!boards now` |
| `radio_handler.py` | `!skyking`, `!numbers`, `!radio`, `!buzzer`, `!tacamo`, `!beacons`, `!overnight` |
| `sky_handler.py` | `!iss`, `!nasa`, `!earth`, `!spaceweather`, `!rocks`, `!launch`, `!quake`, `!sky` |
| `nightshift.py` | `!nightshift`, and the small print on each radio/sky box naming its siblings |
| `panels.py` | Registers the `!help` and `!nightshift` buttons at boot, so panels already posted keep answering |
| `profile_handler.py` | Answers "kaia, who do you know?" with the names she has logs for |
| `scanner_handler.py` | `!scanner` — the panel, listen-along, history and presets |
| `stance_handler.py` | `!stance` — the stance-stability harness |
| `embed_style.py` | The embed box every `!` command answers in (`box`, `add_field`, `notice`, `clean`) |
| `stale_view.py` | A button pressed after its interaction expired is answered quietly, not logged as a fault |

## Music (`utils/audio/`)

No model and no VRAM: Strudel runs in a headed browser and is captured into voice.

| Module | Purpose |
|--------|---------|
| `strudel_patterns.py` | The arranged track for each genre |
| `tracks.py` | Plays a track; `check()` enforces the rules that keep every bar audible |
| `performance.py` | A lane — one `$:` line of the program — and the edits made to it |
| `dj.py` | Kaia as DJ: genre from mood and hour, tempo from arousal, requests as lane edits |
| `strudel_engine.py` | Local server, Chromium via Playwright, PipeWire sink, ffmpeg capture |
| `strudel_session.py` | A voice-channel session driving the engine |
| `strudel_source.py` | The Discord audio source fed by the capture |
| `levels.json` | Measured per-part gains, written by `audition_tracks.py --calibrate` |
| `library.py` | The record crate from `dj_catalog.json`, which record plays next, and the finished mixes listed in `music.records_mixes` |
| `records.py` | Records decks/mixer, measured transitions, frame renderer, manual lane ownership, crossfader curves/assignments, independent PFL headphone bus, safe cue recall, bounded beat loops, momentary slip rolls, live jog bend with source-clock/PFL synchronization, and a manual tempo-locked master echo |
| `record_cues.py` | Persistent one-memory/eight-hot cue banks keyed by stable audio identity, with atomic serialized storage outside the DJ catalog |
| `audio_identity.py` | A record's identity: a BLAKE2 of its whole audio payload, tags excluded; every audio cache is keyed by it |
| `songmap.py` | Loudness and band curves over a record, the points a mix can leave it at, and its phrase profile |
| `musical_plan.py` | A soft preference among transitions already measured to lock, with its reasons |
| `dj_skills.py` | Bounded catalog and phrase action scheduler for autonomous operations; slip roll, live jog bend and master echo exist as manual `records.py` controls only, not autonomous skills; permanent pitch rides, scratch and further FX remain absent |
| `records_intent.py` | Typed, expiring listener direction for future autonomous records picks; feature-proxy scoring only, not vocal/percussion detection or immediate mixer control |
| `steadygrid.py` | The fixed beat grid of a record made to one tempo: tempo, phase, the kick's half of the beat, bar and phrase, read off the whole record |
| `beatgrid.py` | Beat and bar grids (from `steadygrid` where there is one, else tracked ticks and the first strong beat), the bassline's entry bar, the last strong beat, the rubberband stretch and key-shift filter |
| `dj_dashboard.py` | The DJ booth: state and waveform server, bounded local PFL PCM stream, pop-out window, and validated loopback routes for cue, loop, slip-roll, jog-bend, persistent pitch and echo controls (page in `assets/dj/`) |
| `now_playing.py` | The record she is spinning on the desktop's media controls (MPRIS): title, artist, cover, next and pause. Runs beside the bot under the system Python and reads the booth's state; there is none without a desktop session |
| `stems.py` | Where a record sings, and its voice and melody apart from its drums (written by `tools/maintenance/record_stems.py`): what a blend turns off, and the booth's VOCAL and MELODY |
| `genre_lookup.py` | An artist's or song's genre from MusicBrainz and Deezer, for the tools that fill genres in; not called at runtime |
| `setlist.py`, `mixcheck.py` | Which records lock with which, measured ahead of time, and the sets that follow; whether a planned blend locks, measured on the two records' attacks bar by bar |
| `set_script.py` | Each saved set's blends measured, judged and auditioned offline, and the best kept in `memory/records/set_scripts.json`; the mixer replays it when that pair comes up untouched, and searches live otherwise |
| `dj_voice.py` | What she says about her DJing in the booth's feed, built from what the mixer actually did |
| `voice_busy.py` | Whether she is playing in voice now, so work that can wait (`wait_until_quiet`) holds off; and what is loading (`loading`), which music waits for |
| `process_lifecycle.py` | Terminating and reaping the child processes the audio and radio code own |

The records DJ's product-quality bar is musical judgment over the whole set, not maximizing
technical lock scores. See [records-and-booth.md](records-and-booth.md) for the expert-DJ target,
[records-what-was-tried.md](records-what-was-tried.md) for what was tried and why it has this shape,
current limitations, skill repertoire and listening-based acceptance requirements.

## Radio (`utils/radio/`)

Guest on volunteer services: polled every `radio.poll_hours`, history in `memory/radio/`.

| Module | Purpose |
|--------|---------|
| `fetch.py` | The one HTTP path: identifying User-Agent, public-only connector, caches |
| `eam_watch.py`, `priyom.py` | eam.watch's EAM log; Priyom's number-station schedule |
| `kiwi.py` | KiwiSDR directory, receiver choice, recording, S-meter and live streams |
| `watch.py` | Scheduled listening: HFGCS windows and followed stations, cross-checked against eam.watch |
| `transcribe.py`, `phonetic.py` | CPU faster-whisper, and phonetic readbacks merged with `?` where they disagree |
| `live.py` | `!radio`/`!buzzer`/`!scanner` live in a voice channel, clip playback, and `free_voice` so features hand the connection over |
| `beacons.py` | The NCDXF beacon chain, judged from the S-meter |
| `adsb.py` | E-6B/E-4B sightings on adsb.lol |
| `overnight.py` | The morning box: facts gathered in Python shown by section, her account above them written through the chat pipeline, invented numbers rejected |
| `log.py` | `memory/radio/log.json` and the clips |
| `scanner.py` | The local RTL-SDR: nightly schedule, nets, classification (voice/data/carrier/noise, Morse IDs), which catches keep a clip, listen-along |
| `waterfall.py` | The hopping waterfall watch, NBFM demodulator, carrier measurement and Bell 202 packet detection; follows a conversation, locks out constant carriers; run in a forked child with its output on /dev/null |
| `ledger.py` | `memory/radio/local_ledger.sqlite3`: channels with an hour-of-day histogram, and every catch |
| `dongle.py`, `rtl.py` | librtlsdr through ctypes; the device lock, `rtl_fm` streams and audio measurement |
| `rx_scope.py`, `rx_dashboard.py` | KAIA//RX (`!scanner dash`): band panoramas and waterfalls from the watcher's spectra, and the page's server (state, clips, spectrograms, monitor audio, tune) |
| `spectrogram.py` | A kept clip as a picture, rendered once beside it and pruned with it |
| `bookmarks.py` | The receiver's bookmarks: channels a person named, tagged and marked |
| `decode.py` | APRS packets and pager messages from a data catch, via multimon-ng if installed |
| `interest.py` | Which catches in the ledger are worth playing, and why |
| `streets.py` | Street names in dispatch transcripts corrected against a local street list |

## News (`utils/news/`)

| Module | Purpose |
|--------|---------|
| `kaia_news.py` | Reads the filed briefs for retrieval and news turns |
| `brief.py` | A brief as headlines and stories, for `!news` |

## Sky (`utils/sky/`)

| Module | Purpose |
|--------|---------|
| `feeds.py` | NASA, NOAA SWPC, JPL, USGS, Launch Library 2, DSN Now |
| `passes.py` | ISS passes, moon and planets from `sky.location`, computed locally with Skyfield |

## KAIA // OPS (`utils/admin/`)

The read-only admin dashboard, run in its own process by `tools/maintenance/kaia_admin.py`.

| Module | Purpose |
|--------|---------|
| `logscan.py` | `logs/kaiacord.log` read into dated events (dates walked back from the file's mtime) and followed by byte offset |
| `sources.py` | Readers for `memory/`, `knowledge_base/`, Ollama, the journal and `/proc`; each returns the files it read, cached on their mtimes |
| `server.py` | The page's server, its `READERS` and the read-only `CHECKS` |

## Social (`utils/social/`)

| Module | Purpose |
|--------|---------|
| `kaia_bluesky.py` | Bluesky API client (AT Protocol) |
| `kaia_twitter.py` | X/Twitter API client (Twikit lazy-loaded) |
| `social_tasks.py`, `social_bluesky_polling.py`, `social_twitter_polling.py` | The idle-quip and mention loops, per-platform polling and replies |
| `social_tracker.py` | Per-thread reply counts that stop bot loops |
| `kaia_social_responder.py` | Multi-platform social mention listener & responder |
| `social_response_generator.py` | Her quips and longer posts: what they start from (a reflection of hers, those archived in the last weeks included, or a standing subject, each used once in about two weeks; with none left, no post), how they are asked for, and the feed's filters |
| `draft_checks.py` | Checks on a post before it goes out: generation-failure strings, repetition against her recent posts, and a thread's interest score |
| `agent_boards.py` | Moltbook, Agent Room and field notes: reading, replying and posting through the chat pipeline, boxed copies to `#kaia-opolis` |
| `agent_board_verify.py` | Moltbook's obfuscated maths challenges, solved in Python |
| `kaia_twitch.py` | Twitch chat: the EventSub reader, who she answers and how often, sending, and her token |

## TTRPG (`utils/ttrpg/`)

| Module | Purpose |
|--------|---------|
| `combat_engine.py` | Combat resolution (DEF soft-cap + global cap) |
| `dungeon.py` | Room-first dungeon generation: rooms joined by a spanning tree plus loop corridors, roles (boss, shrine, treasure, trap, guard) from the graph |
| `spine_dungeon.py` | 77-floor Spine of the World mega-dungeon generation |
| `class_advancement.py`| 10 advanced classes, stat scaling, and proc logic |
| `character_manager.py`| Per-user character sheet I/O (async, locked) |
| `monster_registry.py` | Monster stat blocks (369 / 44 boss-tier at time of writing — verify with `exec()` + `len(MONSTERS)`) |
| `equipment_registry.py`| 395 pieces of gear across 7 tiers, plus 58 consumables |
| `fishing.py` & `fishing_engine.py` | 248 fish species, rods, bait, and fishing economy |
| `shop.py` | Merchant inventory and pricing (Hemlock, the caravan); a merchant sells only its stock |
| `enhancement.py` & `town_projects.py` | Endgame gil sinks: gear rework +1..+5, and pooled gil for the town walls |
| `housing.py`, `farming.py`, `pets.py`, `alchemy.py` | Estate management, harvesting, companions, brewing |
| `furniture.py`, `look_targets.py`, `pantheon.py` | The furniture catalog, `!rpg look at` targets per location, and the pantheon |
| `rpg_core_handler.py` | Compatibility/dependency adapters and remaining orchestration; the public `!rpg` dispatcher is `utils/commands/rpg_handler.py` |
| `rpg_world_handler.py`, `rpg_navigation_handler.py`, `rpg_inventory_handler.py`, `rpg_recovery_handler.py`, `rpg_bank_handler.py`, `rpg_reference_handler.py`, `rpg_consumable_handler.py`, `rpg_gamble_handler.py`, `rpg_shrine_handler.py`, `rpg_scout_handler.py`, `rpg_advancement_handler.py`, `rpg_character_creation_handler.py`, `rpg_sheet_handler.py`, `rpg_status_handler.py`, `rpg_combat_handler.py`, `rpg_housing_handler.py`, `rpg_shop_handler.py`, `rpg_social_handler.py` | Domain handlers grouped by world/navigation, inventory/equipment, recovery/rest, banking, reference, consumables, gambling, Shrine, scouting, advancement, character creation, sheets/status, combat, housing, shop, and social actions |
| `rpg_admin_handler.py` | Owner-only `!rpg give` and `!rpg heal`; locks caller and target in sorted UID order, taking one lock for self-targets |
| `calendar.py` | Seasons, dynamic weather, and 14 special calendar days |
| `quest_registry.py` | 13 progressive quests (L1–L15) |
| `npc_registry.py` & `loot_tables.py` | NPC dialogue definitions and tiered drop tables |
| `world.py`, `world_state.py` | The map, and the shared world (weather, events) saved in `memory/ttrpg/world_state.json` |
| `session_manager.py` | Per-session file locks plus per-player action locks; combat takes channel then user, owner admin mutations take caller/target locks in sorted UID order |
| `rpg_views.py`, `rpg_ui.py` | Discord component views, stale-safe controls and RPG display helpers |
| `dice_engine.py`, `progression.py`, `encounter_tables.py`, `forest_events.py`, `micro_events.py` | Rolls (`secrets`), levelling, encounters and events |
| `storyteller.py` | The one way the game asks for prose: on the replies model, cut at a whole sentence, "" when it couldn't be written |
| `rpg_prompt_builder.py`, `narration.py`, `broadcast.py` | What the model is given to narrate; validated world-event log with worker-thread async reads/writes, and Discord broadcasts |
| `outing.py` | Hunts and events gathered per player into one daily record, told once at midnight |
| `turn_buttons.py` | Every `!rpg` turn ends on a card with buttons; combat buttons answer with their first card in one call |
| `combat_outcomes.py`, `housing_transactions.py`, `quest_completion.py` | Crash-safe journals: combat outcomes, a sheet plus one per-player resource, and exactly-once quest settlement |
| `inventory_capacity.py` | The inventory cap (distinct item keys) and the grant-or-mail helpers |
| `forest_events_rare.py`, `noon_events.py`, `rare_spawns.py`, `lore.py` | Rarer and night-only events and easter eggs; the noon events that boost them; rare monster variants; the Lore Codex (21 pages in 5 sets) |
| `record_scan.py` | Structured reports of partial RPG record-directory scans |
