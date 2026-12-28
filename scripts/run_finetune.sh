#!/usr/bin/env bash
# run_finetune.sh — Run the Kaia LoRA fine-tune pipeline.
# Stops immediately if any step fails.
#
# The dataset is built separately, because building it is a decision worth
# looking at before a GPU hour is spent:
#     python finetune/01_convert_logs.py            # what a rebuild would keep, and why
#     python finetune/01_convert_logs.py --apply
#     python finetune/01g_review.py                 # optional: review targets by hand
#
# --serving trains each reply under her real prompt, rebuilt first with
#     python finetune/01h_serving_prompts.py --apply
# (03b_train_serving.py); without it, under the one-paragraph prompt (03_train.py).
# Anything after -- goes to the trainer:
#     scripts/run_finetune.sh --serving -- --lr 1e-4
# A probe (--probe), a trial (--stop-at, --name) or --help ends with the trainer:
# there is no finished adapter to merge.

# -u catches an unset variable instead of expanding it to the empty string;
# -o pipefail makes a failure anywhere in a pipeline fail the step.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)" || exit 1
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)" || exit 1
cd "$PROJECT_ROOT" || { echo "Cannot enter project root: $PROJECT_ROOT" >&2; exit 1; }

SERVING=0
TRAIN_ARGS=()
while (( $# )); do
    case "$1" in
        --serving) SERVING=1 ;;
        --) shift; TRAIN_ARGS=("$@"); break ;;
        *) echo "unknown argument: $1 (--serving, then -- and the trainer's own options)" >&2; exit 2 ;;
    esac
    shift
done

TRAIN_ONLY=0
for arg in "${TRAIN_ARGS[@]}"; do
    case "$arg" in
        --probe|--probe=*|--stop-at|--stop-at=*|--name|--name=*|-h|--help) TRAIN_ONLY=1 ;;
    esac
done

VENV="$PROJECT_ROOT/venv/bin/python3"
if [[ -f "$VENV" ]]; then
    PYTHON="$VENV"
else
    PYTHON="python3"
fi

echo ""
echo "============================================="
echo "  Kaia LoRA Fine-Tune Pipeline"
echo "============================================="
echo ""

# ---------------------------------------------------------------------------
# Pre-flight: the dataset against today's rules. A gate, not a report: an
# adapter was once trained on a corpus carrying 753 duplicate exchanges and
# the runtime's own failure messages because this step printed and carried on.
# ---------------------------------------------------------------------------
echo ">>> Pre-flight: dataset check"
echo "---------------------------------------------"
if ! $PYTHON finetune/01f_check_dataset.py; then
    echo ""
    echo "Aborting: rebuild the dataset (python finetune/01_convert_logs.py --apply), then re-run."
    exit 1
fi
if (( SERVING )); then
    # Rebuilt from an older dataset, the serving rows train replies it no longer holds.
    for f in serving_train serving_eval; do
        if [[ ! finetune/dataset/$f.jsonl -nt finetune/dataset/train.jsonl ]]; then
            echo "Aborting: finetune/dataset/$f.jsonl is missing or older than train.jsonl;" \
                 "run python finetune/01h_serving_prompts.py --apply." >&2
            exit 1
        fi
    done
fi
echo ""

# ---------------------------------------------------------------------------
# Step 1: Hardware & dependency check
# ---------------------------------------------------------------------------
echo ">>> Step 1/4: Hardware & dependency validation"
echo "---------------------------------------------"
$PYTHON finetune/02_check_hardware.py
echo ""
echo ">>> Hardware check PASSED — proceeding to training"
echo ""

# ---------------------------------------------------------------------------
# Step 2: Training
# ---------------------------------------------------------------------------
echo ">>> Step 2/4: LoRA fine-tuning"
echo "---------------------------------------------"
STARTED="$(mktemp)"
trap 'rm -f "$STARTED"' EXIT
if (( SERVING )); then
    $PYTHON finetune/03b_train_serving.py "${TRAIN_ARGS[@]}"
    ADAPTER=finetune/output/kaia_lora_serving
else
    $PYTHON finetune/03_train.py "${TRAIN_ARGS[@]}"
    ADAPTER=finetune/output/kaia_lora_adapter
fi
echo ""
if (( TRAIN_ONLY )); then
    echo ">>> The trainer is done; nothing is merged or exported after a probe or a trial."
    exit 0
fi
if [[ ! $ADAPTER/adapter_config.json -nt $STARTED ]]; then
    echo "Aborting: this run wrote no adapter to $ADAPTER, and what is there is an earlier one's." >&2
    exit 1
fi
echo ">>> Training COMPLETE — proceeding to merge & export"
echo ""

# ---------------------------------------------------------------------------
# Step 3: Merge & GGUF export
# ---------------------------------------------------------------------------
echo ">>> Step 3/4: Merging adapter & exporting GGUF"
echo "---------------------------------------------"
$PYTHON finetune/04_merge_export.py --adapter "$ADAPTER"
echo ""
echo ">>> GGUF export COMPLETE"
echo ""
if [[ ! -f finetune/output/kaia_merged/kaia_merged.Q4_K_M.gguf ]]; then
    echo "Aborting: finetune/output/kaia_merged/kaia_merged.Q4_K_M.gguf was not written." >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Step 4: Load into Ollama + live validation
# ---------------------------------------------------------------------------
echo ">>> Step 4/4: Loading into Ollama and running validation"
echo "---------------------------------------------"
# A candidate tag, never `kaia-lora` itself: that name is the one her config can
# serve, and a create replaces it the moment it succeeds. Serve a candidate only
# after replay_turns.py has judged it against the stock model:
#   ollama cp kaia-lora:candidate kaia-lora
ollama create kaia-lora:candidate -f finetune/Modelfile
echo ""
$PYTHON -u finetune/05b_test_ollama.py kaia-lora:candidate
echo ""
echo ">>> Persona evaluation — does the fine-tune need the guardrails less?"
echo "---------------------------------------------"
# The measurement that matters: how often would the live filter stack have to
# remove real content? A fine-tune that has internalised the persona scores
# lower than the base model. 05b prints samples to read; this counts.
$PYTHON -u finetune/05c_evaluate_persona.py --models kaia-lora:candidate kaia-lora gemma3:12b
echo ""
echo "============================================="
echo "  Pipeline complete!"
echo "============================================="
