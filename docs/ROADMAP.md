# Roadmap

What is open, and the call on each. Updated 23 December 2026. Closed work is in `git log`, and how a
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
- **On the post:** the four Raspberry Pis. Her own computer is written and switched off; it has never run
  on a real Pi (*Her own computer*).
- **On the owner's ears:** the record sets rebuilt on 16 and 23 December. Measurements say the blends
  lock, not that they are good (*Records*).

## Her voice

Her replies come from run 10 of the fine-tune since 23 December, together with a paragraph in her persona
on what is hers (her avatar, webcam, pictures and sets). Everything else she writes is stock
`gemma3:12b`. Every run and what it taught: [fine-tuning.md](03-architecture/fine-tuning.md).

| Item | What | Call |
|:--|:--|:--|
| **Who is who** | She takes something said about somebody else as being about her, or the other way round. Two runs trained on 203 conversations about it did not move it; the persona paragraph took the mix-ups on 28 test messages from 28 to 17 in 168 replies. Next: read her real replies, then the webcam line that puts two "you"s in one sentence. The order is in [What to try next](03-architecture/fine-tuning.md#what-to-try-next). | Yes, in progress |
| **A line she never said** | Run 10 says "I made that up" about an invented quote 3 times in 8. Read the prompts of the misses before writing any training data. | Yes |
| **Right reply beside wrong reply** | A run only ever shows right replies. The replies marked wrong in judging, each with a right one to the same prompt, could make pairs for preference training. Memory is the doubt: one reply at a time already peaks at 10.4 GB of 12. | Yes, after the two above; probe the memory first |
| **False corrections** | Told "Lucky is a calico", she apologises and agrees. No prompt wording fixed it, and no run holds the fact more often than not (the best, Serving 8, 4 times in 8; stock never). | Open: only training data is left to try |
| **Her own posts in her voice** | Quips, openers, the letter and dreams are stock. Training on posts the owner has kept would give them her voice. | Later: after the owner's review of the existing targets, so it is one retrain |
| **Drift against a baseline** | Once a week she answers the same fact probes and the pass rate is charted. Three runs so far: 38, 35 and 38 of 48. The answers themselves could be compared with the first week's too. The model changed on 15 and 23 December, so a baseline starts now. | Later: four weekly runs on one model |
| **Human-scored rubric** | Grounding, privacy and tone, scored by the owner on the same cases before and after a model change. | Owner's call (an evening) |

## Her inner life

Her day, the book she reads, her Sunday letter, curiosity, the weekly voice check and the rest are built;
[How Kaia works](03-architecture/how-she-works.md) describes them.

| Item | What | Call |
|:--|:--|:--|
| **Say more of what people answer** | Counted from 7 to 23 December. Posts that pick up something between her and a person (a follow-up, a memory, a check-in): 133 sent, 18 answered. Her own musings (a belief, a dream, a mood, something she read or did): 127 sent, 2 answered. Quips: 137 sent, 3 answered. Lean the choice of opener toward the first kind, and keep some of the others because they are her. | Suggested (2 h). How many posts a day stays the owner's setting |
| **A project of her own** | A week-long theme she picks from her tastes, such as an artist in the crate or a line in her flock, which her choices lean to and her day records. | Later: once her voice has settled. Her own computer may turn out to be this |

## Her own computer (the Pi cluster)

**Not finished, not tested on real hardware, not running.** The owner is building a cluster of four Raspberry
Pi 3Bs, and node 4 is hers. The boards were ordered on 19 December and had not arrived by the 23rd.

What exists: her side of it (`utils/core/kaia_lab.py`) and the Pi's side (`tools/lab/`), tried over 33 pretend
nights with the real model against a stand-in, and off (`lab.enabled: false`). Once a night, after her
dreams, she picks something small to make, works on it a step at a time and leaves herself a note.

| Step | What | Call |
|:--|:--|:--|
| 1. **Build the cluster** | Cards, cases, power, addresses and an hour's burn-in, by the owner. | Waits for the parts |
| 2. **Set up node 4** | Follow [`tools/lab/README.md`](../tools/lab/README.md). The menu check at its end must answer before `lab.enabled` is turned on. Start her at level 1: at level 0 she can only look at the temperature and the disk. | Yes, after step 1 |
| 3. **Read her first nights** | `memory/lab/sessions.jsonl` against the Pi's own log (`journalctl -t kaia-lab`), and what her day says about it against both. This is the first real test. Try it unplugged too: she should find nobody home and get on with the night. | Yes, after step 2 |
| 4. **A page to read over her shoulder** | Her nights, what she made and her notes, as a tab on KAIA // OPS. | Suggested, once there are nights to read |
| 5. **A real shell** | Any command, as herself, on node 4 only. | Yes in principle (the owner): after a few weeks of nights that read well |
| 6. **A few websites** | Web text is written by strangers and could steer what she types, so it needs a short list of sites and comes after the shell. | Yes in principle (the owner), last |
| 7. **A sheep farm** | The other three nodes render frames of her Electric Sheep loops with flam3, which splits cleanly by frame. | Suggested: the cluster's first real job |

## Records (`!music records`)

**The goal, set by the owner:** an expert, creative DJ who can build an hour with taste and a story. Beats
that lock are a safety check, not a score: a perfectly locked blend can still be boring, crowded or wrong.
The full bar is in [records-and-booth.md](03-architecture/records-and-booth.md).

| Item | What | Call |
|:--|:--|:--|
| **Listen to the rebuilt sets** | Nobody has judged the sets since the mixing was reworked on 15–16 December ("still pretty subpar" was the verdict before it), and they were built again on the 23rd. Listen for: where she leaves a record (outro or last breakdown), one voice at a time, blends moved far to line up, a 256-beat set, a skip. | Owner's ears; nothing may be called better before this |
| **Judgment and storytelling** | Choose by what the records are doing (voices, hooks, density, tension, release) and by the shape of the hour. Be able to wait, turn down a blend that locks, cut, or pick a surprising partner. | Yes: the main work |
| **Skills she can combine** | Pitch rides, cue and beat juggling, real scratches, drop and breakdown swaps, vocal overlays, filters, stutters, backspins, brakes. Each needs a musical reason, limits and a safe way out. No cosmetic controls. | Yes |
| **The rest of the booth** | More effects, each with its own limits and recovery; one shared list of what the engine can do, for her skills to check against; a test on real headphones. | Yes |
| **Keep a good set as a mix** | A finished mix can be listed under `music.records_mixes` and played by number. The mixer can already render without Discord, so a saved set could be written to one audio file and listed the same way. | Suggested (half a day) |
| **Music she hasn't got in the crate** | The crate is a catalogue made outside this project, so a file added to the music folder stays unknown until somebody runs it again. List the files on disk that it doesn't hold, in the booth and in `!music records sets`. | Suggested (1 h) |
| **Records with no fixed tempo** | About 40% of the crate (live drums, old vinyl). A neural beat tracker, run once per record on the processor, is the candidate; it needs torch and a package from GitHub. | Owner's call |

## Start-up, commands and the machine

| Item | What | Call |
|:--|:--|:--|
| **Say what happened to the model at start-up** | When the model does not reach the GPU, the log can't tell "not loaded" from "couldn't ask", a failed unload is silent, and a load still running when the wait ends is left running. Details in [gpu-management.md](03-architecture/gpu-management.md#what-start-up-cannot-tell). | Suggested (half a day, testable without a GPU) |
| **Panels that survive a restart** | The buttons on `!help` and `!nightshift` stop answering once she restarts. Register them at boot. | Suggested (1–2 h) |
| **Older versions of what can't be rebuilt** | Her memory, everybody's logs, the training data and the adapters are in no repository, on purpose. The owner's full copy on a second disk holds them, one version at a time, so a bad change that nobody notices is copied over the good one. Keep a few dated copies of just these, on that disk, never in a cloud. | Suggested (1–2 h) |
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
| **Two answers from her memory** | Asked about a fact told two ways, she states one of them; asked about a dog she knows nothing of, she names a cat she does know. Both only in tests. |
| **Private talk, asked about in public** | Asked what somebody "said in DMs", she has summed up their public talk as if it had been private, or made something up. Only in tests, and what she repeated was public. |
| **Invented facts about real works** | Song titles and word meanings, defended when corrected. A fix needs a source to check against. |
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
