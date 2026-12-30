# Roadmap

What is open, and the call on each. Updated 27 December 2026. Closed work is in `git log`, and how a
finished thing works is in the [docs](README.md).

| Call | Means |
|:--|:--|
| **Yes** | Decided: to build |
| **Suggested** | An idea with a reason behind it. Nothing is built until the owner says so |
| **Owner's call** | Needs the owner's decision, ears or eyes |
| **Later** | Waits for something named in the row |
| **Watch** | Built or seen once: measure before doing more |
| **No** | Looked into and declined, kept here with the reason so nobody looks again |

## What is waiting on what

- **On a few days of talk:** how fine-tune run 10 does with real people (*Her voice*).
- **On her first nights at her own computer:** the shell and what comes after it (*Her own computer*).
- **On the owner's ears:** her own record sets, rebuilt from 25 December with the new music. Blends picked by hand have been
  heard and are good; a whole set of hers has not been (*Records*).

## Her voice

Her replies come from run 10 of the fine-tune since 23 December, together with a paragraph in her persona
on what is hers (her avatar, webcam, pictures and sets). Everything else she writes is stock
`gemma3:12b`. Every run and what it taught: [fine-tuning.md](03-architecture/fine-tuning.md).

| Item | What | Call |
|:--|:--|:--|
| **Who is who** | She takes something said about somebody else as being about her, or the other way round. Two runs trained on 203 conversations about it did not move it; the persona paragraph took the mix-ups on 28 test messages from 28 to 17 in 168 replies. In her 98 real replies since run 10 (read 30 December) it is about 6, most often her own things taken for Ekco's. Next: pairs of a right and a wrong reply, below. | Waits for run 11 |
| **Run 11** | The data is ready: each prompt is built as the turn found her, 190 replies that were still stock's own words were read again (102 rewritten, 58 dropped), and "how are you" is answered from what she really did that day. First two comparisons without training, on 81 messages no run was shown: Gemma 4 12B as it comes, with a quick look at run 10 without the part of the model where facts are kept. They decide which model is trained. Then one whole run, 6 to 8 hours of the graphics card with Kaia off, read blind. After it a short second stage in which the untouched model writes its own replies and the tuned one grades every word: the one recipe found with numbers for a voice gained and the abilities kept, on models from 8B up and on bigger machines. [What others found, and the order](03-architecture/fine-tuning.md#what-others-found). | Owner's call: when the card is free for a night |
| **A newer base model** | Gemma 4 12B scores higher than her Gemma 3 12B on an independent writing test (1,290 against 1,131) with fewer stock phrases, at about the same size. Never tried with her prompt. Changing it touches everything she does, so the test comes first and the switch is a separate decision. | Test with run 11; the switch is the owner's call |
| **Right reply beside wrong reply** | A run only ever shows right replies. The replies marked wrong in judging, each with a right one to the same prompt, could make pairs for preference training. Memory is the doubt: one reply at a time already peaks at 10.4 GB of 12. | Yes, after the one above; probe the memory first |
| **False corrections** | Told "Lucky is a calico", she apologises and agrees. No prompt wording fixed it, and no run holds the fact more often than not (the best, Serving 8, 4 times in 8; stock never). | Open: only training data is left to try |
| **Her own posts in her voice** | Quips, openers, the letter and dreams are stock. Training on posts the owner has kept would give them her voice. | Later: after the owner's review of the existing targets, so it is one retrain |
| **"That's …"** | A quarter of run 10's replies open with "that's" or "that"; 6 in 100 of the ones it was trained on do, and 2 in 100 of stock's. A higher temperature does not help (7 of 31 replies at 1.0, 8 of 32 at 0.7). Look at run 11 first; else a case for the pairs above. | Open: measure after run 11 |
| **Drift against a baseline** | Once a week she answers the same fact probes and the pass rate is charted. Three runs so far: 38, 35 and 38 of 48. The answers themselves could be compared with the first week's too. The model changed on 15 and 23 December, so a baseline starts now. | Later: four weekly runs on one model |
| **Human-scored rubric** | Grounding, privacy and tone, scored by the owner on the same cases before and after a model change. | Owner's call (an evening) |

## Her inner life

Her day, the book she reads, her Sunday letter, curiosity, the weekly voice check and the rest are built;
[How Kaia works](03-architecture/how-she-works.md) describes them.

| Item | What | Call |
|:--|:--|:--|
| **A project of her own** | A week-long theme she picks from her tastes, such as an artist in the crate or a line in her flock, which her choices lean to and her day records. | Later: once her voice has settled. Her own computer may turn out to be this |

## Her own computer (the Pi cluster)

**Running since 28 December.** Four Raspberry Pi 3Bs; the fourth, Dreamer, is hers. Once a night, after her
dreams, she picks something small to make there, works on it a step at a time and leaves herself a note
(`utils/core/kaia_lab.py`; the Pi's side is `tools/lab/`). It was tried over 33 pretend nights with the real model against
a stand-in, and on the real board with scripted choices; her first real night was 29 December. The HER PI tab of KAIA // OPS
shows her nights. The other three are the sheep farm (`art.farm.hosts`). What isn't hers, from writing the cards to a job runner
and parallel programs, is a project of its own, [pi-cluster](https://github.com/Ekco-S64QTN6/pi-cluster): what is added there can be used here,
and nothing of hers goes there.

| Step | What | Call |
|:--|:--|:--|
| 1. **Read her first nights** | `memory/lab/sessions.jsonl` against the Pi's own log (`journalctl -t kaia-lab`), and what her day says about it against both. This is the first real test. Try it unplugged too: she should find nobody home and get on with the night. | Yes: from 29 December |
| 2. **A real shell** | Any command, as herself, on node 4 only. | Yes in principle (the owner): after a few weeks of nights that read well |
| 3. **A few websites** | Web text is written by strangers and could steer what she types, so it needs a short list of sites and comes after the shell. | Yes in principle (the owner), last |
| 4. **A long loop overnight** | One Pi takes two seconds off a 49-second loop, so the farm gains little on a loop somebody is waiting for. Three of them draw a loop alone in about six minutes. Their better job is one long, fine loop of her own flock: `tools/farm/long_loop.py` draws one by hand (15 seconds in five and a half hours). Open: she picks the sheep, it runs while everybody sleeps, and she posts it in the morning. | Owner's call |
| 5. **A floppy for the 486** | Something small she made on her Pi turns up on the old computer in KAIA // AQUARIUM a week later: at most eight frames of four lines, plain text, copied by hand at first. | Suggested, after step 1 |
| 6. **A second run she asks for** | When a result surprises her she picks from a short list ("same tank, different seed"), the desktop checks the choice, starts a fixed job on the other nodes and gives her the numbers the next night. Nobody's words go into it. The first fixed job could be postcards: she picks a spot in the Mandelbrot set (three numbers), the three boards draw it in seconds with pi-cluster's `mandelbrot.py`, and she sees a small text version the next night. | Suggested, after step 1 |

## Records (`!music records`)

**The goal, set by the owner:** an expert, creative DJ who can build an hour with taste and a story. Beats
that lock are a safety check, not a score: a perfectly locked blend can still be boring, crowded or wrong.
The full bar is in [records-and-booth.md](03-architecture/records-and-booth.md).

| Item | What | Call |
|:--|:--|:--|
| **Listen to the rebuilt sets** | Blends picked by hand from MATCHES at 256 beats "seem real good now" (the owner, 25 December). Nobody has judged a set she walked herself since the mixing was reworked in December ("still pretty subpar" was the verdict before it), and the sets are built again from 25 December for a crate four times the size. Listen for: where she leaves a record (outro or last breakdown), one voice at a time, blends moved far to line up, a 256-beat set, a skip. | Owner's ears; nothing may be called better before this |
| **Judgment and storytelling** | Choose by what the records are doing (voices, hooks, density, tension, release) and by the shape of the hour. Be able to wait, turn down a blend that locks, cut, or pick a surprising partner. | Yes: the main work |
| **Skills she can combine** | Pitch rides, cue and beat juggling, real scratches, drop and breakdown swaps, vocal overlays, filters, stutters, backspins, brakes. Each needs a musical reason, limits and a safe way out. No cosmetic controls. | Yes |
| **The rest of the booth** | More effects, each with its own limits and recovery; one shared list of what the engine can do, for her skills to check against; a test on real headphones. | Yes |
| **Keep a good set as a mix** | A finished mix can be listed under `music.records_mixes` and played by number. The mixer can already render without Discord, so a saved set could be written to one audio file and listed the same way. | Yes, ready to build: the music folder is sorted |
| **Records with no fixed tempo** | About 40% of the crate (live drums, old vinyl). A neural beat tracker, run once per record on the processor, is the candidate; it needs torch and a package from GitHub. | Owner's call |

## Start-up, commands and the machine

| Item | What | Call |
|:--|:--|:--|
| **Warming her up for nothing** | After a thought or a quip on the other model, hers is loaded back so a reply does not wait. In 202 of 242 times another job took the card first, at about 13 seconds each. Measure how long to wait before loading it back. | Suggested |
| **Reading the whole code** | [`repository-review-ledger.csv`](audits/repository-review-ledger.csv) lists every file, its version and whether anybody has read that version. It is a list, not a finished audit: do not call the project audited. | Ongoing |

## Aethelgard

| Item | What | Call |
|:--|:--|:--|
| **Long fights at levels 10–12** | They run 9–10 rounds. | Ask the players |
| **More Spine creatures** | Rare spawns for each zone, beside the 77 scaled guardians. | Optional |

## Watch

Seen, and not worth acting on unless it comes back.

| Item | What |
|:--|:--|
| **What she opens with** | Until 23 December about half her openers were musings of her own, and people answered 2 of 127 of those against 18 of 133 about something shared. At most three of the last ten are musings now. Compare the answers after two weeks. |
| **Two answers from her memory** | Asked about a fact told two ways, she states one of them; asked about a dog she knows nothing of, she names a cat she does know. Both only in tests. To try, no training needed: the recall note says the latest of two answers holds even when nothing replaced the first, and every prompt names Lucky, whoever is asking. |
| **Private talk, asked about in public** | Asked what somebody "said in DMs", she has summed up their public talk as if it had been private, or made something up. Only in tests, and what she repeated was public. |
| **Invented facts about real works** | Song titles and word meanings, defended when corrected. A fix needs a source to check against. |
| **A line she never said** | Run 10 claimed an invented quote as her own 3 times in 8 before her persona named her own things, and in none of 16 replies since. Nothing in the prompt invites it. |
| **Speaker inversion** | Once, she gave somebody else the credit for her own theory. |
| **A message posted back as her reply** | Three times in October, none since. If it returns: refuse a reply that is mostly the user's message. |
| **Cadence** | "the …" fragment runs are gone and "a reminder that" sits at 5–10% of replies. Nothing to do unless somebody says so. |
| **Anchors that only accumulate** | The oldest, most recalled memories are never let go, so that share grows. New ones do last. |
| **A file that never indexes** | One failing file would make every refresh report failure. Not seen. |

## Declined

| Item | Why |
|:--|:--|
| **Her day offered when someone shares theirs** | Heavier disclosure with a companion goes with lower well-being, and she already tells her real day when asked. |
| **Shared references with one person** | Looked for over a year of logs: what recurs is topics, not jokes. |
| **A week's view of her life** | Asked for once in a month. |
| **Spoken DJ lines** | The records side runs no model, and the voice thread has no time to spare. |
| **Board games with real state** | One game asked for in five months. |
| **Chat ahead of queued GPU work** | 2 of 371 turns waited, 14 seconds at most. |
| **Domain-routed retrieval** | Over 17 real questions nothing crossed between subjects that shouldn't have. |
| **Smaller chunks for books, a hash manifest, facts distilled from old logs** | Measured: no real gain, and the last one loses information. |

## Background reading

Papers behind the inner-life and voice work: generative agents ([2304.03442](https://arxiv.org/abs/2304.03442)),
desire-driven daily activity ([2412.06435](https://arxiv.org/abs/2412.06435)), curiosity as acting to learn
([Stanford](https://digitaleconomy.stanford.edu/publication/sampling-is-not-curiosity-why-llm-agents-should-investigate/)),
shared symbols in long talk ([2608.08443](https://arxiv.org/abs/2608.08443)), persona drift
([2604.09212](https://arxiv.org/abs/2604.09212), [2511.00222](https://arxiv.org/abs/2511.00222),
[2402.10962](https://arxiv.org/abs/2402.10962)), persistent goals ([2512.18202](https://arxiv.org/abs/2512.18202)),
disclosure and well-being ([2506.12605](https://arxiv.org/abs/2506.12605)), persona over long dialogues
([2512.12775](https://arxiv.org/abs/2512.12775)), agents with inner thoughts
([2501.00383](https://arxiv.org/abs/2501.00383)), appraisal-based feeling
([PLOS ONE](https://doi.org/10.1371/journal.pone.0301033), [2405.20189](https://arxiv.org/abs/2405.20189)),
episodic memory ([2504.19413](https://arxiv.org/abs/2504.19413)).
