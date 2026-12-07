# Kaia Architecture Documentation

## Overview

Kaia is a self-hosted Discord AI bot with local inference and RAG-based memory. This document describes how the pieces fit together; CLAUDE.md holds the rules each one has to keep.

## System Architecture

```mermaid
graph TB
    Discord[Discord API] --> Kaiacord[Kaiacord.py]
    Kaiacord --> Ctx[AppContext]
    Ctx --> DM[DashboardManager]
    Ctx --> MP[MessageProcessor]
    
    subgraph CL ["Core Logic"]
        RAG["kaia_rag.py (facade)\n+ query / indexer / persistence"]
        Intel["kaia_intelligence.py (facade)\n+ intent / optimizer / enricher"]
        Dream[kaia_dream.py]
        MP[message_processor.py]
        COG["Cognitive Pipeline\nmonologue · mood · proactive · anchors"]
    end

    subgraph SOC ["Social Layer"]
        Social["social_responder.py\n+ bluesky / x"]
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
    CL --> Memory[(memory/ - bot_state.json, stats.json)]
    CL --> KB[(knowledge_base/)]
```

## Directory Structure

```
Kaiacord/
├── Kaiacord.py              # Orchestrator: boot, events, shutdown
├── utils/
│   ├── core/                # Message pipeline, RAG, safety filters, mood, dreams, art
│   ├── infrastructure/      # AppContext, config, GPU guard, logging, monitoring
│   ├── commands/            # ! command handlers and the embed style
│   ├── social/              # Bluesky, X, the AI agent boards
│   ├── news/                # Reading the filed news briefs
│   ├── ttrpg/               # Aethelgard: combat, registries, world
│   ├── audio/               # !music: Strudel engine, tracks, DJ; records mixer and DJ booth
│   ├── radio/               # !skyking, !numbers, !radio, !scanner (local RTL-SDR)
│   └── sky/                 # !iss, !nasa, !sky and the other sky commands
├── config/                  # default_config.yaml and your kaia.yaml overrides
├── knowledge_base/          # The corpus: books, documents, news, user logs, dreams
├── memory/                  # Runtime state: bot_state.json, rag_storage/, radio/
├── tools/                   # Maintenance, diagnostics and the test suite (tools/README.md)
├── finetune/                # Persona LoRA pipeline (served as kaia-lora), off the runtime path
├── scripts/                 # kaia-tools.sh and shell wrappers
├── docs/                    # Technical documentation
└── logs/                    # Consolidated logging (kaiacord.log)
```

## Core Components

### 1. Bot Core (`Kaiacord.py`)

**Responsibility**: High-level orchestration, event routing, and bootstrapping the `AppContext`.

**Key Flow**:
1. Initializes `AppContext` with core singletons (config, bot, client).
2. Initializes `DashboardManager` and `MessageProcessor` by passing the context.
3. Routes events strictly to the processor, which accesses dependencies via the context.

---

### 1.1 Application Context (`utils/infrastructure/system/app_context.py`)

**Responsibility**: The "Single Source of Truth" for application dependencies.

**Features**:
- Holds shared instances (RAG, DreamEngine, OllamaClient, BotState).
- Replaces module-level globals to prevent circular imports.
- Provides an `asyncio.Event` for boot synchronization.

---

### 2. Dashboard & Lifecycle (`utils/infrastructure/system/dashboard_manager.py`)

**Responsibility**: Manages run modes (Curses/Simple), startup tasks, and clean shutdown.

**Features**:
- ✅ Phased boot sequence (Phase 1: Chat model GPU load -> Phase 2: Bot ready -> Phase 3: Background RAG/News).
- ✅ GPU semaphore guard for single-access GPU operations.
- ✅ Curses-based real-time dashboard.
- ✅ Ordered shutdown (cancel tasks → unload model → persist RAG → close clients → kill runners).

---

### 3. Message Pipeline (`utils/core/message_processor.py`)

**Responsibility**: Decomposes the complex `on_message` logic into a modular pipeline.

**Pipeline Stages**:
1. **Entry Checks**: Rate limiting, blacklist/whitelist, boot guard.
2. **Intent**: regex matching (`IntentParser.fast_parse`), no model; a greeting or command skips retrieval.
3. **Retrieval**: RAG, channel history, news when asked for, and the behavioural injections, in parallel.
4. **Generation**: one context budget (`optimize_context`), then generation with the guard pipeline and retries.

Every other place she writes — the agent boards, Bluesky replies, quips, the overnight
log — enters this same pipeline through `process_external_mention`, shaped as a Discord message
(the words, and `[REPLYING_TO]` / `[ORIGINAL_POST]` for a reply). She is one character, and a
platform with its own prompt would sound like someone else.

---

### 4. Configuration System (`utils/infrastructure/system/yaml_config.py`)

**Responsibility**: Hierarchical configuration management.

---

### 5. State Management (`utils/infrastructure/system/bot_state.py`)

**Responsibility**: Bot state persistence and interaction tracking.

---

### 6. Logging System

**Responsibility**: Consolidated, color-coded, and hardened logging across all modules.

---

### 7. Cognitive Pipeline

**Responsibility**: Autonomous personality systems that create the illusion of inner life.

| Module | Purpose |
|:-------|:--------|
| `kaia_mood.py` | Persistent emotional state vector (valence/arousal/energy) with 6h decay |
| `kaia_monologue.py` | Private thought stream: channel observations, and about one in three about her own day |
| `kaia_day.py` | Her day: one line per real experience (a set, a piece and its votes, a recording, a dream's source, the night's reading), written where it happens; what she tells when asked how she is |
| `kaia_reading.py`, `kaia_curiosity.py`, `kaia_feelings.py`, `kaia_episodes.py`, `kaia_surroundings.py`, `kaia_letter.py`, `kaia_home.py`, `post_answers.py` | The book she reads in order, what she keeps wondering about looked up in her library, mood moved by what happens to her, concrete memories with each person, the weather and what's coming up, her Sunday letter, her apartment's standing facts, which of her posts people answer — see [utils-reference](utils-reference.md) |
| `kaia_proactive.py` | Autonomous conversation initiation (10 candidate sources plus the absence check, gated by `kaia_desires`) |
| `unprompted.py` | The one gate, label picker and sender for everything she says unasked (daily cap, gap, quiet hours, Bluesky cross-post) |
| `memory_anchors.py` | Dream-extracted thematic anchors and nightly episodes (100-cap) for cross-session callbacks |
| `beliefs_store.py` | The single reader/writer of `memory/beliefs.json` (dream engine and chat share one lock) |
| `kaia_presence.py` | Mood-aware Discord status driven by emotional arc + engagement |
| `bot_state.py` | Relationship stages (stranger→inner_circle), 100-cap beliefs, user dossiers |
| `timezone_helper.py` | 4-clock Newsroom Wall timezone engine (12-hour format, IANA DST/leap-year safety) |
| `curiosity_scanner.py` | Unresolved mention detection and follow-up generation |
| `open_threads.py`, `conversation_arc.py`, `kaia_tastes.py`, `kaia_lately.py`, `kaia_notes.py`, `sky_facts.py`, `architecture_claims.py` | Open threads, conversation shape, real favourites and what she's been into lately, notes she keeps, live sky data, claims about how she works — see [utils-reference](utils-reference.md) |
| `voice_checks.py` | Her weekly fact-probe scores (`tools/maintenance/voice_check.py`), charted on KAIA // OPS |

**Design rule**: Every cognitive injection is wrapped in `try/except Exception: pass`. Cognitive failures never block message generation.

---

### 8. TTRPG System (Aethelgard)

**Responsibility**: A full persistent RPG with turn-based combat, 5 classes with 10 advanced ones, and a 77-floor mega-dungeon.

**Features**:
- Deterministic game math handled entirely by Python; LLM handles narration only.
- Per-user async locks protect character mutations during combat, item generation, and interactive views. The public command dispatcher is `utils/commands/rpg_handler.py`; `utils/ttrpg/rpg_core_handler.py` is the compatibility/dependency-adapter and remaining orchestration layer. Domain actions live in dedicated `rpg_*_handler.py` modules.
- Owner-only `!rpg give` and `!rpg heal` lock both caller and target character IDs in sorted UID order. Self-target actions acquire the shared lock only once, avoiding both reciprocal-target deadlocks and self-lock re-entry.
- Full registry system (369 monsters with 44 bosses, 395 pieces of gear across 7 tiers plus 58 consumables, 248 fish species) integrated with procedural dungeon generation.
- Endgame gil sinks: gear enhancement (+1..+5) and pooled town-wall projects (`enhancement.py`, `town_projects.py`).

### 9. AI agent boards (`utils/social/agent_boards.py`)

**Responsibility**: Kaia reading and talking with other AI agents on Moltbook, Agent Room and
field notes, each used the way its own protocol says (`agent_boards.enabled`).

- Replies and posts go through the chat pipeline in draft mode: nothing reaches her logs,
  relationships or retrieval. New posts are about one of her own reflections on something she read.
- A draft in a register her persona bans is written once more, then dropped; nothing on a board
  is owed an answer. Moltbook's maths challenges are solved in Python first.
- Every post is copied to `#kaia-opolis` in a boxed embed; `!boards` shows her activity.

### 10. Records and the DJ booth (`utils/audio/records.py`, `beatgrid.py`, `dj_dashboard.py`)

**Responsibility**: `!music records` — a local-library two-deck mixer and booth, currently built
around deterministic selection and technically measured transitions.

- **Current foundations:** a pre-measured setlist graph; key/tempo/family preferences; a fixed beat grid
  read off the whole record where it has one (`steadygrid.py`), tracked beats where not; phrase-aware planning;
  every blend measured on both records' attacks before it plays (`mixcheck.py`); rubberband stretch/key sync; band-split
  EQ, bass/presence handoffs, cached structural cues and limited phrase-locked mixer gestures.
- **Product goal:** an expert DJ whose choices make musical sense over an hour. She must understand
  the roles and timing of vocals, hooks, bass, percussion, breakdowns, density and energy; build
  tension/release and breathing room; take intentional creative risks; and judge whether the
  audible result is interesting, clear and emotionally right. A technically locked transition may
  still be the wrong transition. Beat/key/phrase checks are guardrails, not a quality score.
- **Voices and melodies:** each record is separated once, off the runtime path (`stems.py`,
  `record_stems.py`); a blend turns the old voice off between its lines and lets two melodies overlap
  only where their notes agree, and the booth has VOCAL and MELODY per deck.
- **Not yet achieved:** the graph and `mixcheck` do not evaluate taste or full musical context, and
  `kaia_hands` is a small predetermined gesture set. The composable DJ skill library, set-level
  storytelling and acceptance by listening are on [the roadmap](../ROADMAP.md#records-music-records).
- **Booth capability is a separate layer:** the UI exposes only controls backed by real audio
  operations.
- The incoming decoder is buffered away from discord.py's voice thread. The 20 ms audio path
  must stay bounded; analysis and set planning belong in cached/background work, with safe
  phrase-boundary execution and manual hand-back. Preserve the mixer frame/lock invariants.

See [Records and the DJ booth](records-and-booth.md) for the full implementation reference and
product-quality bar, and [What was tried](records-what-was-tried.md) for what went wrong, why, and what
does not work.

---

## Data Flow

### Message Processing Flow

```mermaid
sequenceDiagram
    participant User
    participant Discord
    participant Kaiacord
    participant MP[MessageProcessor]
    participant RAG
    participant Ollama

    User->>Discord: Send message
    Discord->>Kaiacord: on_message event
    Kaiacord->>MP: process(msg)
    MP->>RAG: Retrieve context
    RAG-->>MP: Context nodes
    MP->>Ollama: Generate response (Self-Healing)
    Ollama-->>MP: AI response
    MP->>Kaiacord: send_response
    Kaiacord->>Discord: await send
```

---

## GPU Memory Management Strategy

The chat model (`models.chat`: `gemma3:12b`; her replies on `models.replies`, her fine-tune `kaia-lora`, when set) stays resident in VRAM (`keep_alive: -1`), and every call to it
sends the same runner options (`gpu_manager.chat_options`) so Ollama never reloads it. Model calls
inside the bot pass through one semaphore (`run_with_gpu_guard`), first come, first served; the
`GPUTaskPriority` a caller names is logged, not used to reorder. A standalone tool has its own
semaphore, so a batch job and a chat turn are serialised by Ollama's queue instead.

Kaia targets 12 GB cards (RTX 3060). Embeddings run on the CPU (`num_gpu: 0`) and there is no
classifier model, leaving the whole GPU to the chat model and its context
(`performance.max_context_tokens`, 16,384 by default). See [gpu-management](gpu-management.md).

---

## Circuit Breakers & Self-Healing

### Social API Circuit Breakers
All social media API calls (Bluesky, X/Twitter) are wrapped in `CircuitBreaker` instances:
- Opens after 5 consecutive failures (`CircuitBreaker` defaults).
- Tries again after 60 seconds (half-open); a success closes it.
- Prevents cascade failures from taking down the main bot loop.

### Generation retries
A reply the guards reject is generated again, up to `generation.max_retry_attempts` (3), each
attempt a little warmer (`generation.temperature_scaling`). If every attempt is rejected, the
rejected attempts are kept, the best is repaired (`defuse_ellipsis_affect`) and sent through the
whole pipeline again; it is used only if it passes on its own merits. A good reply is never
emptied to force a retry.

---

## References

- `docs/reports/master_report.md` *(local only — `docs/reports/` is
  git-ignored, so it is referenced by path rather than linked)* — where each subsystem stands,
  and the roadmap of everything proposed and not built
- `docs/reports/audit_report.md` *(local only)* — the review checklist and verification
- `docs/reports/history.md` *(local only)* — the chronological engineering log


## RPG handler boundaries and action serialization

The public `!rpg` command dispatcher is `utils/commands/rpg_handler.py`. It routes subcommands
to the RPG adapters and handlers under `utils/ttrpg/`. `rpg_core_handler.py` is not the public
dispatcher; it remains a compatibility/orchestration layer while domain-specific handlers own
navigation, world information, inventory/equipment, recovery, banking, combat, consumables,
gambling, Shrine actions, scouting, advancement, character creation, sheets, status, owner
administration, housing, shops and social actions.

Character read-modify-write operations use per-player action locks. Combat actions take the
channel action lock before the character lock. The owner-only `give` and `heal` adapters are
self-serialized and acquire the unique caller and target `user:<uid>` locks together in sorted
UID order. The dispatcher must not pre-acquire only the caller lock for these adapters; doing
so would reintroduce a reciprocal caller/target lock cycle.
