from utils.infrastructure.logging.kaia_logger import log_error, log_info
#!/usr/bin/env python3
"""
Utility script to aggressively clear GPU memory when Kaiacord has OOM issues.
Run this script to reset PyTorch's CUDA allocator without restarting the bot.
"""

import gc


def _torch_if_loaded():
    """torch, only if something in this process already imported it.

    A process that never imported torch holds no CUDA context through it, so
    there is nothing to clear — and importing it just to find that out cost
    the bot about 450 MB of RAM for the life of the process."""
    import sys
    return sys.modules.get("torch")


def clear_gpu_memory(silent: bool = False):
    """Aggressively clear all GPU memory"""
    if _torch_if_loaded() is None:
        return
    try:
        import torch
    except ImportError:
        if not silent:
            log_info("PyTorch not installed")
        return
    
    if not torch.cuda.is_available():
        if not silent:
            log_info("CUDA not available")
        return

    # Nothing of ours is on the GPU unless this process initialised CUDA, and
    # the bot never does — inference is Ollama's. empty_cache() and
    # synchronize() would *create* a context here, which is how "clearing GPU
    # memory" put 104 MiB of the bot on a card with 200 MiB to spare.
    if not torch.cuda.is_initialized():
        return
    
    if not silent:
        log_info("Clearing GPU memory...")
    
    # Empty cache multiple times (2 passes is usually sufficient)
    for _ in range(2):
        gc.collect()
        torch.cuda.empty_cache()
    
    # Synchronize CUDA operations
    torch.cuda.synchronize()
    
    # Reset memory stats
    torch.cuda.reset_peak_memory_stats()
    torch.cuda.reset_accumulated_memory_stats()
    
    # Final cache clear
    torch.cuda.empty_cache()
    
    if not silent:
        log_info("GPU memory cleared")


def force_clear_gpu() -> bool:
    """
    Emergency GPU cleanup - more aggressive than clear_gpu_memory.
    
    Attempts to release ALL GPU memory including reserved pools.
    Use during shutdown or after critical failures.
    
    Returns:
        True if cleanup was successful, False otherwise
    """
    if _torch_if_loaded() is None:
        return True  # torch never loaded here = nothing to clear = success
    try:
        import torch
    except ImportError:
        return True  # No torch = nothing to clear = success
    
    if not torch.cuda.is_available() or not torch.cuda.is_initialized():
        return True  # no CUDA context in this process: nothing to release

    try:
        # Step 1: Standard cleanup (Reduced loops for efficiency)
        for _ in range(2):
            gc.collect()
            torch.cuda.empty_cache()
        
        torch.cuda.synchronize()
        
        # Step 2: Reset allocator stats
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.reset_accumulated_memory_stats()
        
        # Step 3: IPC cleanup for multi-process scenarios
        try:
            torch.cuda.ipc_collect()
        except Exception:
            pass
        
        # Step 4: Final cleanup
        gc.collect()
        torch.cuda.empty_cache()
        
        torch.cuda.synchronize()
        
        # Check result
        allocated = torch.cuda.memory_allocated() / 1024**3
        
        return allocated < 0.5  # Success if less than 0.5 GiB still allocated
        
    except Exception as e:
        log_info(f"GPU force clear error: {e}")
        return False


def stop_and_reap(proc, grace: float, kill_wait: float = 5.0) -> bool:
    """Ask a process to end, kill it if it does not, and say whether it is gone.

    Sending SIGKILL is not the process ending: the caller goes on to use what
    the process held (the GPU, the bot's token), so it is told the truth.
    """
    import psutil
    try:
        proc.terminate()
        try:
            proc.wait(timeout=grace)
            return True
        except psutil.TimeoutExpired:
            pass
        proc.kill()
        proc.wait(timeout=kill_wait)
        return True
    except psutil.NoSuchProcess:
        return True
    except psutil.TimeoutExpired:
        return False


def _is_ollama_runner(cmdline) -> bool:
    """An Ollama model runner: `ollama runner …` in older releases, and
    `/usr/lib/ollama/llama-server --model …/blobs/sha256-…` since. The daemon
    itself (`ollama serve`) is not one. Read from the program that runs, never
    from the words after it: what matches is stopped, and an editor, a log
    search or a test run can hold "ollama" and "runner" in its arguments."""
    if not cmdline:
        return False
    folder, _, program = str(cmdline[0]).rpartition("/")
    if program == "ollama":
        return len(cmdline) > 1 and cmdline[1] == "runner"
    return program == "llama-server" and "ollama" in folder.split("/")


def _runners_to_stop(processes, preserved_digests, current_pid):
    """The Ollama runners to stop: every one but this process and those serving
    a preserved model (its blob digest is in the runner's command line;
    killing that runner is the reload preserving the model was meant to avoid)."""
    import psutil
    for proc in processes:
        try:
            cmdline = proc.info.get('cmdline') or []
            if not _is_ollama_runner(cmdline) or proc.info['pid'] == current_pid:
                continue
            cmd_str = ' '.join(cmdline).lower()
            if any(digest and digest.lower() in cmd_str for digest in preserved_digests):
                continue
            yield proc
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue


def kill_orphaned_runners(preserve_model: str = None, preserve_ctx: int = None, force_all: bool = False):
    """Aggressively unload VRAM via sync HTTP, then kill any lingering ollama runners."""
    import psutil
    import os
    import json
    import urllib.request
    import urllib.error

    # 1. Graceful Synchronous Unload (Bypasses active async event loops)
    log_info(f"🔄 Ensuring all models are flushed from VRAM via HTTP (force_all={force_all})...")
    preserved_digests = set()
    try:
        # Check what's ACTUALLY running instead of all installed tags
        req = urllib.request.Request("http://127.0.0.1:11434/api/ps", method="GET")
        with urllib.request.urlopen(req, timeout=3.0) as response:
             data = json.loads(response.read().decode())
             running_models = data.get("models", [])
             
        for model_info in running_models:
             name = model_info.get("name", "")
             ctx_len = model_info.get("context_length", 0)
             
             # Optimization: If the model we want is already running with correct context, skip unloading it
             if not force_all and preserve_model and (preserve_model in name or name in preserve_model):
                 if preserve_ctx is None or ctx_len == preserve_ctx:
                     # CRITICAL: Verify it's actually in VRAM, not sitting in CPU
                     if model_info.get("size_vram", 0) > 0:
                         log_info(f"  ✅ Preserving {name} (already resident in VRAM with {ctx_len} ctx)")
                         if model_info.get("digest"):
                             preserved_digests.add(str(model_info["digest"]).removeprefix("sha256:"))
                         continue
                     else:
                         log_info(f"  ⚠️  Model {name} found but resident in CPU. Triggering unload...")
             
             log_info(f"  🔄 Unloading {name}...")
             payload = json.dumps({"model": name, "keep_alive": 0}).encode("utf-8")
             preq = urllib.request.Request(
                 "http://127.0.0.1:11434/api/generate",
                 data=payload,
                 headers={"Content-Type": "application/json"},
                 method="POST"
             )
             try:
                 with urllib.request.urlopen(preq, timeout=2.0) as p_resp:
                     pass # Unloaded cleanly
             except Exception:
                 pass
        log_info("  ✅ Sent kill signals to Ollama daemon.")
    except Exception as e:
        log_info(f"  ⚠️ Could not ping Ollama daemon for flush: {e}")

    # 2. Hard Kill lingering rogue runners
    still_running = []
    for proc in _runners_to_stop(psutil.process_iter(['pid', 'cmdline']),
                                 preserved_digests, os.getpid()):
        try:
            if not stop_and_reap(proc, grace=2.0):
                still_running.append(proc.info['pid'])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    if still_running:
        log_error(f"Ollama cleanup incomplete: runner(s) {still_running} survived SIGKILL and still hold VRAM.")
    else:
        log_info("✨ Ollama cleanup finalized.")
    return still_running


if __name__ == "__main__":
    kill_orphaned_runners()
    clear_gpu_memory()

