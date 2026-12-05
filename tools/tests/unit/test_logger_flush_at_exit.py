"""A process that logs and exits keeps its last lines.

The unified logger writes from a daemon thread in batches. A maintenance tool
that logged its result and returned lost it: the interpreter stopped the thread
before the batch was written, so `reindex_rag.py` exited 0 with no "complete"
line, and a FATAL line logged just before `sys.exit(1)` could go the same way.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

SCRIPT = """
import sys
from utils.infrastructure.logging.kaia_logger import log_error, log_success
log_success("first line before exit")
log_error("last line before exit")
if sys.argv[1] == "exit1":
    sys.exit(1)
"""


def _run(tmp_path, mode):
    log = tmp_path / f"{mode}.log"
    env = {**os.environ, "KAIACORD_LOG_FILE": str(log), "PYTHONPATH": str(ROOT)}
    done = subprocess.run([sys.executable, "-c", SCRIPT, mode], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)
    return done, (log.read_text(encoding="utf-8") if log.exists() else "")


def test_lines_logged_just_before_a_normal_exit_are_written(tmp_path):
    done, text = _run(tmp_path, "return")
    assert done.returncode == 0, done.stderr
    assert "first line before exit" in text
    assert "last line before exit" in text


def test_lines_logged_just_before_sys_exit_are_written(tmp_path):
    done, text = _run(tmp_path, "exit1")
    assert done.returncode == 1
    assert "last line before exit" in text
    assert "last line before exit" in done.stdout + done.stderr
