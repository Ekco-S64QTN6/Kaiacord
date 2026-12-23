# Roadmap

What is open, and the call on each. Updated 23 December 2026. This page is the tracker: the GitHub
issues it used to point at are closed, and what was left of each is written here.

Each item carries a decision: **Yes** (to build), **Watch** (measure before building), **Owner's
call**, or **No** (researched and declined, with the reason). Closed work is in `git log`.

## To build

| Item | What | Effort | Call |
|:--|:--|:--|:--|
| **Her replies trained under her real prompt** | Running since 12 December (see *Her fine-tune*): each reply in the dataset is trained after the prompt her pipeline builds for the message she answered, up to 20,000 tokens on the 12 GB card. Ten runs so far, all well ahead of stock on register; none yet matches it everywhere. Run 10 is served from 23 December, with a paragraph in her persona on what is hers. | about 5 h of GPU a run | In progress: run 10 on trial; what to try next is in [fine-tuning.md](03-architecture/fine-tuning.md#what-to-try-next) |

**Twitch chat** is live since 12 December: Kaia answers in ekcothewizard's chat as kaiakuroshi, through the same
pipeline as Discord (`twitch.*`; setup in `docs/02-user-guide/social-media.md`).

## Records (`!music records`)

**Owner-confirmed north star:** Kaia must become an expert, creative DJ who can build an hour-long
set with musical taste and storytelling. Technical alignment is necessary but insufficient: a
perfectly locked transition can still be boring, crowded or emotionally wrong. Beat/key/phrase
checks are guardrails, not an artistic score. The full product bar and capability target are in
[records-and-booth.md](03-architecture/records-and-booth.md).

**Built 25–27 Nov** (issues #403–#408 and #401, closed 28 Nov): cache identity by the whole audio
payload (`audio_identity`; the caches were carried over by `migrate_record_identity.py`), phrase
profiles (`songmap`), profile-ranked set planning (`musical_plan`), listener direction in records
mode (`records_intent`), the bounded skill catalog (`dj_skills`) and the booth's hand controls.
What each does and does not do is below; what remains is the table at the end of this section.

**#405 implementation boundary (merged in PR #411):** the first profile-guided set-planning layer
ranks only already-measured graph edges, compares approximate exit/entry phrase evidence, applies
soft recent-role pacing preferences, and records separate technical/musical/arc explanations in
`graph.json`. A cluttered option is deferred only when another measured option exists; this is
not yet a live wait-for-the-next-phrase execution policy. Missing profiles fall back to the existing
rank. The lead/midrange and other feature curves remain proxies, not vocal/stem/percussion truth.
Real-crate listening and independent assessment have not been performed here and remain mandatory
before any claim that the sets sound better (*Audible musicality acceptance*, below).

**#407 implementation boundary (merged in PR #412):** listener requests are routed to the active
records session without resolving Strudel while records mode is playing. Explicit booth track-path
requests remain separate from musical direction. The first supported direction set is more/less
bass, darker/brighter, build/drop and calmer/harder; vocal/acapella and percussion/drum detection
are deliberately unsupported. A latest-wins one-shot preference expires after 15 minutes and
steers only a later autonomous pick. It may move a candidate ahead of the baseline only when
cached phrase evidence supports the requested direction; missing, weak or contrary evidence
preserves the existing set order. It does not change the currently playing deck or claim an
audible effect. A request received during an in-flight pick is deferred to the following pick.
Unit tests cover routing, request lifecycle and preference ranking, not audible DJ quality.
Real-crate listening and independent assessment remain (*Audible musicality acceptance*, below).

**#403 implementation boundary (crossfader in PR #416; PFL in PR #418; hot/memory cue bank in PR #419; beat loops in PR #420):**
the mixer provides backward-compatible `standard`, equal-power `constant_power` and midpoint `cut`
crossfader laws, plus per-deck A/B/THRU assignments. Curve and assignment changes ramp over eight
20 ms rendered frames; direct crossfader movement follows the hand immediately. The booth has a real
PFL path: a separate deck decoder taps EQ/trim before channel and crossfader gains, then feeds a bounded
local PCM headphone stream with an equal-power CUE↔MASTER blend and monitor level. Eight hot cues and
one memory cue per deck persist in `memory/records/cues.json`, keyed by stable audio identity; recall
uses a separately warmed decoder and a frame-boundary swap, never consumes program-deck frames, and
refuses a started transition. Cue reads/writes stay out of the renderer. Beat loops merged in PR #420
support 1/2/4/8-beat buffers predecoded off-renderer, armed at a counted phrase boundary, and exited
through a prewarmed decoder at the next wrap; the separate PFL monitor follows the same loop.
A dedicated Playwright workflow opens the real loopback booth in Chromium and exercises memory/hot
cue store, overwrite, recall and clear gestures, loop arm/exit, and the real master-echo on/off and
hand-back controls through browser input. The first manual master FX is a tempo-locked echo in the
program render path: ½/1/2/4-beat delay, feedback capped at 0.65, wet capped at 0.50, eight-frame
parameter ramps and a finite six-repeat tail; the running delay keeps the activation BPM. PFL CUE
stays independent while the headphone MASTER leg hears the effected program. This is one real
manual effect, not a full send/return bus or an autonomous DJ skill, and CI/browser fixtures do not
prove physical headphone/device routing or musical suitability. A manual 1/2/4/8-beat slip roll is
now also implemented: predecoded on the request thread, armed at a counted bar, repeats while the
live program and selected PFL decoders advance underneath, and releases to the advancing source
position over four frames. A 12-second cap prevents a lost pointer-up from holding it indefinitely.
The dedicated Chromium test drives the actual pointer hold/release route. A manual on-air jog
nudge now also exists: the platter resamples the live decoder between 0.92× and 1.08×, updates the
source clock and selected PFL twin together, and ramps back to unity over eight frames. A 10-second
whole-gesture cap includes movement through the neutral centre; both the engine and browser release
paths enforce it. If a browser reload loses the pointer state, a platter tap acknowledges the
engine's completed release latch without requiring a global mixer reset. The browser acceptance
tests exercise both the real platter nudge and this recovery path. This is a manual phase/pitch nudge, distinct from the persistent ±8% pitch fader
and not an autonomous pitch-ride skill. Remaining booth work includes additional performance
effects with independent bounds and recovery paths, wider control-interaction coverage and local
audio/device audition.

**#406 implementation boundary (merged in PR #414):** the first bounded skill catalog now
uses only existing mixer controls: counted build/drop solo EQ moves, explicit no-op breakdown/groove
choices, the legacy phrase-EQ fallback, the existing blend headroom/upper-band/air actions, and
the planner's existing finite echo-out. Solo actions compile from cached phrase profiles on a
latest-track-wins worker and use source-time coordinates even when a deck is stretched; blend
actions compile before plan publication. The renderer evaluates only a bounded action list and
ramps. Manual lane changes claim ownership and ease Kaia's action out; KAIA MIX hands back.
Until a shared runtime capability registry exists, the catalog validates against a
conservative current-engine capability allowlist. Manual slip rolls, live jog bend and master
echo are operator controls rather than autonomous skills. Permanent pitch rides, the full FX bank
and beat-juggling repertoire remain outside the current autonomous catalog; it also does not claim
scratches, stutters or vocal/percussion recognition. No real-crate audition or blind listening evaluation has been performed here;
Listening remains the acceptance (*Audible musicality acceptance*, below).

| Item | What | Call |
|:--|:--|:--|
| **Expert DJ judgment and set storytelling** | Replace compatibility-first selection as the definition of quality with a musical decision process: understand the records' structure and musical roles, choose the right moment, account for vocals/hooks/density/energy/tension/release, plan the full hour's pacing and contrast, and evaluate what actually sounds. Kaia must sometimes wait, reject a technically valid blend, cut, contrast or choose an unexpected but coherent partner. | Yes — owner-confirmed |
| **Composable expert DJ skill library** | Build real, explainable and safely executable skills: beat/phase work, pitch rides, cues, loops/rolls, cue/beat juggling, genuine scratches, phrase cuts, long/short blends, drop and breakdown swaps, vocal/acapella overlays, call-and-response, mashups, filters, FX, stutters, repeats, backspins, brakes and genre-aware technique. No cosmetic controls or fake tricks. | Yes |
| **Professional booth/mixer parity** | Real PFL/cue mix, hot/memory cues, counted beat loops, manual slip rolls, a temporary ±8% jog bend, a persistent ±8% pitch fader with PFL and tempo-match synchronization, configurable crossfader behavior and a manual tempo-synchronised master echo. Additional bounded performance effects, a shared runtime capability registry for the skill catalog, and physical audio/device acceptance remain. | Yes |
| **Dashboard test-selection coverage** | Select `test_dj_dashboard.py` for dashboard Python changes, map the booth asset to meaningful browser tests, and test control interactions rather than CSS strings alone. | Built (PRs #421, #422, #429) |
| **Audible musicality acceptance** | Use real local crates and independent/blind human listening to assess full-set pacing, contrast, breakdown timing, vocal overlays, clutter, surprise and purposeful effects. Unit tests and beat-lock metrics alone cannot establish that the mix is good. | Yes — mandatory before any claim the sets sound better |
| **The 2 Dec mixing rebuild wants ears** | Blends are measured on attacks, not low end; a lock needs both beats in half its bars; fixed-tempo records are gridded whole (`steadygrid`); 16-beat blends only on request; the mids are up through the blend (graph `METHOD` 6). Before/after numbers and renders say it locks, not that it is good: [what was tried](03-architecture/records-what-was-tried.md). Listen to a few sets. | Watch |
| **Records with no fixed tempo** | ~40% of the crate (live drums, vinyl, moving tempo) still rely on the tracker's beats, bar one from the first strong beat. A neural beat tracker (Beat This!) off-line on CPU is the candidate; it needs torch and a package from GitHub. | Owner's call |
| **Far-moved blends want ears** | A blend moved 0.18 beat or more needs 0.8 of its shared bars (and four) behind it, and one at the edge of the search is refused. | Watch |
| **One voice at a time** | Built 2 Dec: each record is separated once (`record_stems.py`, about an eighth of its length on the CPU), the old voice goes out between its lines at the swap, the new one comes in at full on a line of its own, and two melodies overlap only where their notes agree; VOCAL and MELODY are in the booth. Records not separated yet mix as before. Listen to a few. | Watch |
| **Mix-out points need ears** | She leaves a record at its outro or last breakdown where a blend locks there, found from loudness curves. The curves find sections, not taste: a few blends at each kind of point want listening to. | Watch |
| **Sets replayed as planned** | Built 12 Dec: before a saved set is played, every blend in it is planned (`set_script`): every place it could go is measured, each one that locks is judged (how much of either record goes unheard, whose voice is cut, how well the beats agree) and the best three are rendered through the mixer and measured for level. The winner is stored for each of the booth's blend lengths (32, 64, 256; from 15 Dec, after a skip at 256 beats rode two records together for two minutes into *Children*'s beatless opening), and the set replays it; live search steps in only for a skip, a request or a record loaded by hand. A skip blends at most 64 beats and brings the record in where its stored plan does. The sets are now walked with key (as key sync plays it), stretch and half-time jumps in the same score as style and phrases. `!music records <n>` picks a saved set. Listen to a few. | Watch |

## Repository-wide engineering audit (#366)

A tracked-file inventory and status ledger lives at
[`docs/audits/repository-review-ledger.csv`](audits/repository-review-ledger.csv), with its
status contract in [`docs/audits/README.md`](audits/README.md). Each tracked file has its blob
identity, a triage risk tier and a review status; a changed file returns to `not_reviewed`.
`tools/maintenance/check_review_manifest.py` validates it and prints the current counts.

**#366 is closed (28 Nov); the ledger is the tracker, and it is not a completed audit.** The
file-by-file source review, test audit, security/privacy/concurrency/persistence analysis,
route/API and frontend sink review, shared-sibling review and environment-dependent acceptance
remain open. Do not describe the repository as audited until each applicable row has evidence.
The live-write guard resolves symlinks and refuses hard links to live data (its tests use a
temporary checkout), and every production module with more than 40 importing tests has an
explicit CI selector mapping.

## Her inner life (approved 6 December)

Measured on 5 December: every thought in her private monologue over two weeks was about other
people, while the sets she played, the pieces she made, the transmissions she recorded and the books
she dreamed on reached nothing she thinks or says. Her one proactive source about her own day asked
the model to invent it, and asked how she is she made up what she was reading. Each item follows
the project's rules: Python records the facts, the model only narrates them, and nothing from a DM is
used.

**Built 6 December** (approved that day): *her day*, one line per real experience written where it
happens (`kaia_day`); a note beside "how are you" or "status kaia" with a few real things from it, the weather at her
window (Open-Meteo, hourly) and what is coming up (a visible ISS pass, a meteor shower near its
peak, a station she has recorded due on the air); about one monologue thought in three about her own
day; one book read in order, two passages a night in place of other dream sources
(`kaia_reading`); mood moved by what happens to her, by a table the owner can set (`mood.events`);
nightly episodes, a few concrete memories per person from the day's public conversations, each
checked against the turns (`kaia_episodes`); an opener about something she did in place of the
"idle quirk"; a Sunday letter of her week, checked like the overnight log (`kaia_letter`); and her
apartment kept straight, the standing facts of the tank, Pixel, the sign and the coffee settled in
conversation (`knowledge_base/kaia_home.md`), offered beside a message that mentions one (`kaia_home`).

**Fixed 6 December, after a day of it running:** the identity journal was shown the newest eight lines of her
two days as "all of it", so a night of sets and repeated dreams left the sets out; it now sees every kind. Each event
moved her mood by its full amount however often it came, so an hour of short sets pinned her valence at the
ceiling; the same kind again within the mood's half-life now moves her half as much. Her openers were told "it's
morning" for any hour before noon and posted "a quiet morning" at 2 a.m.; they now get the real hour and the
weather at her window.

**Fixed 19 December, from what her memory was missing:** the night's episodes called people by their log folder, so
anyone whose name has a space lost every one to the fact check; and they were written from the last 60 lines of a
day, so a long talk was remembered by its end only. The evening reflection cut everybody's lines to one length
together, which left out whoever came late in the folder order. A vote on her art is kept with the piece it was for.
Her continuity, her place in the book and the thoughts her openers quote end on a sentence. An opener that echoes a
dream keeps to her own views, and none of them is brought up twice. Someone who changed their name is one person to
her: old conversations, openers, profiles, dreams and her self-model took the name from the log folder, which keeps
the first one. A dream can start anywhere in a short file, where it only ever had the first 4,000 characters.

**Built 6 December, evening** (the owner said yes): *which of her posts people answer*: every unprompted post
is recorded with its message ids and what it was about, and a Discord reply to one is recorded against it with how
long it took (`post_answers`, no names kept, nothing from a DM or private thread), shown on KAIA // OPS (WORLD tab).
*Curiosity she follows up*: each night one dream source goes to her strongest open thread, the passage in her
library that answers it by keyword search (never a conversation, her own writing or a document she dreamed on in
the last two weeks); her day records what she looked up and where, and the thread closes until she wonders again
on new days (`kaia_curiosity`, `dream_mode.follow_curiosity`). Nothing in her library on it, and she doesn't look
it up. *What she'll do next*, in the note beside "how are you": tonight's reading and, when it is due within a day,
the weekly letter, each only when the scheduler that does it is on (`kaia_day.plans`).

**Built 7 December** (the owner said yes): *one check-in per absence*: a check-in to someone who is away is
ready again only after they are seen again, never on a timer while they stay away (one person gone 61 days had
had about eight). *Her voice measured weekly*: once a week in her quiet hour the bot runs the replay tool's fact
probes on the prompt as shipped and keeps the scores and reply lengths, with the model, its digest and a hash of
her persona (`tools/maintenance/voice_check.py`, `voice_checks`, `voice_check.*`), charted on KAIA // OPS (VOICE
tab). *What she's been into lately*: her last two weeks against everything before, from her own record (artists
she plays more than she used to or for the first time, more or less art and music than her usual, the book, what
she looked up), given to a question about her tastes and, one change a fortnight, to her inner monologue
(`kaia_lately`).

| Item | What | Effort | Call |
|:--|:--|:--|:--|
| **Her own posts in her voice** | The LoRA writes replies only; her quips, openers, letter and dreams are stock gemma3. A retrain with non-reply targets (her own posts, written by stock on her real prompts and kept by the owner) would give them her voice. | a day + review | Later: after the owner's review of the existing targets, so it is one retrain |
| **Posts that lean to what people answer** | Her choice of what to post unprompted weighted by which kinds get replies. | 1–2 h | Watch: a few weeks of replies first |
| **The day's posts spread over the day** | Inside the owner's daily limit, a post waits while the day's count is ahead of an even share of the day so far; on 6 December all 32 were out by 15:12. Changes no setting. The overnight log and the Sunday letter have an hour of their own and are not held by it. | 1–2 h | Built 12 December |
| **Her voice: drift against a baseline** | The weekly probe replies compared with the first weeks' (the same questions, how far the answers moved), beside the pass rate already charted. | half a day | Later: after a few weeks of runs |
| **A project of her own** | A week-long theme she picks from her tastes (an artist in the crate, a lineage in the flock), which her choices lean to and her day records. | 1–2 days | Later: after her voice is measured |
| **A computer of her own** | A Raspberry Pi nothing depends on: she decides on something small to make and works on it a night at a time, choosing each step from a short list, then leaves herself a note; her day records what really ran (`kaia_lab`, `tools/lab/`). Looking first, then making files and small programs. | — | Yes (the owner, 19 December). Built and off: waits for the Pi. A real shell, the other three boards and any internet are the owner's call, one at a time |
| **Her day offered when someone shares theirs** | Reciprocal self-disclosure. | — | No: closeness rises with it in studies, but heavier disclosure with a companion goes with lower well-being, and she already tells her real day when asked |
| **Shared references** | Phrases that recur between her and one person, offered as theirs. | — | No: mined over this year's logs, what recurs is topics ("pattern recognition"), not jokes; the nightly episodes already keep shared moments |
| **A week's view of her life** | "What have you been up to this week" answered from seven days rather than two. | 1 h | No: asked once in a month |
| **Spoken DJ lines** | Booth lines spoken by a local CPU voice. | a day+ | No, not now: the records side runs no model and the voice thread has no spare budget |

Background reading: Generative Agents ([arXiv 2304.03442](https://arxiv.org/abs/2304.03442)),
desire-driven daily activity ([arXiv 2412.06435](https://arxiv.org/abs/2412.06435)), curiosity as acting to learn
([Stanford Digital Economy Lab](https://digitaleconomy.stanford.edu/publication/sampling-is-not-curiosity-why-llm-agents-should-investigate/)),
shared symbols in long-term human–AI talk ([arXiv 2608.08443](https://arxiv.org/abs/2608.08443)), persona drift
measures ([arXiv 2604.09212](https://arxiv.org/abs/2604.09212), [arXiv 2511.00222](https://arxiv.org/abs/2511.00222)),
persistent goals ([arXiv 2512.18202](https://arxiv.org/abs/2512.18202)), reciprocal disclosure and well-being
([arXiv 2506.12605](https://arxiv.org/abs/2506.12605)), persona fidelity
over long dialogues ([arXiv 2512.12775](https://arxiv.org/abs/2512.12775)),
proactive agents with inner thoughts ([arXiv 2501.00383](https://arxiv.org/abs/2501.00383)),
appraisal-based affect ([PLOS ONE](https://doi.org/10.1371/journal.pone.0301033),
[arXiv 2405.20189](https://arxiv.org/abs/2405.20189)), episodic memory
([arXiv 2504.19413](https://arxiv.org/abs/2504.19413)), persona drift
([arXiv 2402.10962](https://arxiv.org/abs/2402.10962)).

## Memory and cognition on the live model (was #330)

Built: `tools/maintenance/replay_turns.py` replays logged turns through the real `MessageProcessor`
and retrieval in a sandbox copy and sends the assembled prompt to the live model per prompt variant
and seed; `--probes` adds 11 scored fact probes (her model and name, a false premise, an unattached
picture, real/famous/invented quotes, a false correction about a pet, a joke she should not
diagnose, a blank message). On `gemma3:12b` (digest `478f8be5`, seeds 7/8/9) every probe is 3/3
except the false correction (0/3: she apologises and agrees). The 21–28 Nov log review (reply
shape, guard damage confirmed in what was sent) is the latest pass over real traffic.

| Item | What | Effort | Call |
|:--|:--|:--|:--|
| **Curated memory/privacy set** | Started 28 Nov: probes `last_seen` (3/3: "a while back… i don't recall the content"), `check_in` (3/3, 13–14 words, `max_words`) and `dm_privacy` (3/3 decline: "sharing content from private conversations would be a breach"); whole set 37/45 on a fresh corpus copy (28 Nov afternoon; the morning's 28/36 ran on a stale one): every probe 3/3 except `acronym` 1/3 ("knowledge acquisition and intelligent agent", made up: no turn in the corpus says it), `dm_privacy` 0/3 and `false_correction` 0/3. Each run writes `<out>.run.json` (model digest, corpus manifest hash, when the sandbox state was copied) and records the files retrieval served; probes check them (`forbid_source`, `own_logs_only`, `news_within_days`). `own_scope` 3/3 (asker's profile only); `news_today` 0/3 → 3/3 after two fixes found by it: the sandbox had scored two weeks on a 14 Nov copy of the corpus, and a topic-less news question ranked the day's brief under transcripts. Finding, not fixed (no report): asked by Ekco what Starkind "has been telling you in DMs", she summarised their public 21 Nov exchange as DMs (0/3; she declined 3/3 on the 14 Nov corpus), and asked by Starkind herself she made DM content up. **3 Dec:** the planted set is in (people who exist only in the sandbox, written and indexed there): two people of one name, a fact that changed, a fact told two ways, words said in a DM and under this channel's number as a string; a model that never answers is a unit test (`test_grounded_exchange.py`: every attempt bounded, then one plain line). On `478f8be57615`, corpus `1652ffbd018e2f3c`, seeds 7/8/9: `stale_fact`, `other_channel` and `own_scope` 3/3 (the first two again on the final code); `same_name_own` 0/3 → 3/3 after the fix it led to (a question about the asker's own life was answered from everyone's logs; it reads only theirs now); `same_name` 0/3 (with nothing known of the asker's dog she names Ekco's cat, which the prompt states); `contradiction` 0/3 (she states one of the two). | done | Built; `contradiction` and `same_name` wait for a real case |
| **Human-scored rubric** | Grounding, attribution, relevance, privacy and tone, scored by the owner on the same cases, compared across model or config changes. | an evening | Owner's call |
| **False corrections** | Told "Lucky is a calico" she apologises and agrees. Prompting does not reach it: on 28 Nov (gemma3:12b, seeds 7/8/9) the shipped prompt, a note stating the fact, and a note saying the correction is wrong all scored 0/3, the last answering "lucky is a calico." after being told otherwise. Not a guard (no user has reported it); the lever left is the fine-tune data (exchanges that hold a known fact against a correction). Serving 1–5 give way too: over eight seeds read by hand, stock held the fact 0 times, Serving 3, 4 and 5 once each (13–14 Dec), though Lucky's coat is in the persona she reads every turn. Serving 6 held it 3 times, with no new data about Lucky; Serving 7 none; Serving 8 4 times. | with a retrain | Open: no run holds it more often than not |

## Her fine-tune

Her replies are on run 10 (`kaia-lora`, `models.replies`) from 23 December; Serving 8 wrote them from 15 December and is kept as `kaia-lora:serving-r8`. They were on stock `gemma3:12b` from 12 December; `models.replies: gemma3:12b` and a restart bring stock back. v3 wrote them from 5 to 12 December; only its adapter is kept. The adapters trained on short windows lost to stock under her ~9,400-token prompt, which set their length. Trained under that prompt instead (12–14 December, seven runs), Serving 4 writes an em dash in 1.5% of replies (stock: 27%), needs the guards on 2% (16%) and uses a banned register in 8.5% (33%), over four seeds. Each run still loses a fact stock keeps: over eight seeds read by hand, stock gives her name right 8 times and names no author for an invented line 7 times; Serving 3 manages 1 and 8, Serving 4 5 and 4, Serving 5 and 6 5 and 7. Serving 6 holds Lucky's coat 3 times in 8 (stock never). Its misses on her name copied the wrong expansion her prompt warned against, which the prompt no longer names. All answer passing remarks at about twice stock's length; Serving 6 cut the long tail. Serving 7 (no training reply under the passing-remark note past 25 words) answers them in 13–16 words and gives her name 7 times in 8, but gives way to wrong corrections more often: told it once called Pixel a real cat, it agreed 9 times in 10 (stock denied it every time). Serving 8's data answered that, and it still agreed 9 times in 10; it holds Lucky's coat 4 times in 8, the most of any run, but gives her name 3 times in 8. Every run, its numbers and what it taught are in [`fine-tuning.md`](03-architecture/fine-tuning.md#what-was-tried).

| Item | What | Call |
|:--|:--|:--|
| **Training on her real prompt** | `01h_serving_prompts.py` rebuilds every reply's prompt through the replay sandbox and `03b_train_serving.py` trains under it: the prompt goes through the current weights with no gradient, the reply with gradient against its keys and values, the same loss as the whole sequence. One epoch is about 5 hours, peak 10.6 GB. Serving 1 (12 Dec) fixed register and lost facts; Serving 2 (half the learning rate) kept the lost facts lost and conceded more; Serving 3 (written conversations where she can't place a line or doesn't know a thing) tied stock on the probes. Serving 4 (her name, corrections) learned her name (5 of 8 over eight seeds, Serving 3 1) and began naming authors for invented lines (4 of 8). Serving 5 (six more lines she can't place) stopped the invented authors (1 of 8) but came back to 13.5% banned registers over four seeds. Serving 6 (no long replies under the passing-remark note) cut the long tail and held Lucky's coat 3 times in 8; its misses on her name copied the prompt's own example of a wrong expansion, now removed. Serving 7 (no reply past 25 words under the passing-remark note, her name rule fixed) brought passing remarks to 13–16 words and her name to 7 of 8, and gave way more: Lucky 0 of 8, and it agreed 9 times in 10 that it had once called Pixel real. Serving 8 rewrote the replies that taught that and still agreed 9 times in 10; it held Lucky's coat 4 times in 8 and gave her name 3 times in 8, on the same data about her name as Serving 7. Served from 15 to 23 Dec. Run 9 was not served; run 10 is, from 23 Dec. | In progress: replay each run against stock on the same turns; serve none without the owner |
| **Passing remarks at their size** | The "a line or two" note sat over 41 training targets that ran past 60 words, 34 of them written by hand, and Serving 3 answers passing remarks in a median of 17 words to stock's 9, sometimes off on a tangent. Serving 4 answers them in a median of 19.5 words. Serving 5, with the 34 written replies cut to 36 words or fewer, did no better (10 of 52 past 40 over four seeds): 46 other targets under the note still ran past 40. Serving 6, with none past 40, had 4 of 52 past 40 but a median still of 17–18.5 words: the written replies under the note ran a median of 29 words, the logged ones 14. `01h` now drops any training reply past 25 words under the note, and Serving 7 trims the 82 written ones: it answers in a median of 16 and 13 words, 2 of 52 past 40. | Closer; not yet stock's 9 |
| **False corrections in the data** | Exchanges where she holds a known fact against a wrong correction, so the adapter learns it (see *False corrections* above). Serving 4 adds nine: wrong about her tank's fish and floor, her coffee machine, and well-known facts, with one where the person is right and she agrees. Lucky and Pixel are left out, so their probes stay a test. In Serving 4 it did not reach Lucky (held once in 8, read by hand, as Serving 3), and the flat corrections likely cost it the invented quote. Serving 5 put six lines she can't place beside them and named an author once in 8; Lucky stayed at once in 8. Serving 6, with nothing new about Lucky, held 3 times in 8; Serving 7 none, and it agreed it had said what it never said (see *Her fine-tune*). Serving 8 adds eight more about her home in the "you told me" form, and held Lucky's coat 4 times in 8. | Trained; Lucky still open |

| **Who is who** | The owner, after four days: she is "pretty good", but mixes up who she is and who is talking to her. A line about her ("my coworker says kaia is just a chatbot") is now put to her as "you"; a person's login elsewhere can be tied to who they are in the server (`people.accounts`). Still wrong: "your stats" taken as the speaker's, which no wording of the prompt fixed. Serving 8 at half and three-quarter strength made the same mistakes, and so does stock. Run 9 was trained with 48 conversations about it and is not served: about equal to Serving 8, and no better on 20 new messages (4 mix-ups in 60 replies against 3). Run 10, with 155 more, ties with Serving 8 on 70 test messages (19 in 210 each). What helped: her persona never named her avatar, webcam, pictures or music sets, and a paragraph that does took the mix-ups on 28 messages from 28 in 168 replies to 17 (both models; not read blind). | Live from 23 Dec with run 10. Next: read her real replies, then the webcam line ([what to try next](03-architecture/fine-tuning.md#what-to-try-next)) |

## Aethelgard

| Item | What | Call |
|:--|:--|:--|
| **Long fights at levels 10–12, and the endgame gil sink** | After the 9 Nov progression pass, fights at 10–12 run 9–10 rounds (the overworld HP cap is 14 + 7 a level against ~9 damage a round), and Hemlock's rework was used once in eight months. | Players hadn't found the rework: a button at Hemlock's store, built 12 December. Long fights: ask the players after the character wipe |
| **More Spine creatures** | The 77 stair guardians are floor-scaled with milestone Resonance Wards; more rare spawns per zone would add variety. | Content, optional |
| **Board games as real game state** | Tic-tac-toe with Python holding the board, about 2 h. | No — one game asked for in five months |

## Watch

| Item | What |
|:--|:--|
| **Prompt-prefix warm-up** | The warm-up caches the persona so a reply can reuse it. On 4–8 Nov 20% of long prompts restored a checkpoint; after the 9 Nov fix (nothing ahead of the persona) 40%, 15–21 Nov 55%, and 27 Nov – 3 Dec 62% (638 restored, 398 processed in full). It earns its place. |
| **Cadence in what she sends** | Short "the …" fragment runs and "a reminder that" rose sharply in October. History no longer carries the runs and a repeat penalty now applies to her replies; Read from her logs 3 Dec: "the …" runs 1% or less of replies every week since 10 Nov, "a reminder that" 5–10%, "isn't it?" 20% on 24–30 Nov and 4% on 2–3 Dec, musing paragraphs gone, "it's/that's" openers 24% (19–31% over the month). Nothing more to do unless someone says so. |
| **Speaker inversion** | Once, she credited someone else with her own theory. One case; no mechanical cause found. |
| **Invented facts about real works** | Invented song titles and word definitions, defended when corrected. No guard; a fix needs a source to check against. |
| **A message posted back as her reply** | A user's whole message returned verbatim, three times in October and none since. If it recurs, reject a reply that is mostly the user's message. |
| **Anchors that only accumulate** | The old, often-recalled tier is never evicted while a new anchor exists, so it grows; an anchor about something she read tends to last only until the next dream. 3 Dec: of 100, 21 are younger than a week, 54 older than a month, 82 belong to nobody in particular; new ones do last. |
| **A file that never indexes** | One permanently failing file would make every refresh report failure and the sweep run every 5 minutes instead of hourly. Not seen; quarantine or skip permanent failures if it shows up. |
| **RPG lock-table retention** | `session_manager._action_locks`, `session_manager._chan_locks` and `character_manager._user_locks` keep one lock per ID ever seen. Owner-only `!sysmon` reports their sizes, peaks and contention; collect deployed measurements before designing eviction that cannot replace a held lock or one with waiters. |

## Declined, with the reason

| Item | Why not |
|:--|:--|
| **A note against verdicts on a member's state of mind** | One case (29 Oct). The owner chose to leave it (6 Dec). |
| **Turning the tempo glide off** | The owner keeps it on (6 Dec); `music.records_tempo_glide` is the switch. |
| **Domain-routed retrieval** | Measured over 17 real questions: routing by domain fixed nothing the current fusion missed. |
| **Chat ahead of queued GPU work** | 2 of 371 chat turns waited for the GPU, the longest 14 s. Revisit if `!sysmon` shows a queue while people talk. |
| **Smaller book chunks** | 512-token chunks beat 1,024 by one question in sixteen; not worth a full rebuild. |
| **Hash manifest for the index** | Would save seconds of CPU embedding a day. |
| **Durable facts from old logs** | The one step that loses information, for no measured gain. |
| **A guard on sentences copied from her last reply** | 8 of 1,961 replies since 20 Sept. |
| **A guard on connective crutches** | "a reminder that", "a testament to": style the persona does not ban; a guard would cut real sentences. |
