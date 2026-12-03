"""The beat grid of a record made to a fixed tempo, read off the whole record.

Most of what is mixed was made on a computer: one tempo to the third decimal,
every kick on one straight grid from the first beat to the last. A beat tracker
does not know that. It quantises to its ~11.6 ms hop, loses its place in
breakdowns, comes back half a beat away, and settles on the off-beat hats as
readily as on the kick — so bars counted on its beats were the wrong bars for
about a third of the crate, and tempos read through them were up to 0.3% out.

Where the attacks of the whole record agree on one tempo (`constant`), the grid
is that tempo: the phase the attacks fall on, the half of the beat the kick is
in (every band's vote, 16 bars at a time), and the beat of the bar the record
changes on — its arrangement's own bar lines. Anything else (live drums, vinyl,
a tempo that moves) is left to the tracker. CPU only, ~0.3 s a record.
"""
from __future__ import annotations

import functools
import subprocess
from dataclasses import dataclass
from typing import Optional

import numpy as np

#: How far from the catalog's tempo the record's own is looked for.
SPAN = 0.02
#: How well the whole record's attacks must agree on one tempo, and how far the
#: 8 s pieces of it may typically sit from that grid.
COHERENT = 0.4
WOBBLE_S = 0.012
#: 16-bar stretches' votes for the kick being on this half of the beat (over 0)
#: or the other: under SIDE_CLEAR either way, the tracker's beats decide.
SIDE_CLEAR = 1.0
#: The beat of the bar (and bar of the phrase) the record changes on is believed
#: when it beats the next best by this much; else its first strong beat is bar
#: one. Estimated from each half of a record alone, 0.89 agree at this margin.
BAR_CLEAR = 1.5
PHRASE_BARS = 8
#: The biggest change in the record must be at least this plain (spreads, over
#: three windows): under it what is measured is noise.
PLAIN_CHANGE = 1.0
MIN_BEATS = 96


@dataclass(frozen=True)
class Steady:
    beat: float                 # seconds
    first: float                # the first beat's time
    beats: int                  # in the record
    coherence: float
    bar: Optional[int]          # beat number (from `first`) mod 4 a bar starts on, if clear
    phrase: Optional[int]       # beat number mod 4 * PHRASE_BARS a phrase starts on, if clear


def tempo(attacks: np.ndarray, rate: float, beat0: float) -> Optional[tuple]:
    """(beat, phase of the half-beat grid, coherence, wobble seconds) of the
    attacks' sum, near `beat0`."""
    x = np.asarray(attacks, dtype=np.float64)
    block = int(rate)
    m = len(x) // block
    if m < 32 or beat0 <= 0:
        return None
    f0 = 2.0 / beat0
    t = np.arange(m * block) / rate
    z = (x[:m * block] * np.exp(-2j * np.pi * f0 * t)).reshape(m, block).mean(axis=1)
    piece = 8
    mm = m // piece
    z = z[:mm * piece]
    # Loud passages must not outvote quiet ones: each 8 s counts about the same.
    size = np.abs(z).reshape(mm, piece).mean(axis=1).repeat(piece)
    u = z / np.maximum(size, np.median(size) * 0.5 + 1e-12)
    n = 1 << int(np.ceil(np.log2(m * 64)))
    spectrum = np.abs(np.fft.fft(u, n)) / (np.abs(u).sum() + 1e-12)
    freq = np.fft.fftfreq(n, block / rate)
    near = np.where(np.abs(freq) <= SPAN * f0)[0]
    k = near[int(np.argmax(spectrum[near]))]
    f = f0 + float(freq[k])
    turn = u * np.exp(-2j * np.pi * float(freq[k]) * np.arange(len(u)) * (block / rate))
    angle = float(np.angle(turn.sum()))
    pieces = turn.reshape(mm, piece).sum(axis=1)
    heard = np.abs(pieces) > 0.4 * np.abs(u).reshape(mm, piece).sum(axis=1)
    off = np.angle(pieces[heard] * np.exp(-1j * angle)) / (2 * np.pi * f)
    wobble = float(np.median(np.abs(off - np.median(off)))) if len(off) else 1.0
    # The block's centre is where its phase was measured.
    beat = 2.0 / f
    phase = -angle / (2 * np.pi * f)
    return beat, phase % (beat / 2), float(spectrum[k]), wobble


def _folded(env: np.ndarray, bins: np.ndarray, n: int) -> np.ndarray:
    return np.bincount(bins, env, minlength=n) / np.maximum(1, np.bincount(bins, minlength=n))


def kick_side(kick: np.ndarray, boom: np.ndarray, attack: np.ndarray, rate: float, first: float, beat: float) -> float:
    """Over 0: the kick is on the beats from `first`; under 0: halfway between.
    The median over 16-bar stretches with a low end of five votes: the boom after
    the beat, its rise, and the attack in each band. An off-beat bassline or hat
    carries one or two of them, the kick all."""
    n = min(len(kick), len(boom), attack.shape[1])
    x = (np.arange(n) / rate - first) / beat
    level = float(boom[:n].mean())
    on, off, e = [18, 19, 0, 1, 2], [8, 9, 10, 11, 12], 0.02
    votes = []
    for w in range(int(x[-1] // 64) + 1):
        a, b = np.searchsorted(x, (w * 64, (w + 1) * 64))
        if b - a < 8 * rate:
            continue
        bins = ((x[a:b] % 1.0) * 20).astype(int) % 20
        low = _folded(boom[a:b], bins, 20)
        if float(low.mean()) < 0.5 * level:
            continue
        low = low - low.min()
        pairs = [(low[:7].mean() + e, low[10:17].mean() + e)]
        rise = _folded(kick[a:b], bins, 20)
        pairs.append((rise[on].max() + 1e-3, rise[off].max() + 1e-3))
        for band in attack:
            v = _folded(band[a:b], bins, 20)
            pairs.append((v[on].max() + e, v[off].max() + e))
        votes.append(sum(float(np.clip(np.log(p / q), -1.5, 1.5)) for p, q in pairs))
    return float(np.median(votes)) if votes else 0.0


def changes(boom: np.ndarray, attack: np.ndarray, rate: float, first: float, beat: float) -> np.ndarray:
    """Per beat, how much the record changes there (0 where a neighbouring beat
    is a bigger change): the level and attacks on and off the beat, the 2, 4 and
    8 beats before against those after."""
    n = min(len(boom), attack.shape[1])
    x = (np.arange(n) / rate - first) / beat + 0.08
    i = np.floor(x).astype(int)
    nb = int(i.max())
    rows = []
    for part in ((x - i) < 0.28, (x - i) >= 0.28):
        m = part & (i >= 0)
        for env in (boom[:n], *attack[:, :n]):
            v = (np.bincount(i[m], env[m], minlength=nb + 1) / np.maximum(1, np.bincount(i[m], minlength=nb + 1)))[:nb]
            # In units of its own spread, but never of a spread that is nothing:
            # a record that never changes has no bar lines to read.
            rows.append(v / max(float(v.std()), 0.2 * float(v.mean()) + 1e-9))
    f = np.asarray(rows)
    c = np.concatenate([np.zeros((len(f), 1)), np.cumsum(f, axis=1)], axis=1)
    b = np.arange(nb)
    total = np.zeros(nb)
    for w in (2, 4, 8):
        lo, hi = np.maximum(0, b - w), np.minimum(nb, b + w)
        before = (c[:, b] - c[:, lo]) / np.maximum(1, b - lo)
        after = (c[:, hi] - c[:, b]) / np.maximum(1, hi - b)
        total += np.abs(after - before).mean(axis=0)
    top = np.array([total[max(0, k - 3):k + 4].max() for k in range(nb)]) if nb else total
    peaks = np.where(total >= top, total, 0.0)
    peaks[:4] = 0.0                                  # where it starts and ends is not a change in it
    peaks[-4:] = 0.0
    return peaks


def bar_lines(change: np.ndarray) -> tuple:
    """(beat of the bar, beat of the phrase) the record changes on, each None
    where nothing stands out."""
    q = change ** 2
    by_bar = np.array([q[k::4].sum() for k in range(4)])
    order = np.sort(by_bar)
    if not len(change) or float(change.max()) < PLAIN_CHANGE or order[-1] < BAR_CLEAR * order[-2]:
        return None, None
    bar = int(by_bar.argmax())
    long = 4 * PHRASE_BARS
    by_phrase = np.array([q[bar + 4 * k::long].sum() + 0.5 * q[(bar + 4 * k) % (long // 2)::long // 2].sum()
                          for k in range(PHRASE_BARS)])
    order = np.sort(by_phrase)
    phrase = bar + 4 * int(by_phrase.argmax()) if order[-1] >= BAR_CLEAR * order[-2] else None
    return bar, phrase


def read(kick: np.ndarray, boom: np.ndarray, attack: np.ndarray, rate: float, beat0: float,
         ticks: Optional[np.ndarray] = None) -> Optional[Steady]:
    """The steady grid of a record's envelopes (`mixcheck.envelope`), or None.
    `ticks` (tracked beats) settle which half of the beat the kick is in where
    the sound does not."""
    total = attack.sum(axis=0)
    found = tempo(total, rate, beat0)
    if found is None:
        return None
    beat, phase, coherence, wobble = found
    if coherence < COHERENT or wobble > WOBBLE_S:
        return None
    side = kick_side(kick, boom, attack, rate, phase, beat)
    if abs(side) < SIDE_CLEAR:
        if ticks is None or len(ticks) < 32:
            return None
        side = float(np.cos(2 * np.pi * (np.asarray(ticks) - phase) / beat).sum())
    if side < 0:
        phase += beat / 2
    # Onto the attack itself: the sharpest rise within an eighth of a beat.
    n = attack.shape[1]
    bins = 400
    fold = _folded(total, (((np.arange(n) / rate - phase) / beat) % 1.0 * bins).astype(int) % bins, bins)
    fold = np.convolve(np.concatenate([fold[-8:], fold, fold[:8]]), np.hanning(9) / np.hanning(9).sum(), "same")[8:-8]
    reach = bins // 10
    near = np.arange(-reach, reach + 1)
    phase += float(near[int(np.argmax(fold[near % bins]))]) / bins * beat
    first = phase % beat
    if first > 0.9 * beat:                           # the beat the record opens on, a few ms before its first sample
        first -= beat
    beats = int((n / rate - first) / beat)
    if beats < MIN_BEATS:
        return None
    bar, phrase = bar_lines(changes(boom, attack, rate, first, beat))
    return Steady(beat, first, beats, coherence, bar, phrase)


@functools.lru_cache(maxsize=1024)
def _constant(path: str, bpm: float, identity: str, ticks: Optional[bytes]) -> Optional[Steady]:
    from utils.audio import mixcheck
    kick, boom, attack = (mixcheck.envelope(path, band) for band in ("kick", "boom", "attack"))
    if kick is None or boom is None or attack is None:
        return None
    return read(kick, boom, attack, mixcheck.ENV_RATE, 60.0 / bpm,
                None if ticks is None else np.frombuffer(ticks, dtype=np.float64))


def constant(path: str, bpm: Optional[float], ticks: Optional[np.ndarray] = None) -> Optional[Steady]:
    """The record's steady grid, keyed by its audio; None where it has none."""
    from utils.audio import beatgrid
    identity = beatgrid._audio_identity(path)
    if identity is None or not bpm or bpm <= 0:
        return None
    try:
        found = _constant(path, round(float(bpm), 3), identity, None)
        if found is None and ticks is not None:
            found = _constant(path, round(float(bpm), 3), identity, np.asarray(ticks, dtype=np.float64).tobytes())
        return found
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
