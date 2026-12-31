# Radio, the scanner and KAIA//RX

How Kaia listens: shortwave through other people's receivers, a local RTL-SDR at night, and KAIA//RX, the page that
shows what the receiver is doing. The commands are in the [user guide](../02-user-guide/commands.md).

**Read this before changing anything under `utils/radio/`, `assets/rx/` or `assets/kaia-avatar/`.** Those files, and
this page, are shared byte for byte with the standalone KaiaRX repository (`CLAUDE.md` §1), so a change here must keep
working without the bot. Most of the rules below come from something that broke, and the numbers were measured here.

## Rules that hold everywhere

- **Kaia never transmits.** Whatever is plugged in, any push-to-talk line stays unused.
- **She is a guest on other people's servers.** eam.watch and Priyom are read through undocumented JSON: at most one
  poll every `radio.poll_hours` (6 by default), one request at a time, with the identifying User-Agent in
  `utils/radio/fetch.py`, through `public_only_connector`.
- **An answer in an unexpected shape raises `FeedError`,** and the command says so. It must never become an empty list,
  which reads as "no traffic".
- **Nothing claims to decode an EAM or a number station.** They are encrypted.
- **Radio history lives in `memory/radio/`,** never in `knowledge_base/`: it is noise to retrieval.
- **Local repeaters, nets and streets are facts about one place.** They live in config and `memory/radio/`, never in code
  or a tracked page.

## Shortwave: scheduled listening

`utils/radio/watch.py` records public KiwiSDRs on a schedule through `kiwirecorder`, which
`tools/maintenance/fetch_radio_assets.py` fetches into `assets/kiwiclient/` (never vendored: it has no licence file and
GPL parts). The audio is band-passed, transcribed on the CPU by faster-whisper `large-v3`, and read by
`phonetic.parse`, which merges the readbacks and writes `?` where they disagree.

- **Take little.** Pick a receiver with a free slot and no time limit, hold the slot only while a job or `!radio` needs
  it, and listen to one thing at a time.
- **A scheduled listen is done only when it completed** (`watch._run_scheduled`). `run_job` returns `None` for "could not
  run": no kiwiclient, no free receiver, or every receiver failed. Marked at launch, a busy receiver cost a station its
  whole day.
- **A recording that came back in pieces is one broadcast** (`watch.stitch`): a reconnect starts a new file. Squelched
  files stay separate, because each is a transmission.
- **A number-station recording is kept only for speech or a keyed tone** (`watch.keyed_tone`): prominent within the
  recording's own passband, and switching on and off. Measured against the whole speech band, a narrow CW filter makes
  pure static look tonal, and a steady carrier passes as a tone.
- **Accuracy is measured, not claimed:** `watch.cross_check` compares with eam.watch's human copies.
- **Keep the model and the filter.** Small and medium Whisper, raw audio, and the voice-activity filter all
  invented text on shortwave. Rerun the comparison before changing any of them.

**Receivers are judged by what they sent, not by the directory.** `kiwi.py` keeps `memory/radio/kiwi_health.json`, fed by
every recording, S-meter reading and live stream:

| What came back | What happens |
|:--|:--|
| Digital silence on an unsquelched recording | That receiver is benched on that frequency for 14 days. Some mute a frequency for API clients while their S-meter still reads it |
| A refusal, an early stop, an empty S-meter | The host is benched for 6 hours, doubling |
| A squelched recording with no openings | Nothing: that is a quiet band |

`choose()` skips benched receivers and ranks one that has worked before 6 dB up.

## The local scanner

`scanner.py`, `waterfall.py`, `ledger.py` and `dongle.py` drive an RTL-SDR on this machine. During `radio.local.hours` it
hops the voice bands (a pass takes about 3 seconds), holds on what stands out, records it, and files it as voice, data,
carrier or noise in `memory/radio/local_ledger.sqlite3`. `radio.local.nets` pins it to one channel for a net's window.

### Finding a transmission

- **The plan covers every channel.** `waterfall.hop_plan` tiles each band and moves slice centres off the seeded and
  configured channels. A fixed plan missed 5 of 7 test transmissions: its centres sat on repeater outputs, and there were
  gaps between slices.
- **What counts:** 10 dB over the bin's own rolling floor, or 16 dB on first sight. Triggers and holds also subtract the
  slice's median rise, because a household noise source lifts whole slices by 10 dB, and holds on hiss keep the floor from
  adapting.
- **A hot bin is read again at once** (`_visit`), not a pass later.
- **A hold records the rest of its slice too** (`_sides`, two at a time): the dongle sees 1.92 MHz while it waits for a
  reply. Together with the second read and the habits below, two simulated busy nights caught 102 of 179 overs instead of
  88. The limit now is following a conversation, which keeps the receiver on one slice.
- **Keep `COOLDOWN_S` short** (3 s). At 30 seconds every reply was missed.

### Is there a carrier, and is it a voice?

- **The carrier is measured against a fixed hiss level.** An FM discriminator reads phase, so an empty channel gives the
  same hiss at any input level (`waterfall.HISS_DB`, pinned by a test). A frame 6 dB under it has a carrier. A recording's
  own tail is no reference: a hold cut off at its limit has none.
- **Measure a catch over `carried_audio`.** Its tail and gaps are hiss, which has the shape of digital data.
- **`voice_like`** wants the voice band swinging under a carrier that quiets the hiss by 10 dB and holds steady. A weak
  carrier fading in and out swings as well.
- **Packet radio is told by its tones** (`waterfall.is_packet`): the Bell 202 pair, 1200 and 2200 Hz, in at least 45% of at
  least 10 carrier frames. Real packets measure 52–62%, voice at most 36%, hiss 0%. They are filed as data before Whisper
  is asked.
- **A catch is filed where its carrier is** (`waterfall.carrier_freq`): the centre of the power summed while it was keyed.
  The trigger's peak moves by kilohertz with a voice, and gave busy channels a shadow row 6.25 kHz up. Cooldowns stay
  on the trigger's frequency, and a tuned channel is filed where it was tuned.
- **Under 0.1 s of carrier is noise:** not transcribed, not clipped, not a channel. A channel configured `mode: digital` is
  exempt.

### Following a conversation, and letting go

| Case | What the watch does |
|:--|:--|
| A voice | Stays on the channel and records each reply into the same catch until `FOLLOW_IDLE_S` of quiet (15 s), `FOLLOW_MAX_S` at most (300 s). A reply with no carrier under it ends the follow |
| A hold that runs the whole minute, and is speech | Still followed: a linked repeater keeps its transmitter up through a conversation |
| A whole minute that is not speech | A constant carrier: ±75 kHz is locked out for 30 minutes, doubling at each return up to 4 hours |
| A pulse train (short bursts, squelch never open within `PULSED_DECIDE_S`, 4 s) | Released, and its channel left alone for 5 minutes, doubling. `mode: digital` channels are exempt |
| RF with under `STATIC_CARRIER_S` (0.1 s) of FM carrier | The same lockout. With the plain cooldown one such frequency was held 750 times in ten nights |

- **The lockout's reach is measured.** Over 30 nights half of the returning carriers were 45 kHz or more from the earlier
  hold, and the reach hid about 4 voice catches in 2,012. A channel with voices lately (`ledger.voice_channels`: three in
  30 days) is therefore locked out only by a carrier on that channel itself (`Watcher._locked_out`).
- **Habitual data is noted, not held** (`ledger.habitual`, `Watcher._habit_holds`): a channel heard 30 or more times in a week,
  briefly and never with a voice. Its bursts are written as `seen`: hits and hours count, but there is no audio and it is
  never a "catch". A burst longer than its usual longest is held, and so is every fortieth (`SAMPLE_EVERY`). Configured
  channels and priority bookmarks are never treated so. Skip the skirts of a rejected peak too, or each burst is held
  7.5 kHz off.

### What is kept

- **Only what is worth hearing keeps a clip:** a voice, a net, a Morse ID, a reply too short to call a voice
  (`scanner.short_reply`), and a speech-like carrier Whisper was *not asked* about. Asked and hearing nothing, it is not
  speech. A Morse ID (`scanner.morse_id`) is kept once per channel in six hours. Clips rotate at 300, so a junk clip pushes
  out a real one.
- **Speech has its own allowance.** What passes `voice_like` spends `SPEECH_PER_NIGHT` (400), everything else
  `TRANSCRIBE_PER_NIGHT` (60), which finds a channel's first words. With one shared 60, the night's dispatch went in as
  carriers from about 01:30.
- **The band notebook** is written after every watch (`tools/maintenance/band_notebook.py`, into the git-ignored
  `docs/reports/reference/local_band_notebook.md`). It identifies what it can from the clips there are and keeps its "My
  notes" section as written. Data keeps no clip, so a data channel is described by its timing alone.
- **Bookmarks are a person's** (`bookmarks.py`, `memory/radio/bookmarks.json`). `priority` lowers the gate there and `ignore`
  removes it; nothing else ignores a channel on anyone's behalf. Gqrx's `bookmarks.csv` can be imported (yours win) and
  exported.
- **`interest.py` ranks and sorts, and hides nothing:** words, new or rare channels, unusual hours and urgent words, and
  channels as talk, data, timer (`ledger.period_of`) or carrier.

### Turning speech into text

- **One place decides** (`scanner.hear`, used by the scanner and by `ledger_repair.py`): a strict pass; then a plain one if the
  catch is speech-like; then, only if both heard nothing, any language without a prompt, counted from
  `ANY_LANGUAGE_MIN_WORDS` (6) up. Forced English returned nothing for Spanish conversations.
- **Only segments Whisper scores as speech are kept** (`transcribe.transcribe_speech`). On bare FM static it invents text,
  such as subtitle credits in another language.
- **It hears the carried audio with the band's vocabulary:** `speech_audio` (the carried runs, padded, 0.3 s apart) and an
  `initial_prompt` for the band (`prompt_for`). **Keep the prompts word lists.** Example sentences were copied into
  transcripts, and the dispatch list rewrote a ham conversation.
- **`looks_like_speech` drops repeated filler** but lets an address read twice through.
- **The model runs in int8** (`transcribe.COMPUTE_TYPE`), 2–10 s of CPU a catch. float32 read 29 of 37 street names
  against 27 and held about 6 GB all night, which matters more.
- **Not measured yet:** voices on ham repeaters. NOAA Weather Radio scored every sentence that is in the printed text.

**Dispatch street names are put right against a local list** (`streets.correct`, through `scanner.fix_streets`; ham bands are
left alone). `tools/maintenance/fetch_street_names.py "<area>" --write` builds `memory/radio/streets.json` from
OpenStreetMap, and without it nothing changes. A name the list lacks, right before its type, becomes the one street of
that type it sounds like. Each limit comes from reading every change over 659 real transcripts:

- never an English word, a direction or a type word, and never a fix of spacing only;
- sound skeleton at least 0.8, the mean of sound and spelling at least 0.79, and the same number of syllables;
- a known tail ("Hill") blocks only a fix of a different length;
- single-word fixes need nltk's word list. Without it, only phrases are fixed.

### Listening along

- **Listeners hear a transmission, never the sweep.** Nothing is sent while hopping. A hold reaches the monitor and a
  listen-along through `waterfall.Squelch`, which opens where a carrier ran `OPEN_S` (0.4 s) and delays the output by as
  much, so an over is heard from its first syllable.
- **A tuned channel uses `LiveSquelch`** (open on the second carried frame, no look-ahead): 127 ms from key-up to sound
  instead of 613.
- **SQL OPEN** (`scanner.set_squelch_open`) plays a tuned channel continuously, hiss included; AUTO plays only what keys up.
- **What waits to be heard has a limit** (`waterfall.BACKLOG_BYTES`, 64 MB). Past it a catch is noted without its audio, and
  the log says how many. The night's summary waits up to half an hour for the last ones.
- **Each listen-along has its own queue** (`scanner._along_audio`, one per server, bounded, the oldest chunk dropped). A shared
  queue split the stream between two listeners.

## The dongle and its processes

- **One dongle, one holder.** `rtl.DEVICE` is held by the watch. A live listen sets `rtl.YIELD`, and the watch gives it up
  within a hop. A process outside the bot holds the device where `rtl.DEVICE` can't see it, and the bot's watch then
  fails "busy" and waits 15 minutes: stop any run by hand before a net or the nightly hours.
- **The watcher is a forked child with its output on `/dev/null`.** librtlsdr prints from C straight to the terminal,
  beneath Python's logging, and destroyed the dashboard. Fork, not spawn: spawn imports the whole bot again.
- **Every process that holds the dongle dies with the bot.** The bot leaves by `os._exit`, which skips multiprocessing's
  cleanup, so `child_main` and `rtl.open_stream` arm `PR_SET_PDEATHSIG`.
- **A wedged read ends the watcher, never the handle.** `rtlsdr_read_sync` can't be cancelled. If a `Stream` reader does not
  stop within 10 s, `close()` returns False, no further C call is made on that dongle, and the watcher exits with
  `StreamCloseTimeout`; the end of the process releases the device.
- **librtlsdr through ctypes, not pyrtlsdr,** which needs a function the distribution's library does not export.
- **A hold and a tuned channel read through a `Stream`;** hopping reads inline after each retune. `rtlsdr_read_sync` keeps
  nothing between calls, so work done between inline reads lost 22% of the audio.
- **Demodulate with state** (`Decimator`, overlap-save). Chunk by chunk without it, there was a click at every read. Chunked
  output equals one-shot output.
- **The crystal error stays under a kilohertz** here (about +2 ppm), so `radio.local.ppm` can stay 0.
- **discord.py needs a real file for FFmpeg's stderr.** `subprocess.DEVNULL` is an int, and it crashes on every play.

## KAIA//RX

`!scanner dash` opens it (`rx_dashboard.py`, `rx_scope.py`, `assets/rx/`); nothing opens it at night unasked. **It draws what
the watcher measures and nothing else.**

### The picture

- **Where it comes from.** The child sends each slice's spectrum and each pass's lockouts on a queue with `put_nowait`, so
  a missing reader drops frames instead of blocking the sweep. The spectrum is smoothed over two bins; the trigger keeps
  its 12.5 kHz smoothing. `rx_scope` lays the slices into one panorama per band, relative to each slice's median.
- **A band's panorama has `span / COL_HZ` columns** (about 2.3 kHz each, `MAX_COLS` at most). A fixed 2,048 zoomed to blocks.
- **Band waterfalls move once a pass and only then.** On one channel (a hold, a tune, a net) the child sends every bin and
  `rx_scope` keeps that slice as the TUNED span, the last of `bands`. A hold that moved band rows made the page lurch and
  blink.
- **The span stream** (`/span`) is binary, a row the moment the watcher makes it: 8,192 bins of 293 Hz, 30 rows a second,
  quantised in the child on `waterfall.DISPLAY_*`.
- **The overview** lays every band side by side in one row (`OV_COLS`, max-pooled so a carrier survives). The dial shows it
  while sweeping, with her needle across it, and eases into the TUNED span on a channel (FOLLOW KAIA; a zoom or drag hands
  the view to you).
- **Waterfalls are WebGL2 ring textures** (`Falls`), which WebKitGTK runs. Spectrograms (`spectrogram.py`) are drawn once
  beside a clip and pruned with it. Kaia herself is the [shared avatar](avatar.md).
- **The top row has a fixed height** and her line is clamped: a row sized by its text squeezed the waterfall every few
  seconds.

### Tuning and scanning

- **A tune is a command, never a restart.** The running child takes `tune`, `scan`, `gain`, `habits` and `marks` on its
  `control` queue (`Watcher._poll`, checked between hops and at every read of a hold). `scanner.tune_now` and `untune_now`
  send it from the page's thread, and `_watch` sends what nets, expiring tunes and the hours ask for. Inside the current
  span (`IN_SPAN_HZ`) only the demodulator moves. From scan to tuned takes 104 ms, in span 34, to another band 180.
- **A tuned channel is held, recorded and filed** exactly as the scan would.
- **Only an idle dongle starts a watch for a tune,** one start at a time (`_restart`): a click during one only marks it to look
  again, so a burst of clicks ends on the last. Every watch registers its stop in `_stops`, a restart stops them all, and a
  stopping watch frees the dongle before its last transcription.
- **▶ SCAN** (`scanner.start_scan`) runs the sweep outside the nightly hours, for as long as asked and only while a page is open
  (`DASH_GONE_S`; the page's stream calls `seen_by_dashboard`).
- **MONITOR is one stream per press:** off is silent, two quick tunes do not start two, and a stream that ends unlights the
  button.

### The window

- Every launch (`open_window`) bumps `launch` in the page's stream, and an open page reloads when it changes: the window
  is usually reused.
- **It works on a phone.** The layout fits narrow screens and the canvases' resolution is capped. Touch drags and taps like a
  mouse, the wheel zooms the dial, and pinch zoom is left to the browser.
- **It costs nothing hidden.** Redraws follow the data (25–30 frames a second) and respect reduced motion. A hidden tab stops
  its drawing and its streams, and a visible one starts them again only after the old reader has gone, so `/span` never has
  two.
- `!scanner history` lists voice and data and folds bare carriers into one line; every catch is in the page's LOG tab.

## Checking a change

| To check | Use |
|:--|:--|
| Coverage, holds, follows, lockouts | `test_local_scanner.py`: the real `Watcher` against a simulated dongle and clock. Never judge coverage by reading the plan |
| The page | `tools/maintenance/rx_preview.py`, the real watcher on a simulated sky; `--real` on the real dongle, only while the bot's scanner is idle |
| The page on a phone and in a hidden tab | `tools/tests/browser/test_rx_dashboard_responsive.py`, in Chromium |
| The real receiver | `tools/diagnostics/scanner_hardware_check.py`, against NOAA Weather Radio, outside the watch hours |
| What is already in the ledger, after a rule changed | `tools/maintenance/ledger_repair.py`, a dry run unless `--apply` (`--clips` judges clips again, `--streets` fixes names) |

## The Quansheng UV-K5

`tools/maintenance/uvk5.py` reads the handheld over its programming cable: it finds the port, the firmware and bootloader
version, and makes an EEPROM backup (calibration is at 0x1E00–0x1FFF; take one before any flash). It is read-only, and
nothing in the bot uses it. The radio demodulates one channel inside itself and sends no IQ, and the cable carries no
audio, so it can't feed the scanner or KAIA//RX.
