# Records and the booth: what was tried

What went wrong in `!music records` and KAIA//BOOTH since they were built (2 Oct 2026), what measured as the
cause, what fixed it, and what was tried and does not work. [Records and the DJ booth](records-and-booth.md)
says how the code works now; this says why it has that shape. **Read it before changing how records are
mixed, how the booth draws, or how music starts. Add to it when you learn something, including when what you
tried did not work.** KaiaBooth carries a read-only copy.

Numbers are from this library (347 records until 2 Dec, some 470 to 564 until the 25th, about 1,900 since) on this machine (Ryzen, RTX 3060, NVIDIA,
Wayland).

## The short version, for someone about to change something

1. **Every lock check so far has been wrong in a way its own numbers could not show.** Four in a row reported
   "16/16 bars agree" on blends a listener called terrible. A check measures what it listens to: the next one
   has to be judged in a band it does not use, on real pairs, and then by ear.
2. **Judge a blend by rendering it** through the real `Deck` and `CrossfadeSource` and measuring the two decks
   in what comes out ([how](#how-to-measure-a-blend)). Not from the plan, not from the grids, not from a beat
   tracker.
3. **A beat tracker is a proposal.** Most of this library was made on a computer to one fixed tempo: read that
   off the whole record (`steadygrid`) and use ticks only where there is none.
4. **Silence is not evidence.** A bar with nothing to clash says nothing about whether two records clash.
5. **Short and late is not a mix.** Sixteen beats with everything changing, or a blend over the last record's
   empty tail, is heard as a switch, however well it locks.
6. **The voice thread needs the interpreter every 20 ms.** The meters in this process see lateness; they do
   not see what a listener hears. Nothing heavy runs in the bot while music plays or is about to.
7. **The booth has one thread.** Whatever a frame costs, a hand on the platter waits for.
8. **Passing tests have never once meant it sounded right.** Ekco listening has.

## Mixing: the reports, the causes, the fixes

| When | What was heard | What measured as the cause | What was done |
|:--|:--|:--|:--|
| 2–3 Oct | hard cuts, beats clashing | no beat grid at all, then a grid extrapolated from one place: 70–490 ms off by the drop in half the blends | Essentia's tracker, every beat cached (`beat_ticks.py`); bars counted from bar one, not from accents |
| 3 Oct | onsets ~20 ms early | ffmpeg `atempo` | rubberband (≤ 1 ms on clicks; see *Stretching*) |
| 4 Oct | 8-bar crossfades of unmatched beats | a fallback that overlapped anything | two beats only together when measured to lock; else a clean switch, later the echo-out |
| 5 Oct | a 109 ms flam on a "matched" blend | tracker early on one record, late on the other | `mixcheck`: measure every planned blend bar by bar, move it by the lag |
| 9 Oct | nine in ten transitions were cuts | the check read one spot (a pad outro), and a bar with one kick as a clash; pairs outside the graph were never searched | the search (`find_blend`), alternatives, echo-outs. **Also introduced the fake locks below** |
| 24 Oct | two vocals at once; "slams into whatever is next" | both records' mids at 55% through the blend; her hands killed the bass before every swap | mids staged and handed over at the swap; hands made subtle and rare |
| 31 Oct | "way too jerky" | a one-beat bass swap | equal power across two bars |
| 13 Nov | left mid-verse; vocals over each other | the search took the first lock walking back; a singer's consonants are in the highs | near-the-end first (`NEAR_END_S`), outro and breakdown points (`songmap`), the presence band changes hands with the voice |
| 15 Nov | one rough blend | moved far on one shared kick | `move_refused` |
| 25 Nov | rough on 11 of 16 bars | the agreement share | `music.records_lock_agree` |
| 28 Nov – 2 Dec | nothing audible at all | a lock-file refresh took `davey` to 0.2, which discord.py 2.7.1 cannot drive: every frame encrypted under a key nobody holds, nothing logged | pinned below 0.2 (CLAUDE.md §1). Import success was checked; a listener was not |
| 2 Dec | Modest Mouse into EDM | 233 of 347 genres were "Electronic", and sets asked only whether grids lock | `library.kinds`/`clash`, genres looked up, sets held to their first record's kind |
| 2 Dec | "terrible, waited till the very end"; "abruptly switches the bass from one song to the other" | the five below, together | rebuilt: attacks, evidence, fixed grids, tempo, blend shape |
| 2 Dec | two singers: "you can barely hear the vocals in the background of the coming in track", worst "right on the bass swap", "not even a vocal only issue" | the new singer held at −26 to −36 dB for the whole ride, rising; both melodies up across the swap whatever their notes | stems: a voice or a melody on or off, changed between lines (`stems.arrange`); VOCAL and MELODY in the booth |
| 15 Dec | "still pretty subpar", on blends replayed as planned and locked (13–16 of 16 bars) | the bands could not kill: the split (2nd-order, mids by subtraction) left a low band at zero 6 dB down at 60 Hz, so through the ride the incoming's bass sat 6 dB under itself and for bars after the swap the outgoing's 6–10 dB under; pre-limit peaks at +4.7 dBFS (at −11 LUFS 93% of records peak into the clipper alone); the record after a blend 2.6 dB quieter, its boost capped by its peaks | Linkwitz-Riley crossover (low at zero: −38 dB at 60 Hz, −25 at 90), every frame through it; a limiter in each deck and `TARGET_LUFS` −14; Rubber Band R3; sets walked only through blends judged good (*Choosing records*) |
| 15 Dec | "a bit meh" (into *Shooting Stars*); "an odd choice" (a techno remix into a 1985 new-wave record); "a huge vibe shift" (*Ready to Go* into *Queenstown*) | the judge did not ask where the incoming's bassline drops; a remix sat in its song's family; the walk weighed nothing of how hard a record drives | `bass_landing`; a remix's family from its title; `beatgrid.drive` and `drive_cost` |
| 23 Dec | "it plays the current song's vocals over prodigy and it sounds real bad"; "weird vibe shift" (*Narayan* into *Just For Me (salute Edit)*) | the new singer was let in 9 s before the swap where nobody sang in the old record and the notes "agreed": the notes compared were the two backings', near the swap, never hers, and *Narayan* was drums alone there, 12 dB over her. The edit was filed as drum & bass, so it sat in big beat's family | a new voice never comes in before the swap (`stems.arrange`); the edit filed as UK garage; *Ghost in the Shell [Siro Remix]* in its place (*The Hand That Feeds* and *Colossus* lock there too, and clash once rendered) |

### The five things wrong on 2 December

They are listed because each looked fine alone, and each hid the others.

1. **The check listened to the wrong thing.** It lined up the *low band's* rise. How a kick's low end swells
   differs from kick to kick and with the bassline under it; the knock, the claps and the hats agree with each
   other to 1–4 ms, and the low band was more than 15 ms from all of them in 25–38% of pairs. It reported 0 ms
   for flams, and on Ferry Corsten – Fire → Beachball took a blend that was right and moved it 60 ms.
   *Now:* attacks in three bands (`mixcheck.attack_envelope`).
2. **It counted silence as agreement** (since 9 Oct, `86265965`). Pads over pads was "locked: never two kicks
   at once", and bars with one kick counted as agreeing. Confidence was therefore *inverted*: the emptier the
   overlap, the surer the lock. 39% of the graph's sampled edges had fewer than four bars of evidence, and the
   search, which takes the first lock, learned to wait for a record's beatless tail. That is "waited till the
   very end". *Now:* both beats in at least half the bars, and three quarters preferred.
3. **Tempo was a line through the ticks by number.** One missed beat in a breakdown tilts it: up to 0.3%, half
   a beat over a 64-beat blend. *Now:* the fixed grid; else the spacing the ticks' phases agree on
   (`tick_lattice`); then the bars' own slide (`tempo_error`).
4. **The ticks were on the wrong beat.** On the off-beat hats on about 8% of records; a half-beat slip somewhere
   inside 55 of the 326 fixed-tempo records; and missed or added ticks, each of which moves every bar after it.
   Counting bars from the first strong beat put bar one where the record's arrangement says it is only 59–65%
   of the time. *Now:* `steadygrid` (kick side, bar, phrase), `even_ticks`, and `belongs` as the last look.
5. **The blend had no middle.** Mids held at −14 dB, then mids and bass handed over in the same two bars. A
   64-beat "blend" was hats, then a switch; and 38% of blends were the 16-beat kind, where that switch is all
   there is. *Now:* mids at −9 dB through the ride, a 16-beat equal-power handoff, 16-beat blends only on
   request.

Same 240 random tempo-compatible pairs, before → after: 112 blends → 213; 47 → 202 of them at 64 beats; 66 → 213
with real evidence in them. Rendered through the real mixer and measured in the audio: Fire → Beachball 16 of 16
bars (worst 5 ms), Andromeda → Innerbloom 16 of 16 (3 ms), Bells → Robert Hood 16 of 16 (5 ms), ARTBAT → Throttle
12 of 16 at an outro (4 ms). ARTBAT → Hometown (124 against 118) locks nowhere and is now swapped for another
record instead of being forced.

### What was tried and does not work

Measured on this library; please do not spend the time again without a new idea.

- **Beat side from the kick band alone, at half a beat** — an off-beat bassline is as strong in 50–150 Hz as the
  kick. Too noisy per pair, and per record it slips where the bass changes. It works only as one vote of many
  (all attack bands plus the boom level, over 16-bar stretches of a record whose grid is already exact).
- **Moving ticks onto "the kick" by low-band energy** — one record read −182 ms overall and +43 ms in one minute.
- **Which beat has the clap, from the click band** — no information about the bar: 2 and 4 look alike.
- **Phrases from 16-bar windows or a hierarchy of novelty** — worse than changes over 2, 4 and 8 beats.
- **Counting bars from the first strong beat** — right about 60% of the time (pickups, fills, long intros).
- **The median, or a least-squares line by number, of the tick spacings for tempo** — 1% out (quantised by the
  tracker's hop), and 0.3% out (missed beats). A phase fit over the record's attacks is right to 0.001%.
- **Claiming a bar line where the changes do not clearly favour one** — under `BAR_CLEAR` the two halves of a
  record agree on it 31% of the time (chance is 25%); over it, 90%.
- **Eight-bar phrases from one record's changes** — the halves agree on the phrase (mod 32 beats) about 65% of
  the time even where the bar is clear; the phrase is a preference, never a requirement.
- **Accents on a log-energy onset curve for the downbeat** — wrong beat of the bar on two of three click tracks.
- **A quicker lock by letting clap-less, kick-less bars pass** — that was the fake lock.
- **A bar-by-bar search past a quarter beat** — an off-beat bassline becomes the alignment. (Whole half beats and
  beats are a different question, asked band against band: `belongs`.)
- **Blend length by graph confidence first** — key-compatible steps fell from 88% to 72% (31 Oct); length is one
  part of the rank (`blend_rank`), not its first.
- **Killing the bass before the swap; gesturing into every phrase** — "first five minutes with a mixer" (24 Oct).
- **A 256-beat blend kept up to the end** — it held the old singer up for 64 s past the swap.
- **Reading 124 against 118 BPM as "close enough"** — a 5% stretch is also where rubberband is least accurate.

Not tried: a neural beat/downbeat tracker (Beat This!) for the ~40% of records with no fixed tempo. It needs torch
and a package from GitHub; installing it was refused on 2 Dec and has not been needed since. It would be the next
thing to try for live drums and vinyl, on CPU, off-line, cached like the ticks.

### Stretching

Rubberband places onsets within ±2 ms at small ratios, but 8–27 ms out at ±5% stretch (2 Dec, click tracks). A
small stretch is a better lock than a large one, so a pair within 2% is worth more than one at 5% whatever the
graph says about keys. `atempo` is 20 ms early; its fallback is compensated. Key shifts keep formants
(`formant=preserved:pitchq=quality`, channels together) and move no onset.

Since 15 Dec the stretch runs on Rubber Band's R3 engine (`beatgrid.RUBBERBAND_FINER`): ffmpeg's filter has no
engine option but ORs its integer options into Rubber Band's flags, so the engine bit goes in as the value of
`transients`. On real records against the source timeline its onsets land 1–3 ms from the record's at 0.98, 1.02
and 1.05 and a semitone up, the same as R2; it is the cleaner of the two on voices and held notes, which a key
shift on every other step of a set had made audible. It costs three to four times the CPU: a deck with its stems,
a stretch and a key shift decodes at 3× real time (R2: 5×), stretch alone 15× (40×).

### How to measure a blend

- **Render it.** Build the outgoing as a `Deck` near its end, the incoming as a `Next`, run `CrossfadeSource.read()`
  frame by frame with a pause while a plan is made, and keep each deck's own frames. Measure the *attacks* of the
  two per bar through the overlap (`mixcheck.attack_envelope`), plus band levels of the mix. Then listen to it.
- **First harness error, 2 Dec:** the render measured ~50 ms out, and it was not starvation, ffmpeg's `-ss`
  (exact) or the stretch: it was the low-band estimator. The instrument was the bug it was looking for.
- **Count what a verdict rests on.** `Verdict.kick_bars` (bars with both beats) beside `bars`. A 16/16 with three
  bars of evidence is nothing.
- **Compare on the same random pairs, old code against new**, in a scratch copy; then read what changed.
- **Never swap old code into the live checkout to prove a test fails** — the running bot imports from it (2 Dec;
  a set was playing). Use a scratch clone, niced, after checking `grep -E "now playing|set ended" logs/kaiacord.log`.
- **Dot products start BLAS threads, one per core.** Five graph workers doing it put a load of 50 on twelve cores and slowed
  every one of them (2 Dec); the same line in the mixer would compete with the voice thread. Use `(x * y).sum()` in anything
  the bot runs; `records_graph.py` pins BLAS to one thread a worker.
- **The tick lattice is kept** (`beatgrid._tick_lattice`). Asked again for every place a blend was tried, over an hour-long record
  it took 100 s for one pair, on the plan thread, against a 10 s budget that is only checked between tries (2 Dec). Anything a
  search calls per try is cached or cheap.
- Heavy measurements run `nice -19` and never while a set plays: the full suite with NumPy on every core was one
  of the stalls heard on 24 Oct.

## The booth window

| When | What it felt like | Cause | Done |
|:--|:--|:--|:--|
| 4 Oct | a browser tab, popups, half the mixer zoomed away | pages in a browser | GTK/WebKit desktop windows (`app_window`), pointer capture, no zoom |
| 5 Oct | over half the CPU of a core | a layout read per canvas per frame | cached sizes (`ResizeObserver`), 30 fps |
| 14 Nov | meters out of time and jumpy | timed by the newest *rendered* frame, 250 ms ahead; the avatar drawn on the CPU took three cores from the canvases | `heard`: the frame being handed to Discord; avatar at 6 fps where there is no GPU |
| 2 Dec | jog, selecting and tabs lagging | **software drawing** (`WEBKIT_DISABLE_DMABUF_RENDERER=1`, set always since 4 Oct for a driver error that no longer happens) plus about two hundred `shadowBlur` calls a frame; plus debounced controls, per-frame rebuilds of the crate list, and Nagle's 43 ms on every request | GPU, software only where the GPU window dies at once; glow drawn once and stamped; writes only on change; sends while a control moves; `TCP_NODELAY` |

Measured in WebKit, both decks late in a blend, Kaia on the knobs: 30 → 60 fps, web process 99 → 45%, input lag
median 21 → 4 ms, tab switches 165 → 15–50 ms. It had been 7 fps at 130 ms a click with software drawing. The
variable went unnoticed because the dashboards opened in Chromium until `gst-plugins-good` was installed (31 Oct).
The "window is slow" reports were always one of those causes; measure in WebKit, not Chromium, where it was fast
throughout. The rules that keep it there are in [records-and-booth.md](records-and-booth.md) under *What it costs
to draw*.

**Not to do again:** `mix-blend-mode` over the window (one surface, all redrawn); blurring in a frame loop;
`getBoundingClientRect` after writing the DOM; a debounce on a moving control; a knob turned with pointer lock
(the browser announces "press Esc" each time); a page element whose content can widen its grid column; a check
done by reading the HTML or posting to the server instead of using the page.

## Starting, and the voice thread

| When | What was heard | Cause | Done |
|:--|:--|:--|:--|
| 24 Oct | "super rough on boot" | `Deck.frame()` played silence uncounted while its decoder was behind; a refresh indexed under the set | `DECKS_STARVED`, half a second decoded before playing, refresh deferred |
| 5 Oct | 60–170 ms gaps fifteen times in five minutes, and one at every reply | llama_index built an embedding matrix per query; a full gen-2 collection | `install_fast_vector_query`, `gc_quiet.settle()`, the night's jobs wait (`voice_busy`) |
| 2 Dec | the first thirty seconds of a set unusable: "drop out" after "drop out" | the boot's index load: `dataclasses_json` asking in Python what type each of eight million floats is, GIL held 25–42 s | 1.6 s (`install_fast_vector_load`), and music waits for any load (`voice_busy.loading`) with a load bar in Discord and the booth |
| 27 Dec | red DROPOUT as a set began, small gaps now and then | every set began by re-planning the library in three processes and reading 13 MB of measurements back | all of it waits for the music to stop (`_measure_when_quiet`, `setlist.before_piece`) |
| 27 Dec | a second or two of gaps when she answered someone during a set: every buffer underrun in the log sat in the seconds of a search | the keyword index of 10,000 passages built in plain Python, first search after a restart; a thread keeps the interpreter 5 ms at a time and the mixer asks for it many times a frame | `sys.setswitchinterval(0.001)` (27 frames lost → 0), and no collection while an index is made (one 110 ms stop → none) |

What is easy to get wrong here: **a late frame in this process is not what a listener hears** (meters have said
"clean" through sets that sounded rough, and 300 ms of buffer covers most of a stall); anything that holds the
interpreter for tens of milliseconds is felt; a job deferred only by a check at its start runs into a set that
starts a second later (hence `_starting` counting as playing); and a refresh started in the gap between two loads
is why the wait needs two quiet looks in a row. Find the next offender with `py-spy record --gil --native` beside
a 20 ms ticker thread, never `faulthandler.dump_traceback_later` from a ticker (it crashes the process).

## Choosing records

### Which records belong together

- **A lock is not a pairing.** "Dashboard" (Modest Mouse) and BICEP lock at 136 BPM. A set keeps to a kind of music
  (`library.kinds`, `clash`) and to its first record's; a remix is what connects a band to a club record. Until 2 Dec the
  walk's family preference sorted *after* the phrase score and held 59 of 201 steps.
- **Genres have to be right first.** The analysis files what it cannot place as "Electronic", and its Last.fm key had
  stopped working: 233 of 347. After adding records: `tools/maintenance/record_genres.py`, then
  `records_graph.py --sets-only --apply`.
- **A remix is not its song's kind of music** (15 Dec, "an odd choice"). Röyksopp's *What Else Is There? (ARTBAT Remix)*,
  melodic techno, went into 'Til Tuesday's *Love in a Vacuum*: 27 remixes carried their song's genre. A remix's family is
  now the one its title's brackets name, else "Electronic" for a song from outside club music and rap. `remade` had read the
  artist's name too, so every Lil Flip record was a remix ("flip").
- **Two records that lock can be a vibe apart** (15 Dec, "a huge vibe shift"). *Ready to Go* into *Queenstown*, 130 and 132
  BPM: a big-beat anthem into a band strumming over its drums. What separates them is how strongly the sound repeats with
  the beat (`beatgrid.drive`): 0.70 against 0.32. The steps heard as wrong in that set were its biggest changes of it. A
  cost alone (`drive_cost`) only reorders steps, and the walk still took a costly one where the better ones had been
  refused, so past `DRIVE_MAX` it is not a step at all.

### The graph

- **It is extended, never rebuilt, unless `METHOD` is bumped.** A bump measures every pair again; `SET_METHOD` walks the sets
  again only. Changing what identifies a record's audio invalidates every cache and needs a migration.
- **A gap in the graph is more often the check than the records.** In October 163 of 347 records had no measured partner,
  because the check refused good pairs.
- **Every pair stops being possible as the crate grows** (25 Dec). With 1,900 records it would be over a million pairs, so each
  record's 80 likeliest partners are measured (`CANDIDATES`). Hour-long finished mixes had been among the partners she
  could pick, and are left out.
- **Check what disappeared from a saved path** (22 Dec). Looking only for changed audio among the records still there missed
  deletions: two shortened sets still had enough tracks to count and ran 29 and 36 minutes. A set stops at the gap, since
  the join across it has never been heard, and the minimum length applies to what is left.

### The walk

- **Key and tempo ranked behind the phrase score decided nothing.** The walk sorted on style and phrase preference, a float
  that is almost never tied. The sets of 12 Dec had 49% of their steps in key even with key sync, 63 of 206 stretched more
  than 4%, and 14 jumped to half or double time. Summed into one score (`flow_cost`): 92%, 16 and 4, with 99% of steps in
  the set's family. The first try cost a clash as "key unknown", because `library.key_step` answers None for both. A lower
  genre weight let a hip-hop set wander into drum & bass for the sake of its keys.
- **A lock is not a good blend either** (15 Dec). The sets were walked through measured locks, and nothing took the planned
  blends' judgment back to the walk: 54 of 203 steps were under 2.5 points and 56 had the melodies clashing. The walk now
  asks before it takes a step (`make_sets(step_ok=…)`): the first asked about some 580 steps, refused 368 and still made 16
  hour-long sets.
- **Walk again only the set with the weak step** (`make_sets(keep=…)`). Walking every set again each round never came to none
  (26, 11, 4, then 5 weak steps): one refused step moved some 40 steps in the sets after it, and some of those failed in turn.
- **An artist comes back only after `ARTIST_GAP` others** and at most `ARTIST_MAX` times: Röyksopp was in one set five times.
  "– 4K Restoration", "– Live" and "– Official Video" are versions to `same_song`.
- **The walk judges at the bot's blend length only.** At 64 beats every one of 213 steps was good; at 32 and 256 beats 21 and 17
  of the same steps were not.

### Planned blends, and what the judge missed

- **The live search takes the first place that locks, and that is often not the best** (12 Dec). Over 202 blends it would have
  chosen the judged place 78 times. It left more than 30 s of the outgoing's music unheard in 56 blends (judged: 21). Nothing
  in it is wrong: it has ten seconds, and a set can be planned for as long as it takes.
- **A length changed at the booth, or a skip, threw the plan away** (15 Dec, the blend into *Children* "was terribad"). Plans were
  made at 64 beats only, so with the booth at 256 every blend was searched live. The skip found no good place in its three
  seconds and took *El Niño* out 2½ minutes in, into a beatless opening, with the melodies clashing. Every pair is now planned
  at each length the booth offers; a skip blends at most 64 beats and tries the stored plan's cue first.
- **A swap for a pick that locks nowhere took the first record over the floor** (15 Dec, three blends in a row in a rock set:
  "terrible"). Two locked in 9 of 16 bars and one in 11. Live drummers give fewer clear bars, so rock pairs sit at the floor.
  With `music.records_lock_agree` at 0.7 all three are refused. Not yet heard: how many more echo-outs that makes.
- **A blend can hold level and still leave the room empty** (15 Dec). *Maboroshi* into *E Samba* was 24 dB quieter after the blend
  than before it: the plan cued a quiet percussion intro and the outgoing left before it built. The hearing had measured a
  dip against the quieter record, which was that intro. It measures the fall now (`FALL_DB`).
- **A refusal is the pair's, not its key shift's.** The same pair came back a semitone up, unheard at that shift and so judged
  good. And a step is heard before it is taken from the second walk on (`StepJudge(hear=True)`): 11–23% of the steps a later
  walk took had been judged good and were not once heard.
- **A plan the rehearsal could not replay counted as heard and good** (15 Dec). It rendered faster than real time, so the new
  stretch had no time to fill its buffer, and `plan_pair` took the place unheard over places it had heard. It waits
  `REHEARSAL_FILL_S` now, and "not heard" is never `good`.
- **A blend that locks can waste the incoming's drop** (15 Dec, "a bit meh"). *PROBLEMS* into *Shooting Stars* locked in 15 of 16
  bars, and its bassline dropped 4 bars into the ride, under the kill. 70 of the sets' 208 blends missed the swap that way.
  `bass_landing` scores it.
- **A shared blend can arrive in two keys** (22 Dec). Key sync depends on the record before, and a pair stored by length alone
  overwrote the other route's hearing; unordered workers also gave both results to the first pair. Each worker returns its
  whole row now, plans are stored per key shift, and pruning keeps the refusals heard at other shifts.

## Stems: what it took

- **Which model**: torchaudio's Hybrid Demucs (`HDEMUCS_HIGH_MUSDB_PLUS`) on the CPU, 7.6 times faster than real
  time on six threads, so about six hours for the library, once. Its voice is good enough to find lines by:
  instrumental techno reads 0% sung and −60 dB, *Closing Time* each line to the tenth of a second.
- **FLAC, not Opus**: four channels of Opus at 256 kb/s are aligned but 19 dB down, which is heard as soon as the
  parts are taken away rather than added up. What the model leaves where nobody sings is gated out (−55 dB).
- **Separate the render, not the plan.** The first version said the voice was off and it was 3 dB down: ffmpeg
  calls a four-channel file *4.0*, and `aformat` or a one-to-one `pan` to another layout **mixes the channels into
  each other without a word**. The levels looked right (−2 dB, −11 dB). Running the separator on the deck's own
  output found it; `channelmap` takes channels by number, and
  `test_each_part_is_in_its_own_stream_and_in_no_other` decodes tones through the whole chain.
- **rubberband keeps left and right together for its first pair only** (`channels=together` in eight channels):
  parts stretched as left and right came back 1.3 dB thinner added up, as middle and side 0.8.
- **Agreement on the notes alone** put a fifth as far apart as a semitone (72% of the order right); with the fifth
  and third of each note counted, 98%. Camelot keys from the catalog contradict the measured notes in several pairs.
- **What it did to a blend** (each deck separated after its gains): *Rhythm Is a Dancer* into *Lay Low*, the new
  voice was up at −36 rising to −25 dB for twelve seconds before the swap; now nothing until the swap, then −19.
  *Weak* into *Lay Low*: −34 to −25 under the old singer for ten seconds; now nothing, and the old line ends first.
- **The parts as Opus instead of FLAC** (3,037 records, 141 GB): eight blends with singing in both records, rendered with either, differ by
  0.08 to 0.17 dB a band and measure the same dips and bulges. Each channel is coded by itself (`-mapping_family 255`): coded as pairs,
  ffmpeg lets one part hide what is wrong with another, and the mixer then takes the first one away. 256 kbit/s would do; 320 leaves room.

## What is still open

- **Her own sets have not been judged by ear since the mixing was rebuilt in December.** Blends picked by hand from MATCHES at 256
  beats "seem real good now" (Ekco, 24–25 Dec), with one bad pair, the one in the table under 23 Dec. That is not the same thing:
  a set is walked, judged and replayed, and nobody has listened to one on the new crossover and limiters, nor to a skip cued
  where its plan brings the record in.
- **The set walk and the live pick do not read the stems;** the planned blends do, to choose *where* in a chosen pair the
  blend goes. What that costs, measured on 44 separated trance records (24 Dec): of orders walked on key labels, 13 of 27 blends
  were refused once the melodies were read. Walked on the melodies themselves, with each record free to sit a semitone up
  or down, all 36 passed. Of 1,301 pairs, 535 were good unshifted and 426 more only with the shift.
- **Agreement of the melodies says nothing about level.** Vocal, progressive and 2000s trance passed all 25 blends of their first
  orders. Of early acid (1992–97) 8 of 36 were refused though the melodies agreed, most by a dip or a fall of 5 to 11 dB at
  the swap: one record opens on a bare kick, or the other ends on a quiet passage. In the worst pair 66 places were tried and none
  passed. Such a record opens a set or stays out of it.
- **Echo-outs** are the fallback for a pair that locks nowhere, never a substitute for a better pair.
- **Beat This!** (above) for records without a fixed tempo.
- **Musical judgment itself:** a lock only says it can be done, not that it should be.
