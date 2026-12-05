#!/usr/bin/env python3
"""
04_merge_export.py — Merge LoRA adapter into base model and export to GGUF.

Loads the base model + the saved adapter from training, merges them, and
exports a q4_k_m GGUF and the vision projector, ready for Ollama.
"""

import os
import sys

# Disable HF Hub network activity/telemetry checking
# os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

from unsloth import FastLanguageModel

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

SCRIPT_DIR    = os.path.dirname(os.path.abspath(__file__))
ADAPTER_DIR   = os.path.join(SCRIPT_DIR, "output", "kaia_lora_adapter")
GGUF_OUTPUT_DIR = os.path.join(SCRIPT_DIR, "output", "kaia_merged")

# ---------------------------------------------------------------------------
# Model config — MUST match 03_train.py exactly
# ---------------------------------------------------------------------------

MAX_SEQ_LENGTH = 1024  # 03_train.py's value
DTYPE          = None
LOAD_IN_4BIT   = True


# save_pretrained_merged("merged_16bit") downloads the original 16-bit weights
# (unsloth/gemma-3-12b-it, ~24 GB) and merges the adapter into those, not into
# the 4-bit training base. Then the merged copy (~24 GB) and a temporary F16
# GGUF (~24 GB) are written before the Q4_K_M. Running out of disk at that
# point, after a night of training, wastes the night.
MIN_FREE_GB = 60


def main():
    import argparse
    import shutil
    global ADAPTER_DIR
    ap = argparse.ArgumentParser(description="Merge the LoRA adapter and export GGUF + vision projector.")
    ap.add_argument("--adapter", default=ADAPTER_DIR,
                    help="adapter to merge: the trained one by default, or a checkpoint directory")
    ADAPTER_DIR = os.path.abspath(ap.parse_args().adapter)
    free_gb = shutil.disk_usage(SCRIPT_DIR).free / 1024 ** 3
    if free_gb < MIN_FREE_GB:
        print(f"ERROR: {free_gb:.0f} GB free; the merge and export need about {MIN_FREE_GB} GB.")
        sys.exit(1)

    # Verify adapter exists
    if not os.path.isdir(ADAPTER_DIR):
        print(f"ERROR: Adapter directory not found: {ADAPTER_DIR}")
        print("Run 03_train.py first.")
        sys.exit(1)

    # -----------------------------------------------------------------
    # 1. Load base model + adapter
    # -----------------------------------------------------------------
    print(f"\n{'='*60}")
    print(f"Loading base model + LoRA adapter")
    print(f"Adapter:        {ADAPTER_DIR}")
    print(f"MAX_SEQ_LENGTH: {MAX_SEQ_LENGTH}")
    print(f"{'='*60}\n")

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=ADAPTER_DIR,
        max_seq_length=MAX_SEQ_LENGTH,
        dtype=DTYPE,
        load_in_4bit=LOAD_IN_4BIT,
        local_files_only=True, # Prevent telemetry/hangs by forcing local weights
    )

    # -----------------------------------------------------------------
    # 2. Merge model weights and save to 16-bit format
    # -----------------------------------------------------------------
    merged_16bit_dir = os.path.join(SCRIPT_DIR, "output", "kaia_merged_16bit")
    print(f"\nMerging and saving to 16-bit format...")
    print(f"Output directory: {merged_16bit_dir}\n")
    os.makedirs(merged_16bit_dir, exist_ok=True)
    
    model.save_pretrained_merged(
        merged_16bit_dir,
        tokenizer,
        save_method="merged_16bit",
    )

    # -----------------------------------------------------------------
    # 3. Convert to GGUF using local llama.cpp script
    # -----------------------------------------------------------------
    import subprocess
    os.makedirs(GGUF_OUTPUT_DIR, exist_ok=True)
    f16_gguf_path = os.path.join(GGUF_OUTPUT_DIR, "unsloth.F16.gguf")
    q4_gguf_path = os.path.join(GGUF_OUTPUT_DIR, "kaia_merged.Q4_K_M.gguf")
    
    print(f"\nConverting to GGUF F16 format...")
    convert_script = os.path.join(SCRIPT_DIR, "llama.cpp", "convert_hf_to_gguf.py")
    
    convert_cmd = [
        sys.executable, convert_script,
        merged_16bit_dir,
        "--outtype", "f16",
        "--outfile", f16_gguf_path
    ]
    print(f"Running: {' '.join(convert_cmd)}")
    subprocess.run(convert_cmd, check=True)
    
    # -----------------------------------------------------------------
    # 4. Quantize to Q4_K_M using compiled llama-quantize
    # -----------------------------------------------------------------
    print(f"\nQuantizing to Q4_K_M...")
    quantize_bin = os.path.join(SCRIPT_DIR, "llama.cpp", "build", "bin", "llama-quantize")
    if not os.path.exists(quantize_bin):
        # Fallback to tools directory
        quantize_bin = os.path.join(SCRIPT_DIR, "llama.cpp", "build", "tools", "quantize", "llama-quantize")
        
    quantize_cmd = [
        quantize_bin,
        f16_gguf_path,
        q4_gguf_path,
        "Q4_K_M"
    ]
    print(f"Running: {' '.join(quantize_cmd)}")
    subprocess.run(quantize_cmd, check=True)
    
    # The vision tower and projector are a separate GGUF. Without it the served
    # model takes no pictures: a text-only model swapped in for gemma3:12b
    # would answer every image post blind. The adapter does not change them.
    mmproj_path = os.path.join(GGUF_OUTPUT_DIR, "mmproj.gguf")
    mmproj_cmd = [sys.executable, convert_script, merged_16bit_dir,
                  "--mmproj", "--outtype", "f16", "--outfile", mmproj_path]
    print(f"\nRunning: {' '.join(mmproj_cmd)}")
    subprocess.run(mmproj_cmd, check=True)

    # Clean up large temp F16 GGUF file
    if os.path.exists(f16_gguf_path):
        print(f"\nCleaning up temporary F16 GGUF file: {f16_gguf_path}")
        os.remove(f16_gguf_path)

    print(f"\n{'='*60}\nGGUF export complete")
    for path in (q4_gguf_path, mmproj_path):
        print(f"  {path}  {os.path.getsize(path) / 1024 ** 3:.2f} GB")
    # Both are what finetune/Modelfile's FROM lines name.
    print("Next: ollama create kaia-lora:candidate -f finetune/Modelfile, and replay it against the stock model before serving it")


if __name__ == "__main__":
    main()
