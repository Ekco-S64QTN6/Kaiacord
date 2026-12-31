#!/usr/bin/env python3
"""03b_train_serving.py — train the persona LoRA under her real prompt.

`03_train.py` trains each reply after a one-paragraph system prompt; she is
served under 6,000–15,000 tokens of persona, retrieval, notes and history, and
an adapter learns length and register from what comes before the reply. This
trains on `serving_{train,eval}.jsonl` (`01h_serving_prompts.py`): each reply
after the prompt her pipeline builds for the message she answered, rendered as
the Modelfile renders it.

On a 12 GB card the prompt is run through the current weights with no gradient
and the reply with gradient against its keys and values (`serving.reply_loss`):
the loss is the full sequence's, and a 9,000-token prompt costs one forward
pass. No Unsloth here: its patched forward is not checked against a cached
prompt, and transformers' own gradient checkpointing would drop the prompt.

    venv/bin/python3 finetune/03b_train_serving.py --probe        # seconds and memory on the longest prompts
    venv/bin/python3 finetune/03b_train_serving.py --epochs 1     # train; an adapter at each save
    venv/bin/python3 finetune/03b_train_serving.py --resume       # continue an interrupted run
    finetune/venv-gemma4/bin/python3 finetune/03b_train_serving.py --base gemma4   # on Gemma 4 12B

Gemma 4 needs newer libraries than the bot's venv holds, so it has one of its own
(`requirements-gemma4.txt`), and folders of its own (`…_gemma4`).

Wants the GPU to itself: stop the bot and unload Ollama's models first. The
adapter goes to `output/kaia_lora_serving/` (and `checkpoints_serving/`), in the
layout `04_merge_export.py --adapter <dir>` merges. Choose one by replay
(`tools/maintenance/replay_turns.py`), not by eval loss.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import time
from pathlib import Path

os.environ.setdefault("PYTORCH_ALLOC_CONF", "expandable_segments:True")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("USE_HUB_KERNELS", "NO")      # transformers would fetch compiled layers from the hub

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import serving  # noqa: E402

#: The models a run can start from: the weights, whether they are put into 4 bits as they load (none are
#: published in 4 bits), the learning rate (at 2e-4 others' Gemma 4 runs diverged), and what is trained.
#: Gemma 4's layers are named by their path: the plain names would also match its picture and sound input.
PROJECTIONS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
BASES = {
    "gemma3": {"model": "unsloth/gemma-3-12b-it-bnb-4bit", "quantize": False, "lr": 2e-4, "targets": PROJECTIONS},
    "gemma4": {"model": "unsloth/gemma-4-12b-it", "quantize": True, "lr": 1e-4,
               "targets": r".*language_model\.layers\.\d+\.(self_attn|mlp)\.(" + "|".join(PROJECTIONS) + ")"},
}
TRAIN_FILE = HERE / "dataset" / "serving_train.jsonl"
EVAL_FILE = HERE / "dataset" / "serving_eval.jsonl"
CHECKPOINT_DIR = HERE / "checkpoints_serving"
OUTPUT_DIR = HERE / "output" / "kaia_lora_serving"

# The served adapter's settings (03_train.py says why), and its layout: the same
# module names, so the merge treats both alike.
LORA_R = 16
LORA_ALPHA = 32
GRAD_ACCUM = 4
WARMUP_RATIO = 0.05
WEIGHT_DECAY = 0.01
MAX_GRAD_NORM = 1.0
#: A prompt longer than her context window is not one she is ever served.
MAX_CONTEXT = 32768
#: Tokens a prefill chunk runs at once: bounds the activations of the no-gradient pass.
PREFILL_CHUNK = 2048
#: Free GPU memory below which a run would die on its first long prompt.
MIN_FREE_GB = 10.5
SEED = 42
#: The end of the prompt that learns with the reply, in tokens (`serving.reply_loss`).
PROMPT_SUFFIX = 0


def load_rows(path: Path, tokenizer, max_context: int, base: str = "gemma3") -> tuple[list[dict], int]:
    rows, skipped = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        context, target = serving.encode(tokenizer, row["messages"], base)
        if len(context) > max_context:
            skipped += 1
            continue
        rows.append({"key": row.get("key"), "context": context, "target": target})
    return rows, skipped


def sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.exists() else None


def load_model(alpha: int = LORA_ALPHA, base: str = "gemma3"):
    import torch
    from peft import LoraConfig, get_peft_model
    torch.manual_seed(SEED)      # the adapter's first weights are drawn: two runs start alike
    from transformers import AutoModelForImageTextToText, AutoTokenizer, BitsAndBytesConfig

    name, extra = BASES[base]["model"], {}
    if BASES[base]["quantize"]:
        extra["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16)
    tokenizer = AutoTokenizer.from_pretrained(name, local_files_only=True)
    model = AutoModelForImageTextToText.from_pretrained(
        name, local_files_only=True, device_map={"": 0}, dtype=torch.bfloat16,
        attn_implementation="sdpa", **extra)
    model.config.use_cache = True
    for p in model.parameters():
        p.requires_grad_(False)
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(
        r=LORA_R, lora_alpha=alpha, lora_dropout=0.0, bias="none",
        target_modules=BASES[base]["targets"], task_type="CAUSAL_LM"))
    model.train()
    return model, tokenizer


def evaluate(model, rows: list[dict]) -> float:
    """Token-weighted mean loss of her replies in `rows`."""
    import torch
    total, tokens = 0.0, 0
    with torch.no_grad():
        for r in rows:
            total += serving.reply_loss(model, r["context"], r["target"], chunk=PREFILL_CHUNK,
                                        checkpoint=False).item() * len(r["target"])
            tokens += len(r["target"])
    return total / max(1, tokens)


def accumulate(model, group: list[dict], suffix: int = PROMPT_SUFFIX) -> tuple[float, dict | None]:
    """The gradients of one step over `group`: its loss and None, or 0.0 and the
    reply that ran out of memory. A backward cut short leaves part of a gradient
    behind, so the caller clears them and runs the step again without that reply."""
    import torch
    tokens = sum(len(r["target"]) for r in group)
    total = 0.0
    for r in group:
        # Token-weighted over the step, as the trainer weighs a batch.
        try:
            loss = serving.reply_loss(model, r["context"], r["target"], chunk=PREFILL_CHUNK, suffix=suffix)
            (loss * len(r["target"]) / tokens).backward()
            value = loss.item()
            # The loss holds its graph, and the graph the prompt's cache: released
            # here, not when the next reply's loss replaces it, or two caches coexist.
            del loss
        except torch.cuda.OutOfMemoryError:
            return 0.0, r
        total += value * len(r["target"]) / tokens
    return total, None


def probe_rows(rows: list[dict], n: int) -> list[dict]:
    """What a run could die on: the `n` longest prompts, then the longest reply, which is held
    with its gradient where a prompt is not."""
    longest = sorted(rows, key=lambda r: len(r["context"]), reverse=True)[:n]
    replies = sorted(rows, key=lambda r: (len(r["target"]), len(r["context"])), reverse=True)[:1]
    return longest + [r for r in replies if r not in longest]


def probe(model, rows: list[dict], n: int, optimizer, suffix: int = PROMPT_SUFFIX) -> bool:
    """Seconds and peak memory of real training steps on `probe_rows`, and whether all of them
    fitted; nothing is saved. The optimizer steps too: its state is on the card for the rest of a run."""
    import torch
    fitted = True
    for r in probe_rows(rows, n):
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()
        t = time.time()
        value, failed = accumulate(model, [r], suffix)
        size = f"prompt {len(r['context']):6} + reply {len(r['target']):4} tokens"
        if failed is not None:
            optimizer.zero_grad(set_to_none=True)
            torch.cuda.empty_cache()
            print(f"{size}: OUT OF MEMORY (peak {torch.cuda.max_memory_allocated() / 2**30:5.2f} GB); "
                  "lower --max-context", flush=True)
            fitted = False
            continue
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        torch.cuda.synchronize()
        print(f"{size}: {time.time() - t:6.1f} s, peak {torch.cuda.max_memory_allocated() / 2**30:5.2f} GB, "
              f"loss {value:.3f}", flush=True)
    lengths = sorted(len(r["context"]) for r in rows)
    print(f"{len(rows)} replies, prompt median {lengths[len(lengths) // 2]} tokens, longest {lengths[-1]}")
    return fitted


def differs(state: dict, settings: dict) -> list[str]:
    """How a run to be resumed was set otherwise than now: a changed setting changes the replies it
    takes next or the rate they are learned at, without a word. One it did not record may have changed."""
    was = state.get("settings", {})
    return [f"{k} was {was.get(k, 'not recorded')}, is now {v}" for k, v in settings.items() if was.get(k) != v]


def folders(name: str = "") -> tuple[Path, Path]:
    """Where a run keeps its checkpoints and its finished adapter."""
    tail = f"_{name}" if name else ""
    return CHECKPOINT_DIR.with_name(CHECKPOINT_DIR.name + tail), OUTPUT_DIR.with_name(OUTPUT_DIR.name + tail)


def save_adapter(model, tokenizer, path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(path))
    tokenizer.save_pretrained(str(path))


def main() -> int:
    # No shortened options: run_finetune.sh reads these too, and knows them by their whole names.
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    ap.add_argument("--probe", type=int, nargs="?", const=3, metavar="N",
                    help="time a training pass on the N longest prompts (default 3) and stop")
    ap.add_argument("--base", choices=sorted(BASES), default="gemma3", help="the model to start from")
    ap.add_argument("--epochs", type=float, default=1.0, help="epochs to train (default 1)")
    ap.add_argument("--lr", type=float, help="learning rate (default: the base model's own)")
    ap.add_argument("--alpha", type=int, default=LORA_ALPHA, help=argparse.SUPPRESS)
    ap.add_argument("--save-every", type=int, default=50, help="optimizer steps between saved adapters")
    ap.add_argument("--eval-limit", type=int, default=40, help="eval replies scored at each save (fixed subset)")
    ap.add_argument("--max-context", type=int, default=MAX_CONTEXT)
    ap.add_argument("--prompt-suffix", type=int, default=PROMPT_SUFFIX,
                    help="last prompt tokens that learn with the reply: at 0 its first token is not learned")
    ap.add_argument("--resume", action="store_true", help="continue the run in its checkpoint folder")
    ap.add_argument("--stop-at", type=int, default=0, metavar="STEP",
                    help="save at this step and stop, with the warm-up and decay of the whole run: a short "
                         "trial that --resume can finish. No adapter is written to output/")
    ap.add_argument("--name", default="", help="a trial's own folders: checkpoints_serving_<name>/ and "
                                               "output/kaia_lora_serving_<name>/")
    args = ap.parse_args()
    if args.name and not re.fullmatch(r"[A-Za-z0-9-]+", args.name):
        ap.error("--name takes letters, digits and dashes")
    if args.stop_at < 0:
        ap.error("--stop-at is a step, counted from 1")
    base = BASES[args.base]
    args.lr = args.lr or base["lr"]
    checkpoints, output = folders("-".join(x for x in (args.base if args.base != "gemma3" else "", args.name) if x))

    for path in (TRAIN_FILE, EVAL_FILE):
        if not path.exists():
            print(f"ERROR: {path} not found. Build it: venv/bin/python3 finetune/01h_serving_prompts.py --apply")
            return 1

    import torch
    if not torch.cuda.is_available():
        print("ERROR: no CUDA device.")
        return 1
    free_gb = torch.cuda.mem_get_info(0)[0] / 2**30
    if free_gb < MIN_FREE_GB:
        print(f"ERROR: {free_gb:.1f} GB free on the GPU, {MIN_FREE_GB} needed. Stop the bot and unload "
              "Ollama's models (`ollama stop <model>`), then run this again.")
        return 1

    model, tokenizer = load_model(args.alpha, args.base)
    train, skipped_train = load_rows(TRAIN_FILE, tokenizer, args.max_context, args.base)
    evaluation, skipped_eval = load_rows(EVAL_FILE, tokenizer, args.max_context, args.base)
    print(f"train {len(train)} replies ({skipped_train} over {args.max_context} tokens skipped), "
          f"eval {len(evaluation)} ({skipped_eval} skipped)", flush=True)
    import bitsandbytes as bnb
    from transformers import get_cosine_schedule_with_warmup

    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = bnb.optim.AdamW8bit(params, lr=args.lr, weight_decay=WEIGHT_DECAY)
    if not train or not evaluation:
        print(f"ERROR: nothing to {'train on' if not train else 'score with'} under {args.max_context} tokens.")
        return 1
    if args.probe:
        return 0 if probe(model, train, args.probe, optimizer, args.prompt_suffix) else 1
    steps_per_epoch = math.ceil(len(train) / GRAD_ACCUM)
    total_steps = max(1, math.ceil(steps_per_epoch * args.epochs))
    scheduler = get_cosine_schedule_with_warmup(optimizer, math.ceil(WARMUP_RATIO * total_steps), total_steps)
    eval_rows = random.Random(SEED).sample(evaluation, min(args.eval_limit, len(evaluation)))

    state = {"step": 0, "eval": [], "train_loss": [], "out_of_memory": []}
    settings = {"model": base["model"], "train_sha256": sha(TRAIN_FILE), "eval_sha256": sha(EVAL_FILE),
                "prompt_suffix": args.prompt_suffix, "max_context": args.max_context, "learning_rate": args.lr,
                "epochs": args.epochs, "r": LORA_R, "alpha": args.alpha, "eval_limit": args.eval_limit,
                "seed": SEED, "grad_accum": GRAD_ACCUM, "warmup_ratio": WARMUP_RATIO, "epoch_ends": "with its own"}
    state_path = checkpoints / "state.json"
    if args.resume:
        if not state_path.exists():
            print(f"ERROR: nothing to resume in {checkpoints}.")
            return 1
        state = json.loads(state_path.read_text())
        changed = differs(state, settings)
        if changed or "settings" not in state:
            print(f"ERROR: the run in {checkpoints} was set otherwise: {'; '.join(changed) or 'it says not how'}.")
            return 1
        from peft import set_peft_model_state_dict
        from safetensors.torch import load_file
        last = checkpoints / f"step-{state['step']}"
        set_peft_model_state_dict(model, load_file(str(last / "adapter_model.safetensors")))
        optimizer.load_state_dict(torch.load(last / "optimizer.pt", weights_only=False))
        scheduler.load_state_dict(torch.load(last / "scheduler.pt", weights_only=False))
        print(f"resuming at step {state['step']} of {total_steps}", flush=True)
    elif checkpoints.exists() and any(checkpoints.iterdir()):
        print(f"ERROR: {checkpoints} holds an earlier run. Pass --resume, or delete it to start fresh.")
        return 1
    state["settings"] = settings

    # One fixed order per epoch, so a resumed run takes the same replies next. An epoch's
    # last step takes what is left of it: filled up from the next, it would teach some
    # replies twice before others came round again.
    steps, epoch = [], 0
    while len(steps) < total_steps:
        idx = list(range(len(train)))
        random.Random(SEED + epoch).shuffle(idx)
        steps += [idx[i:i + GRAD_ACCUM] for i in range(0, len(idx), GRAD_ACCUM)]
        epoch += 1
    del steps[total_steps:]

    def save(step: int) -> None:
        loss = evaluate(model, eval_rows)
        state["eval"].append([step, loss])
        where = checkpoints / f"step-{step}"
        save_adapter(model, tokenizer, where)
        torch.save(optimizer.state_dict(), where / "optimizer.pt")
        torch.save(scheduler.state_dict(), where / "scheduler.pt")
        state["step"] = step
        whole = state_path.with_suffix(".tmp")          # named last, and at once: what it names is there
        whole.write_text(json.dumps(state, indent=1))
        os.replace(whole, state_path)
        print(f"step {step}: eval loss {loss:.4f} ({len(eval_rows)} replies), adapter in {where}", flush=True)

    last_step = min(total_steps, args.stop_at or total_steps)
    checkpoints.mkdir(parents=True, exist_ok=True)
    started, done = time.time(), 0
    for step in range(state["step"] + 1, last_step + 1):
        skip = set(state.get("out_of_memory", []))
        group = [r for r in (train[i] for i in steps[step - 1]) if r["key"] not in skip]
        step_loss = 0.0
        while group:
            step_loss, failed = accumulate(model, group, args.prompt_suffix)
            if failed is None:
                break
            optimizer.zero_grad(set_to_none=True)
            torch.cuda.empty_cache()
            state["out_of_memory"].append(failed["key"])
            group = [r for r in group if r["key"] != failed["key"]]
            print(f"step {step}: out of memory on a {len(failed['context'])}-token prompt with a "
                  f"{len(failed['target'])}-token reply; left out, the step runs on the other {len(group)}", flush=True)
        if group:
            torch.nn.utils.clip_grad_norm_(params, MAX_GRAD_NORM)
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
            state["train_loss"].append([step, step_loss])
            scheduler.step()             # a step that taught nothing uses up none of the rate
        done += len(group)
        if step % 5 == 0 or step == last_step:
            rate = (time.time() - started) / max(1, done)
            left = (last_step - step) * GRAD_ACCUM * rate
            print(f"step {step}/{total_steps} loss {step_loss:.4f} lr {scheduler.get_last_lr()[0]:.2e} "
                  f"{rate:.1f} s/reply, ~{left / 3600:.1f} h left, peak {torch.cuda.max_memory_allocated() / 2**30:.2f} GB",
                  flush=True)
        if step % args.save_every == 0 or step == last_step:
            save(step)

    if last_step < total_steps:
        print(f"\nstopped at step {last_step} of {total_steps}, saved in {checkpoints}. The same command with "
              "--resume and without --stop-at finishes the run.")
        return 0
    if not state["train_loss"]:
        print(f"\nERROR: every one of the {total_steps} steps ran out of memory, so nothing was learned and no adapter "
              f"is written; {checkpoints} holds the run as it is. Lower --max-context.")
        return 1
    save_adapter(model, tokenizer, output)
    best = min(state["eval"], key=lambda e: e[1]) if state["eval"] else None
    record = {
        "model": base["model"], "trainer": "03b_train_serving.py (prompt without gradient, reply with)",
        "dataset": {"train_sha256": settings["train_sha256"], "eval_sha256": settings["eval_sha256"],
                    "train_replies": len(train), "presented": sum(map(len, steps)),
                    "steps_learned_from": len(state["train_loss"]), "eval_replies": len(evaluation),
                    "skipped_over_context": skipped_train + skipped_eval, "eval_scored": len(eval_rows)},
        "lora": {"r": LORA_R, "alpha": args.alpha, "dropout": 0.0, "target_modules": base["targets"]},
        "training": {"learning_rate": args.lr, "epochs": args.epochs, "grad_accum": GRAD_ACCUM,
                     "warmup_ratio": WARMUP_RATIO, "weight_decay": WEIGHT_DECAY, "max_grad_norm": MAX_GRAD_NORM,
                     "max_context": args.max_context, "prefill_chunk": PREFILL_CHUNK, "seed": SEED,
                     "prompt_suffix": args.prompt_suffix},
        "steps": total_steps, "eval_loss": state["eval"], "lowest_eval": best,
        "left_out_out_of_memory": state.get("out_of_memory", []),
        "train_loss": state["train_loss"],
    }
    (output / "run.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    print(f"\nadapter: {output} (run.json beside it); every save is in {checkpoints}.")
    print("Next: 04_merge_export.py --adapter <dir>, then replay it against stock before serving it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
