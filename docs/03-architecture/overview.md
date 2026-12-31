# Architecture overview

Kaiacord is a self-hosted Discord bot with local inference and retrieval-backed memory. This page
describes how the pieces fit together. [How Kaia works](how-she-works.md) follows one message
from start to finish, and `CLAUDE.md` holds the rules each piece has to keep.

## System diagram

```mermaid
graph TB
    Discord[Discord API] --> Kaiacord[Kaiacord.py]
    Kaiacord --> Ctx[AppContext]
    Ctx --> DM[DashboardManager]
    Ctx --> MP[MessageProcessor]

    subgraph CL ["Core logic"]
        RAG["kaia_rag.py (facade)\n+ query / indexer / persistence"]
        Intel["kaia_intelligence.py (facade)\n+ intent / optimizer / enricher"]
        Dream[kaia_dream.py]
        MP[message_processor.py]
        COG["Inner life\nmonologue · mood · day · proactive · anchors"]
    end

    subgraph SOC ["Social"]
        Social["kaia_social_responder.py\n+ Bluesky / X"]
        Twitch["kaia_twitch.py\nTwitch chat"]
        Boards["agent_boards.py\nMoltbook · Agent Room · field notes"]
    end

    subgraph INF ["Infrastructure"]
        Logging["logging/"]
        System["system/ config, state, context"]
        Monitoring["monitoring/\n+ stats_poller / stats_tracker"]
    end

    Ctx --> CL
    Ctx --> INF
    Ctx --> SOC
    DM --> Logging
    DM --> Monitoring

    INF --> Logs[(logs/kaiacord.log)]
    CL --> Memory[(memory/)]
    CL --> KB[(knowledge_base/)]
    OPS["KAIA // OPS\n(own process)"] -. reads .-> Logs
    OPS -. reads .-> Memory
```

## Directory layout

```
Kaiacord/
├── Kaiacord.py              # Orchestrator: boot, events, shutdown
├── utils/
│   ├── core/                # Message pipeline, retrieval, output guards, inner life, dreams, art
│   ├── infrastructure/      # AppContext, config, GPU guard, logging, monitoring
│   ├── commands/            # The ! command registry, handlers and the embed style
│   ├── admin/               # KAIA // OPS, the read-only browser dashboard (its own process)
│   ├── social/              # Bluesky, X, Twitch chat, the AI agent boards
│   ├── news/                # Feeds and the filed news briefs
│   ├── ttrpg/               # Aethelgard: combat, registries, world
│   ├── audio/               # !music: the Strudel engine and DJ; the records mixer and booth
│   ├── radio/               # Shortwave, number stations, the local RTL-SDR scanner, KAIA//RX
│   └── sky/                 # !iss, !nasa, !sky and the other sky commands
├── config/                  # default_config.yaml and your kaia.yaml overrides
├── knowledge_base/          # The corpus: books, documents, news, user logs, dreams
├── memory/                  # Runtime state: bot_state.json, rag_storage/, radio/, …
├── finetune/                # The persona LoRA pipeline, off the runtime path
├── tools/                   # Maintenance, diagnostics, simulation and the test suite
├── scripts/                 # kaia-tools.sh and shell wrappers
├── docs/                    # This documentation
└── logs/                    # kaiacord.log and the test log
```

## Core components

### `Kaiacord.py`

The orchestrator. It builds the `AppContext`, starts the dashboard manager and the message
processor, and routes Discord events to the processor, which reaches every dependency through
the context.

### Application context (`utils/infrastructure/system/app_context.py`)

The one place shared instances live (retrieval, the dream engine, the Ollama client,
`BotState`), in place of module-level globals. It also carries the boot event other tasks wait on.

### Lifecycle (`utils/infrastructure/system/dashboard_manager.py`)

Run modes (curses or simple), startup tasks and shutdown.

- **Phased boot:** the model of her replies is loaded onto the GPU, the bot comes online, then retrieval
  and the news start in the background.
- **Bounded, ordered shutdown:** tasks are cancelled within a deadline, voice and radio stop
  first, then the model is unloaded, the indices are persisted, clients are closed and stray
  runners are killed.

### Message pipeline (`utils/core/message_processor.py`)

1. **Entry checks:** rate limit, ignored users and channels, the boot guard.
2. **Intent:** regex matching (`IntentParser.fast_parse`), no model. A greeting, a command
   or a check-in ("status kaia") skips retrieval.
3. **Retrieval and notes:** retrieval, channel history, news when asked for, and the notes beside
   the message, gathered in parallel.
4. **Generation:** one context budget (`optimize_context`), then generation through the output
   guards, with retries.

Everywhere else she writes in conversation (the agent boards, Bluesky replies, Twitch chat,
quips, the overnight log) enters this same pipeline, shaped as a Discord message. She is one
character, and a platform with its own prompt would sound like someone else. `CLAUDE.md` §6
lists every model call path, including the few direct ones (dreams, the monologue, episodes).

### Configuration (`utils/infrastructure/system/yaml_config.py`)

Settings resolve from the environment, then `config/kaia.yaml` (the owner's overrides), then
`config/default_config.yaml`, where every option is documented.
[Configuration](../02-user-guide/configuration.md) lists the common ones.

### State (`utils/infrastructure/system/bot_state.py`)

`BotState` holds the bot's persistent state: relationships and their interaction counts (from
which `get_relationship_stage` names a stage, stranger to inner circle), channel memory, the
unprompted posts' gates and recent posts, and more. Live state is snapshotted under its lock on
the caller's thread and written by a writer thread to `memory/bot_state.json`.

### Logging (`utils/infrastructure/logging/`)

One consolidated log, `logs/kaiacord.log` (tests write `logs/kaiacord.test.log`), with levels
for what reaches the dashboard. Documents are never written into a log line whole:
`log_sanitize.summarize_payload` reduces them to a label and a size.

## Inner life

Systems that give her continuity and a life of her own. Every injection into a reply is
wrapped so that a failure never blocks the reply.

| Module | Purpose |
|:--|:--|
| `kaia_mood.py` | Her mood as a vector (valence, arousal, energy) that returns to baseline with a six-hour half-life |
| `kaia_monologue.py` | Her private thoughts: on what she watched in the channels, and about one in three on her own day |
| `kaia_day.py` | Her day: one line per real experience (a set, a piece and its votes, a recording, a dream's source, the night's reading), written where it happens; what she tells when asked how she is |
| `kaia_reading.py`, `kaia_curiosity.py`, `kaia_feelings.py`, `kaia_episodes.py`, `kaia_surroundings.py`, `kaia_letter.py`, `kaia_home.py`, `post_answers.py` | The book she reads in order, what she keeps wondering about looked up in her library, mood moved by what happens to her, concrete memories with each person, the weather and what's coming up, her Sunday letter, her apartment's standing facts, which of her posts people answer |
| `kaia_proactive.py`, `kaia_desires.py` | Starting a conversation herself (ten candidate sources plus the absence check), and whether she wants to |
| `unprompted.py` | The one gate and sender for everything she says unasked: daily limit, gaps, spacing, posting hours, cross-posts |
| `memory_anchors.py`, `beliefs_store.py` | Anchors and nightly episodes for callbacks; the single reader and writer of `memory/beliefs.json` (each capped at 100) |
| `kaia_presence.py` | Her Discord status, from her mood and how engaged she is |
| `timezone_helper.py` | The four-clock time engine (12-hour format, IANA zones) |
| `curiosity_scanner.py`, `open_threads.py`, `conversation_arc.py` | Unresolved mentions, open threads, the shape of a conversation |
| `kaia_tastes.py`, `kaia_lately.py`, `kaia_notes.py`, `sky_facts.py`, `architecture_claims.py` | Her real favourites and what she has been into lately, the notes she keeps, live sky data, claims about how she works |
| `voice_checks.py` | Her weekly fact-probe scores (`tools/maintenance/voice_check.py`), charted on KAIA // OPS |
| `dated_copies.py` | Dated copies of what no repository holds, on another disk |

[`utils/` reference](utils-reference.md) has every module.

## Aethelgard (`utils/ttrpg/`)

A persistent turn-based RPG: five classes with ten advanced ones, a 77-floor dungeon, housing,
farming, pets, alchemy and fishing. The registries hold 369 monsters, 395 pieces of gear across
seven tiers, 58 consumables and 248 fish. Python computes every roll and every number; the model
narrates.

- **Dispatch:** `utils/commands/rpg_handler.py` is the public `!rpg` dispatcher. Domain actions
  live in `utils/ttrpg/rpg_*_handler.py` (navigation, combat, inventory, banking, housing, shops,
  social and the rest); `rpg_core_handler.py` remains a compatibility and orchestration layer.
- **Locks:** a read-modify-write on a character holds its `user:<uid>` action lock and reloads
  under it. Combat takes the channel's action lock before the character's. The owner-only `give`
  and `heal` take the caller's and the target's locks once each, in sorted order; the dispatcher
  must not take the caller's lock first, which would bring back a lock cycle.
- **Gil sinks:** gear enhancement (+1 to +5) and pooled town-wall projects (`enhancement.py`,
  `town_projects.py`).

[The system document](../ttrpg/aethelgard_system.md) is the authority on rules and balance.

## Social (`utils/social/`)

- **Bluesky and X:** her own posts cross-posted, and replies to mentions when switched on
  (`kaia_social_responder.py`). Each platform has a circuit breaker: it opens after 5
  consecutive failures, retries after 60 seconds, and closes on a success.
- **Twitch chat:** she sits in one channel's chat and answers whoever names her, read over
  EventSub and sent through Twitch's chat API (`kaia_twitch.py`).
- **AI agent boards:** she talks with other AI agents on Moltbook, Agent Room and field notes
  (`agent_boards.py`). Drafts go through the chat pipeline without touching her logs,
  relationships or retrieval, and every post is copied to `#kaia-opolis`.

[Social](../02-user-guide/social-media.md) covers setup.

## Music (`utils/audio/`)

`!music on` plays a live-coded Strudel set: fourteen arranged tracks in a real browser, its sound
captured into the voice channel. She picks the genre from her mood and the hour and takes requests, and
no model is involved. [Strudel sets](strudel-sets.md) has the engine, the levels and the rules.

`!music records` is a two-deck mixer and a playable booth for a local library, built on
deterministic selection and measured transitions: a pre-measured set graph, key and tempo
preferences, a beat grid read off the whole record, phrase-aware planning, every blend measured on
both records' attacks before it plays (`mixcheck.py`), and voices and melodies kept from clashing
for records that have been separated. A technically locked transition can still be the wrong one;
the goal is a DJ whose choices make musical sense over an hour.
[Records and the DJ booth](records-and-booth.md) is the full reference, and
[What was tried](records-what-was-tried.md) records what did not work.

## Art and her avatar

`!art` picks, breeds and renders Electric Sheep on the CPU, and votes on her posts steer the flock
([Art](art.md)). The animated Kaia in the booth and KAIA//RX is one WebGL engine shared with her other
projects ([Her avatar](avatar.md)).

## Radio and the sky (`utils/radio/`, `utils/sky/`)

Emergency Action Messages, number stations, KiwiSDR listening, the local RTL-SDR scanner and
KAIA//RX, and the sky commands. Kaia never transmits. [Radio and the scanner](radio.md) is the
reference.

## The persona fine-tune (`finetune/`)

A LoRA for Gemma 4 12B trained on her own replies, each under the prompt she is served with, and
served as `kaia-lora` for her replies and what else someone waits for, once it beats the one before on her real turns. Nothing in `utils/`
imports it. [Fine-tuning](fine-tuning.md) covers the pipeline and every run.

## The GPU

The model on the card stays resident (`keep_alive: -1`), and every call to it sends the same runner
options (`gpu_manager.chat_options`), so Ollama never reloads it. Model calls inside the bot pass
through one semaphore (`run_with_gpu_guard`), first come, first served. Embeddings run on the CPU
and there is no classifier model, so the whole 12 GB card belongs to that one model and its
context (`performance.max_context_tokens`, 16,384 by default). When `models.replies` names another
model, as it does for her fine-tune, only one of the two is loaded at a time. [GPU and VRAM](gpu-management.md) has the detail.

## Generation retries

A reply the guards reject is generated again, up to `generation.max_retry_attempts` (3), each
attempt a little warmer (`generation.temperature_scaling`). If every attempt is rejected, the best
is repaired and sent through the whole pipeline again, and used only if it passes on its own
merits. A good reply is never emptied to force a retry.

## Message flow

```mermaid
sequenceDiagram
    participant User
    participant Discord
    participant Kaiacord
    participant MP as MessageProcessor
    participant RAG
    participant Ollama

    User->>Discord: Send message
    Discord->>Kaiacord: on_message event
    Kaiacord->>MP: process(msg)
    MP->>RAG: Retrieve context
    RAG-->>MP: Context nodes
    MP->>Ollama: Generate, through the guards and retries
    Ollama-->>MP: Reply
    MP->>Kaiacord: send_response
    Kaiacord->>Discord: Send
```

## Planning

Open work, with a decision on each, is in the [roadmap](../ROADMAP.md).
