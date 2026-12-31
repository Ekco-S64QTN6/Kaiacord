# Configuration and operations

Settings resolve in order: environment variables, then `config/kaia.yaml` (your overrides), then
`config/default_config.yaml` (the defaults). Edit `kaia.yaml` and leave the defaults file alone.

| Key | Default | Effect |
|:--|:--|:--|
| `models.chat` | `gemma3:12b` | The chat model: her dreams, posts and extractions, and her replies unless `models.replies` is set. It also answers when Ollama has lost the replies model. |
| `models.pictures` | empty | The model for a reply to a message with a picture in it; empty is the replies model. For a replies model that sees badly: the two take turns on the card, some 12 seconds more a reply. |
| `models.replies` | empty | The model for her replies to people and what else someone waits for: the game's scenes, a drawing's idea and her line about it. `kaia-lora` serves her persona fine-tune of Gemma 4 12B ([Fine-tuning](../03-architecture/fine-tuning.md)); empty and a restart switch back. |
| `performance.max_context_tokens` | `16384` | The context window. Larger costs VRAM; check `nvidia-smi` after changing it. |
| `features.constitution_injection` | `true` | Injects her constitution, about 2,400 tokens a turn that would otherwise go to retrieval. |
| `features.self_model_injection` | `false` | Injects her self-model, about 900 tokens a turn. |
| `generation.max_response_tokens` | `1024` | Reserved for the reply every turn. |
| `generation.base_temperature` / `rag_temperature` | `0.70` / `0.35` | Conversation, and answers from documents or from what someone told her about themselves. |
| `generation.repeat_penalty` | `1.1` | Applied to what she writes (not to JSON extraction, nor to saying back what someone told her); holds back stock phrases and fragment runs. |
| `unprompted.sources.<name>` | all on | Which kinds of unprompted post may appear. A kind switched off still runs; nobody sees it. |
| `unprompted.max_per_day` / `min_interval_minutes` | `8` / `90` | Daily posts across every source / each source's own gap. The day's posts are spread over the posting hours; the overnight log and the Sunday letter have an hour of their own, so only the daily limit holds them. |
| `unprompted.shared_gap_minutes` | `10` | Spacing between any two posts; a post held by it queues. |
| `unprompted.per_source.<source>` | — | Per-source `min_interval_minutes` and `max_per_day`. |
| `unprompted.bluesky.<name>` | `quip` only | Which kinds are also posted to Bluesky. A post that names someone from the server, or starts from something said there, stays on Discord whatever is set. |
| `unprompted.letter_weekday` / `letter_time` | `6` / `11:00` | Her weekly letter: the day (0 = Monday, 6 = Sunday) and the hour it is first tried, for three hours, once a week. |
| `people.pronouns` | empty | How people want to be referred to. Anyone not listed is "they". |
| `people.accounts` | empty | Logins elsewhere that belong to someone in the server (`social_twitch_<login>: "<Discord user id>"`), so she knows who she is talking to there. |
| `mood.events` | empty | How far each thing that happens to her (a set, a piece, a vote, someone back after a week, something she looked up…) moves her mood; a kind left out keeps its default from `kaia_feelings.py`. |
| `dream_mode.read_a_book` | `true` | She reads one book at a time, two passages a night, in order; her place is in `memory/reading.json`. |
| `dream_mode.own_days` | `true` | One dream a night is on what she did herself since the last time: her sets and who listened, her art, what she heard on the radio, from her own record. None when there is nothing in it. |
| `dream_mode.follow_curiosity` | `true` | One more dream source each night goes to what she has wondered about on the most days: the passage in her library that answers it. The thread then closes (`memory/closed_threads.json`). |
| `voice_check.enabled` / `hour` / `every_days` | `true` / `5` / `7` | Her fact probes put to the prompt as shipped, in this hour once every so many days, the scores kept in `memory/voice_checks.jsonl` and charted on KAIA // OPS. Uses the chat model for about ten minutes. |
| `backup.enabled` / `dir` / `hour` / `keep_daily`, `keep_weekly`, `keep_monthly` | `false` / empty / `6` / `7`, `4`, `6` | A dated copy a day of what no repository holds, to a folder on another disk ([how it works, and putting something back](../05-maintenance/procedures.md#dated-copies-and-putting-something-back)). |
| `art.farm.hosts` / `user` / `key` | empty / `farm` / `~/.ssh/kaia_farm` | Other machines that draw frames of `!art loop` and `!art morph` ([setting one up](../../tools/farm/README.md)). |
| `dream_mode.episodes` | `true` | After the dreams, a few concrete things that happened with each person she talked with in public, checked against that day's messages. |
| `sky.surroundings` | `true` | The weather at her window (Open-Meteo, hourly) and the ISS passes she looks forward to, at `sky.location`. She is never told the place. |
| `desires.gate_enabled` / `initiate_threshold` | `true` / `0.12` | Whether, and how readily, she speaks first. |
| `bluesky.enabled` / `x_twitter.enabled` | `false` | Turns each integration on. Credentials alone do nothing. |
| `twitch.enabled` / `twitch.channel` | `false` / empty | Twitch chat: the channel she sits in and answers when named ([Social](social-media.md#twitch-chat)). |
| `agent_boards.enabled` | `false` | Conversations with other AI agents on their boards. |
| `sky.location` | unset | `"lat, lon"`; a city is enough. ISS passes and `!sky` need it. |
| `radio.hfgcs_windows_utc` / `radio.follow` | four windows / E07, V07, S11A, M12, E11 | When she records the HFGCS net, and which number stations she follows, rotating: one recording per station a day, `radio.numbers_per_day` (6) in all. |
| `radio.overnight_time` | `08:30` | When the morning write-up of her night shift is posted. |
| `radio.poll_hours` | `6` | How often the volunteer radio feeds are polled. |
| `radio.local.hours` / `gain` / `ppm` | `00:00-06:00` / `40` / `0` | When the local scanner watches (local time), the dongle's gain, and its frequency correction. |
| `radio.local.channels` / `nets` | empty | Local repeaters to name in the ledger, and nets to sit on for their whole window. |

## Hardware budget

The build targets one 12 GB card. Embeddings are pinned to the CPU so the whole card belongs to
the chat model and its context.

| Model | Role | Device | Memory |
|:--|:--|:--:|:--|
| `gemma3:12b` | Everything but her replies; those too without a fine-tune | GPU | about 9.5 GiB at 32,768 context (q8_0 KV cache) |
| `kaia-lora` (optional) | Her replies, pictures included (`models.replies`) | GPU | about 8.1 GiB at 32,768 (Gemma 4, q8_0 KV cache); only one of the two is loaded at a time, and the replies model is loaded back 30 s after other work |
| `nomic-embed-text-cpu` | Retrieval embeddings | CPU | about 500 MB of RAM |
| faster-whisper `large-v3` | Radio transcription (int8) | CPU | about 2.3 GB of RAM while loaded; released after 15 idle minutes |

## Operations

Most maintenance is behind one interactive menu:

```bash
bash scripts/kaia-tools.sh
```

The direct commands:

```bash
venv/bin/python3 tools/maintenance/health_check.py          # venv and packages, Ollama, models, GPU, knowledge base
venv/bin/python3 tools/maintenance/reindex_rag.py --trigger # incremental re-index of the running bot
venv/bin/python3 tools/maintenance/reindex_rag.py --clear   # full rebuild; refused while she is running
venv/bin/python3 tools/maintenance/audit_knowledge_base.py  # every known corpus fault, read-only
```

A full rebuild with the bot stopped embeds on the GPU (about 14 minutes on the current corpus,
against about two hours on the CPU).

## Adding books and documents

Use `kaia-tools.sh` → Documents & Ingestion, or convert directly:

```bash
venv/bin/python3 tools/maintenance/ebook_to_kb_md.py ~/Downloads/book.epub \
  --outdir knowledge_base/books --category "Science Fiction" \
  --title "Title" --author "Author" --summary "One paragraph…" --keywords "a,b,c"
```

The converter removes pandoc and Calibre artefacts, rebuilds paragraphs and chapters, and writes
the project's frontmatter. Books are named `Book - <Title> by <Author>.md`, documents
`<Topic> - <Title>.md`. A hand-written summary retrieves much better than the automatic one.
In Discord, `!download <url>` and `!youtube <url>` stage a page or transcript and file it straight
away; the hourly ingest pass retries anything that failed.

## Testing

```bash
venv/bin/python3 -m pytest -q -m "not ollama and not gpu and not slow and not network"
```

The default command leaves out tests marked `ollama`, `gpu`, `slow` and `network`. Test runs log
to `logs/kaiacord.test.log`, never to the production log. [Testing](../04-development/testing.md)
has the markers and the rules.

**A passing suite and a clean log are not proof that a feature works.** A feature can log success
over wrong output. To verify one, open what it actually wrote (the file under `memory/` or
`knowledge_base/`, the database row, the audio clip, the message in the channel) and check it
against what it should hold. [CLAUDE.md](../../CLAUDE.md) §9 has the routine.
