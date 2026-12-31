"""
Standalone RAG Rebuild & Reindex Tool
=======================================

Rebuilds BM25 and vector RAG indices standalone or signals the live bot to perform an incremental refresh.
"""

import os
import sys
import shutil
import subprocess
import time
import argparse
import asyncio
import traceback
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from utils.infrastructure.logging.kaia_logger import log_info, log_success, log_error, log_action, log_warning
from utils.core.kaia_rag import KaiaRAG


# What --clear removes: one directory per index type, and the manifests.
_INDEX_TYPES = ("persona", "user_profiles", "knowledge", "logs", "dreams")
# Each type's directory plus the _tmp/_old siblings an interrupted persist leaves.
INDEX_ARTEFACTS = tuple(f"{t}{suffix}" for t in _INDEX_TYPES for suffix in ("", "_tmp", "_old")) + (
    "file_manifest.json", "indexed_files.json")


def _bot_running() -> bool:
    """True if a Kaiacord process is holding the GPU."""
    try:
        # A python process whose script is Kaiacord.py. A bare "Kaiacord.py"
        # pattern also matched any shell whose command line merely mentioned
        # the file, and its dot matched any character.
        out = subprocess.run(["pgrep", "-f", r"python[0-9.]*\s+(\S*/)?Kaiacord\.py(\s|$)"],
                             capture_output=True, text=True, timeout=5)
        return bool(out.stdout.strip())
    except Exception:
        return True          # unknown: assume it is, and leave VRAM alone


async def rebuild_rag(clear_storage: bool = False, file_path: str = None,
                      force_cpu_embed: bool = False, force: bool = False, prune_missing: bool = False):
    """Rebuild or refresh the RAG index. `prune_missing`: files that are gone were taken
    out on purpose, however many they are."""
    persist_dir = os.path.join(PROJECT_ROOT, "memory", "rag_storage")

    # memory/rag_storage has one live owner: the bot process. The shared
    # persistence flock only serializes individual commits; it cannot merge a
    # standalone KaiaRAG instance loaded from an older in-memory snapshot with
    # the bot's newer indices. Refuse every standalone mode while the bot is up,
    # not just --clear. --trigger is handled before rebuild_rag() in the CLI.
    bot_up = _bot_running()
    if bot_up and not force:
        msg = ("Kaia is running and owns memory/rag_storage. Refusing to open a "
               "second standalone RAG instance.\n"
               "  - to refresh the live bot's index: "
               "tools/maintenance/reindex_rag.py --trigger\n"
               "  - to reindex one file or rebuild offline: stop the bot first\n"
               "  - to override anyway (can overwrite newer bot state): --force")
        print(f"REFUSED: {msg}", file=sys.stderr)
        log_error(msg.replace("\n", " "))
        return False
    
    if clear_storage:
        # Only the index. The directory also holds runtime state that is not
        # rebuilt from the corpus — dream_history.json (which sources have
        # been dreamed) and kaia_continuity.md — and an rmtree of the whole
        # directory erased both.
        log_warning(f"CLEARING RAG indices in: {persist_dir}")
        from types import SimpleNamespace
        from utils.core.rag_persistence_lock import persistence_transaction_lock
        # Coordinate destructive cleanup with the live bot's snapshot swaps.
        with persistence_transaction_lock(SimpleNamespace(persist_dir=persist_dir)):
            for name in INDEX_ARTEFACTS:
                target = os.path.join(persist_dir, name)
                if os.path.isdir(target):
                    shutil.rmtree(target)
                elif os.path.exists(target):
                    os.remove(target)
            os.makedirs(persist_dir, exist_ok=True)
        log_success("Indices cleared; other files in the directory kept.")

    # Embeddings default to CPU so a running bot keeps the 12b chat model in
    # VRAM. Nothing is holding that VRAM during an offline rebuild, and the job
    # is tens of thousands of embeddings, so use the GPU when the bot is not
    # running. `--cpu-embed` forces the old behaviour.
    if bot_up:
        log_info("Bot is running — embedding on CPU so the chat model keeps its VRAM.")
    elif force_cpu_embed:
        log_info("--cpu-embed given — embedding on CPU despite the bot being stopped.")
    else:
        os.environ["KAIA_EMBED_GPU"] = "1"
        log_info("No bot process detected — embedding on GPU for this rebuild.")

    log_info("Initializing KaiaRAG engine...")
    try:
        rag = KaiaRAG()
        rag.allow_mass_prune = prune_missing
        # As the bot does first: NLTK's lazy corpus loader is not thread-safe,
        # and the parallel indexer raced it and skipped documents.
        await asyncio.to_thread(rag._preload_nltk)
        await asyncio.to_thread(rag._load_indexed_files)
        await asyncio.to_thread(rag._initialize_indices)
        
        if file_path:
            log_action(f"Re-indexing single target file: {file_path}")
            abs_file = os.path.abspath(file_path)
            if abs_file in rag.indexed_files:
                del rag.indexed_files[abs_file]
                rag.persist_needed = True
            if await rag.refresh_knowledge_base() is not True:
                raise RuntimeError(f"Target file re-index did not complete: {file_path}")
            log_success(f"Target file re-indexed: {file_path}")
        else:
            log_action("Starting full knowledge base refresh...")
            start_time = time.time()
            if await rag.refresh_knowledge_base() is not True:
                raise RuntimeError("Full RAG refresh did not complete; see the log for failed files or persistence.")
            duration = time.time() - start_time
            log_success(f"RAG rebuild complete in {duration:.2f} seconds.")
            
    except Exception as e:
        log_error(f"FATAL: RAG rebuild failed: {e}")
        traceback.print_exc()
        sys.exit(1)


def trigger_bot_reindex():
    """Touch trigger file to signal running bot to perform incremental reindex."""
    from utils.core.rag_utils import request_reindex
    request_reindex()
    log_success("Created .trigger_reindex file. Live bot will pick up changes on next loop.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Standalone RAG Rebuild & Reindex Tool")
    parser.add_argument("--clear", action="store_true", help="Clear storage directory before rebuilding")
    parser.add_argument("--trigger", action="store_true", help="Signal running bot to reindex via trigger file")
    parser.add_argument("file", nargs="?", default=None, help="Optional single file path to re-index")
    parser.add_argument("--force", action="store_true",
                        help="Proceed even though the bot is running (can corrupt the index)")
    parser.add_argument("--cpu-embed", action="store_true",
                        help="Keep embeddings on CPU even with the bot stopped "
                             "(the default while it is running, to protect its VRAM)")
    parser.add_argument("--prune-missing", action="store_true",
                        help="Take files that are gone out of the index even when they are most of it "
                             "(refused otherwise, as a missing disk looks the same)")
    args = parser.parse_args()

    if args.trigger:
        trigger_bot_reindex()
    else:
        ok = asyncio.run(rebuild_rag(clear_storage=args.clear, file_path=args.file,
                                     force_cpu_embed=args.cpu_embed, force=args.force,
                                     prune_missing=args.prune_missing))
        # `rebuild_rag` returns False when it declines. Exiting 0 on a refusal
        # made a no-op indistinguishable from a rebuild for any caller.
        sys.exit(0 if ok is not False else 1)
