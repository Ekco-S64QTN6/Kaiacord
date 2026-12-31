"""Where a record sings, and its voice and melody apart from its drums.

`tools/maintenance/record_stems.py` separates each record once, in its own
process (Hybrid Demucs on the CPU, about an eighth of the record's length), and
leaves two files keyed by the record's audio:

    memory/records/stems/<identity>.opus   four channels: melody L R, voice L R
    memory/records/stems/<identity>.npz    what is heard when (`Map`)

Nothing here separates anything, and nothing here imports torch. A deck whose
record has both files decodes them beside the record (`records.open_pcm`) and
can turn its voice or its melody off; one without plays as it always did. What
is left when both are taken away — drums and bass — is the record less the two,
so the three add up to it exactly.

`arrange` decides, for one blend of two particular records, whose voice is up
when. The rules are a DJ's with a vocal button on each channel: one voice at a
time, on or off and never half heard, changed between two lines rather than in
the middle of a word; and one melody at a time where the two do not agree.
"""

from __future__ import annotations

import importlib.util
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

STEM_DIR = Path(__file__).resolve().parents[2] / "memory" / "records" / "stems"
#: What the parts are written as, and what they were: a FLAC five times the size
#: is read until `record_stems.py --compress` has been over it.
SOUND, OLD_SOUND = ".opus", ".flac"
#: What the files hold. A record separated for another version is separated again.
VERSION = 1
#: `Map` curves are this many values a second; the chroma this many.
RATE = 20
CHROMA_RATE = 2
#: A voice is heard where it is within this much of the whole record, and not
#: merely bleed in a quiet bar. On the library, tracks with nobody singing sit
#: 20 to 60 dB under, sung choruses 3 to 11 dB.
VOICE_UNDER_DB = 13.0
VOICE_FLOOR_DB = -42.0
#: A breath this short does not end a line; a sound this short is not one.
BREATH_S = 0.35
LINE_S = 0.30


@dataclass
class Map:
    """One record's loudness curves (dB of full scale, `RATE` a second) and
    what notes its bass and melody are on (`CHROMA_RATE` a second, 12 wide)."""
    mix: np.ndarray
    voice: np.ndarray
    melody: np.ndarray
    rhythm: np.ndarray
    chroma: np.ndarray
    _lines: Optional[list] = field(default=None, repr=False, compare=False)

    def lines(self) -> list:
        """[(start, end)] of each line sung, in the record's own seconds."""
        if self._lines is None:
            self._lines = find_lines(self.mix, self.voice)
        return self._lines

    def singing(self, at: float) -> bool:
        return any(a <= at < b for a, b in self.lines())


def find_lines(mix: np.ndarray, voice: np.ndarray) -> list:
    mix, voice = np.asarray(mix, dtype=np.float32), np.asarray(voice, dtype=np.float32)
    n = min(len(mix), len(voice))
    up = (voice[:n] > mix[:n] - VOICE_UNDER_DB) & (voice[:n] > VOICE_FLOOR_DB)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], up.astype(np.int8), [0]])))
    runs = [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2])]
    joined: list = []
    for a, b in runs:
        if joined and a - joined[-1][1] < BREATH_S * RATE:
            joined[-1] = (joined[-1][0], b)
        else:
            joined.append((a, b))
    return [(a / RATE, b / RATE) for a, b in joined if b - a >= LINE_S * RATE]


def _files(identity: str) -> tuple[Path, Path]:
    from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
    base = Path(telemetry_path(str(STEM_DIR / identity.split(":")[-1])))
    sound, npz = base.with_name(base.name + SOUND), base.with_name(base.name + ".npz")
    old = base.with_name(base.name + OLD_SOUND)
    return (old if not sound.is_file() and old.is_file() else sound), npz


def files(path: str) -> Optional[tuple[Path, Path]]:
    """Where this record's stems and map are, or are to be put."""
    from utils.audio import library
    identity = library.audio_signature(path)
    return None if identity is None else _files(identity)


def _held(identity: str) -> bool:
    """Whether this audio has been separated, without reading its whole map."""
    sound, npz = _files(identity)
    try:
        with np.load(npz) as z:
            return int(z["version"]) == VERSION and sound.is_file()
    except (OSError, ValueError, KeyError):
        return False


_MEM: dict = {}
_MEM_RECORDS = 48
_lock = threading.Lock()


def load(path: str) -> Optional[Map]:
    """The record's map, if it has been separated. Never on the render thread:
    the first call reads the audio's identity and a file."""
    found = files(path)
    if found is None:
        return None
    npz = found[1]
    with _lock:
        held = _MEM.pop(str(npz), None)
        if held is not None:
            _MEM[str(npz)] = held
            return held
    try:
        with np.load(npz) as z:
            if int(z["version"]) != VERSION:
                return None
            m = Map(*(z[k].astype(np.float32) for k in ("mix", "voice", "melody", "rhythm", "chroma")))
    except (OSError, ValueError, KeyError):
        return None
    with _lock:
        _MEM[str(npz)] = m
        while len(_MEM) > _MEM_RECORDS:
            _MEM.pop(next(iter(_MEM)))
    return m


def audio(path: str) -> Optional[str]:
    """The record's stem file, if it has one and its map (written last)."""
    found = files(path)
    if found is None or load(path) is None or not found[0].is_file():
        return None
    return str(found[0])


#: Longer than this is a mix, not a record, and shorter a clip or a broken
#: download: neither is separated.
MAX_RECORD_S = 20 * 60.0
MIN_RECORD_S = 30.0


def unseparated(crate: list, graph: Optional[dict] = None) -> list:
    """The records still to separate. `graph` (`setlist.load`) says how long each
    is and, where its file has not been touched, which audio it holds."""
    from utils.audio import setlist
    known = (graph or {}).get("records", {})
    out = []
    for r in crate:
        entry = known.get(r.path) or {}
        if entry.get("seconds") and not MIN_RECORD_S <= entry["seconds"] <= MAX_RECORD_S:
            continue
        identity = setlist.identity(entry, r.path)
        if identity is not None and not _held(identity):
            out.append(r)
    return out


def separate_in_background(crate: list, graph: Optional[dict] = None) -> bool:
    """Separate the records that are not, in a niced process of its own that
    waits while a set plays and ends with the bot. True when one was started."""
    import json
    import subprocess
    import sys
    import tempfile
    from dataclasses import asdict
    from utils.infrastructure.logging.kaia_logger import log_action, log_info, log_warning
    from utils.infrastructure.monitoring.telemetry_paths import is_test_run
    missing = unseparated(crate, graph)
    if not missing or is_test_run():
        return False
    if importlib.util.find_spec("torchaudio") is None:
        log_info("[stems] torch and torchaudio are not installed: records are mixed without separating them")
        return False
    if not _running.acquire(blocking=False):
        return False
    root = Path(__file__).resolve().parents[2]
    rows = ""

    def over():
        _running.release()
        try:
            os.remove(rows)
        except OSError:
            pass

    def run():
        try:
            cmd = [sys.executable, str(root / "tools" / "maintenance" / "record_stems.py"), "--apply", "--quiet",
                   "--threads", "4", "--with-parent", "--crate", rows]
            done = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, stdin=subprocess.DEVNULL)
            lines = (done.stdout or done.stderr or "").strip().splitlines()
            for line in lines[:-1]:
                if "failed" in line or "left alone" in line:      # which record, and why
                    log_warning(f"[stems] {line}")
            (log_action if done.returncode == 0 else log_warning)(f"[stems] {lines[-1] if lines else 'ended'}")
        except Exception as e:
            log_warning(f"[stems] separation did not run: {e}")
        finally:
            over()

    # Until the thread runs, what it would clear up is cleared up here.
    try:
        fd, rows = tempfile.mkstemp(prefix="kaia-stems-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump([asdict(r) for r in missing], fh)
        threading.Thread(target=run, daemon=True, name="kaia-records-stems").start()
    except Exception as e:
        over()
        log_warning(f"[stems] separation could not be started: {type(e).__name__}: {e}")
        return False
    log_action(f"[stems] separating {len(missing)} record(s) when nothing is playing (background process)")
    return True


_running = threading.Lock()


def save_map(npz: Path, m: Map) -> None:
    npz.parent.mkdir(parents=True, exist_ok=True)
    tmp = npz.with_name(f".{npz.stem}.{os.getpid()}.tmp.npz")
    np.savez(tmp, version=np.asarray(VERSION), **{k: getattr(m, k).astype(np.float16) for k in
                                                  ("mix", "voice", "melody", "rhythm", "chroma")})
    os.replace(tmp, npz)


# ── two records, one blend ───────────────────────────────────────────

#: The voices change hands within this many bars of the bass swap, where a line ends.
WINDOW_BARS = 2
#: The incoming's voice, caught in the middle of a line, waits this many bars
#: at most for the next line to start.
WAIT_BARS = 4
#: Two melodies that agree hand over across this many beats, around the swap.
#: Two that do not are never up together: the old one goes over the last of its
#: CLASH_BEATS before the swap, and the new one comes in on it.
AGREE_BEATS = 16.0
CLASH_BEATS = 4.0
#: How alike the notes have to be (`agreement`) to be played together.
AGREE = 0.65
#: A record whose drums are this far under it has nothing to ride in with but
#: its melody: let in at MELODY_HOLD, where the two agree.
THIN_DB = 14.0
MELODY_HOLD = 0.5


@dataclass(frozen=True)
class Voices:
    """Whose voice and melody are up when, in the plan's own seconds. None for
    a record without stems: that side is left to the mixer's bands."""
    out_off: Optional[float] = None
    in_on: Optional[float] = None
    #: (from, to) the outgoing's melody goes across, and the incoming's comes in.
    melody: Optional[tuple[float, float]] = None
    melody_in: Optional[tuple[float, float]] = None
    hold: float = 0.0
    agree: Optional[float] = None
    note: str = ""

    def outgoing(self, t: float) -> tuple[float, float]:
        """(voice, melody) of the outgoing at `t`."""
        if self.out_off is None:
            return 1.0, 1.0
        return (1.0 if t < self.out_off else 0.0), float(np.cos(_along(self.melody, t) * np.pi / 2))

    def incoming(self, t: float) -> tuple[float, float]:
        if self.in_on is None:
            return 1.0, 1.0
        up = float(np.sin(_along(self.melody_in, t) * np.pi / 2))
        return (1.0 if t >= self.in_on else 0.0), max(self.hold, up)


def _along(span: Optional[tuple[float, float]], t: float) -> float:
    if span is None:
        return 1.0
    a, b = span
    return float(min(1.0, max(0.0, (t - a) / max(1e-3, b - a))))


#: What else sounds with a note: its fifth and third, and a little of its sixth.
#: Comparing notes alone called a fifth apart as bad as a semitone. With this, on
#: the library's records moved by every interval, unison, fifth and fourth are
#: above semitone and tritone 98 times in 100 (72 without).
_SPREAD = {0: 1.0, 7: 0.8, 4: 0.4, 9: 0.25}


def agreement(a: np.ndarray, b: np.ndarray, semitones: int = 0) -> Optional[float]:
    """How well two stretches' notes go together, 0 to 1 (a half is no relation).
    `b` is moved up by `semitones` first, as it will be heard. None where either
    is near silent."""
    if not len(a) or not len(b):
        return None
    x, y = np.asarray(a, dtype=np.float64).mean(axis=0), np.asarray(b, dtype=np.float64).mean(axis=0)
    if x.sum() <= 1e-6 or y.sum() <= 1e-6:
        return None
    y = np.roll(y, int(semitones))
    x, y = (sum(w * np.roll(v / v.sum(), k) for k, w in _SPREAD.items()) for v in (x, y))
    x, y = x - x.mean(), y - y.mean()
    n = float(np.sqrt((x * x).sum() * (y * y).sum()))
    return float(0.5 + 0.5 * (x * y).sum() / n) if n > 1e-9 else None


def _between(chroma: np.ndarray, a: float, b: float) -> np.ndarray:
    i, j = max(0, int(a * CHROMA_RATE)), max(0, int(np.ceil(b * CHROMA_RATE)))
    return chroma[i:j]


def arrange(plan, out_ratio: float, out_map: Optional[Map], in_map: Optional[Map],
            semitones: int = 0) -> Optional[Voices]:
    """The voices and melodies of one blend, or None where neither record has
    been separated. Times are the plan's: seconds of the outgoing as played."""
    if plan.kind != "blend" or (out_map is None and in_map is None):
        return None
    swap, bar = plan.drop + plan.length / 2, 4 * plan.beat
    rate = max(0.01, float(getattr(plan, "playback_rate", 1.0)))
    per = plan.ratio / rate                                     # incoming own seconds per plan second

    def own_in(t: float) -> float:
        return plan.offset + (t - plan.start) * per

    def own_out(t: float) -> float:
        return t * out_ratio

    end = plan.done
    out_lines = ([(a / out_ratio, b / out_ratio) for a, b in out_map.lines()
                  if b / out_ratio > plan.drop and a / out_ratio < end] if out_map else [])
    in_lines = ([(plan.start + (a - plan.offset) / per, plan.start + (b - plan.offset) / per) for a, b in in_map.lines()
                 if own_in(plan.drop) < b and a < own_in(end)] if in_map else [])
    notes = []

    # The outgoing's voice goes at the swap, or where the line being sung there
    # ends or began, whichever is nearer and near enough; a line with no end in
    # reach is cut on the bar.
    off = swap
    across = next(((a, b) for a, b in out_lines if a < swap < b), None)
    if across:
        near = [t for t in across if abs(t - swap) <= WINDOW_BARS * bar]
        if near:
            off = min(near, key=lambda t: abs(t - swap))
            notes.append("old voice to the end of its line" if off > swap else "old voice gone before its next line")
        else:
            notes.append("old voice cut on the bar")

    agree = None
    if out_map is not None and in_map is not None:
        w = 4 * bar
        agree = agreement(_between(out_map.chroma, own_out(swap - w), own_out(swap + bar)),
                          _between(in_map.chroma, own_in(swap - bar), own_in(swap + w)), semitones)
    together = agree is not None and agree >= AGREE

    # The incoming's voice waits for the swap and for the outgoing's to be gone,
    # and comes in on a line of its own. Never earlier: until the swap its own
    # drums, bass and melody are down, and a singer without them over another
    # record is not a blend, whatever the two records' notes say.
    on = max(off, swap)
    across = next(((a, b) for a, b in in_lines if a < on - 0.05 and b > on + 0.05), None)
    if across:
        starts = [a for a, _ in in_lines if off - 0.05 <= a <= on + WAIT_BARS * bar]
        if starts:
            on = min(starts, key=lambda t: abs(t - swap))
            notes.append("new voice on its next line" if on >= swap else "new voice on its own line")
        else:
            notes.append("new voice on the bar")
    if any(a < d and c < b for a, b in out_lines for c, d in in_lines):
        notes.append("one voice at a time")

    if together:
        h = min(AGREE_BEATS * plan.beat, plan.length / 4)
        melody = melody_in = (swap - h / 2, swap + h / 2)
        notes.append("melodies agree")
    else:
        melody, melody_in = (swap - CLASH_BEATS * plan.beat, swap), (swap - plan.beat / 4, swap)
        if agree is not None:
            notes.append("melodies clash: switched on the bar")
    hold = 0.0
    if together and in_map is not None and _thin(in_map, own_in(plan.drop), own_in(swap)):
        hold = MELODY_HOLD
        notes.append("thin drums: its melody under")
    return Voices(off if out_map is not None else None, on if in_map is not None else None,
                  melody, melody_in, hold, None if agree is None else round(agree, 2), "; ".join(notes))


def _thin(m: Map, a: float, b: float) -> bool:
    i, j = max(0, int(a * RATE)), max(0, int(b * RATE))
    mix, rhythm = m.mix[i:j], m.rhythm[i:j]
    return bool(len(mix)) and float(np.median(mix - rhythm)) > THIN_DB
