"""memory/beliefs.json, read and written in one place.

Two writers change it: the dream engine forms and revises beliefs, and every
chat turn that touches one bumps its access count. Each used to read the whole
file, change its copy and write the whole copy back, from different threads —
so a turn that read the file before a dream wrote it put its stale copy back
afterwards and the new belief was gone. Every change now goes through
`update()`, which re-reads under a lock, applies the change and writes
atomically.
"""
from __future__ import annotations

import json
import re
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable, List, Optional, TypeVar

from utils.infrastructure.logging.kaia_logger import log_info
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

BELIEFS_PATH = Path(telemetry_path("memory/beliefs.json"))
USER_LOGS = Path("knowledge_base/user_logs")

_lock = threading.RLock()
T = TypeVar("T")

MAX_BELIEFS = 100
#: A belief this new is not up for eviction. A dream's new belief starts at a
#: confidence below what almost every older one scores, so with the store full
#: the weakest was always the one just written: it evicted itself on the spot.
PROTECT_NEW_S = 7 * 86400
#: How many beliefs may be inside that week at once. Past it, a new belief
#: displaces the weakest of the other new ones, not a settled one: a dream forms
#: about nine a night, and with every new belief protected the only ones left to
#: evict were her oldest and most recalled. A settled belief makes room only when
#: a new one lasts its week, by being recalled or reached again.
PROBATION_SLOTS = 20


_ABOUT_SOMEBODY = re.compile(
    r"^\s*(?:the|this)\s+(?:individual|user|person)(?:\s*\([^)]*\))?\s+(?:is|was|has|had|\w+ed)\b", re.IGNORECASE)


@lru_cache(maxsize=4)
def _people(_stamp: int) -> tuple:
    names = []
    for folder in USER_LOGS.iterdir() if USER_LOGS.is_dir() else ():
        if folder.is_dir() and not folder.name.startswith((".", "social_", "forum_", "Kaia")):
            name = folder.name.rsplit("_", 1)[0].replace("_", " ").strip()
            if len(name) >= 4:
                names.append(name)
    return tuple(names)


def about_a_person(position: str) -> bool:
    """Whether a belief's position is a claim about somebody she knows ("The
    individual (Ekco) was attempting to exert control…"). What she thinks of a
    person belongs to her notes on them; held as an opinion it is recalled in
    front of everybody and can be posted as a musing."""
    text = position or ""
    if _ABOUT_SOMEBODY.match(text):
        return True
    try:
        names = _people(USER_LOGS.stat().st_mtime_ns)
    except OSError:
        return False
    return any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.IGNORECASE) for n in names)


def retention_score(belief: dict, now: float) -> float:
    """Confidence reinforced by use and decayed by age: +0.05 per recall (capped),
    -0.01 per day untouched (capped), so an unused belief takes about a month to
    fall a full band. Confidence alone would never let a fresh view outrank a
    fortnight-old one nothing has referenced since."""
    conf = float(belief.get("confidence", 0.5) or 0.5)
    accesses = int(belief.get("access_count", 0) or 0)
    age_days = max(0.0, (now - float(belief.get("last_updated", now) or now)) / 86400.0)
    return conf + min(0.25, 0.05 * accesses) - min(0.30, 0.01 * age_days)


def evict_weakest(beliefs: List[dict], keep_topic: str = "", now: Optional[float] = None) -> Optional[dict]:
    """Over the cap, drop the single weakest belief and return it. While fewer than
    PROBATION_SLOTS beliefs are inside their protection, that is the weakest
    settled one; past that, the weakest of the new. Never `keep_topic`, the one
    being written. A burst of new beliefs cannot wipe a block, and file order stays."""
    if len(beliefs) <= MAX_BELIEFS:
        return None
    now = time.time() if now is None else now
    keep = keep_topic.strip().lower()
    candidates = [i for i, b in enumerate(beliefs) if str(b.get("topic", "")).lower() != keep]
    if not candidates:
        return None
    settled = [i for i in candidates
               if now - float(beliefs[i].get("last_updated", 0) or 0) >= PROTECT_NEW_S]
    new = [i for i in candidates if i not in set(settled)]
    pool = new if (len(new) >= PROBATION_SLOTS or not settled) else settled
    weakest = min(pool, key=lambda i: retention_score(beliefs[i], now))
    evicted = beliefs.pop(weakest)
    log_info(f"🧠 Belief evicted (store at cap): '{str(evicted.get('topic', '?'))[:40]}' "
             f"conf={evicted.get('confidence')} accesses={evicted.get('access_count', 0)}")
    return evicted


def load() -> List[dict]:
    """The current beliefs; [] when the file is missing or unreadable."""
    with _lock:
        try:
            with open(BELIEFS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []


def update(change: Callable[[List[dict]], T]) -> T:
    """Apply `change` to a fresh read of the beliefs and save the result.

    `change` mutates the list in place and may return a value, which is
    passed back. Nothing is written if it raises — or if the file exists and
    can't be read: `load()` answers [] then, and saving the change on top of
    that would replace every belief with it.
    """
    from utils.core.atomic_write import write_atomic
    with _lock:
        beliefs = load()
        if not beliefs and BELIEFS_PATH.exists() and BELIEFS_PATH.stat().st_size > 2:
            raise ValueError(f"{BELIEFS_PATH} is unreadable; not overwriting it")
        result = change(beliefs)
        write_atomic(BELIEFS_PATH, json.dumps(beliefs, indent=2))
        return result


def bump_access(topics) -> None:
    """Count one use of each named belief."""
    wanted = {str(t).lower() for t in topics if t}
    if not wanted:
        return

    def _bump(beliefs):
        for b in beliefs:
            if str(b.get("topic", "")).lower() in wanted:
                b["access_count"] = b.get("access_count", 0) + 1

    update(_bump)
