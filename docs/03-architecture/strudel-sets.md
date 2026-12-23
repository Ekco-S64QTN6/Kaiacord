# Strudel sets (`!music on`)

Kaia joins a voice channel and plays a live-coded set in [Strudel](https://codeberg.org/uzu/strudel).
No language model and no GPU are involved, so a set is safe beside a conversation. Mixing the local
library is a different engine: [Records and the DJ booth](records-and-booth.md).

The files here are shared byte for byte with the standalone `KaiaStrudel` repository (CLAUDE.md §1).

| File | What it does |
|:--|:--|
| `utils/audio/tracks.py` | The arranged-track engine: a form, parts, per-bar automation, `check()` |
| `utils/audio/strudel_patterns.py` | The fourteen genres, each one track |
| `utils/audio/dj.py` | Her choices: genre from mood and hour, tempo from arousal, requests |
| `utils/audio/strudel_session.py` | One session per server: the engine, the voice connection, the clock |
| `utils/audio/strudel_engine.py` | The browser, the null sink and the capture |
| `utils/audio/strudel_source.py` | Hands 20 ms frames to discord.py |
| `utils/audio/levels.json` | The measured loudness correction of each part |

## How a track works

- **A form.** Dance tracks run intro, groove, build, drop, breakdown, a second build and drop, and an
  outro. Lofi, trip-hop, dub, Berlin school and ambient have calmer forms of their own.
- **Every part is in the program from bar one.** Each carries a per-bar mask saying where it sounds and
  per-bar automation: a filter opening through a build, a snare roll doubling its rate, a riser's gain.
  A dance track has its kick, bass and a groove in bar one, and a test holds it to that.
- **Builds lead into drops.** The roll and the riser run through the build, the kick cuts out for the
  last bar or two, and a crash lands on the drop.
- **It keeps its place.** Sequences are rotated to an anchor on Strudel's own clock, so a new program (a
  request, the next pass) goes on from the bar it was at. The next pass moves the key and the figures.
- **An energy curve.** The whole mix rides a level per section. The kick and bass dominate every
  section's loudness, so without it a drop measures barely louder than the groove before it.

## Kaia as the DJ

- With no genre given she reads her mood as a feeling word, picks a genre that fits it and says why.
  After midnight she keeps to the late ones.
- Her arousal moves the tempo by up to 3% either way.
- A request (`!music darker`, `faster`, `drop`, `more bass`, `no drums`) edits the parts that are playing
  and never the arrangement. A test runs every request against every genre.
- When a set ends it goes into the channel's history and her day's record.

## Levels are measured, not guessed

`tools/maintenance/audition_tracks.py` plays tracks through the real engine and records the output:

```bash
venv/bin/python3 tools/maintenance/audition_tracks.py                             # every genre: parts, then sections
venv/bin/python3 tools/maintenance/audition_tracks.py --genre techno --calibrate  # write levels.json for one
venv/bin/python3 tools/maintenance/audition_tracks.py --sections-only --demo DIR  # a build-to-drop clip per genre
```

`--calibrate` solos each part, compares its loudness with the target for its role (`ROLE_DB` in
`tracks.py`) and writes the correction. It is applied after `gain`, so a request that changes `gain`
does not undo the balance. **Run it again for any genre whose parts change.** A part it reports SILENT
is broken.

## Rules learned from silence

A Strudel pattern that fails does not raise. It plays silence, or keeps playing the old program.

- **No event longer than a bar.** `<a b>/2` or `.slow(2)` on a trigger is locked to absolute cycles, and
  one that starts in a masked bar never sounds. `tracks.check()` rejects it; write `<a a b b>`.
- **Sample addresses go in single quotes.** Strudel reads a double-quoted string as mini-notation, so
  `samples("github:…")` is an error that leaves the previous program playing.
- **Errors are collected** from the browser's console, and `play()` returns False on one.
- **Sounds are warmed up.** Soundfonts and samples load on first use and would drop the first bar, so
  every one is played once, inaudibly, when the engine starts.

## The capture chain

```
assets/strudel/player.html (local server)
  → Chromium through Playwright, its audio on a PipeWire null sink
    → ffmpeg captures the sink's monitor
      → StrudelAudioSource → Discord voice
```

Three things here look like bugs and are not:

- **The browser runs with a window.** Headless Chromium emits pure silence although the routing looks
  perfect. The window is parked off-screen unless `music.show_window` is on.
- **Programs are applied by clicking a real button.** Playwright's `evaluate()` is not a user gesture:
  it reports success and produces nothing.
- **A null sink has no speakers.** `music.monitor_on_speakers: true` plays the set on this machine too.

`PULSE_SINK` is set in Chromium's environment only, never in the bot's.

## Setup and licence

`tools/maintenance/fetch_music_assets.py` fetches Strudel and Chromium; `ffmpeg` and `pactl` must be
installed. Strudel is AGPL-3.0. It is fetched as its own unmodified bundle and only driven from here,
never copied into this repository.
