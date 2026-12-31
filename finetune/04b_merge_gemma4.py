#!/usr/bin/env python3
"""04b_merge_gemma4.py — merge a Gemma 4 adapter into the 16-bit weights and export it for Ollama.

`04_merge_export.py` does this for Gemma 3 with Unsloth. Gemma 4 is one 24 GB file, more than this
machine can hold beside the merge, so it is read tensor by tensor and written in parts; only the
layers the adapter trained are changed. Then the current llama.cpp makes the Q4_K_M and the picture
and sound input, which the adapter does not touch.

    finetune/venv-gemma4/bin/python3 finetune/04b_merge_gemma4.py --adapter finetune/output/kaia_lora_serving_gemma4
    ollama create kaia-lora:candidate-gemma4 -f finetune/Modelfile.gemma4
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("USE_HUB_KERNELS", "NO")      # transformers would fetch compiled layers from the hub

HERE = Path(__file__).resolve().parent
BASE = "unsloth/gemma-4-12b-it"
LLAMA_CPP = HERE / "llama.cpp-gemma4"
MERGED = HERE / "output" / "kaia_merged_gemma4_16bit"
EXPORT = HERE / "output" / "kaia_merged_gemma4"
#: The merged weights (24 GB), the 16-bit GGUF (24 GB) and the finished one (8 GB).
MIN_FREE_GB = 65
PART_BYTES = 4 * 2**30
PEFT_PREFIX = "base_model.model."


def adapter_pairs(adapter_dir: Path) -> tuple[dict, float]:
    """({weight name in the base: (A, B)}, the scale they are added at)."""
    from safetensors.torch import load_file
    config = json.loads((adapter_dir / "adapter_config.json").read_text(encoding="utf-8"))
    if config.get("alpha_pattern") or config.get("rank_pattern") or config.get("use_rslora") or config.get("use_dora"):
        raise ValueError("this adapter's scale is not lora_alpha / r alone")
    halves: dict = {}
    for name, tensor in load_file(str(adapter_dir / "adapter_model.safetensors")).items():
        for half in ("lora_A", "lora_B"):
            tail = f".{half}.weight"
            if name.startswith(PEFT_PREFIX) and name.endswith(tail):
                halves.setdefault(name[len(PEFT_PREFIX):-len(tail)] + ".weight", {})[half] = tensor
                break
        else:
            raise ValueError(f"not a LoRA weight: {name}")
    broken = [k for k, v in halves.items() if len(v) != 2]
    if broken or not halves:
        raise ValueError(f"half an adapter: {broken[:3] or 'no weights'}")
    return {k: (v["lora_A"], v["lora_B"]) for k, v in halves.items()}, config["lora_alpha"] / config["r"]


def merge(base_dir: Path, adapter_dir: Path, out_dir: Path, strength: float = 1.0, part_bytes: int = PART_BYTES) -> int:
    """Write the base with the adapter added to `out_dir`; how many weights were changed. An adapter weight
    that finds no layer in the base is an error: it would be left out of the model without a word."""
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file

    pairs, scale = adapter_pairs(adapter_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    for f in base_dir.iterdir():
        if f.is_file() and not f.name.endswith(".safetensors") and not f.name.endswith(".index.json"):
            shutil.copy(f, out_dir / f.name)

    where, part, size, number, total, changed = {}, {}, 0, 0, 0, 0

    def write() -> None:
        nonlocal part, size, number
        if part:
            number += 1
            name = f"model-{number:05d}.safetensors"
            save_file(part, str(out_dir / name), metadata={"format": "pt"})
            where.update(dict.fromkeys(part, name))
            part, size = {}, 0

    for source in sorted(base_dir.glob("*.safetensors")):
        with safe_open(str(source), framework="pt") as weights:
            for name in weights.keys():
                tensor = weights.get_tensor(name)
                if name in pairs:
                    a, b = pairs.pop(name)
                    tensor = (tensor.float() + strength * scale * (b.float() @ a.float())).to(tensor.dtype)
                    changed += 1
                part[name] = tensor.contiguous()
                size += tensor.numel() * tensor.element_size()
                total += tensor.numel() * tensor.element_size()
                if size >= part_bytes:
                    write()
    write()
    if pairs:
        raise ValueError(f"{len(pairs)} adapter weights are for no layer of the base: {sorted(pairs)[:3]}")
    (out_dir / "model.safetensors.index.json").write_text(
        json.dumps({"metadata": {"total_size": total}, "weight_map": where}, indent=1), encoding="utf-8")
    return changed


def export(merged: Path, out: Path, tools: Path) -> list[Path]:
    """The Q4_K_M and the picture and sound input, from the merged weights.

    The second is written as BF16, never F16: on the card this model's picture layer runs past the largest
    number F16 holds, and the model is then shown noise. It answers all the same, and wrongly."""
    # Made beside the last pair, which stays until both of these are whole and checked:
    # the two belong together, and half of each is no model.
    new = out / "new"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    wide, finished, inputs = new / "bf16.gguf", new / "kaia_merged.Q4_K_M.gguf", new / "mmproj.gguf"
    convert = [sys.executable, str(tools / "convert_hf_to_gguf.py"), str(merged)]
    try:
        subprocess.run([*convert, "--outtype", "bf16", "--outfile", str(wide)], check=True)
        subprocess.run([str(tools / "build" / "bin" / "llama-quantize"), str(wide), str(finished), "Q4_K_M"], check=True)
        wide.unlink()
        subprocess.run([*convert, "--mmproj", "--outtype", "bf16", "--outfile", str(inputs)], check=True)
        if narrow := f16_tensors(inputs, tools):
            raise ValueError(f"{inputs.name} holds F16 weights, and pictures would reach her as noise: {narrow[:3]}")
        return [path.replace(out / path.name) for path in (finished, inputs)]
    finally:
        shutil.rmtree(new, ignore_errors=True)


def f16_tensors(path: Path, tools: Path) -> list[str]:
    """The weights of a GGUF that are stored as F16."""
    sys.path.insert(0, str(tools / "gguf-py"))
    from gguf import GGUFReader
    return [t.name for t in GGUFReader(str(path)).tensors if t.tensor_type.name == "F16"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    ap.add_argument("--adapter", required=True, type=Path, help="the adapter's folder, or a checkpoint's")
    ap.add_argument("--strength", type=float, default=1.0, help="merge at this fraction of the trained effect")
    ap.add_argument("--keep-merged", action="store_true", help="keep the 24 GB of merged 16-bit weights")
    args = ap.parse_args()
    if not 0 <= args.strength <= 1:
        ap.error("--strength is between 0 (the base as it is) and 1")
    free = shutil.disk_usage(HERE).free / 2**30
    if free < MIN_FREE_GB:
        print(f"ERROR: {free:.0f} GB free; the merge and export need about {MIN_FREE_GB} GB.")
        return 1
    from huggingface_hub import snapshot_download
    base = Path(snapshot_download(BASE, local_files_only=True))
    changed = merge(base, args.adapter, MERGED, args.strength)
    print(f"merged {changed} layers at strength {args.strength} into {MERGED}", flush=True)
    for path in export(MERGED, EXPORT, LLAMA_CPP):
        print(f"  {path}  {path.stat().st_size / 2**30:.2f} GB")
    if not args.keep_merged:
        shutil.rmtree(MERGED)
    print("Next: ollama create kaia-lora:candidate-gemma4 -f finetune/Modelfile.gemma4, then replay it "
          "against what she is served before serving it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
