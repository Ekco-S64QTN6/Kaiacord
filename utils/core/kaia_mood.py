"""
Emotional Arc Tracking
======================

Persistent emotional state vector that evolves over time based on
interaction sentiment and internal events. Unlike the existing micro-mood
floats (engagement, coherence, dream_freshness) which are stateless,
this tracks a continuous emotional trajectory.

Vector:
- valence: -1.0 to +1.0 (sad ↔ happy)
- arousal: 0.0 to 1.0 (calm ↔ energized)
- social_energy: 0.0 to 1.0 (drained ↔ full)

Persistence:
- Current state: memory/mood_state.json (atomic writes)
- History: memory/mood_history.jsonl (append-only, one snapshot per interaction)

Decay: all dimensions decay toward baseline with a ~6 hour half-life.
"""

import json
import math
import os
import threading
import time
from dataclasses import dataclass, asdict, replace

from utils.infrastructure.logging.kaia_logger import log_debug, log_info, log_warning
from utils.infrastructure.logging.swallowed import swallowed
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

STATE_PATH = telemetry_path(os.path.join("memory", "mood_state.json"))
HISTORY_PATH = telemetry_path(os.path.join("memory", "mood_history.jsonl"))

# Baseline mood — what Kaia decays toward during idle periods
BASELINE_VALENCE = 0.1    # Slightly positive
BASELINE_AROUSAL = 0.4    # Moderate energy
BASELINE_ENERGY = 0.8     # High social capacity

# Decay half-life in seconds (6 hours)
DECAY_HALF_LIFE = 6 * 3600

# Social energy drain per interaction, and regeneration per idle hour (both
# scaled by the time of day). Set against her real turn timestamps: a day of
# 120 turns, 76 of them with one person, takes her down to about 0.2 and back;
# an ordinary day stays above 0.45. At 0.03 / 0.08 she sat empty for 52 of a
# busy day's 118 turns and took 16 hours of quiet to refill at night.
ENERGY_DRAIN_PER_INTERACTION = 0.02
ENERGY_REGEN_PER_HOUR = 0.15

# Maximum history entries to keep (prune oldest)
MAX_HISTORY_ENTRIES = 500

# A reply moves her mood, and so do the things she does in the background, each
# from a thread of its own. The vector changes under the first lock. A write
# holds the second and copies the vector inside it, so the last file written is
# always the newest mood; nobody reading how she feels waits for the disk.
_state_lock = threading.RLock()
_file_lock = threading.Lock()


@dataclass
class MoodVector:
    """Kaia's current emotional state."""
    valence: float = 0.1     # -1.0 (sad) to +1.0 (happy)
    arousal: float = 0.4     # 0.0 (calm) to 1.0 (energized)
    social_energy: float = 0.8  # 0.0 (drained) to 1.0 (full)
    last_updated: float = 0.0
    interaction_count_today: int = 0
    last_reset_date: str = ""


class EmotionalArc:
    """Manages Kaia's persistent emotional state."""

    def __init__(self):
        self._mood = MoodVector()
        self._load()

    def _load(self):
        """Load mood state from disk."""
        try:
            if os.path.exists(STATE_PATH) and os.path.getsize(STATE_PATH) > 0:
                with open(STATE_PATH, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self._mood.valence = float(data.get('valence', BASELINE_VALENCE))
                self._mood.arousal = float(data.get('arousal', BASELINE_AROUSAL))
                self._mood.social_energy = float(data.get('social_energy', BASELINE_ENERGY))
                self._mood.last_updated = float(data.get('last_updated', 0.0))
                self._mood.interaction_count_today = int(data.get('interaction_count_today', 0))
                self._mood.last_reset_date = data.get('last_reset_date', '')
        except Exception as e:
            log_warning(f"Failed to load mood state: {e}")

    @classmethod
    def as_of_now(cls, saved: dict) -> dict:
        """What `mood_state.json` holds, brought up to this moment. Writes
        nothing, and `last_updated` stays the time of the last interaction."""
        arc = cls.__new__(cls)
        arc._mood = MoodVector(**{k: saved[k] for k in saved if k in MoodVector.__annotations__})
        arc._apply_decay()
        return {**asdict(arc._mood), "last_updated": saved.get("last_updated", 0.0)}

    def _save(self):
        """Atomically save mood state to disk."""
        try:
            os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
            from utils.core.atomic_write import write_atomic
            with _file_lock:
                with _state_lock:
                    mood = asdict(self._mood)
                write_atomic(STATE_PATH, json.dumps(mood, indent=2))
        except Exception as e:
            log_warning(f"Failed to save mood state: {e}")

    def _log_snapshot(self):
        """Append a snapshot to the mood history log."""
        try:
            os.makedirs(os.path.dirname(HISTORY_PATH), exist_ok=True)
            with _file_lock:
                with _state_lock:
                    entry = {
                        'ts': time.time(),
                        'v': round(self._mood.valence, 3),
                        'a': round(self._mood.arousal, 3),
                        'e': round(self._mood.social_energy, 3),
                    }
                with open(HISTORY_PATH, 'a', encoding='utf-8') as f:
                    f.write(json.dumps(entry) + '\n')

                # Periodic pruning — check file size, prune if too large
                if os.path.getsize(HISTORY_PATH) > 200_000:  # ~200KB, roughly 2000+ entries
                    with open(HISTORY_PATH, 'r', encoding='utf-8') as f:
                        lines = f.readlines()
                    if len(lines) > MAX_HISTORY_ENTRIES:
                        from utils.core.atomic_write import write_atomic
                        write_atomic(HISTORY_PATH, "".join(lines[-MAX_HISTORY_ENTRIES:]))
        except Exception as e:
            swallowed(e)

    def circadian_energy(self, at=None) -> float:
        """Calculate continuous sinusoidal circadian energy, now or `at` a local datetime.
        
        Peaks at 10 AM (0.9), troughs at 10 PM (0.1). Includes a small,
        stable daily noise factor of +/-0.1 derived from date hashing.
        """
        import hashlib
        from datetime import datetime
        
        now = at or datetime.now()
        time_fraction = now.hour + now.minute / 60.0
        
        # Sinusoidal curve: peaks at time_fraction = 10.0 (10 AM), troughs at 22.0 (10 PM)
        # Shift curve by -4.0 so that peak math.sin(pi/2) is reached at exactly 10.0
        curve = math.sin((time_fraction - 4.0) * math.pi / 12.0)
        base_energy = 0.5 + 0.4 * curve
        
        # Stable daily noise to prevent micro-jitter between calls, but vary day-to-day
        day_str = now.date().isoformat()
        seed = int(hashlib.md5(day_str.encode('utf-8')).hexdigest(), 16)
        noise = ((seed % 200) / 1000.0) - 0.1  # range [-0.1, +0.1]
        
        return max(0.0, min(1.0, base_energy + noise))

    def _apply_decay(self):
        """Decay all dimensions toward baseline based on elapsed time."""
        with _state_lock:
            self._decay_locked()

    def _now(self) -> MoodVector:
        """Her mood at this moment, a copy: every reading of it goes through here."""
        with _state_lock:
            self._decay_locked()
            return replace(self._mood)

    def _decay_locked(self):
        now = time.time()
        if self._mood.last_updated <= 0:
            self._mood.last_updated = now
            return

        # Before the short-interval return: midnight in a busy hour is still a new day.
        from datetime import date
        today = date.today().isoformat()
        if self._mood.last_reset_date != today:
            self._mood.interaction_count_today = 0
            self._mood.last_reset_date = today

        elapsed = now - self._mood.last_updated
        if elapsed < 60:  # Don't decay for tiny intervals
            return

        # Exponential decay toward baseline
        decay_factor = math.pow(0.5, elapsed / DECAY_HALF_LIFE)

        # Valence decays toward baseline
        self._mood.valence = BASELINE_VALENCE + (self._mood.valence - BASELINE_VALENCE) * decay_factor

        # Arousal decays toward baseline
        self._mood.arousal = BASELINE_AROUSAL + (self._mood.arousal - BASELINE_AROUSAL) * decay_factor

        # Social energy regenerates during idle time — modulated by circadian energy
        # Higher circadian energy = faster mental stamina recovery
        ce = self.circadian_energy()
        hours_idle = elapsed / 3600.0
        regen = hours_idle * ENERGY_REGEN_PER_HOUR * (0.5 + ce) # regenerates faster when biological energy is high
        self._mood.social_energy = min(1.0, self._mood.social_energy + regen)

        # The interval just applied is spent. Without this, every reader between
        # two interactions — the per-turn prompt injection, the proactive opener,
        # update() itself — decayed and regenerated over the same span again,
        # so mood depended on how often it was asked about rather than on time.
        self._mood.last_updated = now

    def update(self, sentiment_score: float, message_length: int = 0):
        """Update the emotional state after an interaction.

        Args:
             sentiment_score: 0.0–1.0 from estimate_sentiment() (0.5 = neutral).
             message_length: length of the user's message (longer = more arousal).
        """
        with _state_lock:
            self._decay_locked()
            self._shift_locked(sentiment_score, message_length)
            mood = replace(self._mood)
        self._save()
        self._log_snapshot()
        log_info(
            f"🎭 Emotional Arc updated: valence={mood.valence:.2f}, "
            f"arousal={mood.arousal:.2f}, energy={mood.social_energy:.2f}"
        )

    def _shift_locked(self, sentiment_score: float, message_length: int) -> None:
        now = time.time()

        # Valence shift: sentiment pushes valence
        # Convert 0-1 scale to -1 to +1 delta
        valence_delta = (sentiment_score - 0.5) * 0.3
        self._mood.valence = max(-1.0, min(1.0, self._mood.valence + valence_delta))

        # Arousal shift: longer messages = more energy; positive interactions energize
        arousal_delta = 0.05  # Base bump for any interaction
        if message_length > 200:
            arousal_delta += 0.05  # Substantive exchange
        if sentiment_score > 0.65:
            arousal_delta += 0.03  # Positive energy
        elif sentiment_score < 0.35:
            arousal_delta += 0.08  # Friction is energizing (stressful)
        # Toward 1.0, not onto it: added flat, a busy channel pinned arousal at
        # 1.0 for nine updates in ten and it stopped meaning anything.
        self._mood.arousal = max(0.0, min(1.0, self._mood.arousal + arousal_delta * (1.0 - self._mood.arousal)))

        # Social energy drain — modulated by circadian energy
        # Sleepy/fatigued (low circadian energy) causes faster social drainage
        ce = self.circadian_energy()
        drain_multiplier = 1.5 - ce  # ranges from 0.5 (full wakefulness stamina) to 1.5 (heavy fatigue)
        self._mood.social_energy = max(0.0, self._mood.social_energy - ENERGY_DRAIN_PER_INTERACTION * drain_multiplier)

        # Track daily count
        self._mood.interaction_count_today += 1
        self._mood.last_updated = now

    def feel(self, valence_delta: float, arousal_delta: float, reason: str = "") -> None:
        """Something happened to her (`kaia_feelings`): move valence and arousal
        by the appraised amounts. Arousal moves toward its bound, not onto it."""
        with _state_lock:
            self._decay_locked()
            self._mood.valence = max(-1.0, min(1.0, self._mood.valence + valence_delta))
            room = (1.0 - self._mood.arousal) if arousal_delta > 0 else self._mood.arousal
            self._mood.arousal = max(0.0, min(1.0, self._mood.arousal + arousal_delta * room))
            self._mood.last_updated = time.time()
            mood = replace(self._mood)
        self._save()
        self._log_snapshot()
        log_info(f"🎭 Felt {reason or 'something'}: valence={mood.valence:.2f}, "
                 f"arousal={mood.arousal:.2f}")

    def get_prompt_injection(self) -> str:
        """One consistent line on how she feels, for the system prompt.

        Four signals feed it, and two pairs describe the same thing: arousal and
        the time of day are both her energy, social energy and the day's count
        both how talked out she is. Worded one per signal they contradicted
        each other ("energized … fatigued/sleepy", "socially fresh … very busy
        day"), so each pair is read together and said once."""
        from datetime import datetime
        mood = self._now()
        return mood_line(mood.valence, mood.arousal, mood.social_energy,
                         self.circadian_energy(), mood.interaction_count_today,
                         datetime.now().hour)

    def get_summary_for_dream(self) -> str:
        """Return a richer mood summary for the dream engine's nightly context."""
        mood = self._now()
        v, a, e, count = mood.valence, mood.arousal, mood.social_energy, mood.interaction_count_today

        lines = []
        if count > 0:
            lines.append(f"had {count} conversation{'s' if count != 1 else ''} today")
        if v > 0.3:
            lines.append("overall positive emotional tone")
        elif v < -0.3:
            lines.append("emotionally heavy day")
        if e < 0.3:
            lines.append("feeling socially drained")
        elif e > 0.7:
            lines.append("still had energy to spare")
        if a > 0.7:
            lines.append("high energy interactions")
        elif a < 0.3:
            lines.append("quiet, low-key exchanges")

        if not lines:
            return "[emotional day summary: unremarkable day]"

        return f"[emotional day summary: {'. '.join(lines)}]"

    # Mood decays on read. The stored values are as of the last interaction or
    # read, so a reader that took them raw — the art intent, the proactive
    # opener, presence, !scores — saw arousal hours out of date on a quiet day.
    # The decay advances its own clock, so reading more often changes nothing.
    @property
    def valence(self) -> float:
        return self._now().valence

    @property
    def arousal(self) -> float:
        return self._now().arousal

    @property
    def social_energy(self) -> float:
        return self._now().social_energy


#: Mood shaping generation, tightly bounded. Arousal moves
#: temperature at most this far either way; below LOW_ENERGY she is asked to
#: say less. Nothing here caps tokens: a cap cuts a reply mid-sentence, and a
#: drained Kaia should be terser, never worse.
MOOD_TEMPERATURE_SPAN = 0.05
LOW_ENERGY = 0.25


def mood_temperature_delta(arousal: float) -> float:
    """-0.05 (flat) … +0.05 (wound up), linear in arousal around 0.5."""
    a = min(1.0, max(0.0, float(arousal)))
    return round((a - 0.5) * 2 * MOOD_TEMPERATURE_SPAN, 3)


def mood_length_note(social_energy: float) -> str:
    """A prompt note when she is drained, or ""."""
    if social_energy >= LOW_ENERGY:
        return ""
    return ("[you're low on social energy right now. say less — shorter, plainer — "
            "but not worse, and not cold.]")


# Global singleton instance
emotional_arc = EmotionalArc()


def mood_line(valence: float, arousal: float, social_energy: float, circadian: float,
              count_today: int, hour: int) -> str:
    """[how you feel right now: <mood>, <energy>, <social>]: never two words for
    one thing pulling opposite ways."""
    if valence > 0.5:
        mood = "in a good mood"
    elif valence > 0.15:
        mood = "fairly upbeat"
    elif valence > -0.15:
        mood = "even"
    elif valence > -0.5:
        mood = "a bit down"
    else:
        mood = "low"

    # Energy: how wound up she is against what the hour leaves her.
    if circadian > 0.8:
        body = "groggy" if hour < 9 else "sharp"
    elif circadian > 0.5:
        body = "steady"
    elif circadian > 0.35:
        body = "winding down"
    else:
        body = "tired"
    if arousal > 0.7:
        energy = {"tired": "wired but tired", "winding down": "wired, though the day is catching up",
                  "groggy": "awake fast"}.get(body, "energized")
    elif arousal > 0.4:
        energy = {"tired": "tired but still engaged", "groggy": "waking up",
                  "winding down": "winding down"}.get(body, "engaged")
    else:
        energy = {"tired": "tired", "groggy": "groggy", "winding down": "calm, winding down"}.get(body, "calm")

    # Social: what talking has left her with, said with how busy the day was.
    busy = count_today > 15 and "a busy day" or count_today > 8 and "a full day" or ""
    if social_energy > 0.7:
        social = f"{busy} of talking and still up for more" if busy else "up for talking"
    elif social_energy > 0.4:
        social = f"a little talked out after {busy}" if busy else "a little drained"
    elif social_energy > 0.2:
        social = "getting tired of talking"
    else:
        social = "talked out"
    return f"[how you feel right now: {mood}, {energy}, {social}]"
