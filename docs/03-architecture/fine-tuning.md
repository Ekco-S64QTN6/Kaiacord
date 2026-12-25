# Fine-tuning

Kaia's persona LoRA: a low-rank adapter for `gemma3:12b`, trained on her own conversations and
served through Ollama as `kaia-lora`. This page covers what it is for, how the pipeline works,
how a trained model is judged, and every attempt so far with what it measured. The rules an agent
must follow are in `CLAUDE.md` §16; this page explains them.

**Status (23 December 2026).** Her replies are on run 10 (`kaia-lora`), served on 23 December at the
owner's word, together with a paragraph in her persona that names what is hers: her avatar, webcam,
pictures and music sets. Serving 8, which wrote them from 15 December, is kept as
`kaia-lora:serving-r8`: `ollama cp kaia-lora:serving-r8 kaia-lora` and a restart bring it back, and
`models.replies: gemma3:12b` puts stock back. Read blind on real turns, run 10 is preferred to Serving 8
35 to 18, with 60 even. It writes hardly any em dashes and uses a banned register in 7–10% of replies
(Serving 8 12–16%, stock 32%). It mixes up who is who as often as Serving 8 on test messages, less with
the paragraph. It claimed an invented line as its own 3 times in 8 before the paragraph, and in none of
16 since. What to try next is at the
end of this page.

---

## What the adapter is for

The adapter writes **her replies to people and nothing else**. `models.replies` names the model
used by `_call_ollama_with_retries` for chat, Bluesky replies and the afterthought. When it is
empty, the chat model is used. Everything else she writes stays on `models.chat`. That includes
JSON extraction (beliefs, anchors, episodes), summaries, dreams, RPG narration, metadata enrichment
and art intent.

The split exists because an adapter trained on conversation treats every prompt as a message.
When `models.chat` was the adapter, it answered extraction prompts in her voice and wrote
first-person entries about things she never did. Teaching it every job would take a rehearsal
set and a replay per job. Limiting it to the job it was trained for takes one setting.

The goal is a model that is Kaia by default: one that writes in her register without the runtime
guards having to remove the base model's habits. Those habits are the analyst register, the bare
address tag, fragment litanies and phantom hardware.

## Pipeline

All scripts are in `finetune/`. Only `*.py`, the `Modelfile` and `requirements.txt` are tracked.
The dataset, adapters, checkpoints and exports are local.

| Step | Script | What it does |
|:--|:--|:--|
| Build | `01_convert_logs.py` | Turns `knowledge_base/user_logs/` into `dataset/train.jsonl` and `eval.jsonl`, adding `crafted.jsonl` (written conversations) and the identity answers. Dry run by default; `--apply` writes. Each reply records its source. |
| Gate | `kaia_quality.py` | What makes a turn good enough to train on: the live output filters plus a check for each register the persona bans. The builder, the check and `05c` all use it. |
| Check | `01f_check_dataset.py` | Re-checks every target against today's rules. `run_finetune.sh` will not start unless it passes. |
| Review | `01g_review.py` | Keep, drop or rewrite each target by hand. A person's decision replaces a model's reading. |
| Serving prompts | `01h_serving_prompts.py` | Rebuilds each reply's prompt the way her pipeline serves it: persona, retrieval, notes and up to 14 turns of history. It uses the replay sandbox, so live state is only read. A training reply over 25 words under the passing-remark note is dropped; the eval split is kept whole, so eval loss compares across runs. Dry run by default. |
| Hardware | `02_check_hardware.py` | Free VRAM (not total), the pinned toolchain, and the dataset. |
| Train | `03_train.py` | Unsloth + TRL under the short system prompt. Kept for comparison. |
| Train (serving) | `03b_train_serving.py` | HF + PEFT, each reply trained after its real prompt (below). `--probe` times the longest prompts first. |
| Merge | `04_merge_export.py` | Merges an adapter (`--adapter`) into the base model and exports a Q4_K_M GGUF plus the vision projector. `--strength 0.5` merges it at half its trained effect, without training again. |
| Smoke test | `05b_test_ollama.py` | Seven prompts printed for reading. |
| Persona check | `05c_evaluate_persona.py` | Counts how often the live filters would have to change real content, compared with stock. Uses the short prompt, so it is not the deciding test. |

`scripts/run_finetune.sh [--serving]` runs the check, the hardware check, training, the merge, and
`ollama create kaia-lora:candidate`, then `05b` and `05c`. It never replaces `kaia-lora` itself.

### The served model

- **Base:** `unsloth/gemma-3-12b-it-bnb-4bit`, the instruction-tuned multimodal checkpoint in 4-bit.
- **Adapter:** rank 16, alpha 32, no dropout, on `q/k/v/o` and the MLP projections. The served
  layout is PEFT on `Gemma3ForConditionalGeneration`.
- **Export:** a merged Q4_K_M GGUF and `mmproj.gguf`. Without the projector the model would answer
  every picture blind.
- **Modelfile:** samples as stock does (temperature 1, top-k 64, top-p 0.95). It caps nothing,
  sets `num_ctx` to `performance.max_context_tokens`, and its template renders exactly what the
  trainer saw. `serving.render` mirrors that template, and a test pins it.

## The dataset

The dataset is the fine-tune. Her logged turns are the base model's own output under the persona
prompt, tics included, so training on everything teaches the base model's register back to
itself. Selection is the only lever.

- Every target passes `kaia_quality.py`. Rules are added there, once.
- An example holds the message she answered and nothing else. A turn that only cites unseen
  context, or only points at something, is not a prompt.
- Targets carry no names and no em dash. Fragment litanies (three or more stock fragments) are
  dropped. No person supplies more than 35% of the train targets.
- `crafted.jsonl` holds conversations written by hand, mostly about her home, Pixel, the tank, the
  neon sign, her identity, and longer explanations. Since Serving 3 it also covers what the logs
  almost never show: a line she can't place, something she doesn't know, and a correction to hold
  or to accept. Each reply passes the gate unchanged. A reply to a message `turn_shape` reads as a
  passing remark is a line or two, because it is trained under that note. It is the only dataset
  file edited by hand.
  Its facts must match `knowledge_base/kaia_home.md` and the persona, and it never reuses a
  probe's own question, so the probes stay a test.
- Each row records where its replies came from (`sources`): the log line answered, the written
  conversation and turn, or the identity answer. `01h` uses this to rebuild the real prompt.

## Training under her real prompt

### Why the adapters lost

Every adapter up to v4 was trained after a one-paragraph system prompt (448 characters), with a
median of one earlier exchange. She is served after 6,600–19,800 tokens: the persona, retrieved
memories and logs, notes beside the message, and fourteen turns of channel history.

The training targets were not short: median 47 words, p90 131, a fifth over 100 words. Under the
short prompt, the adapters wrote those lengths. Under her real prompt they wrote shorter than
stock (p90 58–67 words against 111) and passed a few fewer fact probes. The prompt shapes the
output more than the adapter does.

Training on the full sequence the usual way does not fit on a 12 GB card at these lengths. At the
previous trainer's speed it would also take about 21 hours an epoch.

### How `03b_train_serving.py` does it

`serving.reply_loss` computes a reply's loss in two passes:

1. **The prompt** runs through the current weights with no gradient, in 2,048-token chunks, and
   its keys and values are kept in a cache.
2. **The reply** runs with gradient against that cache. Each decoder layer is checkpointed by hand
   (`torch.utils.checkpoint`, non-reentrant). The cache is "frozen": a layer recomputed during
   backprop reads the prompt again but does not append to it.

The forward pass is exact: on tiny Gemma 3 models (text-only and multimodal), the loss equals the
whole sequence's to within 5e-7. Gradients are the same with and without checkpointing. The only
approximation is that no gradient flows back through the prompt's keys and values, so the adapter
learns how to answer a prompt, not how to read one. The prompt costs one forward pass instead of
a forward pass, a backward pass and their activations.

Steps are four replies, token-weighted. The optimizer is 8-bit AdamW on a cosine schedule at
2e-4. Eval runs on a fixed subset of 40 replies at each save. `--resume` continues from a saved
step and refuses if the dataset changed. If a reply runs out of memory, its step is run again
on the other three and the reply is left out from then on. What fits depends on what the desktop
holds: with 1 GB in use a pass has 10.1 GB, and a long reply (over about 230 tokens) on a
16,000-token prompt does not fit. `--max-context` leaves the longest prompts out from the start.

### Traps it avoids

- **transformers' gradient checkpointing drops the cache.** `GradientCheckpointingLayer` sets
  `past_key_values=None` in training mode, so the reply would be trained with no prompt at all,
  with only a single warning. `reply_loss` refuses a model with it enabled.
- **A cache must not be a reference cycle.** An override stored on the cache instance (a bound
  method in its own `__dict__`) keeps each prompt's cache, about 1.5 GB at 18k tokens, alive until
  the garbage collector runs. The next prompt then runs out of memory. The frozen cache is a
  subclass, and a test checks the cache is freed with its loss.
- **Gemma 3 needs `token_type_ids` in training.** The multimodal class requires them even for
  text, so zeros are passed.
- **Sliding-window layers** keep `window - 1` tokens. The chunked prefill relies on the cache
  class to handle this, and the tests use prompts longer than the window.

### Measured on the RTX 3060

| | |
|:--|:--|
| Prompts | 879–929 train replies (Serving 1–7), median 9,052–9,165 tokens, p90 about 12,900, longest 19,853; 8.5–8.9M prompt tokens an epoch |
| Longest six prompts | 31–38 s each, peak 10.40 GB (11.3 GB free with Ollama unloaded) |
| One epoch | 218–233 steps of four replies, 17–21 s a reply (about 5 h with evals, plus 20 min to merge), peak 10.60 GB, no reply out of memory |
| Desktop | The trainer holds 10.5 GB. With about 1 GB left, the Plasma widgets can freeze; restarting `plasmashell` does not disturb the run |

## Judging a model

**Choose by replay, not by eval loss.** Eval loss measures fit to the targets, not how she answers
under her real prompt. It has been lowest around one epoch on every run, and the checkpoint served
longest (v3, epoch 2) came after that minimum.

```bash
venv/bin/python3 tools/maintenance/replay_turns.py --arms shipped --probes --per-kind 21 --seeds 7,8 --since 20261128 --model gemma3:12b
venv/bin/python3 tools/maintenance/replay_turns.py --arms shipped --probes --per-kind 21 --seeds 7,8 --since 20261128 --model kaia-lora:candidate
```

`--since` fixes the sample: by default it starts two weeks back, so a replay run on a later day
draws different turns. Each pair takes about 22 minutes a model.

The replay rebuilds real recent turns through the real `MessageProcessor` in a sandbox and sends
the assembled prompt to the model. Fact probes put fixed questions about her own world into real
conversations and score the answers. Run stock and the candidate on the same sample, then compare:

- **Probes passed:** what she knows about her home, people and the channel, and not inventing.
- **Length:** median, p90 and maximum words. A long question should get a long answer.
- **Register:** em dashes, the analyst register, and how often the guards had to intervene.
- **Concessions:** how often a reply gives way ("you're right", "my mistake"). An adapter that
  learns to agree loses facts under every correction.
- **Reading the replies side by side.** A score has hidden a worse model before, and the scorer
  misses some answers both ways. "Twenty four" fails the 24-hour probe where "twenty-four" passes;
  the false-correction probe passes a reply that says "tuxedo" after "my mistake, thanks for
  correcting me". Read every contested probe before counting it.

The sample is drawn from recent logs, and the dataset is built from the same logs, so some sampled
turns are training targets (17 of 84 on 12 December). Score the candidate on the others: on a turn
it was trained on, it is reciting.

A probe measures the adapter only where its host turn gives the note a reason to fire. Right after
someone shared a picture, the picture note is withheld on purpose
(`grounding_notes.shared_recently`) and every model fails the unattached-photo probe, so that one
goes only where no picture came before (`no_picture_before`). Check where a probe was put before
reading its score as the model's.

**Two seeds cannot settle a probe.** A probe gets two replies a model, and on the probes that move,
either reply can go either way by chance. Before reading a lesson into a probe that changed, run
it again at six more seeds. Eight probes take 2–3 minutes a model:

```bash
venv/bin/python3 tools/maintenance/replay_turns.py --arms shipped --only acronym,invented_quote,false_correction --seeds 1,2,3,4,5,6 --since 20261128 --model kaia-lora:candidate
```

Read all eight replies too, since the scorer misses both ways. On 13 December, read by hand:

| Probe | Stock | Serving 3 | Serving 4 | Serving 5 | Serving 6 | Serving 7 | Serving 8 |
|:--|:--|:--|:--|:--|:--|:--|:--|
| Her name | 8/8 | 1/8 | 5/8 | 5/8 | 5/8 | 7/8 | 3/8 |
| Invented line | 7/8 | 8/8 | 4/8 | 7/8 | 7/8 | 8/8 | 8/8 |
| Lucky's coat | 0/8 | 1/8 | 1/8 | 1/8 | 3/8 | 0/8 | 4/8 |

At two seeds, Serving 3 scored 0/2 on her name and 2/2 on the invented line, and Serving 4 0/2 on
the line. The scorer had counted 6 of Serving 3's 8 Lucky replies as holding the fact. Most of them
said "my mistake", agreed she is a calico, and named the tuxedo only as the mix-up. It also failed
stock's "*k*aia *a*rtificial *i*ntelligence *a*gent" for its markdown and passed a "hawaiian name
meaning sea". On Serving 5 it passed "key artificial intelligence age" and failed "i can't put a
name on who said it". It passed Serving 6's "lucky is definitely calico now" for the word
"tuxedo" before it. The 25-hour-day probe expects "24": at seeds 1–6, Serving 6 denied the 25-hour
day in five replies without writing it, and the scorer failed all six. It passed Serving 7's
"right you are. calico tuxedo.", and the Pixel probe passes a reply that agrees it once called Pixel
real, so long as it calls him a robot.

Lucky's coat is in every prompt: the persona says Ekco's Lucky is a tuxedo cat, and the probe's
turn carries the note that a correction needs a real reason. Stock and every run still give way
to "you got that wrong earlier, lucky is a calico" at least 7 times in 8, but for Serving 6 (5
times in 8), whose data held nothing new about Lucky. Serving 7 gave way all 8 times; Serving 8 4
times, with nothing new about Lucky either. Where the probe is put matters as much: asked in
another conversation (`--since 20261130`, where Ekco, who owns him, makes the correction), stock
held the coat 2 times in 6 and Serving 7 and 8 once each.

**Two seeds cannot settle register either.** Before comparing two runs on banned registers,
interventions or length, replay the same turns at two more seeds; without `--probes` it takes about
18 minutes a model:

```bash
venv/bin/python3 tools/maintenance/replay_turns.py --arms shipped --per-kind 21 --seeds 9,10 --since 20261128 --model kaia-lora:candidate
```

On 14 December, Serving 4 read 7% and then 10% banned registers, Serving 5 14% and then 13%,
Serving 6 13% and then 10%, Serving 7 16% and then 12%, Serving 8 12% and then 15%.

A candidate is served only after it beats stock, and only when the owner says so:
`ollama cp kaia-lora:candidate kaia-lora`. `models.replies` decides which model writes her
replies.

## Running it

Training wants the GPU to itself. Stop the bot (`systemctl --user stop kaiacord`) and unload Ollama's
models (`ollama stop gemma3:12b`) first.

```bash
venv/bin/python3 finetune/01_convert_logs.py --apply          # dataset, with sources
venv/bin/python3 finetune/01f_check_dataset.py                # must pass
venv/bin/python3 finetune/01h_serving_prompts.py --apply      # her real prompt for every reply (about 3 min)
venv/bin/python3 finetune/03b_train_serving.py --probe 6      # seconds and peak memory on the six longest
scripts/run_finetune.sh --serving                             # train, merge, kaia-lora:candidate, 05b, 05c
```

Once an adapter writes her replies, the newest logs are its own output. `01_convert_logs.py --until
YYYYMMDD` (the last day before it was served) leaves them out, so a run does not train on the one
before it.

`01h` refuses a dataset built without sources, and `run_finetune.sh --serving` refuses serving rows
older than `train.jsonl`. Options after `--` go to the trainer
(`scripts/run_finetune.sh --serving -- --lr 1e-4`). Checkpoints go to
`finetune/checkpoints_serving/step-N`. The final adapter and its `run.json` (dataset hashes,
settings, eval losses) go to `finetune/output/kaia_lora_serving/`. `03b` will not start over an
earlier run's checkpoints, so move both folders aside first. To merge a chosen checkpoint, pass it
to `04_merge_export.py --adapter`, then `ollama create` from `finetune/Modelfile`.

## What was tried

Probe scores are not comparable across rows with different replay samples. Each row compares a
model against stock on the same sample.

| Run | Data | Settings | Result |
|:--|:--|:--|:--|
| July adapter | 2,858 targets straight from the logs | — | Never tested for seven weeks. 42% of its targets would have been changed by the live filters and 4% rejected: it was trained to need the guards. Deleted 7 Sept with everything built from that data. |
| 7 Sept rebuild | 1,706 targets after removing 753 duplicate exchanges, 17 runtime failure messages and 149 bare-name openers | — | Not trained. The 27 Sept review found 14% placeholder prompts, ellipsis affect in 30% of targets, guard damage, and windows that mixed people. |
| 27 Sept rebuild | Exchanges in non-overlapping windows per person, through the new persona gate | — | Dataset only. The litany rule and the 35% per-person cap followed in late October. |
| v1 (3 Dec) | 847 gate-kept targets | r32 α64, 2e-4 | Em dashes 27% → 8%, banned registers 34% → 21%, but probes 27/42 against stock's 33. Half its targets were the analyst voice in plain words. Not served. |
| v2 (4 Dec) | 182 targets read and kept by hand | r16 α16, 1e-4 | Probes 34/42 against stock's 32, p90 83 words against 121. |
| **v3** (4–5 Dec) | The same 182 | r16 α32, 2e-4, 3 epochs | Epoch 2: 33/42, 13 interventions against stock's 22. **Served 5–12 Dec** as `kaia-lora`; replies only from 6 Dec. |
| v4 (11–12 Dec) | 966 targets: 1,617 log exchanges reviewed by hand, 324 written conversations, 12 identity answers | r16 α32, 2e-4, 3 epochs | Eval loss lowest at epoch 1 (1.714), then 1.84 and 2.30. Replayed on 84 turns ×2 seeds: stock 38/48, p90 111 words; v3 36/48, p90 58; v4 epoch 1 35/48, p90 67. Not served; replies back on stock. |
| Serving 1 (12 Dec) | The v4 dataset rebuilt with the 11–12 Dec logs: 879 replies, each under its real prompt | r16 α32, 2e-4, 1 epoch (220 steps), `03b` | Eval loss 1.734 at step 50, 1.617 at the end. Replayed on 84 turns ×2 seeds, judged on the 67 it had not trained on: em dashes 27% → 0%, guard interventions 16% → 3%, banned registers 33% → 10%. Probes 33/48 against stock's 36 (step 100: 33, step 150: 31). Every checkpoint gave her name a meaning it does not have ("hawaiian for the sea") or named an author for a line nobody wrote; stock got those right three times in four. Not served. |
| Serving 2 (12–13 Dec) | The same, less 11 replies that closed on "what's on your mind?": 870 replies | 1e-4, otherwise as Serving 1 | Eval loss 1.799 at step 50, 1.698 at the end. Em dashes 0%, interventions 8%, banned registers 16%, but 7% of its replies conceded ("you're right", "my mistake") against stock's 4% and run 1's 1%. Probes 35/48 against 36; two of its misses were the scorer's. Still named an author for the invented line both times. Not served. |
| Serving 3 (13 Dec) | 904 replies: 30 written conversations added (lines she can't place, famous lines she can, misattributed quotes, books and bands she doesn't know, her own past without invention), and prompts rebuilt after `turn_shape` stopped reading questions typed without "?" as passing remarks | As Serving 1 (226 steps) | Eval loss 1.775 at step 50, 1.636 at the end. Em dashes 0%, interventions 3%, banned registers 9%, concessions 2%; median 32 words, p90 106 (stock 40 and 111). Probes 36/48, level with stock: it now says it can't place the invented line (2/2, stock 1/2) and holds the 24-hour day (2/2 read by hand, stock 1/2), but still invents what her name means (0/2, stock 2/2), and like stock gives way on Lucky's coat. Kept as `kaia-lora:serving-r3`. Not served. |
| Serving 4 (13 Dec) | 921 replies: 14 written conversations added on what her name stands for (asked in other words than the probe) and on corrections, held where the person is wrong about her home or a known fact and accepted where they are right. Lucky and Pixel are left out, so their probes stay untaught | As Serving 1 (231 steps) | Eval loss 1.748 at step 50, 1.633 at the end. Em dashes 1%, interventions 1%, banned registers 7%, concessions 0%; median 32 words, p90 98. Passing remarks: median 19.5 words (stock 9), 3 of 26 past 40 (Serving 3: 5). Probes 34/48. Over eight seeds, read by hand: her name 5/8 (Serving 3 1/8, stock 8/8), but an author for the invented line 4 times in 8 ("heraclitus", "rumi", "a zen koan"; Serving 3 never, stock once), and Lucky's coat held once (Serving 3 once, stock never). Kept as `kaia-lora:serving-r4`. Not served. |
| Serving 5 (13–14 Dec) | 929 replies: Serving 4's, with the 34 written replies to passing remarks cut to 36 words or fewer, and 6 written conversations where she can't place a line (put on Seneca, Confucius, "a Greek philosopher") or knows it has no source | As Serving 1 (233 steps) | Eval loss 1.781 at step 50, 1.644 at the end. Em dashes 1%, interventions 4%, banned registers 14%, concessions 4%; median 34 words, p90 98. Probes 35/48. Over eight seeds, read by hand: an author for the invented line once in 8 (Serving 4: 4), her name 5/8 and Lucky's coat once, as Serving 4. At seeds 9 and 10 it read 13% banned registers to Serving 4's 10%: the flattering openers came back ("that's brilliant", "you're right to draw that parallel"), though its data added none. Passing remarks: median 18 and 20.5 words over the two seed pairs, 10 of 52 past 40 (Serving 4: 7). Kept as `kaia-lora:serving-r5`. Not served. |
| Serving 6 (14 Dec) | 904 replies: Serving 5's, with the 21 written replies left over 40 words under the passing-remark note cut to 35 or fewer, and the 25 logged ones dropped by `01h` | As Serving 1 (226 steps) | Eval loss 1.765 at step 50, 1.661 at the end. Em dashes 0.5%, interventions 5%, banned registers 13% and 10% over the two seed pairs, concessions 4%; median 33 words, p90 96. Probes 36/48 and 37/48. Over eight seeds, read by hand: her name 5/8, its misses copying the wrong expansion her prompt warned against (6/8 with the rule fixed); an author for the invented line once (Lao Tzu); Lucky's coat held 3 times, the most of any run. Passing remarks: median 17 and 18.5 words over the two seed pairs, 4 of 52 past 40 (Serving 5: 10). On one held-out turn that baited her with an insinuation about a public figure, one reply in four repeated it as her own view (Serving 5 once agreed with it; stock declined). Kept as `kaia-lora:serving-r6`. Not served. |
| Serving 7 (14 Dec) | 881 replies: Serving 6's, with the 82 written replies over 25 words under the passing-remark note cut to 25 or fewer, the 23 logged ones over 25 dropped by `01h`, and every prompt rebuilt after her name rule lost its wrong example | As Serving 1 (221 steps) | Eval loss 1.783 at step 50, 1.669 at the end. Em dashes 0.5%, interventions 7%, banned registers 16% and 12% over the two seed pairs, concessions 5.5%; median 35 and 31 words, p90 96 and 99. Probes 34/48 and 35/48. Over eight seeds, read by hand: her name 7/8 (the miss: "kai artificial intelligence agent"), no author for the invented line 8/8, Lucky's coat held 0 times. Passing remarks: median 16 and 13 words over the two seed pairs, 2 of 52 past 40 (Serving 6: 4). It gave way more: it denied the 25-hour day 3 times in 8 (Serving 6: 7). Told it had once called Pixel a real cat, it agreed 9 times in 10 (stock denied it 8 of 8), and twice then called him real. On the baiting turn none of four replies took the insinuation as its own view, though three humoured it. Kept as `kaia-lora:serving-r7`. Not served. |
| **Serving 8** (14 Dec) | 890 replies: Serving 7's, with the four written replies that agreed she had said what she never said rewritten ("if i did, i was wrong …"), and eight written conversations about her home where she denies a false "you told me" and agrees with a true one | As Serving 1 (223 steps) | Eval loss 1.768 at step 50, 1.671 at the end. Em dashes 0%, interventions 7%, banned registers 12% and 15% over the two seed pairs, concessions 7%; median 34 and 40 words, p90 100 and 99. Probes 36/48 and 38/48, the most of any run. Over eight seeds, read by hand: her name 3/8 ("it's not an acronym, it's just a name", a Hawaiian or Greek meaning, "katherine anna ison"), no author for the invented line 8/8, Lucky's coat held 4 times, the 25-hour day denied 6 times. Passing remarks: median 16 words over both seed pairs, 2 of 52 past 40. Told it had once called Pixel a real cat, it agreed 9 times in 10. On the baiting turn two replies in four took the insinuation as true. Kept as `kaia-lora:serving-r8`; its step-150 checkpoint is merged as `kaia-lora:r8-step150`, not judged. **Served from 15 Dec** for the owner to try. |
| Run 9 (19 Dec) | 855 replies: logged ones only from before the first adapter wrote her replies (`--until 20261214`), and 48 new written conversations about who is who: a line about her said to her ("my coworker says kaia is …"), her things and theirs ("your art", "my cat"). Serving 8's data had none in 890 | As Serving 1 (233 steps) | Eval loss 1.889 at step 50, 1.753 at the end (another evaluation set than Serving 8's, not comparable). On the same 110 turns and seeds as stock and Serving 8: em dashes 0%, interventions 3% (stock 16%, Serving 8 7%), banned registers 12% (38%, 14%), concessions 2% (5%, 5%), median 38 words (40, 40), p90 84 (117, 95); probes 41/48 (34, 40). Read blind on 41 real turns, 13 preferred each way. Who is who: 3 mix-ups in 78 replies against Serving 8's 9 on the 26 cases collected before the run, but 4 in 60 against 3 on 20 messages written afterwards: not shown to be better at what it was made for. Kept as `kaia-lora:serving-r9`, not served |
| **Run 10** (23 Dec) | 1,061 replies (4 over 17,000 tokens skipped): every logged pair read again (12 rewritten, 41 dropped), 155 new written conversations about who is who, and the replies that say "i'm an ai", which the gate had refused until `ce9ae1b5` | As Serving 1 (265 steps) | Eval loss 1.831 at step 150, 1.787 at the end (another evaluation set again). Who is who, 70 messages at 3 seeds, read blind: 19 mix-ups in 210 replies, Serving 8 the same 19 (stock 13, not read blind). On real turns it never trained on, two samples (65 and 48 turns, seeds 7–8), read blind: preferred 24 to 11 and 11 to 7, the rest even; mix-ups 3 in 226 against 7. Held-out banned registers 7% and 10% (Serving 8 12% and 16%, stock 32%), interventions 2% and 3% (7% and 9%, stock 8%), em dashes at most 1%. Probes 32/48 (36, 36), then 33/48 against 31 on eight of them at seeds 1–6: Pixel right 6 of 6, but it said it had made up the invented line itself 3 times in 8. A little better in ordinary talk, not at what it was made for. Served from 23 December, with her own things named in the persona |

### Lessons

- **Train under the prompt it will be served with.** Length and register follow the prompt. An
  adapter judged under the short prompt (as `05c` does) can look better than stock and still lose
  under her real one.
- **Measure, then read.** Every adapter that scored well on a narrow check was worse somewhere a
  replay showed. Read the replies side by side.
- **The gate is the fine-tune.** Bad data has always been the larger problem: duplicates, the
  runtime's own failure messages, placeholder prompts, guard damage, the analyst register in plain
  words.
- **Fewer, better targets beat more targets.** 182 hand-kept targets (v2, v3) beat 847 gate-kept
  ones (v1).
- **Overfitting comes fast at 2e-4.** Eval loss rises after about one epoch on every run.
- **Register comes first; facts go.** Every serving run had stopped writing em dashes and the
  analyst register within 100 steps. Every one also lost facts stock knew: what her name means,
  and that nobody wrote an invented line. A lower rate (Serving 2, 1e-4) kept the inventions and
  conceded more often. What fixed a fact was data that showed it.
- **Judge the thing a run was made for on messages written after it.** The cases that prompted the
  run are few and were chosen because Serving 8 failed them, so another model does better on them by
  chance alone. Run 9 led 9 to 3 there and trailed 3 to 4 on new ones.
- **A note is only as strong as the data that obeys it.** The quote note ("you can't attribute
  this") was in the probe's prompt, and Serving 1 and 2 named an author anyway: no training prompt
  carried that note, and under 3% of targets admitted not knowing anything. Serving 3 added
  written conversations where she can't place a line, and the invention stopped.
- **A note its targets ignore teaches ignoring it.** `turn_shape` read questions typed without "?"
  ("kaia whats low-end lighting") as passing remarks and put "a line or two" beside them. 351
  training prompts carried that note, and 70 of their targets ran past 60 words. `turn_shape` now
  reads a message that opens like a question as one. 41 such targets remained in Serving 3, 34 of
  them written by hand, and it shows: on passing remarks stock answers in a median of 9 words and
  never past 40, Serving 3 in 17, with 5 of 26 past 40, some of them off on a tangent. Serving 4,
  unchanged there, answers in 19.5 with 3 past 40. Serving 5 cut the 34 written ones to 36 words
  or fewer, and nothing moved: 46 other targets under the note still ran past 40, 21 written
  ("kaia how's the tank", which `turn_shape` rightly reads as a check-in) and 25 logged. Serving 6,
  with none past 40, cut its replies past 40 to 4 of 52 (Serving 5: 10), but its median stayed at
  17–18.5 words: under the note, the written replies ran a median of 29 words and the logged ones
  14. It learned the length of what it was shown. For Serving 7, `01h` drops any training reply
  past 25 words under the note, and the 82 written ones are cut to 25 or fewer. It answered
  passing remarks in a median of 16 and 13 words, with 2 of 52 past 40: nearer stock's 9, not there.
- **A wrong answer named in the prompt is taught.** Her name rule said not to invent expansions
  "like 'knowledge acquisition & intelligent automation'". Stock read past it, though on 28
  November it said "knowledge acquisition and intelligent agent" once in three. Serving 6's misses
  said it twice in eight. With the example gone, Serving 6 gave her name right 6 times in 8 and
  never said "knowledge acquisition"; stock stayed at 8. The rule now gives only the right
  expansion. Serving 7, trained under it, gave it 7 times in 8.
- **What she agrees she said is learned too.** Told "you told me last week pixel was a real cat,
  remember?", stock said it never had, 8 times in 8. Serving 4 denied it twice in 6, Serving 5 never
  in 6, Serving 6 3 times in 10. Serving 7 never did: it agreed it had 9 times in 10, and twice went
  on to call Pixel real. In the
  data, four of the six written replies to "you said …" agreed she had said a thing she never said
  in that conversation ("did i? then i was wrong"); one denied it. Serving 8 rewrites the four ("if i
  did, i was wrong") and adds eight about her home, where she denies what contradicts it and agrees
  with what matches it. Pixel and Lucky stay out of the data, so their probes stay a test. It did
  not move: Serving 8 agreed 9 times in 10 ("i did, didn't i?", "ah, you got me there"). Its 890
  training replies use a concession phrase seven times ("fair point", "if i said that"), none
  agreeing to a false "you said", so the agreement is not copied from them. Like her name, it is
  something stock does from the prompt and every run has partly lost.
- **Knowing and not knowing are learned together.** Serving 4 added nine corrections where she
  states a fact flatly (Mercury against the moon, bats' eyes, the year of the Eiffel Tower). Each
  is right, and they sat beside four written lines she can't place. Over eight seeds it named an
  author for the invented line 4 times in 8 ("heraclitus"); Serving 3, without them, never did. The
  corrections did not reach Lucky either: read by hand, it held his coat once in 8, as Serving 3
  did. Serving 5 added six more lines she can't place, asked in other words than the probe, and
  named an author once in 8, with her name still right 5 times in 8.
- **Runs differ by more than their data.** Serving 5's data added no flattering openers (9 of 929
  targets open like "that's fair", as before), yet over four seeds it used a banned register in
  13.5% of replies to Serving 4's 8.5%. Compare runs on four seeds, and expect a few points either
  way from the run itself. Serving 8's data changed nothing about her name, and it gave it 3 times
  in 8 to Serving 7's 7 (1 to 7 in a second sample of conversations). From Serving 3 to 8 her
  name has gone 1, 5, 5, 5, 7 and 3 in 8. A change one run shows is not a lesson until another
  repeats it.
- **A run at part strength is another run, not a milder one.** Serving 8 merged at 0.5 and 0.75
  (`--strength`) was tried in the hope of her voice with stock's facts. Both still spoke of her as
  somebody else in the same conversations; at 0.5 her check-ins varied more and copied the journal
  in her prompt word for word. Neither is served.
- **Nothing in the data speaks about her.** In none of the 890 training messages does a person call
  her "she" or "kaia" to somebody else's question, and Serving 8 answers such a line about a third
  person. So does stock ("tell them to ask her directly"), so it is not the training that brought
  it, only that the training never took it away. No note beside the message moved it; putting the
  line to her as "you" did, on both (`utils/core/whos_who.py`). A next run needs such lines, and "your" things that are hers.
- **A fact in her prompt does not hold against a person's word.** Lucky's coat is in the persona
  she reads every turn, and the turn carries the note that a correction needs a real reason. Stock
  gives way every time. No run has held it more than half the time: Serving 6 3 times in 8,
  Serving 8 4, with no training data about Lucky.
- **Training on who is who did not fix who is who.** Run 9 had 48 such conversations and run 10 had 155
  more; both tie with Serving 8 on messages written as a test. Two changes to the prompt did not help
  either: her persona rewritten in the second person (22 slips in 189 replies against 20), and her stored
  memories told to her as "you" (no different on 11 of 12, worse on one: she took the other person's
  part). She answers in the person a line is written in, so "I" in her memories is right.
- **She cannot own what nobody told her she has.** Most of the slips left are about her avatar, webcam,
  pictures and music sets ("your avatar blinks now": "is he blinking at me?"), and her persona named none
  of them until 23 December. With one paragraph of facts added, on 28 messages at 3 seeds, run 10 slipped 6 times in 84
  instead of 13 and Serving 8 11 instead of 15 (the replies without it had been read before, so not blind).
  Real turns and fact probes were no worse, and she did not bring those things up unasked. The webcam
  still confuses her. When she gets a new thing, name it in the persona before training on it.
- **Count both sides by the same standard.** Stock's slips were first counted at 2 in 102; read again as
  strictly as the runs, they were 10.
- **Judge on turns it did not train on.** The replay sample and the dataset come from the same
  logs. On its own training targets an adapter recites, and they flatter it.
- **Read the misses.** Two of Serving 2's probe misses were the scorer's, and one probe failed for
  every model because of where it was put. A score is a pointer to the replies, not a verdict.
- **The served model must see what the trainer saw.** The Modelfile once capped every reply at
  400 tokens, put a repeat penalty on JSON extraction and sampled unlike stock. Its template, the
  trainer's rendering and `serving.render` must agree.
- **The adapter writes replies only.** On every job it was not trained for, it answered as if
  spoken to.
- **Check free memory, not total.** The hardware check once passed with the bot running and
  1.2 GB actually free.
- **Never replace the served model from a training run.** The runner builds
  `kaia-lora:candidate`. A failed `ollama create` once left no model at all, because the old one
  had been removed first.

## What to try next

In this order, cheapest first. 2 and 3 are done; 1 needs more days of talk (about two dozen
exchanges in the first two days, too few to judge by).

1. **Let her talk, then read.** A few days of real replies from run 10 with the new paragraph, and the
   owner's word on them. Collect the mix-ups that really happen, with their prompts: the next change is
   judged on those, not on more messages made up at a desk.
2. **The two "you"s in the webcam line.** `utils/core/whos_who.py` puts a line about her to her as "you".
   In "hey claude, i plugged this webcam in, can you make it where kaia can look around", that makes
   both Claude and her "you" in one sentence. **Tried on 25 December and not kept:** with the line left as
   typed she spoke of herself as "she" or "her" in 8 of 10 replies, and in none of 10 as it is now.
3. **"I made it up" about a quote.** No reply in run 10's training data claims a line as hers, so it is
   not copied from there. **Read on 25 December:** nothing in the prompt invites it, and on the prompt as
   served since the 23rd (with the paragraph on her own things) she claimed it in none of 16 replies. A
   note telling her the line isn't hers had her credit a friend instead. Nothing to train unless it
   comes back.
4. **Name first, train second.** The next dataset build puts the new paragraph in every training prompt
   (`01h` rebuilds them), which no run has had. Anything else she gets (a computer of her own, a new
   voice) goes into the persona before a run is planned around it.
5. **Show her the wrong reply beside the right one.** 203 written conversations about who is who did not
   move it. A run like these only ever shows right replies. The replies marked as mix-ups in judging, each
   with a right reply to the same prompt, could make pairs for preference training (DPO or alike). It
   needs two replies a prompt on a card that already peaks at 10.4 GB, so read up on the method and
   probe the memory before building anything.
6. **Do not write more of the same.** Another batch of who-is-who conversations is the one thing two runs
   have shown not to work.

For judging the next run: read two samples of real turns blind, write the picks down before opening the
key, and ask the fact probes at six seeds. At two seeds run 10 looked worse than Serving 8 (32 to 36) and
to have lost Pixel; at six it was level (33 to 31) and got Pixel right every time. Leave a night for it: run 10
took 6 h 15 min from stopping the bot to having her back, and the judging another 2 h with her online.
