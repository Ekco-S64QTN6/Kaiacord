# Records and the booth: what was tried

What went wrong in `!music records` and KAIA//BOOTH since they were built (2 Oct 2026), what measured as the
cause, what fixed it, and what was tried and does not work. [Records and the DJ booth](records-and-booth.md)
says how the code works now; this says why it has that shape. **Read it before changing how records are
mixed, how the booth draws, or how music starts. Add to it when you learn something, including when what you
tried did not work.** KaiaBooth carries a read-only copy.

Numbers are from this library (347 records until 2 Dec, 564 since) on this machine (Ryzen, RTX 3060, NVIDIA,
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

What is easy to get wrong here: **a late frame in this process is not what a listener hears** (meters have said
"clean" through sets that sounded rough, and 300 ms of buffer covers most of a stall); anything that holds the
interpreter for tens of milliseconds is felt; a job deferred only by a check at its start runs into a set that
starts a second later (hence `_starting` counting as playing); and a refresh started in the gap between two loads
is why the wait needs two quiet looks in a row. Find the next offender with `py-spy record --gil --native` beside
a 20 ms ticker thread, never `faulthandler.dump_traceback_later` from a ticker (it crashes the process).

## Choosing records

- **A shared blend can arrive in two keys** (22 Dec). Key sync depends on the preceding
  record. A pair indexed only by length overwrote the other route's audition. Unordered
  workers also attributed both results to the first matching pair and length. Each worker
  now returns its complete input row and playback looks up the actual transpositions.
  A rehearsal using a copy of the local scripts rendered seven pending blends through
  the mixer. After saving and reloading, zero remained. Pruning keeps rejections heard
  at alternate shifts so an untried key cannot erase a known failure.
- **Check what disappeared from a saved path** (22 Dec). Looking only for changed audio
  among surviving records missed deletions. Two prefixes still had enough tracks to
  qualify by count but ran about 29 and 36 minutes. With known durations, apply the
  same minimum used by the walk. Stop at the gap because the join across it has never
  been heard. The next library check can rebuild paths from the surviving evidence.

- A **lock is not a pairing.** "Dashboard" (Modest Mouse) and BICEP lock at 136 BPM. A set keeps to a kind of
  music (`library.kinds`, `clash`) and to its first record's; a remix is what connects a band to a club
  record. Until 2 Dec a set builder's family preference sorted *after* the phrase score and held 59 of 201
  steps.
- **Genres have to be right first.** The analysis files what it cannot place as "Electronic", and its Last.fm
  key had stopped working: 233 of 347. After adding records: `tools/maintenance/record_genres.py`, then
  `records_graph.py --sets-only --apply`.
- **The graph is extended, never rebuilt, unless `METHOD` is bumped.** A bump re-measures every pair (about an
  hour, niced, no set playing); `SET_METHOD` re-walks the sets only.
- **Changing what identifies a record's audio** invalidates every cache keyed by it and needs a migration
  (`migrate_record_identity.py`).
- **Key and tempo ranked behind the phrase score decided nothing.** The walk sorted on style and phrase
  preference, a float that is almost never tied, so the key, stretch and blend-length rank behind it only broke
  ties. The sets saved on 12 Dec had 49% of their steps in key even with key sync, 63 of 206 stretching the
  incoming more than 4% and 14 jumps to half or double time. Summed into one score (`flow_cost`), on the same
  library: 92%, 16 and 4, with 99% of steps in the set's family (97%) and 187 records in the sets (158). The
  first try also cost a clash as "key unknown": `library.key_step` answers None for both, so the cost asks
  `_camelot` which it is. Four weightings were measured before one was kept (`KEY_CLASH`, `STYLE_WEIGHT`); a
  lower genre weight let a hip-hop set wander into drum & bass for the sake of its keys.
- **The live search takes the first place that locks; judged, the first is often not the best.** Over the 202
  blends of the 16 sets built on 12 Dec, the live order would have chosen the judged search's place 78 times.
  It left more than 30 s of the outgoing's music unheard in 56 blends (judged: 21) and skipped more than 30 s
  of the incoming in 59 (41); the median judged score went from 2.75 to 3.39. Nothing in the live search is
  wrong: it has ten seconds, and the set can be planned for as long as it takes (`set_script`: twelve minutes for
  the 16 sets' 203 blends, every candidate place measured and the best three of each rendered, on six workers).
- **A blend length changed at the booth, or a skip, threw the plan away** (15 Dec; Ekco: the blend into
  *Children* "was terribad"). The plans were made at 64 beats only, so with the booth at 256 every blend of the
  set was searched live, and a skip always is. At 256 the skip's search found no place with both beats in three
  quarters of its bars within its three seconds and took its best "fair" one: *El Niño* mixed out 2½ minutes in,
  *Children [Dream Version]* from bar 0 (its beatless opening, onset contrast 1.7), 256 beats, both beats in 35 of
  48 bars, the melodies clashing (agreement 0.51). The stored plan for the pair: El Niño's end, 64 beats,
  *Children* cued at bar 8, both beats in all 16 bars, the melodies agreeing. Every pair is now planned at each
  of the booth's lengths, and a skip blends at most 64 beats and tries the stored plan's cue first.
- **A swap for a pick that locks nowhere takes the first record over the floor** (15 Dec; Ekco, three blends in a
  row in a rock set: "terrible", "bad also", "this mix is terrible"). The bot running predated the change above,
  so every blend of the set was searched live. Twice the set's own next record (*Symphony Of Destruction*,
  *Orange Crush*) locked nowhere in the search's seconds though a judged plan was stored for it (13/16, 11/16
  bars), and `_alternatives` took the first other record that passed: Dashboard → *Queenstown* 9/16 bars (9 of
  15 with both kicks, `needed(15)` = 9 at `AGREE` 0.6), *Queenstown* → *Never There* 9/16 the same, *Never
  There* → *Can You Feel My Heart* 11/16. Live drummers give fewer clear bars (10 and 12 of 15–16), so rock pairs
  sit at the floor. `music.records_lock_agree` is 0.7 since, which refuses all three (11 of 15, 12 of 16); a
  pair under it swaps again or echoes out. Not yet heard: how many more echo-outs that makes in a rock set.
- **A lock is not a good blend either** (15 Dec). The sets were walked through measured locks and their blends
  planned afterwards, and nothing took the plans' judgment back to the walk: 54 of 203 steps were under 2.5
  points (the worst −2.15, *Peace Sells* into *We Didn't Start The Fire* with 130 s of the outgoing unheard) and
  56 had the melodies clashing. The walk now asks before it takes a step (`make_sets(step_ok=…)`,
  `set_script.step_judge`): the blend planned for it, heard where one is stored and judged without rendering
  where not (under a second), must be `good` — `MIN_POINTS` and no clash, with a clash costing 1.5 in `judge` so
  a place without one wins. The first walk asked about 580 steps and refused 368 and still made 16 hour sets,
  in 8½ minutes. The sets' blends are then planned and heard at every length, and a step its hearing refuses is
  walked around (`walk_sets`, up to `ROUNDS`); the refusal stays in `set_scripts.json` so no later walk takes
  it. Judging without rendering misses what only the rendering hears (a dip, the low end piling up): about 4%
  of steps judged good were not once heard, one at −0.38 with the low end up 10 dB. Walking every set again
  each round never got to none (26, 11, 4, then 5 weak steps): each set's records count against the next, so
  one refused step moved some 40 steps in the sets after it, and 4% of those failed in turn. Only a set holding
  a weak step is walked again now (`make_sets(keep=…)`); the sets already heard good are kept as they are,
  and the next run came to none in four rounds (4, 1, 1, 0; 22, then 7, 2 and 2 new steps). At 64 beats the
  16 sets' 206 steps are all good (lowest +2.52, median 3.55). The walk judges at the bot's blend length only:
  at 32 beats 24 of the same steps are not good, at 256 beats 20.
  An artist comes back only after `ARTIST_GAP` others and at most `ARTIST_MAX` times a set (Röyksopp was in
  one five times), and "– 4K Restoration", "– Live", "– Official Video" are versions to `same_song` (both
  *Remind Me*s were in one set).
- **A blend can hold level and still leave the room empty** (15 Dec). Rendered, 32 of those steps peaked at
  +1.8 dBFS at most and kept the incoming's bass 28 dB down in the ride (median), but *Maboroshi* into *E Samba
  (Junior Jack Club Mix)* was 24 dB quieter after the blend than before it: the record's first minute is
  percussion at −35 dBFS against −12 for its body, the plan cued it at its start, and the outgoing left before it
  built. The hearing measured a dip against the quieter record, which was that intro, so it heard nothing; it
  scored 4.09. The hearing measures the fall now (`set_script.measure`, `FALL_DB` 6, a point per further 6 dB):
  re-planned, the pair's best falls 23.6 dB and scores 0.95, so no walk takes it. Four of the 32 fell more than
  6 dB (6.2, 7.4, 8.4, 24.3); the median change was 2.1 dB.
- **A refusal is the pair's, not its key shift's; a step is heard before it is taken** (15 Dec). With the fall
  heard, six rounds left 29, 15, 7, 6, 5, then 6 weak steps, and *Maboroshi* into *E Samba* was among the last
  though it had been refused: a stored plan counted only at the key shifts it was heard at, so a semitone more
  from the records before it made the pair unheard, judged good without rendering, and no good again. A
  semitone does not lift a fall or a dip; the judge refuses a pair heard no good at any shift now. The rest
  were new steps: from the second round on, 11–23% of the steps a re-walk took judged good and were not once
  heard. From the second walk on the judge renders a step before the walk takes it (`StepJudge(hear=True)`,
  6–27 s each, on the few sets walked again) and stores the plan for the build. The next run came to none in
  two rounds: 2 weak, then 0, with 66 steps heard in the walk.
- **A plan the rehearsal could not replay counted as heard and good** (15 Dec). Eight of the 211 steps in the
  sets had no hearing stored. The rehearsal rendered faster than real time and paused only 1.5 s before the
  blend, so by the time the mixer had started the incoming's decoder its wait for it was a second; R3 with a
  key shift fills slower than that, the mixer asked again under `MIN_LEAD_S` and searched live, and `audition`
  rightly measured nothing. `plan_pair` then took that place unheard, nothing off its points, over places it
  had heard. Re-heard, one dipped 9.1 dB (*Dangerous* into *Just For Me*, 3.23 → 1.21). The rehearsal now waits
  while the mixer plans and gives the decoder `REHEARSAL_FILL_S`; a place it still cannot replay is "not heard",
  ranks after every place heard, and is not `good`. Live, the record plays on in real time while the mixer
  waits (`SCRIPT_FILL_S`), so this was the rehearsal's, not the set's. With the 19 unheard plans planned again,
  the sets came to none in two rounds (2, then 0; 42 steps heard in the walk): 213 steps at 64 beats, every one
  heard and good (lowest +2.50, median 3.46, the fall at most 10.5 dB). Rendered, the rock set's 19 blends
  peaked at +1.0 dBFS and changed level by 3.1 dB at most. At 32 and 256 beats 21 and 17 of those steps are not
  good: the walk judges at the bot's blend length only.
- **A blend that locks can waste the incoming's drop** (15 Dec, "a bit meh"). *PROBLEMS* into *Shooting
  Stars* scored 3.99, 15 of 16 bars locked, melodies agreeing, nothing dipped: the plan cued *Shooting
  Stars* 8 bars in, and its bassline comes in at its bar 12, so it dropped 4 bars into the ride, under the
  kill, and the swap 4 bars later faded in a bassline already playing. The live planner lines the bass entry
  up with the swap (`late`), but a set's plan tries every cue, and the judge had nothing to say about where
  the incoming's bassline lands: the place that dropped it on the swap locked 12 of 16 bars and lost by a few
  bars of agreement. Of the sets' 208 blends at 64 beats, 36 dropped the incoming's bassline in the ride and 34
  after the swap. `bass_landing` scores it now (on the swap +0.4; under the kill, where a cue could have put it
  on the swap, or after the swap, -0.4). METHOD 4.
- **A remix is not its song's kind of music** (15 Dec, "an odd choice"). The synthpop set went from Röyksopp's
  *What Else Is There? (ARTBAT Remix)*, melodic techno, into 'Til Tuesday's *Love in a Vacuum*: the remix is
  tagged with the song's "Electropop / Downtempo", so `family` put it in Synthwave & New Wave, the set's own,
  and its kinds held new wave. 27 remixes carry their song's genre beside dance. A remix's family is now the
  one its title's brackets name ("Afro House Edit"), else, from a song outside club music and rap,
  "Electronic". `remade` read the artist's name too: every Lil Flip record was a remix ("flip"), and dance.
- **Two records that lock can be a vibe apart** (15 Dec, "a huge vibe shift"). *Ready to Go* into *Queenstown*,
  both "Rock & Alternative", 130 and 132 BPM, locked: a big-beat anthem into a band strumming over its drums.
  What separates them is how strongly the sound repeats with the beat (`beatgrid.drive`): 0.70 against 0.32.
  The steps heard as wrong in the rock set were the set's biggest changes of it (into *Queenstown* 0.38,
  *Never There* into *Can You Feel My Heart* 0.30, out of it 0.44); a tenth of all the sets' steps changed by
  more than 0.3 (median 0.12). A change past 0.15 costs the walk 3 a unit (`drive_cost`), about a key clash
  for *Queenstown*'s. Rebuilt so, 8 of 215 steps changed by more than 0.3 (median 0.09), but the rock set
  still went *Dashboard* → *Queenstown* → *Be a Rebel* (0.73 → 0.33 → 0.90) 15 steps in: a cost reorders the
  steps, and the walk takes a costly one where the better ones after it were refused. A change past 0.35
  (`DRIVE_MAX`) is not a step at all now. Not yet heard: whether the sets walked this way flow better.
- **A set's own choice of partner comes from measured locks.** 163 of 347 records had no measured partner in
  October because the check refused good pairs; a gap in the graph is more often the check than the records.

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

## What is still open

- **Nothing has been judged by ear since the 2 Dec rebuild**, and the stems not at all. The numbers above are what
  could be measured.
- The set walk and the live pick do not read the stems: a pair is still chosen without knowing who sings where.
  The stored plans do read them, to choose *where* in a chosen pair the blend goes.
  What that costs, measured on 44 separated trance records (24 Dec): orders walked on key labels had 13 of 27 blends
  refused once the melodies were read. Walked on the melodies themselves, with each record free to sit a semitone up
  or down, all 36 passed when heard. Of 1,301 pairs, 535 were good unshifted and 426 more only with the shift.
  Agreement of the melodies says nothing about level. Vocal, progressive and 2000s trance passed all 25 blends of
  their first orders; of early acid's (1992-97) 8 of 36 were refused though the melodies agreed, most by a dip or a
  fall of 5 to 11 dB at the swap: one record opens on a bare kick, or the other ends on a quiet passage. For the worst
  of them 66 places in the pair were tried and none passed. Such a record opens a set or stays out of it. It took 37
  candidates to find an hour there, against 16 elsewhere.
- The stored plans' judgment (`set_script.judge`, `audition`) is measured. The first set replayed as planned
  (15 Dec: three blends at 64 and 32 beats, 13 to 16 of 16 bars locked) was "still pretty subpar" to Ekco; the
  cause measured was the mixer's bands and levels (table above), not the plans. Not yet heard: a set on the new
  crossover, limiters and judged walk.
  Not yet heard: the 256-beat plans, and a skip cued where its plan brings the record in.
- Echo-outs are the fallback for a pair that locks nowhere; they are never a substitute for a better pair.
- Beat This! (above) for records without a fixed tempo.
- Musical judgment itself (#402): a lock only says it can be done, not that it should be.
