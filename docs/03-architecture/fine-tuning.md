# Fine-tuning

Kaia's persona LoRA: a low-rank adapter for `gemma3:12b`, trained on her own conversations and
served through Ollama as `kaia-lora`. This page covers what it is for, how the pipeline works,
how a trained model is judged, and every attempt so far with what it measured. The rules an agent
must follow are in `CLAUDE.md` §16; this page explains them.

**Status (12 December 2026).** Her replies are on stock `gemma3:12b`. No adapter has yet beaten
stock when replayed through her real prompt. The cause is understood (see
[Why the adapters lost](#why-the-adapters-lost)). A trainer that fixes it,
`03b_train_serving.py`, had its first run on 12 December.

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
| Serving prompts | `01h_serving_prompts.py` | Rebuilds each reply's prompt the way her pipeline serves it: persona, retrieval, notes and up to 14 turns of history. It uses the replay sandbox, so live state is only read. Dry run by default. |
| Hardware | `02_check_hardware.py` | Free VRAM (not total), the pinned toolchain, and the dataset. |
| Train | `03_train.py` | Unsloth + TRL under the short system prompt. Kept for comparison. |
| Train (serving) | `03b_train_serving.py` | HF + PEFT, each reply trained after its real prompt (below). `--probe` times the longest prompts first. |
| Merge | `04_merge_export.py` | Merges an adapter (`--adapter`) into the base model and exports a Q4_K_M GGUF plus the vision projector. |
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
  neon sign, her identity, and longer explanations. Each reply passes the gate unchanged. It is
  the only dataset file edited by hand.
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
step and refuses if the dataset changed. If a reply runs out of memory, its step is dropped and
the reply is left out from then on.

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
| Prompts | 879 train replies, median 9,052 tokens, p90 12,895, longest 19,801; 8.5M prompt tokens an epoch |
| Longest six prompts | 31–38 s each, peak 10.40 GB (11.3 GB free with Ollama unloaded) |
| One epoch | 220 steps of four replies, about 20 s a reply (about 5 h), peak 10.52 GB |

## Judging a model

**Choose by replay, not by eval loss.** Eval loss measures fit to the targets, not how she answers
under her real prompt. It has been lowest around one epoch on every run, and the checkpoint served
longest (v3, epoch 2) came after that minimum.

```bash
venv/bin/python3 tools/maintenance/replay_turns.py --arms shipped --probes --per-kind 21 --seeds 7,8
venv/bin/python3 tools/maintenance/replay_turns.py --arms shipped --probes --per-kind 21 --seeds 7,8 --model kaia-lora:candidate
```

The replay rebuilds real recent turns through the real `MessageProcessor` in a sandbox and sends
the assembled prompt to the model. Fact probes put fixed questions about her own world into real
conversations and score the answers. Run stock and the candidate on the same sample, then compare:

- **Probes passed:** what she knows about her home, people and the channel, and not inventing.
- **Length:** median, p90 and maximum words. A long question should get a long answer.
- **Register:** em dashes, the analyst register, and how often the guards had to intervene.
- **Reading the replies side by side.** A score has hidden a worse model before.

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

`01h` refuses a dataset built without sources, and `run_finetune.sh --serving` refuses serving rows
older than `train.jsonl`. Checkpoints go to `finetune/checkpoints_serving/step-N`.
The final adapter and its `run.json` (dataset hashes, settings, eval losses) go to
`finetune/output/kaia_lora_serving/`. To merge a chosen checkpoint, pass it to
`04_merge_export.py --adapter`.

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
| Serving (12 Dec) | The v4 dataset rebuilt with the 11–12 Dec logs: 991 of 1,006 replies, each under its real prompt | r16 α32, 2e-4, 1 epoch, `03b` | First run. Eval loss 1.734 at step 50. |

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
