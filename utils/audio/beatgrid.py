"""Where the beats and bars are in a record.

A mix is only clean if the incoming record's beats land on the outgoing
record's beats and its bar one lands on a bar one. The catalog gives the tempo
to a whole BPM; that drifts by tens of milliseconds over a 16-beat blend, and
says nothing about where the beats fall. This reads the low end (kick and
bass), builds an onset curve, and finds the beat period and phase whose comb
lines up with it best.

The bar is not guessed from accents — on a log-energy curve they barely
differ, and the guess picked the wrong beat of the bar most of the time, so
kicks met kicks with the claps on the wrong beats. A dance record starts its
beat on a downbeat: `grid_for` takes the record's first strong beat as bar one,
and `grid_at` counts beats from it to wherever the record is being mixed out
of, keeping the bar only when the count comes out whole. CPU only, ~1 s a call.
"""
from __future__ import annotations

import functools
from pathlib import Path
import os
import json
import hashlib
import re
import subprocess
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

RATE = 11025
HOP = 110                       # ~10 ms
HOPS_PER_S = RATE / HOP
FINE_HOP = 22                   # ~2 ms, for lining up kicks
#: A comb peak must stand this far above the average phase to be trusted.
MIN_CONTRAST = 1.35


@dataclass(frozen=True)
class Grid:
    bpm: float                  # refined, in the record's own time
    downbeat: float             # seconds to a bar's first beat, own time
    contrast: float             # how clearly the beat stood out
    #: False when the bar could not be counted from the record's first beat,
    #: and `downbeat` is the accent guess — right about one time in four.
    bar_known: bool = True
    #: Which bar of the record `downbeat` starts, counted from bar one (0):
    #: phrases of 4 and 8 bars are counted from it.
    bar0: int = 0
    #: The record's tracked beats (own seconds), where it has them: what a
    #: plan counts beats on instead of extrapolating `bpm` from `downbeat`.
    ticks: Optional[np.ndarray] = field(default=None, compare=False, repr=False)
    #: The index in `ticks` of a beat that starts a bar — the record's bar one
    #: (its first strong beat), carried from its opening to wherever it is
    #: mixed. Bars and phrases are counted on the ticks from here.
    bar_tick: Optional[int] = field(default=None, compare=False)

    @property
    def beat(self) -> float:
        return 60.0 / self.bpm

    @property
    def tracked(self) -> bool:
        return self.ticks is not None and self.bar_tick is not None and len(self.ticks) >= 32

    def tick_steady(self, own: float, n: int = 32, tol: float = 0.015) -> bool:
        """Whether the `n` tracked beats from `own` sit on a straight line to
        within `tol` seconds: a beat a record can be locked to there, whatever
        its kick pattern (a breakbeat scores low on an onset comb)."""
        if self.ticks is None or len(self.ticks) < n:
            return False
        i = int(np.searchsorted(self.ticks, own))
        i = max(0, min(i, len(self.ticks) - n))
        seg = self.ticks[i:i + n]
        x = np.arange(n)
        fit = np.polyval(np.polyfit(x, seg, 1), x)
        return float(np.std(seg - fit)) <= tol

    def tick_bar(self, own: float, every: int = 1) -> Optional[float]:
        """The first tracked beat at or after `own` (record seconds) that opens
        a phrase of `every` bars, counted from bar one on the ticks."""
        if not self.tracked:
            return None
        step = 4 * max(1, every)
        j = int(np.searchsorted(self.ticks, own - 1e-6))
        j += (-(j - self.bar_tick)) % step
        return float(self.ticks[j]) if j < len(self.ticks) else None

    def tick_index(self, own: float) -> Optional[int]:
        """The index of the tracked beat nearest `own` (record seconds)."""
        if self.ticks is None or not len(self.ticks):
            return None
        return int(np.argmin(np.abs(self.ticks - own)))

    def counted(self, own: float) -> float:
        """`own` (a beat the grid predicts) moved onto the real beat it is: the
        beats are counted from `downbeat` on the ticks, not extrapolated, so a
        tempo that drifts a little across a record still lands on the kick."""
        k0 = self.tick_index(self.downbeat)
        if k0 is None:
            return own
        n = int(round((own - self.downbeat) / self.beat))
        k = k0 + n
        if not 0 <= k < len(self.ticks):
            return own
        return float(self.ticks[k])

    def local_beat(self, own: float = 0.0, beats: int = 0) -> float:
        """The record's beat length round `own`: the straight lattice the ticks
        there fall on, whatever the tracker missed or added (`tick_lattice`);
        the lattice of the whole record where the ticks round `own` fall on none
        (a beatless stretch), and the grid's own beat where there is neither. Not
        a line through the ticks by number: one tick missed or added bends it,
        and records were matched 0.3% off, a beat apart by the end of a long
        blend. Not a median of spacings: ticks are quantised to ~11.6 ms."""
        if self.ticks is None or len(self.ticks) < 16:
            return self.beat
        t = np.asarray(self.ticks, dtype=np.float64)
        near = []
        if beats and len(t) >= 64:
            span = max(64, int(beats)) + 32
            i = max(0, min(int(np.searchsorted(t, own)) - 16, len(t) - span))
            near = [t[i:i + span]]
        for seg in (*near, t):
            found = tick_lattice(seg, self.beat)
            if found is not None:
                return found
        return self.beat

    def next_bar(self, t: float, stretch: float = 1.0, every: int = 1) -> float:
        """The first bar start at or after `t`, in seconds of the record as
        played (stretched by `stretch`, so its tempo is bpm * stretch). With
        `every`, only bars that open a phrase of that many bars, counted from
        the record's bar one."""
        bar = 4 * self.beat / stretch
        period = bar * max(1, every)
        first = (self.downbeat / stretch) - (self.bar0 % max(1, every)) * bar
        k = int(np.ceil((t - first) / period - 1e-9))
        return first + k * period


_RUBBERBAND: Optional[bool] = None
#: ffmpeg's atempo puts every onset about this much early (half its WSOLA
#: window, measured on click tracks at ±2.5%), and its output is that much
#: short. Rubberband with percussive transients is within a millisecond.
ATEMPO_EARLY_S = 0.020


#: How far from the grid's own beat the ticks' is looked for, and how straight
#: they must run on it (1: every tick on one lattice) to be believed.
LATTICE_SPAN = 0.03
LATTICE_STRAIGHT = 0.85


def tick_lattice(ticks: np.ndarray, beat: float) -> Optional[float]:
    """The beat length whose lattice the most ticks fall on, near `beat` (or
    half or twice it, as the tracker may count), in seconds; None when they
    fall on none. Each tick counts by where it falls in the beat, never by its
    number, so a missed or added one changes nothing."""
    if len(ticks) < 16 or beat <= 0:
        return None
    return _tick_lattice(np.asarray(ticks, dtype=np.float64).tobytes(), float(beat))


@functools.lru_cache(maxsize=1024)
def _tick_lattice(ticks: bytes, beat: float) -> Optional[float]:
    """`tick_lattice`, kept: every place a blend is tried asks it again of the
    same ticks, and over a whole record it is thousands of sums."""
    t = np.frombuffer(ticks, dtype=np.float64)
    t = t - t[0]
    span = float(t[-1])
    spacing = float(np.median(np.diff(t)))
    if span <= 0 or spacing <= 0:
        return None
    n = int(2 * LATTICE_SPAN * span / spacing * 6) + 64
    tried = spacing * (1 + np.linspace(-LATTICE_SPAN, LATTICE_SPAN, min(n, 4000)))

    def straight(periods):
        return np.array([abs(np.exp(-2j * np.pi * t / p).mean()) for p in periods])

    r = straight(tried)
    k = int(r.argmax())
    fine = np.linspace(tried[max(0, k - 1)], tried[min(len(tried) - 1, k + 1)], 61)
    rf = straight(fine)
    if float(rf.max()) < LATTICE_STRAIGHT:
        return None
    found = float(fine[int(rf.argmax())])
    found *= min((0.5, 1.0, 2.0), key=lambda m: abs(found * m - beat))
    return found if 0.85 < found / beat < 1.18 else None


def has_rubberband() -> bool:
    global _RUBBERBAND
    if _RUBBERBAND is None:
        try:
            out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=10).stdout
            _RUBBERBAND = bool(re.search(r"\brubberband\b", out))
        except (OSError, subprocess.SubprocessError):
            _RUBBERBAND = False
    return _RUBBERBAND


#: Rubber Band's R3 engine (`RubberBandOptionEngineFiner`). ffmpeg's filter has
#: no option for the engine, but ORs its integer options into Rubber Band's own
#: flags, so it goes in as a value of one of them; a Rubber Band older than 3
#: ignores the bit and stays on R2. R3 is the cleaner of the two on voices and
#: sustained notes, at three to four times the CPU (a deck with its stems, a
#: stretch and a key shift still decodes at 3× real time); onsets land within
#: 1–3 ms of the record's at 0.98–1.05, as with R2. R2's transient options do
#: nothing under R3.
RUBBERBAND_FINER = 0x20000000


def stretch_filter(ratio: float, semitones: int = 0) -> Optional[str]:
    """The ffmpeg filter that plays a record at `ratio` times its tempo, pitch
    kept (or moved by `semitones`, rubberband only), or None when nothing
    changes. Rubberband keeps the kicks where they were; atempo, the fallback,
    moves them ATEMPO_EARLY_S early (`stretch_latency`) and cannot shift key."""
    semitones = semitones if has_rubberband() else 0
    if abs(ratio - 1.0) <= 1e-4 and not semitones:
        return None
    if has_rubberband():
        # A key shift keeps the voice's formants (a semitone up otherwise
        # sounds chipmunked) and uses the quality pitch path; both channels are
        # processed together so the stereo image does not smear. Measured on a
        # click track: onsets unmoved by either (channels together: 0.00 ms; the
        # pitched path sits 1.8 ms off a plain stretch with or without them).
        pitch = (f":pitch={2 ** (semitones / 12):.6f}:formant=preserved:pitchq=quality"
                 if semitones else "")
        return f"rubberband=tempo={ratio:.5f}{pitch}:transients={RUBBERBAND_FINER}:channels=together"
    return f"atempo={ratio:.5f}"


def stretch_latency(ratio: float) -> float:
    """How early `stretch_filter(ratio)` puts the record's onsets, in seconds."""
    return ATEMPO_EARLY_S if stretch_filter(ratio) and not has_rubberband() else 0.0


def _decode(path: str, seconds: float) -> np.ndarray:
    out = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-t", str(seconds), "-i", path,
                          "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"],
                         capture_output=True, timeout=60)
    return np.frombuffer(out.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def onset_curve(samples: np.ndarray, hop: int = HOP) -> np.ndarray:
    """Rises in low-band energy, one value per `hop` samples."""
    from scipy.signal import butter, sosfilt
    low = sosfilt(butter(2, 160, btype="low", fs=RATE, output="sos"), samples)
    n = len(low) // hop
    if n < 10:
        return np.zeros(0)
    e = np.sqrt(np.mean(low[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-6
    # Measured from silence, so a record whose first kick is its first sample
    # has an onset there: that kick is bar one.
    return np.maximum(0.0, np.diff(np.log(e), prepend=np.log(1e-6)))


def find_grid(onsets: np.ndarray, bpm: float) -> Optional[Grid]:
    """The beat comb that best fits `onsets`, searched within 1.5% of `bpm`
    (and at half or double it, should the catalog have the octave wrong)."""
    if len(onsets) < HOPS_PER_S * 10 or not bpm:
        return None
    best = None
    candidates = np.concatenate([np.arange(b * 0.985, b * 1.015, 0.02)
                                 for b in (bpm,) if 60 <= b <= 200])
    for b in candidates:
        period = HOPS_PER_S * 60.0 / b
        beats = np.arange(0, len(onsets) - period, period)
        if len(beats) < 8:
            continue
        phases = np.arange(int(period))
        idx = (phases[:, None] + beats[None, :]).astype(int)
        scores = onsets[np.clip(idx, 0, len(onsets) - 1)].sum(axis=1)
        p = int(np.argmax(scores))
        contrast = float(scores[p] / (scores.mean() + 1e-9))
        if best is None or scores[p] > best[0]:
            best = (scores[p], b, p, contrast, period, scores)
    if best is None:
        return None
    _, b, p, contrast, period, scores = best
    # Sub-hop phase by parabolic interpolation round the peak.
    l, r = scores[(p - 1) % len(scores)], scores[(p + 1) % len(scores)]
    denom = l - 2 * scores[p] + r
    frac = 0.5 * (l - r) / denom if denom else 0.0
    phase = (p + frac) % period
    # A guess at which beat starts the bar, kept for when it cannot be
    # counted (`grid_at` with an anchor does): the beat with the strongest
    # accents. On a log-energy onset curve the accents barely differ, and it
    # picks the wrong beat of the bar most of the time.
    accents = []
    for j in range(4):
        idx = np.arange(phase + j * period, len(onsets), 4 * period).astype(int)
        accents.append(onsets[idx].sum() if len(idx) else 0.0)
    first = phase + int(np.argmax(accents)) * period
    return Grid(bpm=float(b), downbeat=float(first / HOPS_PER_S), contrast=contrast, bar_known=False)


def _beat_phase(g: Grid) -> float:
    """Seconds to the first beat of `g`'s comb (any beat, not the bar)."""
    return g.downbeat % g.beat


def first_strong_beat(onsets: np.ndarray, g: Grid) -> Optional[float]:
    """Seconds to the first beat of the comb where the beat has come in: the
    first tooth well above the noise, with two of the next three as strong.
    A dance record starts its beat on a downbeat, so this is bar one."""
    P = g.beat * HOPS_PER_S
    teeth = np.arange(_beat_phase(g) * HOPS_PER_S, len(onsets) - 2, P)
    if len(teeth) < 8:
        return None
    h = np.array([onsets[max(0, int(t) - 2):int(t) + 3].max() for t in teeth])
    floor = 0.35 * np.percentile(h, 75)
    strong = h > floor
    for k in range(len(teeth) - 3):
        if strong[k] and strong[k + 1:k + 4].sum() >= 2:
            return float(teeth[k] / HOPS_PER_S)
    return None


#: The bar count from the record's first beat is trusted only when the beats
#: between come out this close to a whole number.
COUNT_SLACK = 0.25


def _window(path: str, start: float, seconds: float) -> np.ndarray:
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", str(seconds),
            "-i", path, "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"]
    raw = subprocess.run(args, capture_output=True, timeout=60).stdout
    return onset_curve(np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0)


# ── Beats from Essentia ──────────────────────────────────────────────
# The grids below come from the rise in energy under 160 Hz. On real records
# that follows the bassline as much as the kick, and its phase wandered by up
# to half a beat from one stretch of a record to the next: replayed blends had
# their kicks 30–180 ms apart. Essentia's beat tracker (run by
# tools/maintenance/beat_ticks.py under the system Python, cached per record)
# holds within ~4–8 ms; where a record has its ticks, a grid's tempo and phase
# are taken from them. The onset grid still decides how steady the beat is and
# which beat is bar one.

TICKS_DIR = Path(__file__).resolve().parents[2] / "memory" / "records" / "ticks"
TICKS_TOOL = Path(__file__).resolve().parents[2] / "tools" / "maintenance" / "beat_ticks.py"


def _ticks_path(path: str) -> Path:
    return TICKS_DIR / (hashlib.sha1(path.encode("utf-8")).hexdigest()[:16] + ".json")


def _audio_identity(path: str, *, refresh: bool = False) -> Optional[str]:
    from utils.audio.library import audio_signature
    return audio_signature(path, refresh=refresh)


def _valid_tick_array(value) -> Optional[np.ndarray]:
    """A cached phase must be a finite, strictly increasing one-dimensional beat list."""
    try:
        ticks = np.asarray(value, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return None
    if (ticks.ndim != 1 or len(ticks) < 16 or not np.all(np.isfinite(ticks))
            or np.any(np.diff(ticks) <= 0)):
        return None
    return ticks


@functools.lru_cache(maxsize=512)
def _read_ticks(cache: str, identity: str, cache_mtime_ns: int,
                target_bpm: Optional[float] = None) -> Optional[tuple[np.ndarray, Optional[np.ndarray]]]:
    """Read complete tick candidates only for the audio identity and requested fold target."""
    try:
        data = json.loads(Path(cache).read_text(encoding="utf-8"))
        if data.get("audio_signature") != identity or "alternate_ticks" not in data:
            return None
        if target_bpm is not None:
            stored_target = data.get("target_bpm")
            if stored_target is None or round(float(stored_target), 3) != target_bpm:
                return None
        ticks = _valid_tick_array(data["ticks"])
        if ticks is None:
            return None
        alternate_raw = data["alternate_ticks"]
        alternate = None if alternate_raw is None else _valid_tick_array(alternate_raw)
        if alternate_raw is not None and alternate is None:
            return None
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None
    return ticks, alternate


def _tick_candidates(path: str, bpm: Optional[float] = None):
    """Read cached tick candidates for one unchanged audio identity and target BPM."""
    identity = _audio_identity(path)
    if identity is None:
        return None
    target_bpm = round(float(bpm), 3) if bpm else None
    cache = _ticks_path(path)
    try:
        cache_mtime_ns = cache.stat().st_mtime_ns
    except OSError:
        return None
    cached = _read_ticks(str(cache), identity, cache_mtime_ns, target_bpm)
    if cached is None or _audio_identity(path) != identity:
        return None
    return identity, cached


def ticks_available(path: str, bpm: Optional[float] = None) -> bool:
    """Whether target-matched tick data exists, without choosing a beat phase."""
    return _tick_candidates(path, bpm) is not None


def ticks_for(path: str, bpm: Optional[float] = None, *,
              near: Optional[float] = None) -> Optional[np.ndarray]:
    """Ticks for this audio/target, selected against a local onset-grid phase.

    A double-tempo cache has two plausible phases. It is never returned without
    a local grid hint, and ties fall back to the conservative onset-derived grid.
    """
    candidates = _tick_candidates(path, bpm)
    if candidates is None:
        return None
    identity, (ticks, alternate) = candidates
    if alternate is not None:
        if near is None:
            return None
        primary_distance = float(np.min(np.abs(ticks - near)))
        alternate_distance = float(np.min(np.abs(alternate - near)))
        expected_beat = 60.0 / round(float(bpm), 3) if bpm else float(np.median(np.diff(ticks)))
        ambiguity_margin = max(0.002, 0.05 * expected_beat)
        if abs(primary_distance - alternate_distance) <= ambiguity_margin:
            return None
        if alternate_distance < primary_distance:
            ticks = alternate
    return ticks if _audio_identity(path) == identity else None


#: A Python with Essentia of its own, kept out of the bot's venv (its wheel
#: brings its own numpy). The system Python had it until it moved to 3.14.
ESSENTIA_VENV_PYTHON = Path(__file__).resolve().parents[2] / ".venv" / "essentia" / "bin" / "python3"


def ticks_python() -> str:
    """The interpreter beat_ticks.py runs under: KAIA_TICKS_PYTHON, else the
    project's Essentia venv (.venv/essentia), else the system Python."""
    chosen = os.environ.get("KAIA_TICKS_PYTHON", "")
    if chosen and os.path.exists(chosen):
        return chosen
    if ESSENTIA_VENV_PYTHON.exists():
        return str(ESSENTIA_VENV_PYTHON)
    return "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else "python3"


def ensure_ticks(path: str, bpm: Optional[float]) -> bool:
    """Find ticks for this audio and catalog BPM if that cache is absent (~2–3 s).
    Runs beat_ticks.py under `ticks_python()`. Blocking: call it off the voice thread."""
    if ticks_available(path, bpm):
        return True
    try:
        from utils.infrastructure.monitoring.telemetry_paths import is_test_run
        if is_test_run() or not os.path.isfile(path) or not TICKS_TOOL.is_file():
            return False
        py = ticks_python()
        subprocess.run([py, str(TICKS_TOOL)] + (["--bpm", f"{bpm:g}"] if bpm else []) + [path],
                       capture_output=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        return False
    return ticks_available(path, bpm)


def even_ticks(ticks: np.ndarray, beat: float) -> np.ndarray:
    """The tracked beats with the missed ones filled in and the added ones left
    out, so that counting them counts beats: a tracker that loses its place in a
    breakdown puts every bar after it on the wrong beat."""
    t = np.asarray(ticks, dtype=np.float64)
    if len(t) < 2 or beat <= 0:
        return t
    out = [float(t[0])]
    for x in t[1:]:
        n = int(round((float(x) - out[-1]) / beat))
        if n < 1:
            continue
        last = out[-1]
        out += [last + (float(x) - last) * k / n for k in range(1, n)]
        out.append(float(x))
    return np.asarray(out)


def _on_steady(g: Grid, steady, anchor: Optional[Grid]) -> Grid:
    """`g` on the record's own fixed grid (`steadygrid`): beats, bars and phrases
    counted on it. Bar one is the bar line nearest the first strong beat, on a
    four-bar phrase where the record's phrases are plain."""
    t = np.maximum(0.0, steady.first + steady.beat * np.arange(steady.beats))

    def bar_index(own: float) -> int:
        k = int(round((own - steady.first) / steady.beat))
        if steady.bar is not None:
            k += (steady.bar - k + 2) % 4 - 2
        while k < 0:
            k += 4
        return min(k, steady.beats - 1)

    if anchor is not None and anchor.bar_tick is not None:
        one = anchor.bar_tick
        k = int(round((g.downbeat - steady.first) / steady.beat))
        k += (one - k) % 4
        while k >= steady.beats:
            k -= 4
    else:
        one = k = bar_index(g.downbeat)
        if steady.phrase is not None and k + (steady.phrase - k) % 16 < steady.beats - 64:
            one = k = k + (steady.phrase - k) % 16
    return Grid(60.0 / steady.beat, float(t[k]), g.contrast, True, (k - one) // 4, ticks=t, bar_tick=one)


def _snap(g: Optional[Grid], path: str, anchor: Optional[Grid] = None,
          target_bpm: Optional[float] = None) -> Optional[Grid]:
    """Snap a local grid to ticks folded for the original catalog BPM."""
    if g is None:
        return None
    from utils.audio import steadygrid
    t = ticks_for(path, target_bpm, near=g.downbeat)
    steady = steadygrid.constant(path, target_bpm, t)
    if steady is not None and 0.85 < (60.0 / steady.beat) / g.bpm < 1.18:
        return _on_steady(g, steady, anchor)
    if t is None:
        return g
    beat = Grid(g.bpm, g.downbeat, g.contrast, ticks=t).local_beat()
    if beat <= 0 or not 0.85 < (60.0 / beat) / g.bpm < 1.18:
        return g
    t = even_ticks(t, beat)
    k = int(np.argmin(np.abs(t - g.downbeat)))
    # Bar one on the ticks: here if this grid's downbeat is a counted bar (or
    # it is the record's opening, where bar one is its first strong beat),
    # else the opening's, carried on the same ticks.
    if g.bar_known or anchor is None or anchor.bar_tick is None:
        bar_tick = k - 4 * int(g.bar0) if g.bar_known else k
        bar_tick = bar_tick % 4 if bar_tick < 0 else bar_tick
    else:
        bar_tick = anchor.bar_tick
    return Grid(60.0 / beat, float(t[k]), g.contrast, g.bar_known, g.bar0, ticks=t, bar_tick=bar_tick)


def grid_at(path: str, bpm: Optional[float], start: float = 0.0, seconds: float = 40.0,
            anchor: Optional[Grid] = None) -> Optional[Grid]:
    """Read a local beat grid only while the source audio remains unchanged."""
    identity = _audio_identity(path)
    if identity is None:
        return None
    grid = _grid_at(path, bpm, start, seconds, anchor)
    result = _snap(grid, path, anchor, bpm)
    return result if _audio_identity(path, refresh=True) == identity else None


def grid_for(path: str, bpm: Optional[float], seconds: float = 60.0) -> Optional[Grid]:
    """The opening grid, tick-snapped and keyed to the current audio identity."""
    identity = _audio_identity(path)
    if identity is None:
        return None
    grid = _grid_for(path, bpm, seconds)
    result = _snap(grid, path, target_bpm=bpm)
    return result if _audio_identity(path) == identity else None



def _grid_at(path: str, bpm: Optional[float], start: float = 0.0, seconds: float = 40.0,
             anchor: Optional[Grid] = None) -> Optional[Grid]:
    """The beat grid round one stretch of a record — wherever it is being
    mixed out of — with `downbeat` a bar start in seconds from the record's
    start. The beat is read locally because a record's phase does not hold
    end to end (breakdowns, live drums). The bar is counted: beats from
    `anchor` (the record's `grid_for`, whose downbeat is its first beat) to
    here, whole bars of four. None if the beat there is not clear enough to
    mix on; `bar_known` False if the count does not come out whole."""
    if not bpm:
        return None
    start = max(0.0, start)
    try:
        g = find_grid(_window(path, start, seconds), bpm)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not g or g.contrast < MIN_CONTRAST:
        return None
    here = start + _beat_phase(g)                      # a beat, absolute
    if anchor is None or not anchor.bar_known:
        return Grid(g.bpm, start + g.downbeat, g.contrast, bar_known=False)
    beat = 120.0 / (g.bpm + anchor.bpm)                # the mean beat over the span
    n = (here - anchor.downbeat) / beat
    if abs(n - round(n)) > COUNT_SLACK:
        return Grid(g.bpm, start + g.downbeat, g.contrast, bar_known=False)
    to_bar = (-int(round(n))) % 4
    return Grid(g.bpm, here + to_bar * g.beat, g.contrast, bar_known=True,
                bar0=(int(round(n)) + to_bar) // 4)


@functools.lru_cache(maxsize=128)
def _grid_for_cached(path: str, bpm: Optional[float], seconds: float, identity: str) -> Optional[Grid]:
    """The opening grid, keyed by the record's complete audio identity."""
    if not bpm:
        return None
    try:
        onsets = _window(path, 0.0, seconds)
        g = find_grid(onsets, bpm)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not g or g.contrast < MIN_CONTRAST:
        return None
    first = first_strong_beat(onsets, g)
    if first is None:
        result = Grid(g.bpm, g.downbeat, g.contrast, bar_known=False)
        return result if _audio_identity(path, refresh=True) == identity else None
    contrast = g.contrast
    if first > 3.0:
        # A blend starts the record at its first beat, so its steadiness is
        # measured from there: a beatless intro in the window read as a loose
        # beat (2.2, 3.0) on records whose beat is steady once it starts.
        try:
            g2 = find_grid(_window(path, first, 45.0), g.bpm)
            if g2 is not None:
                contrast = max(contrast, g2.contrast)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    result = Grid(g.bpm, first, contrast, bar_known=True)
    return result if _audio_identity(path, refresh=True) == identity else None


def _grid_for(path: str, bpm: Optional[float], seconds: float = 60.0) -> Optional[Grid]:
    identity = _audio_identity(path)
    return _grid_for_cached(path, bpm, seconds, identity) if identity else None


setattr(_grid_for, "cache_clear", _grid_for_cached.cache_clear)
setattr(_grid_for, "cache_info", _grid_for_cached.cache_info)
setattr(grid_for, "cache_clear", _grid_for_cached.cache_clear)
setattr(grid_for, "cache_info", _grid_for_cached.cache_info)


@functools.lru_cache(maxsize=256)
def _first_sound_cached(path: str, threshold_db: float, identity: str) -> float:
    """Seconds to the first moment the record is audible (Mixxx uses the
    first point over -60 dBFS; -45 skips encoder noise and room tone). A
    record started from its first sample brought its silence in with it."""
    try:
        args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-t", "30", "-i", path,
                "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"]
        a = np.frombuffer(subprocess.run(args, capture_output=True, timeout=30).stdout, dtype=np.int16)
    except (OSError, subprocess.SubprocessError):
        return 0.0
    n = len(a) // 400                                   # 50 ms frames
    if n == 0:
        return 0.0
    rms = np.sqrt(np.mean(a[: n * 400].astype(np.float32).reshape(n, 400) ** 2, axis=1))
    loud = np.flatnonzero(rms > 32768 * 10 ** (threshold_db / 20))
    result = float(max(0.0, loud[0] * 0.05 - 0.05)) if len(loud) else 0.0
    return result if _audio_identity(path, refresh=True) == identity else 0.0


def first_sound(path: str, threshold_db: float = -45.0) -> float:
    identity = _audio_identity(path)
    return _first_sound_cached(path, threshold_db, identity) if identity else 0.0


setattr(first_sound, "cache_clear", _first_sound_cached.cache_clear)
setattr(first_sound, "cache_info", _first_sound_cached.cache_info)


@functools.lru_cache(maxsize=256)
def _bass_entry_cached(path: str, bpm: Optional[float], bars: int, identity: str) -> Optional[int]:
    """The bar (counted from bar one, 0-based) where the record's bassline
    comes in: the first bar whose sub-bass (under 100 Hz) reaches 60% of its
    usual level over the opening and holds for three of the next four. A dance
    record's intro carries kick and percussion with the bassline held back for
    8, 16 or 32 bars, so the result is snapped to a four-bar phrase when within
    a bar of one. None if the record has no counted bar one or no bassline in
    its first `bars` bars."""
    g = grid_for(path, bpm)
    if g is None or not g.bar_known:
        return None
    bar = 4 * g.beat
    try:
        raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{g.downbeat:.3f}",
                              "-t", f"{bars * bar:.2f}", "-i", path, "-ac", "1", "-ar", str(RATE),
                              "-f", "s16le", "pipe:1"], capture_output=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if len(raw) < 2 * RATE * 8 * bar:                       # under eight bars decoded
        return None
    from scipy.signal import butter, sosfilt
    x = sosfilt(butter(4, 100, btype="low", fs=RATE, output="sos"),
                np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0)
    n = int(bar * RATE)
    count = len(x) // n
    if count < 8:
        return None
    rms = np.sqrt(np.mean(x[: count * n].reshape(count, n) ** 2, axis=1))
    on = rms >= 0.6 * np.percentile(rms, 75)
    for k in range(count - 4):
        if on[k] and on[k + 1:k + 5].sum() >= 3:
            near = int(round(k / 4)) * 4
            result = near if abs(near - k) <= 1 else k
            return result if _audio_identity(path, refresh=True) == identity else None
    return None


def bass_entry(path: str, bpm: Optional[float], bars: int = 64) -> Optional[int]:
    identity = _audio_identity(path)
    return _bass_entry_cached(path, bpm, bars, identity) if identity else None


setattr(bass_entry, "cache_clear", _bass_entry_cached.cache_clear)
setattr(bass_entry, "cache_info", _bass_entry_cached.cache_info)


@functools.lru_cache(maxsize=128)
def _last_strong_beat_cached(path: str, bpm: Optional[float], duration: float, tail: float,
                             identity: str) -> Optional[float]:
    """Seconds (own time) of the record's last strong beat: where its music
    ends, before a beatless outro, a fade or trailing silence. DJ software
    mixes out at the outro, not at the end of the file; blending over a fade
    hands the bass swap to nothing. None if no beat is clear in the tail."""
    if not bpm or not duration:
        return None
    start = max(0.0, duration - tail)
    try:
        onsets = _window(path, start, tail)
        g = find_grid(onsets, bpm)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not g or g.contrast < MIN_CONTRAST:
        return None
    P = g.beat * HOPS_PER_S
    teeth = np.arange(_beat_phase(g) * HOPS_PER_S, len(onsets) - 2, P)
    if len(teeth) < 8:
        return None
    h = np.array([onsets[max(0, int(t) - 2):int(t) + 3].max() for t in teeth])
    strong = h > 0.35 * np.percentile(h, 75)
    for k in range(len(teeth) - 1, 2, -1):
        if strong[k] and strong[k - 3:k].sum() >= 2:
            result = float(start + teeth[k] / HOPS_PER_S)
            return result if _audio_identity(path, refresh=True) == identity else None
    return None


def last_strong_beat(path: str, bpm: Optional[float], duration: float, tail: float = 120.0) -> Optional[float]:
    identity = _audio_identity(path)
    return _last_strong_beat_cached(path, bpm, duration, tail, identity) if identity else None


setattr(last_strong_beat, "cache_clear", _last_strong_beat_cached.cache_clear)
setattr(last_strong_beat, "cache_info", _last_strong_beat_cached.cache_info)


#: Where a record's drive is read: shares of its length, each for DRIVE_WINDOW_S.
DRIVE_AT = (0.2, 0.35, 0.5, 0.65, 0.8)
DRIVE_WINDOW_S = 20.0
_DRIVE_RATE, _DRIVE_N, _DRIVE_HOP = 22050, 2048, 512


def drive_of(samples: np.ndarray, bpm: float, rate: int = _DRIVE_RATE) -> Optional[float]:
    """How strongly a stretch of sound repeats with its beat: the full-band
    spectral flux's autocorrelation one beat on or two (a half-time feel),
    whichever is stronger, each at its nearest three lags."""
    if bpm <= 0 or len(samples) < _DRIVE_N * 4:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(samples, _DRIVE_N)[::_DRIVE_HOP] * np.hanning(_DRIVE_N)
    level = np.log1p(np.abs(np.fft.rfft(frames, axis=1)) * 10.0)
    flux = np.maximum(0.0, np.diff(level, axis=0)).sum(axis=1)
    # Smoothed over three frames: a beat is rarely a whole number of frames, and
    # sharp onsets a frame either side of the lag would read as no repeat.
    flux = np.convolve(flux, (0.25, 0.5, 0.25), mode="same")
    o = flux - flux.mean()
    energy = float(np.dot(o, o))
    beat = 60.0 / bpm * rate / _DRIVE_HOP
    if energy <= 0 or 2 * beat + 2 >= len(o):
        return None
    best = -1.0
    for k in (1, 2):
        for lag in range(int(round(k * beat)) - 1, int(round(k * beat)) + 2):
            if lag > 0:
                best = max(best, float(np.dot(o[:-lag], o[lag:])) / energy)
    return best


@functools.lru_cache(maxsize=1024)
def _drive_cached(path: str, bpm: float, duration: float, identity: str) -> Optional[float]:
    """A record's drive (`drive_of`), averaged over DRIVE_AT of its length:
    0.7–0.9 for a programmed or tight four to the floor, 0.3–0.4 for a band
    whose drums sit under strummed guitars and a voice. Two records that lock
    can be far apart in it: the kicks line up and the groove falls away."""
    values = []
    for share in DRIVE_AT:
        start = max(0.0, duration * share - DRIVE_WINDOW_S / 2)
        try:
            raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{start:.2f}",
                                  "-t", f"{DRIVE_WINDOW_S:.1f}", "-i", path, "-ac", "1", "-ar", str(_DRIVE_RATE),
                                  "-f", "s16le", "pipe:1"], capture_output=True, timeout=60).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        v = drive_of(np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0, bpm)
        if v is not None:
            values.append(v)
    if len(values) < 3:
        return None
    result = round(float(np.mean(values)), 3)
    return result if _audio_identity(path, refresh=True) == identity else None


def drive(path: str, bpm: Optional[float], duration: Optional[float]) -> Optional[float]:
    """A record's drive, or None when its tempo or length is not known or too
    little of it decodes. Decodes 100 s of it: background planning only."""
    if not bpm or not duration or duration < 60.0:
        return None
    identity = _audio_identity(path)
    return _drive_cached(path, float(bpm), round(float(duration), 1), identity) if identity else None


def _decode_stretched(path: str, start: float, seconds: float, ratio: float) -> np.ndarray:
    """`seconds` of a record as played at `ratio`, from `start` seconds of its own time."""
    af = stretch_filter(ratio) or "anull"
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{max(0.0, start):.3f}",
            "-t", f"{seconds * ratio:.3f}", "-i", path, "-af", af, "-ac", "1", "-ar", str(RATE),
            "-f", "s16le", "pipe:1"]
    raw = subprocess.run(args, capture_output=True, timeout=60).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def fine_offset(out_path: str, out_ratio: float, out_at: float, in_path: str, in_ratio: float,
                in_at: float, beat: float, seconds: float = 12.0) -> Optional[float]:
    """How far to move the incoming record so its kicks fall on the outgoing
    record's, by cross-correlating their low-end onsets over the blend.

    `out_at` / `in_at` are where each is planned to be (seconds as played)
    at the same instant. Returns the correction in seconds (positive: start the
    incoming later), searched within half a beat, or None if neither record
    has a clear enough kick there to say."""
    try:
        a = onset_curve(_decode_stretched(out_path, out_at * out_ratio, seconds, out_ratio), FINE_HOP)
        b = onset_curve(_decode_stretched(in_path, in_at * in_ratio, seconds, in_ratio), FINE_HOP)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    rate = RATE / FINE_HOP
    n = min(len(a), len(b))
    if n < rate * 4:
        return None
    # A short smear, so a kick that is a hop early still meets its partner.
    k = np.hanning(7)
    a, b = np.convolve(a[:n], k, "same"), np.convolve(b[:n], k, "same")
    a, b = a - a.mean(), b - b.mean()
    reach = int(beat / 2 * rate)
    lags = np.arange(-reach, reach + 1)
    cc = np.array([np.dot(a[max(0, l):n - max(0, -l)], b[max(0, -l):n - max(0, l)]) for l in lags])
    best = int(np.argmax(cc))
    if cc[best] <= 0 or cc[best] < 1.5 * np.median(np.abs(cc)):
        return None
    frac = 0.0
    if 0 < best < len(cc) - 1:
        l, c, r = cc[best - 1], cc[best], cc[best + 1]
        d = l - 2 * c + r
        frac = 0.5 * (l - r) / d if d else 0.0
    # Lag l: incoming onset at hop i matches outgoing at hop i + l, so the
    # incoming must start l hops later.
    return float((lags[best] + frac) / rate)
