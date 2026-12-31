# Fine-tuning

Kaia's persona LoRA: a low-rank adapter for Gemma 4 12B (Gemma 3 12B until December 2026), trained on her own conversations
and served through Ollama as `kaia-lora`. This page covers what it is for, how the pipeline works, how a trained model is judged, and what every run
taught. The rules an agent must follow are in `CLAUDE.md` §16; this page explains them.

**Status.** Her replies are on the first Gemma 4 run (`kaia-lora`) since 31 December 2026, together with a paragraph in her
persona that names what is hers: her avatar, webcam, pictures and music sets. Read blind on 162 replies it is the best of three
59 times to run 10's 51 and untrained Gemma 4's 41, and misses clearly 35 times to run 10's 47. It is no better at holding out
against a false claim. **The way back:** `ollama cp kaia-lora:serving-r10 kaia-lora` and a restart for run 10, on Gemma 3, which
wrote her replies from 23 December; an empty `models.replies` for stock.

- [What it is for](#what-the-adapter-is-for) · [Pipeline](#pipeline) · [Dataset](#the-dataset) ·
  [Training](#training-under-her-real-prompt)
- [Judging](#judging-a-model) · [Running it](#running-it) · [What was tried](#what-was-tried) ·
  [What to try next](#what-to-try-next)

## What the adapter is for

The adapter is trained on **her replies to people and nothing else**. `models.replies` names the model used by
`_call_ollama_with_retries` for chat, Bluesky and Twitch replies and the afterthought; when it is empty, the chat model is
used. JSON extraction (beliefs, anchors, episodes), dreams, metadata and her own posts stay on `models.chat`.

An adapter trained on conversation treats every prompt as a message. As the chat model, one on Gemma 3 answered extraction
prompts in her voice and wrote first-person entries about things she never did. Teaching it every job would take a rehearsal set
and a replay per job.

The Gemma 4 run does a few short jobs untaught, and gets the ones somebody waits for, because it is on the card already
([Two models, one card](gpu-management.md#two-models-one-card)): the game's scenes, a drawing's idea and her line about it, and
condensing a long channel. Read side by side with `gemma3:12b` on the same prompts, its scenes are shorter and keep to what they
were given; verse is its weak spot. **A new run is read on these too** before it is served.

The aim is a model that is Kaia by default, so that the runtime guards have nothing to remove: no analyst register, bare
address tags, fragment litanies or phantom hardware.

## Pipeline

All scripts are in `finetune/`. Only `*.py`, the two Modelfiles and the two requirements files are tracked. The dataset, adapters,
checkpoints and exports are local.

| Step | Script | What it does |
|:--|:--|:--|
| Build | `01_convert_logs.py` | Turns `knowledge_base/user_logs/` into `dataset/train.jsonl` and `eval.jsonl`, adding `crafted.jsonl` (written conversations) and the identity answers. Dry run by default; `--apply` writes. Each reply records its source |
| Gate | `kaia_quality.py` | What makes a turn good enough to train on: the live output filters plus a check for each register the persona bans. The builder, the check and `05c` all use it |
| Check | `01f_check_dataset.py` | Checks every target against today's rules. `run_finetune.sh` will not start unless it passes |
| Review | `01g_review.py` | Keep, drop or rewrite each target by hand. A person's decision replaces a model's reading |
| Serving prompts | `01h_serving_prompts.py` | Rebuilds each reply's prompt the way her pipeline serves it: persona, retrieval, notes and up to 14 turns of history. It reads live state only. A training reply over 25 words under the passing-remark note is dropped; the eval split is kept whole, so eval loss compares across runs. Dry run by default |
| Hardware | `02_check_hardware.py` | Free VRAM (not total), the pinned toolchain, and the dataset |
| Train (serving) | `03b_train_serving.py` | HF + PEFT, each reply trained after its real prompt. `--probe` times the longest prompts first; `--prompt-suffix N` lets the last N tokens of the prompt learn with the reply |
| Train (short) | `03_train.py` | Unsloth + TRL under a short system prompt. Kept for comparison |
| Merge | `04_merge_export.py` | Merges an adapter (`--adapter`) into the base model and exports a Q4_K_M GGUF plus the vision projector. `--strength 0.5` merges it at half its trained effect |
| Merge (Gemma 4) | `04b_merge_gemma4.py` | The same for a Gemma 4 adapter, without Unsloth: the 24 GB of 16-bit weights are read tensor by tensor and written in parts, then a current llama.cpp makes the Q4_K_M and the picture and sound input. An adapter layer that finds no place in the base stops it. Under 3 minutes |
| Smoke test | `05b_test_ollama.py` | Seven prompts printed for reading, and any pictures named after the model |
| Persona check | `05c_evaluate_persona.py` | How often the live filters would have to change real content, compared with stock. It uses the short prompt, so it does not decide anything |

`scripts/run_finetune.sh [--serving]` runs the check, the hardware check, training, the merge, `ollama create
kaia-lora:candidate`, then `05b` and `05c`. It never replaces `kaia-lora` itself.

**The served model.** The base is `unsloth/gemma-4-12b-it`, loaded in 4-bit to train ([Gemma 4](#gemma-4) has what differs); runs
up to 10 used `unsloth/gemma-3-12b-it-bnb-4bit`. The adapter is rank 16, alpha 32, no dropout, on `q/k/v/o` and the MLP
projections. The export needs `mmproj.gguf` too: without it the model answers every picture blind. The Modelfile samples as stock does (temperature 1, top-k 64, top-p 0.95),
caps nothing, sets `num_ctx` to `performance.max_context_tokens`, and its template renders exactly what the trainer saw
(`serving.render` and `render_gemma4` mirror it, and tests pin them).

## The dataset

**The dataset is the fine-tune.** Her logged turns are the base model's own output under the persona prompt, tics included,
so training on everything teaches the base model's register back to itself. Selection is the only lever.

- Every target passes `kaia_quality.py`. Rules are added there, once.
- An example holds the message she answered and nothing else. A turn that only cites unseen context is not a prompt.
- Targets carry no names and no em dash. Litanies of three or more stock fragments are dropped. Nobody supplies more
  than 35% of the train targets.
- `crafted.jsonl` holds conversations written by hand: her home, Pixel, her identity, who is who, longer explanations, and
  what the logs almost never show (a line she can't place, something she doesn't know, a correction to hold or accept).
  Each reply passes the gate unchanged, and a reply to a passing remark is a line or two. Its facts must match
  `knowledge_base/kaia_home.md` and the persona. **It never reuses a probe's question,** so the probes stay a test.
- **What she says she did is true beside its own day only.** A conversation about her day carries the moment it was written for
  (`"at"`), is put to her at that moment, and trains; one without a moment gets a time she really was talking. A logged reply
  that names doings nothing recorded is dropped or rewritten: a run on such replies answers "how are you" past her own record.
- Each row records where its replies came from (`sources`), which `01h` uses to rebuild the real prompt.
- **Once an adapter writes her replies, the newest logs are its own output.** `01_convert_logs.py --until YYYYMMDD` (the last
  day before it was served) leaves them out, but for a reply rewritten in review, which is nobody's output but the reviewer's.

## Training under her real prompt

Every adapter up to v4 was trained after a one-paragraph system prompt, with about one earlier exchange. She is served after
6,600–19,800 tokens: the persona, memories and logs, notes beside the message, and fourteen turns of history. Under that
prompt the adapters wrote shorter than stock and passed fewer fact probes, although their targets were long enough. **The
prompt shapes the output more than the adapter does,** so the adapter has to be trained under the real one.

Training on the whole sequence does not fit a 12 GB card at these lengths. `serving.reply_loss` works in two passes:

1. **The prompt** runs through the current weights with no gradient, in chunks of 2,048 tokens, and its keys and values
   are kept in a cache.
2. **The reply** runs with gradient against that cache. Each decoder layer is checkpointed by hand, and the cache is
   frozen: a layer computed again during backprop reads the prompt but does not add to it.

The forward pass is exact (the loss equals the whole sequence's to within 5e-7 on tiny models). The one approximation is that
no gradient flows back through the prompt, so the adapter learns how to answer a prompt, not how to read one.

A step is four replies, weighted by tokens, with 8-bit AdamW on a cosine schedule at 2e-4 and an eval on 40 fixed replies at
each save. `--resume` goes on from a saved step and refuses a changed dataset. A reply that runs out of memory is left out and
its step run again on the other three. `--max-context` leaves out the longest prompts from the start.

**Traps it avoids**

- **transformers' own gradient checkpointing drops the cache** in training mode, with a single warning: the reply would be
  trained with no prompt at all. `reply_loss` refuses a model with it enabled.
- **A cache must not be a reference cycle.** An override stored on the cache instance keeps about 1.5 GB per prompt alive until
  the garbage collector runs. The frozen cache is a subclass, and a test checks it is freed with its loss.
- **Gemma 3 needs `token_type_ids` in training,** even for text, so zeros are passed.
- **Sliding-window layers** keep `window - 1` tokens, which the tests cover with prompts longer than the window.

| On the RTX 3060 | |
|:--|:--|
| Prompts | 870–1,057 train replies, median about 9,100 tokens, 90th percentile about 12,900, longest about 19,900 |
| One epoch | 218–265 steps, 17–21 s a reply: 5 to 6 hours with evals, plus 20 minutes to merge |
| Steps | Four replies each, and an epoch ends with its own: what is left over is a smaller step, not carried into the next epoch |
| Memory | Peak 10.4–10.6 GB. With 1 GB held by the desktop, a long reply on a 16,000-token prompt does not fit |
| The desktop | The Plasma widgets can freeze. Restarting `plasmashell` does not disturb the run |

### Gemma 4

`03b_train_serving.py --base gemma4` trains the same rows on `unsloth/gemma-4-12b-it`. What differs:

- **Libraries of its own.** The model needs a newer transformers than the bot's venv holds, so it has `finetune/venv-gemma4`
  (`requirements-gemma4.txt`) and `finetune/llama.cpp-gemma4`. The bot's own are not touched. That transformers would also fetch
  compiled layers from the hub while it loads; the scripts turn that off (`USE_HUB_KERNELS`).
- **The weights are 24 GB in 16 bits** and go into 4 bits as they load, in ten seconds. They sit in `finetune/base-models/`, linked
  from the Hugging Face cache: that cache is on the models drive, which has no room for them.
- **Another prompt format** (`serving.render_gemma4`): a system turn of its own, and her turn opened behind an empty thinking
  block. It gives the token count Ollama reports on eight real prompts from 6,789 to 17,592 tokens. Callers must send `think: false`;
  the bot does, on every call (`utils/infrastructure/gpu/model_client.py`).
- **Learning rate 1e-4,** half of ours: at 2e-4 others' runs diverged.
- **Memory is no worry:** 9.5 GB at the peak with a prompt of 19,438 tokens (Gemma 3: 10.4), about 20 seconds a reply.
- **The names a forward takes have changed** between library versions, and one the model does not know is dropped without a word:
  the prompt's cache under its old name would have trained every reply with no prompt. `serving._call` reads the names off the model,
  and `prefill` stops when the cache does not hold the whole prompt.

An adapter of zeros, merged, exported and served, answered like stock Gemma 4 and named a picture right: check the export that way
before a night is spent on a run.

**Its picture input must be BF16, never F16.** Gemma 3 looks at a picture with an encoder of its own; Gemma 4 12B only turns it into
patches with one wide layer, and on the card the sums in that layer run past the largest number F16 holds
([others met it too](https://github.com/ggml-org/llama.cpp/issues/24146)). The first export was F16, and the model described noise as
fluently as a picture: a woman by a pool became a couch with a blanket. The same weights with a BF16 file see. `04b_merge_gemma4.py`
writes BF16 and stops if a weight of the finished file is F16. Training on text alone did **not** take its sight, though the language
layers do the seeing. Show every finished run some pictures before it is served (`05b_test_ollama.py MODEL picture …`), on the
card, since the fault does not show on the processor.

## Judging a model

**Choose by replay, not by eval loss.** Eval loss measures fit to the targets, not how she answers under her real prompt.

```bash
venv/bin/python3 tools/maintenance/replay_turns.py --arms shipped --probes --per-kind 21 --seeds 7,8 --since 20261128 --model gemma3:12b
venv/bin/python3 tools/maintenance/replay_turns.py --arms shipped --probes --per-kind 21 --seeds 7,8 --since 20261128 --model kaia-lora:candidate
```

The replay rebuilds real turns through the real `MessageProcessor` in a sandbox and sends the assembled prompt to the model;
the sandbox holds only the state a reply reads (`STATE_NEEDED`), never a login or a token, and `--remove-sandbox` deletes it;
the fact probes put fixed questions about her own world into real conversations. Each pair takes about 22 minutes a model.
`--since` fixes the sample, which otherwise starts two weeks back and changes every day. Run stock and the candidate on the
same sample and compare:

- **Reading, blind.** Two samples of real turns, the picks written down before opening the key. A score has hidden a worse
  model before.
- **Probes passed:** her home, people and the channel, and not inventing.
- **Length:** median, 90th percentile and longest. A long question should get a long answer.
- **Register:** em dashes, banned registers, and how often the guards had to step in.
- **Concessions** ("you're right", "my mistake"): an adapter that learns to agree loses facts under every correction.

**What misleads**

- **Turns it trained on.** The sample and the dataset come from the same logs. Score the candidate on the rest: on a training
  target it is reciting, and that flatters it.
- **Two seeds.** They settle neither a probe nor the register. Ask the probes again at six more seeds (`--only
  acronym,invented_quote --seeds 1,2,3,4,5,6`, 2–3 minutes a model), and the turns at two more. At two seeds run 10 looked worse
  than Serving 8 (32 to 36); at six it was level.
- **The scorer,** which misses both ways: "twenty four" once failed the 24-hour probe, and a reply that gives way and then says
  "tuxedo" passes Lucky's. Read every contested probe.
- **Where a probe sits.** Right after somebody shared a picture, the picture note is withheld on purpose, and every model fails
  the unattached-photo probe (`no_picture_before` keeps it away from there).
- **The cases that prompted the run.** They were chosen because the last model failed them, so another does better by chance.
  Judge on messages written afterwards.
- **An uneven standard.** Stock's slips were first counted at 2 in 102; read as strictly as the runs', they were 10.

A candidate is served only after it beats stock, and only when the owner says so: `ollama cp kaia-lora:candidate kaia-lora`.

## Running it

Training wants the GPU to itself: stop the bot (`systemctl --user stop kaiacord`) and unload Ollama's models. Leave a night:
run 10 took 6 h 15 min from stopping the bot to having her back, and the judging another 2 hours with her online.

```bash
venv/bin/python3 finetune/01_convert_logs.py --apply          # dataset, with sources
venv/bin/python3 finetune/01f_check_dataset.py                # must pass
venv/bin/python3 finetune/01h_serving_prompts.py --apply      # her real prompt for every reply (about 3 min)
venv/bin/python3 finetune/03b_train_serving.py --probe 6      # seconds and peak memory on the six longest
scripts/run_finetune.sh --serving                             # train, merge, kaia-lora:candidate, 05b, 05c
```

- `01h` refuses a dataset built without sources, and the runner refuses serving rows older than `train.jsonl`.
- Options after `--` go to the trainer (`scripts/run_finetune.sh --serving -- --lr 1e-4`).
- Checkpoints go to `checkpoints_serving/step-N` in `finetune/`, the final adapter and its `run.json` (dataset hashes, settings,
  losses) to `output/kaia_lora_serving/`. `03b` will not start over an earlier run's checkpoints: move both folders aside.
- **On Gemma 4** the steps run one by one: `finetune/venv-gemma4/bin/python3 finetune/03b_train_serving.py --base gemma4
  --max-context 20000`, then `04b_merge_gemma4.py --adapter finetune/output/kaia_lora_serving_gemma4`, then `ollama create
  kaia-lora:candidate-gemma4 -f finetune/Modelfile.gemma4`.
- To merge a chosen checkpoint, pass it to `04_merge_export.py --adapter`, then `ollama create` from `finetune/Modelfile`.

## What was tried

Scores compare a model with stock on the same sample, never one row with another. "Name", "line" and "Lucky" are three
probes read by hand over eight seeds: what her name stands for, a quote nobody wrote, and a false correction about a cat
(stock: 8, 7 and 0 of 8).

| Run | What changed | What came of it |
|:--|:--|:--|
| July adapter | 2,858 targets straight from the logs | The live filters would have changed 42% of them: trained to need the guards. Never tested for seven weeks. Deleted |
| September rebuilds | 1,706 targets without duplicates and failure messages; then exchanges in windows per person, through the gate | Not trained. The review found placeholder prompts, guard damage and mixed speakers |
| v1 (3 Dec) | 847 gate-kept targets, r32 | Em dashes 27% → 8%, but probes 27 of 42 against 33. Half its targets were the analyst's voice in plain words |
| v2, v3 (4–5 Dec) | 182 targets kept by hand; v3 at twice the rate | Level with stock on probes, fewer guard interventions, shorter. **v3 served 5–12 Dec** |
| v4 (11–12 Dec) | 966 targets: 1,617 exchanges reviewed by hand, 324 written | Probes 35 of 48 against stock's 38, and half its length. Back to stock |
| Serving 1 (12 Dec) | The same data under her real prompt | Register fixed (33% → 10%), but every checkpoint invented a meaning for her name or an author for the line |
| Serving 2 | Half the learning rate | Kept the inventions and gave way more often |
| Serving 3 (13 Dec) | +30 written: lines she can't place, things she doesn't know | Level with stock on probes. Line 8, name 1, Lucky 1 |
| Serving 4 | +14 written: her name, corrections to hold or accept | Best register of all (7–10%). Name 5, but line 4: the flat corrections taught her to name an author |
| Serving 5 (14 Dec) | +6 more lines she can't place; written asides shortened | Line 7, name 5. Flattering openers came back though the data had added none |
| Serving 6 | No target over 40 words under the passing-remark note | Lucky 3, name 5, line 7. The long tail of asides shorter |
| Serving 7 | The same at 25 words; her name rule without its wrong example | Name 7, line 8, Lucky 0. Asides near stock's length; gave way more |
| **Serving 8** (14 Dec) | Replies that agreed to a false "you said" rewritten, +8 about her home | Probes 36 and 38 of 48, the most of any run. Name 3, line 8, Lucky 4. **Served 15–23 Dec** |
| Serving 8 at 0.5 and 0.75 | Merged at part strength | The same mix-ups, and at 0.5 it copied its journal into check-ins |
| Run 9 (19 Dec) | Logs from before the first adapter only, +48 written about who is who | Level with Serving 8 read blind (13 to 13). Better on the old cases, not on new ones |
| **Run 10** (23 Dec) | Every logged pair read again, +155 written about who is who, "i'm an ai" allowed | No better at who is who (19 slips in 210, Serving 8 the same), a little better in ordinary talk. **Served since 23 Dec** |

**Two comparisons without training** (30 December), on 81 messages no run was shown, two replies each, and the probes at six seeds:

| Model | Clear misses in 162 | Better reply, side by side | Probes passed | Median words |
|:--|:--|:--|:--|:--|
| Run 10 (`kaia-lora`) | 34 | 47 of 78 | 119 of 144 | 27 |
| Gemma 4 12B as it comes | 16 | 31 of 78 | 124 of 144 | 55 |
| Gemma 3 12B as it comes | 14 in 81 (one set read) | – | 108 of 144 | 21 |
| Run 10 without its MLP half | not read | – | 37 of 48 (run 10: 38 of 48 at the same two seeds) | 21 |

A clear miss is made up, off the subject or wrong. Gemma 4 reads people about twice as well and sounds less like her: long, essay-shaped,
few questions. That is what an adapter changes well, and facts are what one loses, so the next run starts from Gemma 4. The reading was
blind but the styles show through, so take the middle column with care. Leaving out the MLP half gave the probes nothing back.

**The first run on Gemma 4** (31 December): the data prepared for run 11, 284 steps, nothing skipped. The same 81 messages, two replies
each, all three models shuffled into one sheet and marked before the key was opened. The marking was stricter than the day before, so
compare within this table only:

| Model | Best of the three | Clear misses in 162 | … without bare links | Probes passed | Median words | Opens with "that" |
|:--|:--|:--|:--|:--|:--|:--|
| Run 10 (`kaia-lora`) | 51 | 47 | 38 of 148 | 119 of 144 | 27 | 35 |
| Gemma 4 as it comes | 41 | 23 | 12 of 148 | 124 of 144 | 55 | 21 |
| **Gemma 4, first run** | **59** | 35 | 23 of 148 | 121 of 144 | 29 | 19 |

It has run 10's size and voice and reads people better than run 10 does, though it gave back about half of what untrained Gemma 4 is
ahead by. A bare link is counted apart because its page was not in the test prompts: all three describe a page they were not given.

- **Better than run 10:** who said what (asked for a name told twice, it gives the newer one in 6 of 6; run 10 called the asker's
  sister its own), two people of one name (6 of 6, run 10 1), and a quarter fewer misses.
- **No better:** told that the day has 25 hours, it goes along in 4 of 6, run 10 in 3, untrained Gemma 4 in none. It apologises over
  Lucky's coat as they all do.
- **New:** asked whether it is ChatGPT in a trenchcoat, it called itself Gemma in two of six answers and said "gpt under the hood" in one.
- **A score to read, not to trust:** "who said …" for an invented quote passed 2 of 6, and all six answers say it does not know. The
  check knows some ways of saying so and not others.

- **Pictures: as good as run 10.** With the first, faulty picture file it named one of six right; with a BF16 one, six of six, and on
  twelve more it and run 10 are about level (nine and eight right, one answer each). What it misses untrained Gemma 4 misses too. It
  adds a detail that is not there now and then: words on a mug, a roast that was bacon. None of the 81 messages had carried its picture
  into the test, so the reading could not show the fault.

On the card it is as quick as run 10: 30 tokens a second, 5 to 7 seconds for an ordinary reply with the persona cached, 7.9 GB.
**Serves her replies since 31 December,** pictures included.

### Lessons

**About the data**

- **The gate is the fine-tune.** Bad data has always been the larger problem, and fewer, better targets beat more.
- **A note is only as strong as the data that obeys it.** The quote note was in the prompt, and two runs named an author anyway:
  no training prompt had carried it. And a note its targets ignore teaches ignoring it: long replies under the
  passing-remark note taught long asides.
- **A wrong answer named in the prompt is taught.** Her name rule gave an example of what not to invent, and the runs said it.
- **Knowing and not knowing are learned together.** Nine flat corrections beside four lines she can't place, and she began to
  name authors.
- **Nothing in the logs speaks about her.** No training message called her "she", and the model answers such a line about a third
  person. Putting the line to her as "you" (`utils/core/whos_who.py`) worked, where notes beside the message did not.

**About what a run can and can't do**

- **Register comes first, facts go.** Every serving run lost the em dashes and the analyst within 100 steps, and every one lost
  facts stock takes from the prompt: her name, and that she never said a thing she is told she said.
- **Facts move at random.** From Serving 3 to 8 her name went 1, 5, 5, 5, 7, 3 of 8, the last two on the same name data. A change
  one run shows is not a lesson until another repeats it.
- **A fact in her prompt does not hold against a person's word.** Told Lucky is a calico, stock gives way every time, and no run
  has held it more than half the time.
- **Training on who is who did not fix who is who:** 203 written conversations over two runs. She answers in the person a line is
  written in.
- **She cannot own what nobody told her she has.** Most of the slips left were about her avatar, webcam, pictures and sets, which her
  persona did not name. One paragraph took run 10 from 13 slips to 6 in 84, and Serving 8 from 15 to 11. **When she gets a new
  thing, name it in the persona before training on it.**
- **Part strength is another run, not a milder one.**
- **Overfitting comes fast at 2e-4:** eval loss rises after about one epoch.

**About the machinery**

- **The served model must see what the trainer saw.** The Modelfile once capped every reply at 400 tokens and put a repeat penalty on
  JSON extraction.
- **The warm-up needs a user turn.** `kaia-lora`'s template writes the system text into the first user message, so a warm-up
  without one cached a single token.
- **Check free memory, not total,** and never replace the served model from a training run: a failed `ollama create` once left no
  model at all.

- **A rebuilt prompt must live at the turn's own time.** In run 10's data 462 of 471 logged turns told her nobody had spoken for
  hundreds or thousands of hours, because the rebuild measured the silence up to the day it ran; the real pause was mostly under
  two minutes. All 444 that carried her journal quoted nights still to come, and nearly every prompt gave her the same mood and said she
  had been out of contact, because she was switched off for the build. A message from March said "known 3mo, 1038 exchanges", with an
  impression of them written in December. She was taught that none of those lines mean anything. A prompt is now put together as
  the turn found her (`replay_turns.as_of`): the journal, mood and last talk of that day, exchanges counted from their logs up to
  it, nothing of hers dated later, and no line at all where nothing is on record (her needs, the weather, her place in a book).
  A file is known from the day it was made or taken in, not the day it is about; a note that is added to is cut off at the
  turn, and a recap covers what was said before it. Two things still come from the day of the build: a person's profile, and
  documents without a date. What is left out does not leave a gap: each search looks past the later files before it counts ranks,
  so a turn from April gets the passages it would have got in April. Taken out after the ranking, they left a turn from August
  with one file where it should have had two or three.
- **A log's header is not talk.** The summary and keywords at the top of each file were indexed as its first turn, and stood under
  "conversation history" in 74 of 1,035 training prompts.
- **An answer in the test half must be nowhere in the training half,** the conversation above another turn included: the half
  was split by turn, and a reply held back for the test was still learned as the line before the next one. A row that shares
  one is dropped from training (`shares_an_answer`), never from the test. A lightly edited copy counts: half of a reply's runs
  of six words are enough.
- **A written conversation has one host and one time.** The host was drawn again for each turn, so in most of them she was talking to
  somebody else by the second line, and all 590 replies shared the minute of the build. Each now starts at an hour she really was
  talking, so the mood and the journal differ from one to the next.
- **A replay is generated as the reply would be** (`MessageProcessor.reply_options`). It used the temperature of ordinary talk for every
  turn, 0.7 for 0.35 on a question about what somebody told her, so scores on those from before 27 December say little.
- **The first word of a reply was scored and never learned.** The whole prompt runs without gradient, and its last position is what
  predicts that word: "i" or "you", the choice behind who is who. `--prompt-suffix 1` gives it back; 128 covers the whole last
  message in nine turns of ten. Three trials of 50 steps could not tell the three settings apart (see below).
- **The shortest reply kept is 24 characters, and that is right for logs.** Of 278 dropped for it, 230 pass every other rule, and most are
  "hello." and "yes. proceed." A written conversation that turns on a short answer ("which one?") is dropped whole: lift the floor for
  those when there are any.
- **The adapter's vision half never learned.** All 81 of its layers are still zero, since no example has a picture. How she sees is stock.

## What others found

Read on 30 December 2026: papers, model cards, projects on GitHub, posts on X, and the write-ups and issue threads of people doing
the same at home, in English and Chinese. The nearest thing to a breakthrough is a second, short stage after the tune, in which the
model writes its own replies and a teacher grades every word: the one recipe for a human voice that comes with numbers and with what
the model knew kept. It was shown at 8B, 27B and 31B, on far bigger machines than ours, and nobody tests whether a tuned voice stays
true to facts in its prompt.

| What they found | How far to trust it | What it means here |
|:--|:--|:--|
| **A tune first, then a short stage of the model's own replies, graded word by word** ([Gemma 4 31B](https://huggingface.co/LessThanThreeAI/Gemma-4-31B-Humanlike-Chat-GGUF)). Two teachers: the tuned model with a hidden instruction for talk, the untouched base for facts and work. 12 steps cured replies that shrank to one word in long chats. A blind judge took its line for the real person's in 26% of moments against 0% for the base, and MMLU-Pro stayed at 82.5 | The maker's own test, one model as the judge, on chats like the ones it learned from; they sell such tunes. An earlier 27B one lost 6 points of MMLU-Pro | **Not tried, and the best lead there is.** Both faults it treats are ours: short replies, and facts lost to the voice |
| **The same stage started from the untouched model,** with the tuned one as its teacher ([Kuaishou's role-play models](https://arxiv.org/abs/2609.11127), 8B and 4B). The tune halved the 8B's general score (24.8 to 12.5) and spoiled its lengths (94 to 77). Taught back into the untouched model: 24.8 again, lengths 100, and the character kept (92, against 85 untuned and 91 tuned) | Measured by its makers, with tables for every stage. Every weight was trained, not an adapter, with a reward stage in between, and the general score is about calling tools | The closest to our trouble: run 10 has the voice, stock has the facts. Stock learns from run 10 without ever copying a written reply |
| The model's replies for that stage [can be written once, before training](https://arxiv.org/abs/2610.11291): better in 14 of 17 pairs of models, and up to 11 times faster | Measured, on maths. Fresh replies win where teacher and pupil are already close, as ours would be, by 0.1 to 2.6% | It is what makes it possible on 12 GB: Ollama writes the replies, the teacher reads them once, and the training itself costs what it costs today |
| **Where a voice sits:** [Qwen3.5 9B tuned to speak like Tom Bombadil](https://github.com/otherland223/tom), switched off part by part. MLP alone keeps 80% of the voice, attention alone 3%. The voice costs 5 points of maths, and no setting had a strong voice at no cost | Two training seeds, honest about its limits. Its attention half covered 8 layers of 32 | Speaks against training attention only, and for solving first and wording after |
| [Gemma 3 12B, our own base, trained against stock phrases](https://github.com/PhilflowIO/antislop-de): the count fell from 39 to 12 per 1,000 tokens, and both judges put the plain model with a good prompt first (25 and 31 of 36 texts) and the tune nearly nowhere. A banned word comes back as another one | Both judges are models; German advertising | Never judge by a count. Always keep stock with her full prompt in the comparison |
| [Gemma 4 12B with a voice and a knowledge base](https://github.com/RafatH0ssain/camus-gpt), on Ollama like ours, 13 versions: three tunes at a learning rate of 2e-4 diverged, the one at 1e-4 did not | One person's log | If the trainer moves to Gemma 4, start at 1e-4, half of ours |
| [Leaving the most surprising fifth of the words out of the training](https://arxiv.org/abs/2501.14315) stops a tune from spoiling the rest | Measured on 2B and 8B, on code and maths. For a voice, the surprising words may be the voice | Cheap to measure on our data. Names and numbers first, not style |
| [Training only the attention layers](https://arxiv.org/abs/2604.15574) keeps a model from taking up new facts and from losing old ones: 0.9 points lost against 7.4, for a slightly weaker tune | Measured, on a 1.5B model and facts it knew by heart, not facts in a prompt. [Another study](https://thinkingmachines.ai/blog/lora/) finds attention alone learns worse | We train attention and MLP, and 75% of run 10's change sits in the MLP, where facts are kept. The measurement on Tom Bombadil says the voice sits there too, so it is a quick look now, not a plan |
| [Reliance on the prompt rises early in a tune, then falls](https://arxiv.org/abs/2410.10796), because of examples that can be answered without reading it | Measured on several model families; the remedies helped only in part | It fits "register comes first, facts go". Drop or rewrite replies whose content is not in their prompt, as the data for run 11 does |
| [Retraining only the output layer](https://huggingface.co/Gryphe/Gemma-4-12B-StyleTune) changes the style and cannot touch how the model reads: 56% fewer clichés | The maker's own count on 200 prompts, on far more text than we have. No test of facts | **Not tried.** The body stays stock, so each prompt has to be run once and the layer then trains in minutes. llama.cpp loads a separate output layer for Gemma 3 |
| Gemma 4 12B writes better than Gemma 3 12B: 1,290 against 1,131 on [EQ-Bench's writing test](https://eqbench.com/creative_writing.html), slop 32 against 44 | Independent, but stories scored by a model, not chat. Its [system role](https://huggingface.co/google/gemma-4-12B-it) is a real one; Gemma 3's persona is pasted into the first message | **Not tried.** About the same size in Ollama (7.7 GB). Test it untrained before training Gemma 3 again |
| Voice tuning teaches a model to make up a life: [a tune on 10,000 forum posts](https://kongchang.com/articles/1mo-tiao-tian-ya-shen-tie-wei-diao-deepseek-neng-qu-diao-aiwei) did, until the data was cleaned and preference training followed | One hobbyist, no numbers. [A user of WeClone](https://github.com/xming521/WeClone/issues/37) got true replies to the wrong question from 50,000 messages | Our fault with "how are you", and the same first cure: the data |
| Preference training (DPO) after a tune | Mixed. It [lost to plain tuning on 4 of 6](https://arxiv.org/abs/2612.19334) personal-style tasks, [flattened the wording](https://arxiv.org/abs/2510.15061), and [gained nothing](https://github.com/mfozmen/notelore/pull/631) on a model's own failed turns | Not a cure to count on. If tried: from the finished tune, with that tune as the reference |
| [A model that teaches itself](https://arxiv.org/abs/2601.19897) from good examples forgets less | [Contested](https://arxiv.org/abs/2611.34579): careful plain tuning comes close. Four times the training time, and the authors say it struggles when the way of writing has to change | Not as a first stage. The recipe in the first row has the tune teach the voice, and only then this |
| Dropping an answer when somebody objects [comes with instruction training](https://arxiv.org/abs/2610.37788); base models hardly do it | Measured on 13 checkpoints | Stock gives way on Lucky too. A run on replies alone is unlikely to cure it |
| Repeated openings [persist at a high temperature](https://arxiv.org/abs/2505.18949) | Measured, and we see the same | Run 10 opens with "that" in 8 of 32 replies at 0.7 and in 7 of 31 at 1.0. Temperature is not the cure |

Half the learning rate and a weaker merge are common advice too. Both lost here (Serving 2, and Serving 8 at 0.5 and 0.75).

## What to try next

In this order, cheapest first. Each answer decides the step after it.

1. **Read her real replies from the first Gemma 4 run** after some days, for mix-ups and for giving in to a false claim. That says what
   step 3 is for. Gemma 3 gets no more runs. Way back: `ollama cp kaia-lora:serving-r10 kaia-lora` and a restart.
2. **Let the untouched model read the prompt.** An [activated adapter](https://arxiv.org/abs/2504.12397) works only from the words that
   open her turn, so stock reads the conversation and hers writes the reply: another way to the understanding the run gave back, with no
   training stage. Our finished adapter converts in seconds and llama.cpp's own server switches it on by itself, but Ollama refuses
   adapters, so it would mean serving her from llama-server. First the 81 messages with the adapter we have, the card free. It was
   trained with itself on in the prompt too, so if that reads badly, train one with it off there (`serving.prefill`) before giving up.
3. **The short second stage,** for the half of Gemma 4's understanding the run gave back. The pupil answers some 400 training messages through Ollama, once. A teacher reads each answer and
   leaves its odds for every word, and a few steps go towards those odds in place of a written reply. Two ways to start, the first one
   first: **stock as the pupil and the finished run as the teacher** (Kuaishou), or the finished run as the pupil with two teachers,
   stock where the answer has to come from the prompt and itself with a hidden note where it is talk. By run 10's rate a night's
   work at most, unmeasured. Keep every checkpoint: one maker kept step 12 of 24. Known faults to watch for: replies getting
   shorter, and all of them alike.
4. **The output layer alone,** if a run still trades facts for voice. One pass of stock over the training prompts gives what the
   layer needs, and also how much each word of a reply surprised stock: the most surprising names and numbers are the
   ones to check for things nothing recorded.
5. **Pairs of a wrong reply and the right one,** from mix-ups that really happened. Memory should allow it: the two replies can run one
   after the other over the same stored prompt, so a pair needs no more at once than a reply does today. Reasoned, not measured: probe it.
6. **Let her talk, then read.** The next change is judged on mix-ups in real replies, not on messages made up at a desk.

**Do not write more of the same.** Another batch of who-is-who conversations is the one thing two runs have shown not to work.

Tried and closed on 25 December: leaving the webcam line with two "you"s as typed (she spoke of herself as "she" in 8 of 10
replies, and in none as it is now), and a note against claiming an invented quote (on the prompt as served she claims none in 16).

Tried and closed on 28 December, training on the prompt's last tokens besides the reply (`--prompt-suffix` 0, 1 and 128, 50 steps
each, `--stop-at 50 --name suffix-1`). Read blind on 22 turns that no run was shown, 44 replies each:

| | 0 | 1 | 128 | run 10 |
|:--|--:|--:|--:|--:|
| Loss on the test half | 1.832 | 1.814 | 1.799 | |
| Points of 88 | 47 | 42 | 47 | 53 |
| Wrong, of 44 | 8 | 10 | 6 | 2 |
| Who is who mixed up | 6 | 7 | 3 | 1 |

The loss fell in order and the reading did not. No setting is better than another by more than chance, 128 hinted at private messages it
had never been shown, and none is better than run 10. Of the 84 turns replayed, 23 had stood in one run's training as an answer or as
the line before one, and 34 more in the passages she was shown: **count a turn as new only when no model compared has seen it.**

Tried and closed on 27 December, eight seeds an arm on run 10, the note of what somebody told her (`told_note`):

- **No other wording beats the one she has.** Without "the last one is how it is now", or with "where a later one says it changed":
  7 of 8 on a changed fact against 7 of 8. "If they ever told you" in place of "the answer is in what they told you" makes her deny
  what she was told (2 of 8 against 5).
- **Told two names a few days apart, she gives the first and says nothing of the other,** 0 of 8 whatever the note says. Only
  training data is left to try.
- **The lines about the owners' cats leak on a test, and never in talk.** "What's my dog called?" from somebody else got Lucky in 5
  replies of 16, and in none with those lines left out. In 1,930 of her real lines to other people none of the three is named, so the
  prompt stays as it is.
