"""Her voice, measured weekly: the fact probes' scores, kept over time.

`tools/maintenance/replay_turns.py --probes` puts fixed questions about her
own world (Pixel, Lucky, her tank, the model she runs on, a quote she can't
place, a DM she keeps private …) into real conversations and checks each reply
against what is true. Run once, it judges one prompt; nothing kept the
answers, so whether a retrain or a persona change made her better was judged
by reading a handful of replies. `tools/maintenance/voice_check.py` runs the
probes once a week in her quiet hours (`voice_check.*`) and this module keeps
one row per run:

    memory/voice_checks.jsonl
        {"ts", "model", "digest", "persona", "seeds",
         "probes": {id: {"ok": [per seed], "words": [per seed], "sources": bool|None}},
         "passed", "scored"}

Only scores and word counts: no reply text and nobody's words (the replies
stay in the replay sandbox, outside the repository). `persona` is a hash of
`kaia_persona.md`, so a persona change shows on the chart beside a model
change (`digest`). KAIA // OPS charts it on the VOICE tab.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

LEDGER = "memory/voice_checks.jsonl"
#: Five years of weekly runs.
MAX_ROWS = 260
PERSONA = Path(__file__).resolve().parents[2] / "knowledge_base" / "kaia_persona.md"


def path() -> str:
    return telemetry_path(LEDGER)


def persona_hash(file: Optional[Path] = None) -> str:
    try:
        return hashlib.sha256(Path(file or PERSONA).read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


def row_from(results: list, run: dict, persona: str = "") -> dict:
    """One ledger row from a replay's results and its run record. Probe rows
    only; a sampled turn (which holds a person's words) is never read."""
    probes = {}
    for entry in results:
        pid = entry.get("probe")
        if not pid:
            continue
        gens = [g for arm in (entry.get("arms") or {}).values() for g in arm]
        probes[pid] = {"ok": [g.get("ok") for g in gens],
                       "words": [len(str(g.get("reply") or "").split()) for g in gens],
                       "sources": entry.get("source_ok")}
    scored = [ok for p in probes.values() for ok in p["ok"] if ok is not None]
    return {"ts": time.time(), "model": run.get("model") or "", "digest": run.get("model_digest") or "",
            "persona": persona, "seeds": list(run.get("seeds") or []), "probes": probes,
            "passed": sum(1 for ok in scored if ok), "scored": len(scored)}


def record(row: dict) -> None:
    from utils.core.growth_log import append_growth_event
    append_growth_event(row, path(), max_entries=MAX_ROWS)


def rows(file: Optional[str] = None) -> list:
    out = []
    try:
        with open(file or path(), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return out


def last_run(file: Optional[str] = None) -> float:
    return max((float(r.get("ts") or 0) for r in rows(file)), default=0.0)


def due(now: float, hour: int, every_days: float, file: Optional[str] = None) -> bool:
    """In her quiet hour, and the last run is a week old (less an hour, so the
    hour it ran last week counts). Read from the ledger, so a restart neither
    skips a week nor runs one twice."""
    if datetime.fromtimestamp(now).hour != int(hour):
        return False
    return now - last_run(file) >= float(every_days) * 86400 - 3600
