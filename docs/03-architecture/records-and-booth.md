# Records and the DJ booth

How `!music records` reads, chooses and mixes the local library, and how the booth shows it. The live-coded sets are a
different engine: [Strudel sets](strudel-sets.md). What was heard, measured and tried is in
[What was tried](records-what-was-tried.md).

> **Before changing `records.py`, `beatgrid.py`, `setlist.py`, `library.py`, `mixcheck.py`, `dj_dashboard.py` or
> `assets/dj/`, read this page and [What was tried](records-what-was-tried.md).** These files are shared byte for byte
> with the standalone `KaiaBooth` (CLAUDE.md §1), so a change must keep working without the bot.

- [The goal](#the-goal-an-expert-dj) · [The crate](#the-crate) · [Reading a record](#reading-a-record)
- [A blend](#a-blend) · [Choosing what comes next](#choosing-what-comes-next)
- [The voice thread](#the-voice-thread) · [The booth](#the-booth) · [Checking a change](#checking-a-change)

## The goal: an expert DJ

> A technically perfect transition isn't necessarily a great DJ transition. Beat grids can align perfectly while the
> musical result is boring, overcrowded or emotionally wrong.

The owner's goal is an hour in which a listener hears an unexpected but fitting transition, a well-timed breakdown or a
vocal laid over the right groove, and thinks: *that was bloody good mixing*. It is a requirement, not a claim about
today.

- **Technical correctness is a gate, never the score.** Grid, phase, key, tempo and phrase say what can be done safely.
  They don't say whether it is interesting, spacious or right. A less obvious partner, a wait, a phrase cut or a contrast
  can beat the safest long blend. Longer, louder and more layers are not better in themselves.
- **Ask what each record is doing.** Voices and hooks, lead lines, the bass, the drums, breakdowns, density, tension and the
  space between events: does the overlap make a new idea, or stack two that compete?
- **Plan the hour, not the next pair:** pacing, contrast, tension and release, surprise and room to breathe, with no one
  energy curve forced on it.
- **Tricks serve the music.** The skills to grow into are deck work (nudges, pitch rides, cues, juggling, loops, rolls, real
  scratches), transitions (blends, cuts, drop swaps, breakdown handoffs, acapella overlays) and effects (filter, delay,
  reverb, stutters, brakes). Each needs a musical reason, limits and a safe way out. **Never fake one:** a scratch comes
  from a real cue movement, an effect from a real signal path.
- **Tests prove behaviour, not taste.** Nothing may be called better until people have listened to whole sets from the real
  crate.

What is still missing is in [the roadmap](../ROADMAP.md#records-music-records). Choices still lean on measured locks, key,
tempo and genre; `songmap` finds stand-ins for structure, not the arrangement itself; and her own skills are a small
fixed set.

## The crate

The crate is a `dj_catalog.json` of BPM, Camelot key and genre, written outside the repo and named by
`music.library_catalog`. It holds each file's full path, so the music may sit in any folders. Songs in the catalog's
folder that it does not hold are named at the bottom of the booth's crate and under `!music records sets`
(`library.uncatalogued`).

**Genres have to be right.** A lock says two grids line up, not that the records belong together.
`library.kinds` reads a record's genre as rock, new wave, pop, rap, phonk, dance, mellow or groove, and `library.clash`
is two records with no pair of kinds in `_GOES_WITH`: a band does not go into a club record unless somebody remixed it.

- A remix by its title (`remade`, never read from the artist's name) is also dance. Its family (`setlist.family`) is the
  one its title's brackets name, or else "Electronic" when the song is from outside club music and rap: a remix's tagged
  genre is its song's.
- "Electronic" alone is dance. "Music" says nothing, and holds a record back from nothing.

### What is cached, and by what key

Every analysis is keyed by `audio_identity.audio_signature`: a BLAKE2 digest of the whole audio, with the tags at both
ends left out. A retag keeps everything; a replaced file loses it. A record's pairs and planned blends also hang on the tempo
the catalog gave it: a corrected one drops them both ways, and they are made again. The digest itself is cached against device, inode, size,
mtime and ctime, and checked in full at least every five minutes. Background work checks the identity again before it
publishes, and full hashing stays off the voice thread. **Changing the identity throws every cache away,** so it ships with
a migration.

| Tool (`tools/maintenance/`) | What it does | Kept in `memory/records/` |
|:--|:--|:--|
| `beat_ticks.py` | Every beat of a record, from Essentia in `.venv/essentia` (`beatgrid.ticks_python`) | `ticks/` |
| `record_stems.py` | Voice and melody apart from the drums | `stems/` |
| `records_graph.py` | Which records lock with which, the sets, and every blend of the sets planned | `graph.json`, `set_scripts.json` |
| `record_genres.py` | Genres for records the catalog calls only "Electronic" or "Music" | the catalog and the file's tag |
| `relocate_records.py` | After files moved: finds each record by its audio and carries everything to its new path | |
| `migrate_record_identity.py` | After the identity changed: carries over what can be shown to be the same audio | |

The graph and the stems run at idle priority in their own process, never in the bot, and both wait while a set plays, between one
piece of work and the next. One build runs at a time, and one the bot started keeps to a quarter of the processor. A set that begins with records not done has them looked at when the music
stops: the look alone takes seconds, and reading a finished graph back is one block of a quarter of a second, which the voice
thread hears as a dropout. Only a library with no sets yet is measured at once. After adding records: genres first, then the graph.

## Reading a record

### The beat grid

- **A record made to a fixed tempo has a fixed grid, read off the whole record** (`steadygrid`), about six records in
  ten. Every attack is fitted to one tempo and phase. Which half of the beat the kick is on comes from a vote of the attack
  bands and the low end over 16-bar stretches (`SIDE_CLEAR`). **Bar one is the beat of the bar the record *changes* on:**
  parts enter and leave on bar lines, measured over 2, 4 and 8 beats. Nothing is claimed unless it beats the next best by
  `BAR_CLEAR`; over that margin the two halves of a record agree 90% of the time, under it 31%. Everything that uses a
  grid is on it (`beatgrid._on_steady`): bar counts, phrases, the booth's marks, loops.
- **Elsewhere, beats are counted on tracked ticks, never extrapolated** (live drums, vinyl, a moving tempo).
  `even_ticks` fills beats the tracker missed and drops ones it added; `tick_lattice` reads the tempo as the spacing the
  ticks' *phases* agree on. The tracker proposes, and the lock check decides.
- **The bar is counted, never guessed from accents.** Without a fixed grid, bar one is the first strong beat, which is right
  about 60% of the time, and `grid_at` keeps the bar only when the count comes out whole (`bar_known`).
- **Never move ticks onto "the kick" by 50–150 Hz energy:** an off-beat bassline rises in the same band.
- **Only two steady beats are blended.** Any record whose ticks run straight is proposed (`Grid.tracked`), breakbeats
  included. One not yet ticked falls back to the onset grid: contrast under `BLEND_CONTRAST` (3.5) or an uncounted bar
  goes out as an echo. `contrast` and `bar_known` in the journal are the onset grid's.

### Where it changes

`songmap` keeps curves for each record against its own usual level, a second or two of NumPy, cached in `maps/`:

| Curve | What it is, and is not |
|:--|:--|
| `full`, `bass` | All frequencies; below 180 Hz |
| `lead` | Sustained centre energy, 300–3,400 Hz, drum hits taken out. Not a vocal detector |
| `upper` | 3.5–5.2 kHz, limited by the analyser's sample rate. Not all of the air |
| `transient` | Positive spectral flux. Not a drum classifier |

From them come where its **outro** starts (the last stretch with the lead gone), where its **last breakdown** starts (the
low end gone for 8 bars or more, past 60% of the record), and where its bassline enters (`beatgrid.bass_entry`, snapped to
a 4-bar phrase).

`phrase_profile` cuts the curves into phrases (four bars by default) with labels such as `build_candidate` or
`drop_candidate`. **They are evidence, not truth:** without a counted bar one the windows are plain time, marked
`aligned=False`, and no phrase is claimed. It may decode and hash, so it never runs on the voice thread; `profile_from_map()`
is pure and quick.

### Where it sings, and what its melody is

`record_stems.py` separates each record once (Hybrid Demucs, on the CPU, about an eighth of its length) into
`stems/<identity>.opus` (melody and voice, 320 kbit/s, about 13 MB) and `.npz` (`Map`: levels at 20 Hz, notes at 2 Hz). A deck of a
separated record decodes eight channels: the record itself, then drums and bass, melody, and voice. With everything up it
plays the record's own channels, sample for sample. A record without stems is mixed by its bands.

`stems.agreement` compares two records' notes, counting each note's fifth and third as its own, with key shifts included. At
`AGREE` (0.65) it accepts nearly every unison and fifth and refuses semitones and tritones. The catalog's keys often
disagree with it and are not used for this.

### How hard it drives

`beatgrid.drive` is how strongly a record's sound repeats with its beat: about 0.7–0.9 for a tight four to the floor,
0.3–0.4 for a band strumming over its drums. Two records that lock can still be a vibe apart, and this is what tells them
apart.

## A blend

### Its shape

A blend lasts 64 beats by default; the booth offers 32, 64 and 256. It starts on an 8-bar phrase counted from bar one (4 for
a skip) and is fitted before the outgoing's last strong beat, not the end of the file: a blend into a fade swaps the bass
to nothing. The bands are staged (`gains`):

1. **The ride.** The incoming comes in with its highs over one ramp (a quarter of a short blend, an eighth of a long one) and
   its mids held at `MID_HOLD` (0.35, −9 dB), while the outgoing plays on whole. In a long blend the ride is the point.
2. **The swap,** on the halfway bar. The basslines change hands at equal power across `BASS_SWAP_BEATS` (two bars, a quarter
   of the blend at most), and the mids over `MID_HANDOFF_BEATS` (16) centred on it. **The mids are where a mix is heard:**
   held lower and changed quicker, a 64-beat blend sounded like one record, some hats, then another record.
3. **The way out.** The outgoing is gone within `TAIL_BEATS` (32) or a quarter of the blend. `Plan.done` is then, and the deck
   is free.

- **HIGH is two bands,** split at `PRESENCE_TOP_HZ` (6 kHz). The presence under it, the consonants that make a lyric a lyric,
  changes hands with the voice in `PRESENCE_HANDOFF_BEATS` (8); only the air above rides early and leaves late. The booth's
  HIGH knob turns both.
- **A band at zero is gone** (`Deck.split`): a Linkwitz-Riley 4th-order crossover at 180 Hz, 2.5 kHz and 6 kHz whose bands add
  back to the record. Every frame goes through it, alone or in a blend, so the sound doesn't change where a blend begins.
- **The bass swap lands on the incoming's bassline.** Where it comes in later than the swap, the incoming starts that many
  bars into its intro. A cue set at the booth is never moved for it.
- **A skip blends over 64 beats at most** (`SKIP_MAX_BEATS`), and a blend leaves the incoming `IN_LEFT_S` to play alone.

### Voices and melodies

A voice or a melody is on or off, never in between (`stems.arrange`, decided per pair on the planner's thread):

- **The old voice goes at the swap,** or at the end (or the start) of the line it is singing there when that is within
  `WINDOW_BARS` (2). **The new one comes in after it,** on a line of its own (`WAIT_BARS`, 4), at full. Never before the
  swap: her own music is down until then, and she would be alone over the old record.
- **Melodies that agree change hands over 16 beats.** Two that don't are never up together: the old one goes over the last
  bar, the new one is in on the swap.
- The incoming's drums ride at `RHYTHM_HOLD` (0.85), since nothing else is in them, and the old record's mids hold until its
  line has ended.

### Does it lock?

**Two beats play together only when they are measured to** (`mixcheck`, `setlist.verify`). Even good grids are tens of
milliseconds out on some records, so a plan is a proposal: every blend is laid out as the mixer will play it and measured
bar by bar.

- **What is lined up is the attack, not the low end** (`attack_envelope`: rises in 130–400, 400–2,000 and 2,000–5,000 Hz, each
  band against its own). Kicks swell differently, and basslines move them; clicks, claps and low mids agree to 1–4 ms.
- **Locked** means most bars agree on one lag inside `LOCK_S` (12 ms). If they agree on a larger one, the blend is moved by
  it. The search reaches a quarter of a beat.
- **A bar where only one record has a beat is evidence of nothing** (`NO_KICK`, `shared_needed`). Both kicks, or both records'
  claps and hats, must be there in half the bars (`SHARED_SHARE`) and never fewer than four.
- **Is it on the right beat at all?** (`belongs`, asked first.) Half a beat out, hats meet kicks and lock just as tightly. The
  attack bands are tried half a beat and one beat either side, and the incoming moves when that fits better by
  `ELSEWHERE_BY`.
- **The tempo is corrected by the bars' own slide** (`tempo_error`), up to three times.
- **A short overlap must agree in more of its bars** (`needed`: all of 4 to 6, 6 of 7 or 8), because a random lag passes about
  one time in twelve.
- **A far move needs evidence** (`move_refused`): 0.18 beat or more (`FAR_MOVE`) wants 0.8 of the bars that have both beats, and
  at least four. A lag at the edge of the search (`EDGE`) moves nothing.
- **How much must agree** is `music.records_lock_agree` (0.6 by default, held to 0.5–0.95): the share of bars where both
  records have a kick.

### Where she leaves a record

She leaves where the record changes, and near its end. `setlist.find_blend` tries, in order:

1. the swap on the phrase nearest the outro's start, so the outro is not played out. With the energy for it
   (`BREAK_ENERGY`), and for one record in three whatever her mood, the last breakdown comes first;
2. a real blend (32 beats or more) that leaves no more than `NEAR_END_S` (75 s) of music unheard, with the incoming cued at bar
   0, 8, 16 or 32 and the outgoing up to five phrases earlier (a skip looks up to three 4-bar phrases ahead instead);
3. anywhere further back;
4. for a record somebody asked for, or a skip, 16 beats. **Sixteen beats is a switch, not a mix.**

The first place with both beats in `TOGETHER` (three quarters) of its bars is taken; a place with less is kept in hand.
Records whose keys are more than a step apart try 32 beats first (`blend_lengths`). The record on air is read when it takes
over (`_scout`) and planned that much earlier. The live search has `SEARCH_S` seconds; a saved set has its blends
[planned ahead](#blends-planned-ahead-of-time). The journal's `where`, `swap` and `gone` say what was chosen.

### When nothing locks

**An echo-out, never a bare cut** (`as_echo`, `echo_tail`): the old record's last beat, mids and highs, repeats
`ECHO_FEEDBACK` quieter each time under the new one's bar one.

- **Her own pick is swapped first** (`RecordsSession._alternatives`): its measured partners, then records near its tempo,
  within `ALTERNATIVE_S`.
- **A record a person chose is never swapped** (`Next.source` "hand" or "request"). Anything that rebuilds a `Next` uses
  `dataclasses.replace`, or the source is lost. It is searched only from its start or a phrase in (`setlist.HAND_CUES`).
- NEXT pressed while a skip is planned leaves it alone, and pressed while a pick is still being read waits for it
  (`after_load`).

### Stretch, key, tempo and level

- **Stretch with rubberband, not `atempo`,** which puts every onset about 20 ms early; its fallback is compensated
  (`stretch_latency`). Key shifts keep formants, both channels together (`stretch_filter`).
- **Key sync** (`library.key_sync`, `music.records_key_sync`): an incoming that clashes with the key on air and fits a semitone
  up or down is shifted, and stays shifted.
- **The set's tempo moves** (`music.records_tempo_glide`). Sixteen bars after a record takes over it eases toward its own
  tempo, `GLIDE_STEP` (0.5%) every 8 bars. The record is respliced on a bar onto a fresh decoder at the next ratio, so every
  `Deck` keeps one constant ratio. No step happens while a blend is planned or a deck is played by hand.
- **Levels are LUFS** (`gain_db`, to `TARGET_LUFS`, −14). A record is raised only as far as its true peak allows under
  `DECK_CEILING_DB` plus `BOOST_HEADROOM_DB` into its deck's limiter, and lowered as far as needed. Each deck has its own
  look-ahead limiter, and the two sum through a soft clipper.

### Kaia's hands

`kaia_hands` (`music.records_kaia_hands`, HANDS at the booth) rides the mixer on top of the automix, locked to bars and scaled
by her energy: both records −1.5 dB in a ride, the hats traded every 8 bars in a long one (never the mids, which carry the
voices), the old record's air eased back into the swap. Alone, a small EQ move into the end of a 16-bar phrase, at most
every second phrase. Which move is a hash of record and phrase, never random. **Subtle is the rule:** a move she makes every
time is a habit.

## Choosing what comes next

### The measured graph

`memory/records/graph.json` holds each record's `CANDIDATES` likeliest partners (tempo, key after key sync, kind of music),
each measured with `find_blend` at the outgoing's end. Every pair of a large library would be millions of measurements,
nearly all of pairs she would never pick.

- **It is extended, never rebuilt.** A new or changed record costs its own pairs. Bumping `METHOD` measures every pair again;
  bumping `SET_METHOD` only walks the sets again. Never bump one for the other.
- Files longer than `MAX_SET_RECORD_S` (finished mixes) are never measured or picked, only loaded by hand.
- Where the graph has nothing for the record on air, `_measured_pick` measures candidates against its end itself.
- **The live pick** is plain Python: key step, tempo within 6% counting half and double time, genre, nothing recent. A clash
  of kinds takes 20 off the score.

### Walking a set

`setlist.make_sets` walks depth-first until `SET_TARGET_S` (an hour) of played time and drops what ends under
`SET_MIN_S`. A step is refused when it is a clash of kinds with the step before or the set's first record, a change of drive
past `DRIVE_MAX` (0.35), the same song in another version (`library.same_song`), or an artist back before `ARTIST_GAP`
others or for more than `ARTIST_MAX` times. What is left is ranked by one sum:

| Part | What it weighs |
|:--|:--|
| Profile and context (`musical_plan`) | What the two passages do together ([below](#what-the-music-is-doing)) |
| `STYLE_WEIGHT` | The step away from the set's family (`FAMILIES`) |
| `setlist.flow_cost` | The key as key sync will play it, stretch past 2.5%, a jump to half or double time, the measured blend length |
| `drive_cost` | A change of drive past `DRIVE_FREE` (0.15), `DRIVE_PER` a unit |

**They must be one sum.** Ranked behind the preference, key and tempo decided almost nothing.

- A record is in at most `MAX_USES` sets, starts are spread over families and tempos, and a bigger library gets more sets (one
  for every `RECORDS_PER_SET` records, between `MIN_SETS` and `MAX_SETS`).
- Sets rotate per session (`set_rotation.json`). ▶ PLAY in the booth follows a set from its first unplayed record
  (`play_set`); where the record on air is in it, the set's next record follows that one, and what the last set had lined up
  is dropped. A blend already under way finishes first, and what a listener asked for keeps its place. `records_graph.py --md FILE`
  writes the listing.
- A record that is gone starts a new walk. Until then only the measured part before the gap can play, and a part too short
  for a set drops out of the rotation.

### What the music is doing

`musical_plan` is a soft preference among edges already measured to lock. **It never overrules a lock, and it never deletes
an edge.** For the passage each record is in, it reads the phrase profile:

- a complementary handoff earns: build into drop, breakdown into drop, a breath after a peak;
- bass, lead, upper band and hits prominent in both cost. Such a pair is marked `defer_if_alternative`, and stays as a
  fallback;
- the arc of recent roles spaces repeated peaks. It is not a ramp or a template;
- a missing profile is neutral, and an unaligned window never gets a role.

`graph.json` keeps a `set_plans` trace for the chosen steps, with measured facts (`technical`) apart from readings
(`musical`). The walk does not read the stems; the planned blends do.

### Blends planned ahead of time

A saved set is replayed, not improvised. `set_script.py` plans every blend between two of its records in the
`records_graph.py` process (`--scripts-only` runs only that; the bot starts one when a set has blends not planned).

1. **Every place is a candidate:** each blend length up to the one being planned, the swap at the outro, the last breakdown or
   the last phrase and up to five earlier, the incoming cued at each phrase.
2. **Judged** (`judge`): bars agreeing and kicks together, the length asked for, how much of either record goes unheard
   (from eight seconds, a point per further 30), where the incoming's bassline lands against the swap (`bass_landing`), and
   the stems' reading of voices and melodies.
3. **Heard** (`audition`). The best three are rendered through `Deck` and `CrossfadeSource` as the set will play them. A dip
   over 3 dB, a rise over 2, the low end up 3 (two basslines) or a fall over `FALL_DB` (6) after the blend costs. A place that
   could not be rehearsed within `REHEARSAL_FILL_S` is "not heard", ranks after every place heard, and is never `good`.
   A plan made without rendering (a preview) is heard by the next build that can hear.
4. **Kept** in `set_scripts.json` per pair and length, with both identities and the key shifts it was heard at (`64`,
   `64@-1,0`). Pairs are planned at 32, 64 and 256 beats, so changing the length at the booth is still a replay.

- **Sets are walked only through good blends** (`set_script.walk_sets`): at least `MIN_POINTS` and no melodies clashing. From
  the second walk on, a step is heard before it is taken. A set with a weak step is walked again around it, up to `ROUNDS`
  times, and the others are kept. A pair heard to be no good is refused at every key shift.
- **The deck changes over once.** While a build runs, the graph on disk keeps the sets there were and their plans; the new ones
  are written when every blend has been planned and heard. The round with the fewest weak blends is kept, and those left are named.
- **Sets heard to be good stay** in later builds, three quarters of the list at most, so new records get sets too.
  `records_graph.py --fresh` walks them all again.
- **Replayed** (`set_script.lookup`, `CrossfadeSource.scripted`) at the end of a record, when the files and the length match, no
  cue was set at the booth and the pitch fader is at zero. A skip tries the stored plan's cue first. Replayed plans are
  journalled `"scripted": true`.

### Finished mixes

`music.records_mixes` lists audio files played whole. They come first in `!music records sets` and in the booth's SETS tab, in
the order listed, and her own sets are numbered after them. A mix also answers to words from its file name where no record
does. **A number never comes to mean another set:** a file that is missing keeps its number and says so. The command never
turns a message into a path.

A mix plays on one deck (`RecordsSession.play_mix`) with its level kept, no beat analysis and no fader moves, and stops at
its end. The rotation stays where it was.

### Asking for a direction

While records play, `!music` requests go to `RecordsSession.request()` and never to Strudel; with no records session the
Strudel path is unchanged. Explicit tracks from the booth stay in `RecordsSession.requests`.

`records_intent.py` knows more or less bass, darker, brighter, build, drop, calmer and harder. A request is one-shot, the
latest wins, and it lasts 15 minutes. **It steers a later pick and never the record playing,** so she must not say the sound
changed. It moves a candidate up only on positive evidence in the profiles, and "build" and "drop" need a counted phrase.
Voices, drums and tempo are declined with the reason. A pick already in flight is put off by its generation, so she can't
promise to change a choice already made.

### Her skills

`dj_skills.py` is a catalog of moves over controls the mixer already renders. Each entry has a purpose, preconditions,
timing, limits, the lanes it owns, an explanation and a way out, and is checked against `ENGINE_CAPABILITIES`.

- **What is in it:** a little build pressure, a drop reveal, the older phrase EQ move where no aligned profile speaks, headroom
  in a blend, the upper-band exchange, the old record's air easing, and leaving a breakdown or a groove alone.
- **Timing.** A profile worker compiles at most 64 solo actions per record, and the planner four per blend. Profile times are the
  record's own seconds, so allow for the stretch. The renderer only evaluates bounded ramps.
- **The hand wins.** Touching a control at the booth takes that lane from her (`CrossfadeSource.set_control`): her move eases
  out over a bar and doesn't come back until KAIA MIX.
- **Never claim a control the mixer lacks.** The slip roll, jog bend, pitch fader and master echo are the operator's; none is
  hers yet. No scratches, filters or stutters before each has a real, bounded signal path.

## The voice thread

- **Nothing in the 20 ms callback reads a disk or the network, decodes, hashes, plans or calls a model.** Work is prepared on
  the request, picker or planner thread. `CrossfadeSource.read()` runs on a renderer worker and only indexes bounded buffers;
  Discord reads `BufferedRecordsSource`, which hands over a finished frame, or silence, and never waits.
- **The buffer is `music.records_audio_buffer_frames`** (15 frames, about 300 ms). Every control is heard that much later, so
  keep it small.
- **One snapshot a frame.** `read()` takes plan, incoming and start frame once, and `_advance` checks them again under the
  lock. A plan called off in between once stopped a set.
- **A deck is swapped at a frame boundary.** Warm the new decoder off the renderer, check the record and who owns the
  transition again under `CrossfadeSource._lock`, swap, and close the old decoder after the lock.
- **A late decoder plays silence, on time,** so no meter saw it: `DECKS_STARVED` counts those frames, and a set waits for
  `FIRST_DECK_FRAMES` of its first record. The line that ends a set (`[records] set ended`) has the gaps over `LATE_S`, the
  shorter ones over `JITTER_S`, and the buffer's low-water mark.
- **Music does not start into a load** (`voice_busy.loading`). Whatever holds the interpreter says so, and `!music` waits with a
  progress line, 120 seconds at most. A set about to start already counts as `playing()`.
- Opus is told the stream is music (`OPUS_SIGNAL`): on "auto" it changed coding mode on quiet bars.

## The booth

`dj_dashboard.py` and `assets/dj/index.html`, served on 127.0.0.1. **It shows only the mixer's own state:** the decks, their
grids, the plan, the gains applied this frame and the levels produced, at 20 Hz. If the mix did not do it, the screen does
not show it.

### The decks and the mixer

- **The controls are real.** `records.Controls` (trim, three-band EQ, faders, crossfader, master) multiplies the automix.
- **The free deck works like a CDJ.** A click in the crate loads it with its fader down. Dragging its overview, jog or lane
  moves its cue, snapped to a bar. ▶ starts it at the tempo on air, on the same beat of the bar (`play_hand`), and it takes
  over after `HANDOVER_S` of the other being silent.
- **NEXT** with a deck played by hand is Kaia finishing the mix (`finish`). The button has one name; the line under it says what
  it does now.
- **A cue set on the record already in her plan** calls the plan off and plans again from the cue.
- **A knob shows what is applied:** the hand's setting times the automix and her hands. The yellow dot is the hand's own
  setting, and a knob she is holding turns pink with an arc and a dB badge.
- **Crossfader laws.** `standard` keeps both sides full around the centre, `constant_power` is an equal-power pair, `cut`
  switches in the middle. Each deck is on A, B or THRU, which bypasses only the crossfader. A change ramps over eight
  frames; a hand on the fader acts at once. Reset gives back standard, A and B.

### The operator's tools

| Tool | Limits | Lets go |
|:--|:--|:--|
| **Cues** | One memory and eight hot cues a deck, in `memory/records/cues.json`, keyed by the audio, never in the catalog. An empty pad stores, a filled one recalls, Shift-click overwrites, right-click clears | Refused once a transition has started, and while a loop owns the deck |
| **Loop** | 1, 2, 4 or 8 beats, 500 frames at most, on a counted deck with no transition active or being prepared | Exits at the next wrap. `Deck.played` stays monotonic, only `Deck.at()` wraps |
| **Slip roll** | 1 to 8 beats, 600 frames (12 s) at most, from the next counted bar. The record goes on underneath | On release, back to where it would have been |
| **Jog bend** | 0.92× to 1.08×, 500 frames (10 s) at most. Tempo and pitch move together | On release, back to the pitch fader's setting |
| **Pitch fader** | ±8%, ramped over eight frames | Stays until moved. The tempo glide yields to it |
| **Master echo** | ½, 1, 2 or 4 beats of the tempo it was started at, feedback 0.65 and wet 0.50 at most, on the program and not on the phones | A finite tail of six repeats |

- **Loops and rolls are decoded ahead** on the request thread into a fixed buffer, and end planning and the glide wait while one
  of these owns the deck.
- **A lost pointer lets go:** pointer cancel, blur, a hidden page or a reload release a roll or a bend, and the engine has its
  own time limit.
- **PHONES is a separate path.** The cue has its own decoder, takes EQ and trim but not the faders or the master, and never uses
  up the program's frames. The browser hears it on `/phones/stream`, blended with the master, from a queue of at most 50
  frames a listener. Browser audio never goes back to Discord.

### What moves on the screen

- **Meters and playheads are timed by `heard`,** the frame being handed to Discord, not the newest one rendered. SYNC adds what
  Discord takes to play it (160 ms by default).
- **FX is a picture, AUDIO FX is a sound.** The header's FX pill turns on a stage drawn from the stream: a floor and horizon on
  the beat, bars from the applied bands, a reticle on the knob her hand is on, and heat that builds over a run of locked
  blends and breaks on a clash or a late voice frame. The AUDIO FX row is the master echo.
- **KAIA ON THE DECKS** is her feed (`dj_voice`): why the next record, the plan and any nudge, an echo-out or a swapped pick and
  why. Templated from real decisions; no model. The panel is [her avatar](avatar.md): her mood moves the face, her pulse is the
  tempo on air, and she looks toward the deck a blend brings in.

### What it costs to draw

The page has one thread, and a hand on the platter waits behind whatever frame is being drawn. The rules that hold it at
60 frames a second:

- **No canvas blur per frame.** What glows is drawn once into a `layer(owner, name, key, w, h, draw)` and stamped. The key
  names everything the drawing depends on.
- **Draw and write only on change** (`unchanged`, `setText`, `setHTML`, `setClass`, `setTitle`, `setStyle`).
- **No `mix-blend-mode` over the window,** and no layout read in a frame: sizes come from a `ResizeObserver`.
- **A control is sent while it moves** (`sender`): the first value at once, then the newest at most every 35 ms, one request in
  flight. Replies switch off Nagle's algorithm, which cost 43 ms each.
- **MATCHES holds its tempo under a hand** and draws the best `MATCH_ROWS` of each group; the search box finds the rest.
- **Every control is visible at 1600×1000,** the size the window opens at. No grid column may be widened by its contents. Knobs
  use pointer capture, never pointer lock, and the page can't be zoomed.
- Without GPU acceleration (`softwareGL`) the avatar runs at 6 frames a second.

### The windows

Both dashboards open as desktop windows (`utils/infrastructure/system/app_window.py`): GTK around a WebKitGTK view, run by the
*system* Python, which has `gi`. `!music records` and `!music booth` use a window that is already open.

- **The GPU draws the page.** Software drawing (`WEBKIT_DISABLE_DMABUF_RENDERER=1`) is used only when the window dies within 15
  seconds of opening. Set always, it ran the booth at 7 frames a second.
- **Sound needs `gst-plugins-good`.** Without its `autoaudiosink` a browser is used instead: Chromium, then Brave, then Chrome.

## Checking a change

| To check | Do |
|:--|:--|
| A blend | Render it through the real `Deck` and `CrossfadeSource` and measure the two decks in what comes out ([how](records-what-was-tried.md#how-to-measure-a-blend)). Then listen |
| The lock check | Click tracks *and* real pairs, in a band it doesn't use, on the same random pairs before and after |
| The mixer | `test_records.py`; CI runs it (`records-audio-tests.yml`) on any change to `records.py` |
| The booth | Real gestures in Chromium (`tools/tests/browser/`): click, Shift-click, right-click, drag, hold. Then the engine's state. Never a direct POST, and never by reading the HTML |
| Speed of the page | WebKit, not Chromium, where it was fast throughout |
| Taste | People listening to whole sets |
