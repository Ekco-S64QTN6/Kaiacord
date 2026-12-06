"""The radio history: what Kaia recorded, what she heard, how right she was.

Lives in memory/radio/ — deliberately outside knowledge_base/, so the RAG
index never sees it. HF noise, half-heard call signs and base32 strings are
exactly what would pollute retrieval.

    memory/radio/log.json     newest first, capped at MAX_ENTRIES
    memory/radio/clips/       Opus clips, capped at MAX_CLIPS (oldest dropped)
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Optional

from utils.core.atomic_write import write_atomic
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

MAX_ENTRIES = 500
MAX_CLIPS = 300
_lock = threading.Lock()


def log_path() -> Path:
    return Path(telemetry_path("memory/radio/log.json"))


def clips_dir() -> Path:
    p = log_path().parent / ("clips.test" if ".test." in log_path().name else "clips")
    p.mkdir(parents=True, exist_ok=True)
    return p


def entries(strict: bool = False) -> list[dict]:
    """The log, newest first; [] when there is none. A writer (`strict`) that
    finds it unreadable sets it aside first: adding one recording to that []
    replaced the log and orphaned every clip it named."""
    try:
        data = json.loads(log_path().read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        raise ValueError(f"expected a list, found {type(data).__name__}")
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        if strict:
            from utils.core.atomic_write import set_aside
            set_aside(log_path())
        return []


def add(entry: dict) -> None:
    with _lock:
        current = entries(strict=True)
        others = [e for e in current if e.get("id") != entry.get("id")]
        new = len(others) == len(current)
        write_atomic(log_path(), json.dumps(([entry] + others)[:MAX_ENTRIES], indent=1))
    prune_clips()
    if new:
        _remember(entry)


def heard_line(entry: dict) -> str:
    """A kept recording as something she did: "recorded E11 on 14410 kHz, through
    a receiver in Heppen, Limburg, Belgium"."""
    khz = entry.get("khz")
    on = f" on {float(khz):g} kHz" if isinstance(khz, (int, float)) else ""
    where = f", through a receiver in {entry['receiver_location']}" if entry.get("receiver_location") else ""
    if entry.get("kind") == "uvb76":
        return f"heard UVB-76 break from its buzz{on}{where}"
    if entry.get("kind") == "hfgcs":
        return f"recorded an HFGCS transmission{on}{where}"
    return f"recorded {entry.get('station') or 'a station'}{on}{where}"


def _remember(entry: dict) -> None:
    """Into her day, in the bot; a standalone copy has no such record."""
    try:
        from utils.core import kaia_day
    except ImportError:
        return
    try:
        kaia_day.record("radio", heard_line(entry), detail={"id": entry.get("id"), "kind": entry.get("kind")})
    except Exception:
        pass


def update(entry_id: str, **fields) -> Optional[dict]:
    with _lock:
        items = entries(strict=True)
        for e in items:
            if e.get("id") == entry_id:
                e.update(fields)
                write_atomic(log_path(), json.dumps(items, indent=1))
                return e
    return None


def prune_clips() -> None:
    clips = sorted(clips_dir().glob("*.ogg"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in clips[MAX_CLIPS:]:
        old.unlink(missing_ok=True)
        old.with_suffix(".png").unlink(missing_ok=True)          # its spectrogram
