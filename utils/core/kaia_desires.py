"""
Conversational Desire Engine
============================

Internal states that drive behaviour, not just react to it. The proactive
engine picks a topic from its sources by weighted lottery; this decides whether
she *wants* to speak, and what kind of contact she is short of.

This supplies that. Four needs rise while unmet and fall when satisfied:

    social        contact with people
    intellectual  something with substance in it: a real answer, a passage of her book
    creative      making something — art, a music set, a quip, a dream
    rest          accumulated fatigue; raised by activity, recovered by
                  silence — the one need that is met by doing nothing

A need at 0.0 is fully satisfied, at 1.0 it is pressing. What meets a need
meets a share of what is left of it, so frequent small events keep a need low
without holding it at zero. Pressure is the mean of the three outward needs
minus rest, and the proactive loop uses it to decide whether to initiate at
all and which source to favour.

The file holds the needs as of the last event. Anything that shows them reads
`needs_now`, which brings them up to the moment.

State lives in memory/desires.json. Nothing here talks to the model, touches
the network, or blocks: it is arithmetic over timestamps.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, asdict, field

from utils.infrastructure.logging.kaia_logger import log_debug
from utils.infrastructure.logging.swallowed import swallowed
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

STATE_PATH = telemetry_path(os.path.join("memory", "desires.json"))

# Hours for a fully-satisfied need to become pressing again — except `rest`,
# where the figure is how long full fatigue takes to clear. Creative builds
# slowest so she is not constantly demanding to make something.
RISE_HOURS = {
    "social": 8.0,
    "intellectual": 14.0,
    "creative": 30.0,
    "rest": 6.0,
}

# The share of a need that one satisfying event meets. Taken as a fixed amount,
# the things she makes in a day outran what the creative need gains in one, and
# it never left zero.
SATISFACTION = {
    "social": 0.30,
    "intellectual": 0.35,
    "creative": 0.55,
    "rest": 0.25,
}

NEEDS = tuple(RISE_HOURS)


@dataclass
class DesireVector:
    social: float = 0.5
    intellectual: float = 0.5
    creative: float = 0.4
    rest: float = 0.2
    last_updated: float = field(default_factory=time.time)

    def as_dict(self) -> dict:
        return {n: round(getattr(self, n), 4) for n in NEEDS}


def accrue(state: DesireVector, now: float) -> None:
    """Bring `state` up to `now`: unmet needs rise, fatigue clears.

    Linear in elapsed/rise_hours rather than exponential: a need that has
    gone unmet for three times its rise window should be unambiguously
    pressing, not asymptotically approaching it.
    """
    elapsed_h = max(0.0, (now - state.last_updated) / 3600.0)
    if elapsed_h <= 0:
        return
    for need in ("social", "intellectual", "creative"):
        rise = elapsed_h / RISE_HOURS[need]
        setattr(state, need, min(1.0, getattr(state, need) + rise))

    # `rest` is accumulated fatigue, not an appetite: it is raised by being
    # active (see satisfy()) and *recovers* while nothing is happening.
    # Accruing it with elapsed time like the others meant twelve hours of
    # silence left her simultaneously starved of contact and too tired to
    # seek it, which suppressed initiative exactly when it should have
    # risen.
    state.rest = max(0.0, state.rest - elapsed_h / RISE_HOURS["rest"])
    state.last_updated = now


def needs_now(saved: dict, now: float | None = None) -> dict:
    """The needs at this moment, from what `desires.json` holds. Writes nothing."""
    state = DesireVector(**{k: float(saved[k]) for k in saved if k in DesireVector.__annotations__})
    accrue(state, time.time() if now is None else now)
    return state.as_dict()


class DesireEngine:
    """Tracks what Kaia is currently short of."""

    #: Below this, she has nothing pressing enough to interrupt anyone with.
    #
    # The gate shapes *when* and *what kind of* contact she seeks; it is not
    # meant to prevent contact, and a high threshold does exactly that: on an
    # active server the needs are met all day, and rest is taken off their mean.
    #
    # The rest of the engine earns its keep either way: `source_multiplier`
    # picks which source she reaches for, and `get_prompt_injection` colours the
    # prompt. Kept low, she stays quiet only after a long stretch of talking,
    # when rest is genuinely high.
    INITIATE_THRESHOLD = 0.12

    #: Which proactive source serves which need. Sources absent from this map
    #: are unaffected by desire and keep their configured weight.
    SOURCE_NEEDS = {
        "conversation_followup": "social",
        "personal_memory": "social",
        "absence": "social",
        "overheard": "social",
        "private_thought": "social",
        "belief_musing": "intellectual",
        "knowledge": "intellectual",
        "anchor_callback": "intellectual",
        "dream_echo": "creative",
        "own_experience": "creative",
        "mood_reflection": "rest",
    }

    def __init__(self, path: str = STATE_PATH):
        self.path = path
        # A reply meets a need and so does what she makes in the background, from
        # threads of their own: the needs change under the first lock, and a write
        # copies them inside the second, so the last file written is the newest.
        self._state_lock = threading.RLock()
        self._file_lock = threading.Lock()
        self.state = self._load()

    # ── Persistence ─────────────────────────────────────────────────
    def _load(self) -> DesireVector:
        from utils.core.atomic_write import read_json_store
        raw = read_json_store(self.path, {}, kind=dict, label="desires.json")
        try:
            return DesireVector(**{k: raw[k] for k in raw if k in DesireVector.__annotations__})
        except Exception as _lost:
            swallowed(_lost)
            return DesireVector()

    def save(self) -> None:
        try:
            from utils.core.atomic_write import write_atomic
            with self._file_lock:
                with self._state_lock:
                    needs = asdict(self.state)
                write_atomic(self.path, json.dumps(needs, indent=2))
        except Exception as e:
            swallowed(e)

    # ── Dynamics ────────────────────────────────────────────────────
    def _accrue(self, now: float | None = None) -> None:
        """Let unmet needs rise with elapsed time."""
        with self._state_lock:
            accrue(self.state, time.time() if now is None else now)

    def satisfy(self, need: str, amount: float | None = None) -> None:
        """Discharge a need after an event that met it, by a share of what is left."""
        if need not in NEEDS:
            return
        with self._state_lock:
            self._accrue()
            amount = SATISFACTION[need] if amount is None else amount
            left = getattr(self.state, need)
            setattr(self.state, need, max(0.0, left - left * amount))
            # Being social costs rest; resting costs nothing else.
            if need in ("social", "creative"):
                self.state.rest = min(1.0, self.state.rest + amount * 0.4)
        self.save()

    def observe_exchange(self, *, grounded: bool = False, length: int = 0) -> None:
        """Record that a conversational turn happened.

        A substantive, document-grounded exchange feeds the intellectual need;
        any exchange feeds the social one.
        """
        self.satisfy("social", SATISFACTION["social"] * (0.5 if length < 80 else 1.0))
        if grounded or length > 400:
            self.satisfy("intellectual")

    def observe_reading(self) -> None:
        """A passage of her book, read and thought about."""
        self.satisfy("intellectual")

    def observe_creation(self) -> None:
        """Art, a quip, a dream — something made rather than said."""
        self.satisfy("creative")

    # ── Read-out ────────────────────────────────────────────────────
    def current(self) -> dict:
        with self._state_lock:
            self._accrue()
            return self.state.as_dict()

    def pressure(self) -> float:
        """How much she wants to reach out, 0.0–1.0.

        The outward needs push up; rest pulls down, so a depleted Kaia stays
        quiet even with a story to tell.
        """
        c = self.current()
        outward = (c["social"] + c["intellectual"] + c["creative"]) / 3.0
        return max(0.0, min(1.0, outward - c["rest"] * 0.5))

    def wants_to_initiate(self) -> bool:
        """Whether she wants to speak first.

        Both the threshold and the gate itself are configurable, so this can be
        tuned — or reduced to decoration with `desires.gate_enabled: false`,
        which keeps the needs vector shaping source choice and the prompt while
        never blocking initiation.
        """
        try:
            from utils.infrastructure.system.yaml_config import config
            if not config.get("desires.gate_enabled", True):
                return True
        except Exception as _lost:
            swallowed(_lost)
        return self.pressure() >= self.initiate_threshold()

    def initiate_threshold(self) -> float:
        """The threshold `wants_to_initiate` compares against — configured, or
        the class default. Anything reporting the gate should read this, not
        INITIATE_THRESHOLD, or it prints a number the gate did not use."""
        try:
            from utils.infrastructure.system.yaml_config import config
            return float(config.get("desires.initiate_threshold", self.INITIATE_THRESHOLD))
        except Exception:
            return self.INITIATE_THRESHOLD

    def dominant_need(self) -> str:
        c = self.current()
        return max(("social", "intellectual", "creative"), key=lambda n: c[n])

    def source_multiplier(self, source_type: str) -> float:
        """Weight multiplier for a proactive source, from the need it serves.

        Ranges 0.5x (need already met) to 1.8x (need pressing), so desire
        reshapes the existing lottery rather than replacing it — the diversity
        rules and configured weights still apply.
        """
        need = self.SOURCE_NEEDS.get(source_type)
        if not need:
            return 1.0
        level = self.current()[need]
        if need == "rest":
            # A rest-serving source is wanted when she is *depleted*.
            return 0.5 + 1.3 * level
        return 0.5 + 1.3 * level

    def get_prompt_injection(self) -> str:
        """One private line describing what she is short of, or ''.

        Only emitted when a need is genuinely pressing; a running commentary on
        four floats every turn would be noise and cost tokens.
        """
        c = self.current()
        need = self.dominant_need()
        if c[need] < 0.7:
            return ""
        phrasing = {
            "social": "you have been out of contact for a while and feel the lack of it",
            "intellectual": "nothing has been substantial lately and you are restless for it",
            "creative": "you have not made anything in a while and it itches",
        }
        line = phrasing.get(need)
        if not line:
            return ""
        if c["rest"] > 0.75:
            return f"[private: {line}, but you are also depleted]"
        return f"[private: {line}]"


# Module-level singleton, matching emotional_arc in kaia_mood.
desire_engine = DesireEngine()
