# Dashboards

Three views show what Kaia is doing: the terminal dashboard in the bot's own process, **KAIA // OPS**
(a read-only browser view in a process of its own), and the **DJ booth** while records play.

## The terminal dashboard

A live curses view in the style of `btop`: system load, the bot's state, her cognitive layers,
retrieval health and the elevated log. It runs when the bot is started in a terminal. With
`--no-gui` or `KAIA_DASHBOARD=simple` (as the user service runs it) the bot runs without it and
logs to the terminal; KAIA // OPS shows the same information from outside the process.

### Layout

The top half is three columns: system health, the bot's state, and her cognitive layers.

**SYSTEM STATS** (left, 35% of the width): hardware use.
- **CPU**: Total processor load percentage.
- **RAM**: Free and utilized system memory.
- **GPU**: NVIDIA graphic card utilization.
- **VRAM**: free and used video memory (what decides whether the chat model fits).

**BOT STATUS** (middle): the bot itself.
- **Ollama Status**: Shows green online (`🟢 ONLINE`) or red offline indicator.
- **Active Model**: The model on the card now: the one that writes her replies (`kaia-lora`, or `gemma3:12b` without a fine-tune), or `gemma3:12b` while she works on something else.
- **Uptime**: in minutes.
- **Messages**: Number of processed Discord messages since initialization.
- **Dreams**: Number of nightly dream summaries processed.
- **Files**: Total indexed document count across vector stores.

**COGNITIVE PIPELINE** (right): her inner state.
- **Active Beliefs**: Current belief count loaded from `beliefs.json` (100-cap).
- **Memory Anchors**: Count of active episodic memory anchors (100-cap).
- **Relationships**: Count of active user relationship affinity logs in `memory/relationships/`.

### Retrieval health and the log

**RAG health**, below the columns on the right: the last retrieval's confidence and node
count, a running coherence average, the index size, the log file's size, the number of indexed
files and the dream count.

**The live log** (bottom half):
- **High-Visibility Elevation**: While standard `DEBUG` logs are suppressed, elevated operations (inner monologues, dream summaries, belief shifts, scraper stages, proactive checks, and emotional arc updates) are logged as `INFO` or `WARNING` to stream directly to this panel.
- **Color Coding**: Distinct ANSI color profiles for log levels:
  - `INFO`: Cyan/White text.
  - `WARNING`: Yellow text (e.g. hallucination warnings).
  - `SUCCESS`: Green text.
  - `ERROR`: Red text.
- **De-duplication**: Automatically collapses sequential duplicate messages and displays a repeat count to conserve screen space.

### Controls

| Key | Action |
| :--- | :--- |
| **Q** | Quit the dashboard (and shut down the bot gracefully) |
| **C** | Clear the live log and the alerts |
| **S** | Save the bot's stats (`stats_tracker.save_stats`) |
| **H** | Show this list; any key closes it |

Every frame is drawn from a fresh snapshot, so there is no refresh key.

### Implementation

**Interface:** `utils/infrastructure/monitoring/btop_dashboard_v2.py`.
Runs inside curses' alternate screen buffer to preserve shell history. Updates are managed thread-safely via curses' window locks.

**Metric poller:** `utils/infrastructure/monitoring/stats_poller.py`.
Runs a background loop fetching system diagnostics. Once a minute it also reads:
- `memory/beliefs.json`
- `memory/anchors.json`
- `memory/relationships/` directory
- `memory/stats.json` (persisted message and response-time stats)

**Stats tracker:** `utils/infrastructure/monitoring/stats_tracker.py`.
Provides thread-safe helpers (`StatsTracker.increment_messages()`, `record_response_time()`, `set_stat()`) for the bot's counters.

## KAIA // OPS

A read-only admin view in a browser window of its own, served on `127.0.0.1:47433` by a separate
process, so a page load never touches the bot's event loop or the voice thread:

```bash
venv/bin/python3 tools/maintenance/kaia_admin.py              # serve and open the window
venv/bin/python3 tools/maintenance/kaia_admin.py --no-window  # serve only
```

(`d` in `scripts/kaia-tools.sh`.) It reads what the bot writes — the log, `memory/`,
`knowledge_base/`, Ollama, the journal and `/proc` — and has cards for her mood, beliefs, anchors,
relationships, monologue, generation and voice (with her weekly fact-probe scores), the corpus and
index, her unprompted posts and which of them people answer, social and the agent boards,
radio, records, art, Aethelgard and the machine. HER PI shows her nights at [her own computer](../../tools/lab/README.md):
each step and what came back, her note, and the programs as she left them. Every card names its source and has a table of
the rows behind it. The bars for her needs (social, intellect, creative, rest) are full when she is
content and run down as she goes without. The only thing it runs is the read-only diagnostics on its CHECKS tab, when
clicked. It logs to `logs/kaia_admin.log`, never to the bot's log.

**Changing it.** `utils/admin/logscan.py` parses the log; `utils/admin/sources.py` reads state, each
reader cached on its files' mtimes. The log is followed by line number, and a rotation starts the
numbers, and the view, again. Nothing is drawn that was not read, and SQLite opens `mode=ro`.
A new reader goes in `sources.py` and `server.READERS` with a test on a synthetic tree; check a
page by driving it headless.

## The DJ booth

Separate from the terminal dashboard: while `!music records` plays, a desktop window (GTK/WebKit,
drawn on the GPU; a browser where that is missing) shows both decks and the mixer live, and both are playable: load a record on the free deck from the crate,
drag to cue it, hear it in the window's PHONES, ▶ to start it synced, and mix with the faders. See
[commands](commands.md#music) and `music.dj_dashboard`.

A set asked for while Kaia is still starting up, or reading new documents, waits: the window opens on
its idle page with a load bar, and Discord shows the same progress. The music starts when that is done.

The record on air also shows in the desktop's own media controls (Plasma's, a now-playing widget, a phone through KDE
Connect), with its cover, and next and pause there do what the booth's buttons do. A player that was already running
keeps the controls until it is paused.

The booth's lock, meters and timeline report technical synchronization and the mixer's actual
state; they do **not** grade whether a transition is musically good. The deck surface now has
memory/hot cues, counted beat loops and momentary **SLIP** roll pads, plus a separate **AUDIO FX**
row for the real master echo.
The header **FX** pill still controls visual booth effects only; it is not an audio effect.

To perform a slip roll, press and hold one of the **SLIP** pads (1, 2, 4 or 8) on the
on-air deck. The repeated, counted phrase plays while the underlying record keeps advancing;
release the pad to blend straight back to the live playhead. The selected PFL deck follows the
same roll. The roll arms for the next counted bar, so it is not an instantaneous scratch or a
persistent loop. Its hold is capped at 12 seconds as a safeguard if the browser loses the release
event. Slip rolls are manual performance controls, not yet a technique Kaia schedules herself.

To use the master echo, choose a TIME subdivision (½, 1, 2 or 4 beats), set FB (feedback, capped
at 0.65) and WET (effect level, capped at 0.50), then click **ECHO OFF** to turn it on. The delay
locks to the current on-air playback tempo when enabled. While active, you can adjust feedback
and wet level; the beat subdivision stays locked until the effect has fully released. Clicking
**ECHO ON** closes the input gate and lets a finite tail decay. The button reports **ECHO TAIL**
during that release. **KAIA MIX** cancels the tail immediately and hands the mixer back to Kaia.
The effect is on the program/master path: the headphone MASTER leg hears it, while the
independent PFL CUE leg remains dry.

To set a persistent pitch ride, move the **TEMPO** slider on the on-air deck between −8% and
+8%. It changes tempo and pitch together, ramps over eight rendered frames, and updates the
reported BPM and remaining-time clock. The selected PFL decoder follows the same rate whether
PHONES was selected before or after the ride began. Return the slider to 0.0% to restore the
synced/base rate. The pitch fader is distinct from the platter's temporary jog bend and is
available only while the on-air deck is playing without a transition, loop, slip roll, jog hold
or pause owning it. It is also locked while the tempo-synced master echo is feeding or its
bounded tail is releasing, because the echo delay stays fixed until that tail clears.

To give the on-air record a temporary jog nudge, rotate the on-air deck's platter clockwise
to speed it up or counterclockwise to slow it down. A half-turn from the starting point reaches
the ±8% limit; returning toward the starting point moves the rate back toward the current pitch-fader setting. Release
the platter to ramp back to that persistent setting over eight rendered frames. The nudge
changes playback speed and pitch together and resumes from the source position reached during
the gesture. The selected PFL cue follows the same rate. The free deck's platter remains a cue
scrubber, not a live pitch control.

The nudge is available only on an on-air playing deck while no transition, loop, slip roll or
pause owns it. It is momentary, not a permanent pitch slider or an autonomous Kaia skill. A
10-second whole-hold safety cap forces a return to normal speed, including when the platter
crosses its centre without being released; the browser also releases the gesture on pointer
cancellation, window blur and page hide. If the booth later shows **JOG RELEASE** (for example,
after a reload lost the original pointer state), tap the platter once to acknowledge the engine's
completed safety return and re-arm jog control.

This is one human-operated echo effect, not a full effects bank or an autonomous Kaia skill.
Further performance effects and physical headphone/device acceptance are on
[the roadmap](../ROADMAP.md#records-music-records). The browser gesture coverage says nothing about
Kaia's musical decisions: technical tests do not prove that a transition sounds good.

**VOCAL** and **MELODY** on each deck turn that part of the record off and on. They work for a record
that has been separated (`tools/maintenance/record_stems.py`, once, on the CPU); for one that has not
they are greyed out and the record plays whole.
