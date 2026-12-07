#!/usr/bin/env python3
"""Her voice, measured: run the fact probes and keep the scores.

Runs `replay_turns.py --probes` on the prompt as shipped (no sampled turns;
the probes only), in the replay tool's sandbox, then appends one row of scores
to `memory/voice_checks.jsonl` (`utils/core/voice_checks.py`): per probe,
whether each seed passed and how long the reply was, with the model, its digest
and a hash of her persona. No reply text and nobody's words are kept; the
replies stay in the sandbox, as the replay tool's always do.

The bot runs this once a week in her quiet hours (`voice_check.*` in the config).
Generation goes to the Ollama daemon the bot uses, so a turn queued behind it
waits; by hand, run it when nobody is talking to her.

    venv/bin/python3 tools/maintenance/voice_check.py               # run and record
    venv/bin/python3 tools/maintenance/voice_check.py --show        # the recorded runs

Exits non-zero when the replay fails or scores nothing, and records nothing then.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from utils.core import voice_checks  # noqa: E402

REPLAY = ROOT / "tools" / "maintenance" / "replay_turns.py"
#: A probe run is about thirty replies a seed; this is far past it.
TIMEOUT_S = 2 * 3600


def _replay():
    spec = importlib.util.spec_from_file_location("replay_turns_for_voice_check", REPLAY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_probes(seeds: str, sandbox: Path, timeout: float = TIMEOUT_S) -> Optional[Path]:
    """The replay's results file, or None when it failed."""
    out = sandbox / "logs" / f"voice_check_{datetime.datetime.now():%Y%m%d_%H%M%S}.json"
    cmd = [sys.executable, str(REPLAY), "--probes", "--per-kind", "0", "--arms", "shipped",
           "--seeds", seeds, "--sandbox", str(sandbox), "--out", str(out)]
    try:
        done = subprocess.run(cmd, cwd=str(ROOT), timeout=timeout, capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        print(f"voice check: the replay ran past {timeout:.0f} s and was stopped", file=sys.stderr)
        return None
    if done.returncode != 0 or not out.exists():
        tail = (done.stderr or done.stdout or "").strip().splitlines()[-3:]
        print(f"voice check: the replay exited {done.returncode}: {' | '.join(tail)}", file=sys.stderr)
        return None
    return out


def show() -> None:
    runs = voice_checks.rows()
    if not runs:
        print("no voice checks recorded yet")
        return
    for r in runs:
        when = datetime.datetime.fromtimestamp(float(r.get("ts") or 0)).strftime("%Y-%m-%d %H:%M")
        failed = sorted(pid for pid, p in (r.get("probes") or {}).items() if False in p.get("ok", []))
        print(f"{when}  {r.get('model', '?'):14} {r.get('digest', '')[:12]:12} persona {r.get('persona', '')[:8]:8}"
              f"  {r.get('passed', 0)}/{r.get('scored', 0)}  failed: {', '.join(failed) or 'none'}")


def main(argv: Optional[List[str]] = None, runner=run_probes) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seeds", default="7,8", help="comma-separated sampling seeds (default 7,8)")
    ap.add_argument("--show", action="store_true", help="print the recorded runs and exit")
    args = ap.parse_args(argv)
    if args.show:
        show()
        return 0
    sandbox = Path(_replay().DEFAULT_SANDBOX)
    out = runner(args.seeds, sandbox)
    if out is None:
        return 1
    results = json.loads(out.read_text(encoding="utf-8"))
    run_file = out.with_name(out.stem + ".run.json")
    run = json.loads(run_file.read_text(encoding="utf-8")) if run_file.exists() else {}
    row = voice_checks.row_from(results, run, voice_checks.persona_hash())
    if not row["scored"]:
        print("voice check: no probe was scored; nothing recorded", file=sys.stderr)
        return 1
    voice_checks.record(row)
    failed = sorted(pid for pid, p in row["probes"].items() if False in p["ok"])
    print(f"voice check: {row['passed']}/{row['scored']} probe replies passed on {row['model']}"
          + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
