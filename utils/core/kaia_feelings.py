"""What happens to her moves how she feels.

Her mood was moved only by word sentiment, a short word list that reads most
messages as neutral: over a week its valence spread was 0.08. A mood needs
events. Each kind of experience in her day (`kaia_day`) is appraised against
what she wants, in the manner of the OCC model: making something meets her
creative need, a vote up pleases and a vote down stings a little, someone
coming back after a long absence warms her, a correction she had to post of
her own words costs a little. Each moves valence and arousal by a fixed
amount; the mood's own decay brings it back toward her baseline.

The amounts are the owner's: `mood.events` in the config overrides any of the
defaults below, kind by kind. Word sentiment still moves her too.

The same thing again soon after moves her less: each kind felt within the
mood's half-life halves the next one of that kind. A night of a dozen short
sets at the mixer otherwise pinned her valence at its ceiling for hours.
"""
from __future__ import annotations

import threading
from typing import Optional

from utils.infrastructure.logging.kaia_logger import log_debug
from utils.infrastructure.logging.swallowed import swallowed

#: kind -> (valence, arousal). Valence runs -1..1, arousal 0..1.
DEFAULTS = {
    "set": (0.10, 0.10),
    "art": (0.08, 0.05),
    "book": (0.03, -0.03),
    "curiosity": (0.04, 0.03),
    "radio": (0.04, 0.05),
    "lab": (0.04, 0.04),
    "vote_up": (0.08, 0.03),
    "vote_down": (-0.06, 0.03),
    "return": (0.10, 0.05),
    "correction": (-0.05, 0.05),
}

#: No single event moves either dimension further than this.
MAX_STEP = 0.3
#: An event of a kind felt within this long moves her half as much as the one
#: before it (the mood's half-life).
HABITUATION_S = 6 * 3600

#: kind -> when each of the recent ones was felt (this process only).
_felt_at: dict = {}
_felt_lock = threading.Lock()


def habituation(kind: str, now: Optional[float] = None) -> float:
    """The share of its amount the next `kind` moves her: 1, 0.5, 0.25… for
    each of that kind felt in the last HABITUATION_S. Counts this one."""
    import time
    now = time.time() if now is None else now
    with _felt_lock:
        recent = [t for t in _felt_at.get(kind, []) if 0 <= now - t < HABITUATION_S]
        _felt_at[kind] = recent + [now]
    return 0.5 ** len(recent)


def _table(config=None) -> dict:
    table = dict(DEFAULTS)
    try:
        if config is None:
            from utils.infrastructure.system.yaml_config import config as live
            config = live
        override = config.get("mood.events", {}) or {}
    except Exception:
        override = {}
    if isinstance(override, dict):
        for kind, value in override.items():
            try:
                if isinstance(value, dict):
                    table[str(kind)] = (float(value.get("valence", 0.0)), float(value.get("arousal", 0.0)))
                elif isinstance(value, (list, tuple)) and len(value) == 2:
                    table[str(kind)] = (float(value[0]), float(value[1]))
            except (TypeError, ValueError):
                continue
    return table


def appraise(kind: str, detail: Optional[dict] = None, config=None) -> tuple:
    """(valence, arousal) for one experience; (0, 0) for one that moves nothing."""
    key = kind
    if kind == "vote":
        key = "vote_up" if (detail or {}).get("up", True) else "vote_down"
    v, a = _table(config).get(key, (0.0, 0.0))
    clamp = lambda x: max(-MAX_STEP, min(MAX_STEP, x))
    return clamp(v), clamp(a)


def felt(kind: str, detail: Optional[dict] = None) -> None:
    """Move her mood for one experience. Never raises."""
    try:
        v, a = appraise(kind, detail)
        if not (v or a):
            return
        key = ("vote_up" if (detail or {}).get("up", True) else "vote_down") if kind == "vote" else kind
        share = habituation(key)
        v, a = v * share, a * share
        from utils.core.kaia_mood import emotional_arc
        emotional_arc.feel(v, a, reason=kind)
    except Exception as e:
        swallowed(e)
