# Scripts

Shell entry points for operating Kaiacord. The Python tools they call are listed in
[`tools/README.md`](../tools/README.md).

| Script | What it is | Run |
|:--|:--|:--|
| [`kaia-tools.sh`](kaia-tools.sh) | The operations menu: bot, Ollama, index, corpus and documents | `bash scripts/kaia-tools.sh` |
| [`run_finetune.sh`](run_finetune.sh) | The fine-tune pipeline: checks, training, merge, a candidate model in Ollama | `bash scripts/run_finetune.sh [--serving] [-- <trainer options>]` |
| [`run_jspace_probe.sh`](run_jspace_probe.sh) | A behavioural probe battery and log replays against the model | `bash scripts/run_jspace_probe.sh full` |

## `kaia-tools.sh`

A `whiptail` menu for day-to-day operation:

- **Admin dashboard (`d`):** starts KAIA // OPS (`tools/maintenance/kaia_admin.py --detach`), the
  read-only browser dashboard on `127.0.0.1:47433`, in its own process and window; choosing it
  again reopens the window. Standalone: `venv/bin/python3 tools/maintenance/kaia_admin.py`
  (`--no-window` to serve only).
- **The bot:** status, start, stop and restart, log tailing, clearing channel memory
  (`memory/bot_state.json`), startup troubleshooting. Stop waits up to 90 s for the bot to save
  and exit; restart will not start a second bot while the first is still running. The bot is found
  by its command line (a Python process running `Kaiacord.py`), so the terminal it runs in is never
  matched. A bot started here runs outside the user service; when she runs as the service, use
  `systemctl --user` instead ([Maintenance](../docs/05-maintenance/procedures.md)).
- **Ollama:** unload the model, start, stop or restart the service, read its journal.
- **The index:** an incremental reindex (`.trigger_reindex`), one file, or a full rebuild
  (`reindex_rag.py --clear`). A rebuild checks whether Kaia is running first and asks a second time
  if she is: wiping `memory/rag_storage` while the bot holds it open corrupts both the store on
  disk and her copy in memory.
- **The corpus:** OCR artefact cleaning, log sanitising, user profile generation.
- **Documents:** process what `!download` staged, convert EPUB, PDF, TXT or HTML to
  knowledge-base Markdown (`ebook_to_kb_md.py`), repair chapter structure in converted books,
  and enrich frontmatter. The main menu shows how many documents are waiting.

It needs `whiptail`; the script detects the package manager and prints the right command if it is
missing.

```bash
sudo pacman -S libnewt      # Arch
sudo apt install whiptail   # Debian / Ubuntu
sudo dnf install newt       # Fedora
```

## `run_finetune.sh`

Build the dataset first, because it is a decision worth reading before a GPU hour is spent:
`venv/bin/python3 finetune/01_convert_logs.py` shows what a rebuild would keep, `--apply` writes it,
and `01g_review.py` reviews targets by hand. For `--serving`, also rebuild each reply's real prompt
with `finetune/01h_serving_prompts.py --apply`. Stop the bot before running it: training wants the
card to itself.

1. **Checks.** Refuses to start unless `01f_check_dataset.py` passes and `02_check_hardware.py`
   finds at least 9.5 GB of VRAM free. With `--serving`, it also refuses serving rows built from an
   older dataset.
2. **Training.** `03b_train_serving.py` with `--serving` (each reply under the prompt her pipeline
   builds), otherwise `03_train.py` (a one-paragraph prompt). Options after `--` go to the trainer
   (`run_finetune.sh --serving -- --lr 1e-4`). Either takes `--resume` when run by hand.
3. **Merge and export.** `04_merge_export.py --adapter <adapter>` merges it and writes a Q4_K_M
   GGUF.
4. **A candidate in Ollama.** `ollama create kaia-lora:candidate` from `finetune/Modelfile`, then
   samples (`05b_test_ollama.py`) and guard-intervention counts against the served and stock models
   (`05c_evaluate_persona.py`). It never touches `kaia-lora`: a candidate is served
   (`ollama cp kaia-lora:candidate kaia-lora`) only after `replay_turns.py` has judged it against
   the stock model.

This script is for Gemma 3. The model she is served with now is a fine-tune of Gemma 4, which has libraries
and a merge of its own and is run step by step: *Running it* in the page below has the commands.

[Fine-tuning](../docs/03-architecture/fine-tuning.md) explains the pipeline, the numbers and what
has been tried.

## `run_jspace_probe.sh`

Runs `tools/diagnostics/jspace_probe.py`: a fixed battery of prompts and real turns from her logs,
through the model with her persona, without it, and through the fine-tuned model, to show how far
each shapes the reply. Run it with the bot stopped; it talks to Ollama directly.

```bash
bash scripts/run_jspace_probe.sh full                           # the battery and log replays (default)
bash scripts/run_jspace_probe.sh static-only --model gemma3:12b # the battery only
bash scripts/run_jspace_probe.sh replay-only --limit 20         # log replays only (default 12)
```
