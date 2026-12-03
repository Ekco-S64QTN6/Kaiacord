"""Whether a planned blend locks, measured on the two records themselves.

Every other part of the planner predicts: a bar counted on tracked ticks from
bar one, a tempo fitted through them, a drift extrapolated from the fit. A
tick inserted or dropped in a breakdown, a tracker that sits early on one
record and late on another, a tempo that moves — each leaves the prediction
confident and the kicks apart, and nothing noticed until it was heard.

This is the ear. Where each record's sounds start (its attacks, in three bands,
at ~2 ms) is computed once and cached; a blend is laid out on the played timeline
exactly as the mixer will play it — the outgoing at its ratio, the incoming from
its offset at its own — and, bar by bar through the whole overlap, the lag that
best lines the attacks up is measured. A blend whose beats sit together
in every bar it can hear is `locked`; one that drifts, flams or never agrees
is not, whatever the grids said.
"""
from __future__ import annotations

import hashlib
import os
import threading
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

from utils.audio.beatgrid import RATE

ENV_HOP = 22                                  # samples at 11025 Hz: ~2.0 ms
ENV_RATE = RATE / ENV_HOP
ENV_DIR = Path(__file__).resolve().parents[2] / "memory" / "records" / "env2"

#: A bar's beats are together when the lag is inside this; a flam starts to be
#: heard around 20 ms, and two kicks 30 ms apart are plainly two.
LOCK_S = 0.012
#: A bar is judged only when its lag is unambiguous: the best alignment beats
#: every alignment more than a sixteenth of a beat away by this factor. Two
#: records whose drums do not share a pulse (most pop, hip-hop and synthwave
#: pairs) peak anywhere and are judged nowhere — which is the verdict.
CONFIDENT = 1.4
#: Locked (or lockable by one shift): this share of the overlap's bars agree
#: on one lag, within AGREE_S of each other.
AGREE = 0.6
AGREE_S = 0.010
#: A record has no kick in a bar whose low-band onset energy is under this share
#: of its kick level (`kick_level`). Two beats can only flam where both have
#: one, and the lags measured in other bars are noise (they wander to the edge
#: of the search on a pad's swells), so those bars say nothing either way.
NO_KICK = 0.4
#: Bars that say nothing are not evidence. A blend is locked only where the two
#: beats are heard together: in at least this share of its bars, and never in
#: fewer than SHARED_BARS. Counting the silent ones as agreement made a record's
#: beatless tail the easiest place to "lock", and four records in ten of the
#: graph's pairs had never had two beats measured against each other.
SHARED_SHARE = 0.5
SHARED_BARS = 4


def shared_needed(total: int) -> int:
    import math
    return min(total, max(SHARED_BARS, math.ceil(SHARED_SHARE * total)))


#: How far either way a bar's alignment is searched, in beats. An off-beat
#: bassline half a beat away rises in the same band as the kick, and must never
#: be the alignment chosen.
REACH = 0.25
#: A blend whose bars agree on one lag is moved by it. A move this large (in
#: beats) is a different blend from the one planned, so it is made only on
#: strong evidence: FAR_AGREE of the bars where both records have a kick, and at
#: least FAR_BARS of them. One shared kick, or eleven bars of sixteen, can agree
#: on a far lag that is another hit of the groove, and the blend then flams.
FAR_MOVE = 0.18
FAR_AGREE = 0.8
FAR_BARS = 4
#: A lag at the edge of the search is not a measurement: the best alignment may
#: lie beyond it. Past this share of REACH no move is made.
EDGE = 0.9


def needed(n: int) -> int:
    """Bars that must agree out of `n` that can clash. A blend is searched for
    in many places, and on a short overlap noise agrees by chance (a random lag
    falls inside AGREE_S about one time in twelve): four bars must all agree,
    eight need six (so five and six must all agree, seven needs six), longer
    overlaps AGREE of them. Never more than there are."""
    import math
    agree = agree_share()
    return n if n <= 4 else min(n, max(6, math.ceil(agree * n))) if n <= 8 else math.ceil(agree * n)


_agree_share: Optional[float] = None


def agree_share() -> float:
    """AGREE, or `music.records_lock_agree` where set (read once per process).

    Ekco rated a blend locked on 11 of 16 bars "a little rough on the exit"
    (25 Nov); at 0.7 that one is refused, and 1,575 of the graph's 10,206 edges
    (15%) would no longer verify. A setting to try by ear, not a default."""
    global _agree_share
    if _agree_share is None:
        value = AGREE
        try:
            from utils.infrastructure.system.yaml_config import config
            value = float(config.get("music.records_lock_agree", AGREE) or AGREE)
        except Exception:
            pass
        _agree_share = min(0.95, max(0.5, value))
    return _agree_share


#: The second band listened to: claps, snares and hats (2–5 kHz). Where no
#: kick holds two records together, these are the rhythm that is heard, and a
#: bar with no kick on one side can still clash on them.
HITS_DIR = ENV_DIR.parent / "env_hits"


#: Where the sounds start: the rise of the kick's body and knock, the snare and
#: clap, and the hats, each against its own kind (`attack_envelope`). This is
#: what is lined up. The kick's low end is not: how it swells differs from one
#: kick to the next and with the bassline under it, and lining swells up put the
#: attacks more than 15 ms apart in a third of pairs — a flam, called locked.
#: The three bands above agree with each other to a few milliseconds.
ATTACK_DIR = ENV_DIR.parent / "env_attack"
ATTACK_BANDS = ((130, 400), (400, 2000), (2000, 5000))
#: How loud the low end is (the kick's boom), not where it rises: which half of
#: the beat the kick is in.
BOOM_DIR = ENV_DIR.parent / "env_boom"


def _cache_path(path: str, band: str = "kick") -> Path:
    # The array and its source identity live in one atomic NPZ. A separate
    # signature sidecar could be mismatched with the array if two background
    # workers replace the cache concurrently.
    from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
    folder = Path(telemetry_path(str({"kick": ENV_DIR, "hits": HITS_DIR, "attack": ATTACK_DIR, "boom": BOOM_DIR}[band])))
    return folder / (hashlib.sha1(path.encode("utf-8")).hexdigest()[:20] + ".v2.npz")


def _decode(path: str) -> np.ndarray:
    out = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-ac", "1",
                          "-ar", str(RATE), "-f", "s16le", "pipe:1"], capture_output=True, timeout=300)
    return np.frombuffer(out.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def kick_envelope(samples: np.ndarray) -> np.ndarray:
    """Rises in low-band power, at ENV_RATE. The power is smoothed below the
    bass's own frequencies (zero-phase, so it is not delayed) before it is
    differentiated: measured per 2 ms hop without that, the envelope followed
    each cycle of a 50 Hz kick and its derivative was ripple, not onsets."""
    from scipy.signal import butter, sosfiltfilt
    if len(samples) < RATE:
        return np.zeros(0)
    low = sosfiltfilt(butter(4, 150, btype="low", fs=RATE, output="sos"), samples)
    return _onsets(low)


def hits_envelope(samples: np.ndarray) -> np.ndarray:
    """Rises in 2–5 kHz power (claps, snares, hats), at ENV_RATE."""
    from scipy.signal import butter, sosfiltfilt
    if len(samples) < RATE:
        return np.zeros(0)
    return _onsets(sosfiltfilt(butter(4, [2000, 5000], btype="band", fs=RATE, output="sos"), samples))


def attack_envelope(samples: np.ndarray) -> np.ndarray:
    """(bands, n): the rises in each of ATTACK_BANDS at ENV_RATE, each in units
    of its own spread. The level is floored a tenth of the way up the band's
    loud passages, so a sound coming out of silence counts no more than the
    same sound over others."""
    from scipy.signal import butter, sosfiltfilt
    if len(samples) < RATE:
        return np.zeros((len(ATTACK_BANDS), 0))
    out = []
    smooth = butter(2, 60, btype="low", fs=RATE, output="sos")
    for lo, hi in ATTACK_BANDS:
        x = sosfiltfilt(butter(3, [lo, hi], btype="band", fs=RATE, output="sos"), samples)
        amp = np.sqrt(np.maximum(sosfiltfilt(smooth, x * x)[::ENV_HOP], 0.0))
        e = np.log(amp + 0.1 * float(np.percentile(amp, 95)) + 1e-6)
        rise = np.maximum(0.0, np.diff(e, prepend=e[0]))
        out.append(rise / (float(rise.std()) + 1e-9))
    return np.asarray(out, dtype=np.float32)


def boom_envelope(samples: np.ndarray) -> np.ndarray:
    """The level of the lowest octaves at ENV_RATE, in units of its own spread."""
    from scipy.signal import butter, sosfiltfilt
    if len(samples) < RATE:
        return np.zeros(0)
    low = sosfiltfilt(butter(3, [35, 110], btype="band", fs=RATE, output="sos"), samples)
    amp = np.sqrt(np.maximum(sosfiltfilt(butter(2, 25, btype="low", fs=RATE, output="sos"), low * low)[::ENV_HOP], 0.0))
    return (amp / (float(amp.std()) + 1e-9)).astype(np.float32)


def _onsets(band: np.ndarray) -> np.ndarray:
    from scipy.signal import butter, sosfiltfilt
    power = sosfiltfilt(butter(2, 30, btype="low", fs=RATE, output="sos"), band * band)
    e = np.log(np.maximum(power[::ENV_HOP], 1e-9))
    return np.maximum(0.0, np.diff(e, prepend=e[0])).astype(np.float32)


#: Envelopes held in memory, most recently used last: a search measures the
#: same two records dozens of times.
_MEM: dict = {}
MEM_RECORDS = 48


def envelope(path: str, band: str = "kick") -> Optional[np.ndarray]:
    """The record's onset envelope, cached against its complete audio identity.

    Identity checks are streamed on the planner/maintenance worker. No file
    hashing, decoding or disk access belongs in the audio-render callback.
    """
    from utils.audio.library import audio_signature

    signature = audio_signature(path)
    if signature is None:
        return None
    cache = _cache_path(path, band)
    held = _MEM.pop((path, band), None)
    if held is not None and held[0] == signature:
        _MEM[(path, band)] = held
        return held[1]
    try:
        if cache.exists():
            with np.load(cache) as saved:
                if str(saved["signature"].item()) == signature:
                    env = saved["env"].astype(np.float32)
                    if audio_signature(path, refresh=True) != signature:
                        return None
                    _MEM[(path, band)] = (signature, env)
                    while len(_MEM) > MEM_RECORDS:
                        _MEM.pop(next(iter(_MEM)))
                    return env
    except (OSError, ValueError, KeyError):
        pass
    try:
        samples = _decode(path)
        envs = {"kick": kick_envelope(samples), "hits": hits_envelope(samples), "attack": attack_envelope(samples),
                "boom": boom_envelope(samples)}
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if len(envs["kick"]) < ENV_RATE * 10 or audio_signature(path, refresh=True) != signature:
        return None
    for b, env in envs.items():
        c = _cache_path(path, b)
        try:
            c.parent.mkdir(parents=True, exist_ok=True)
            tmp = c.with_name(f".{c.stem}.{os.getpid()}.{threading.get_ident()}.tmp.npz")
            np.savez(tmp, env=env.astype(np.float16), signature=np.asarray(signature))
            os.replace(tmp, c)
        except OSError:
            pass
    result = envs[band].astype(np.float32)
    _MEM[(path, band)] = (signature, result)
    while len(_MEM) > MEM_RECORDS:
        _MEM.pop(next(iter(_MEM)))
    return result

_levels: dict = {}


def kick_level(path: str, env: Optional[np.ndarray] = None, band: str = "kick") -> Optional[float]:
    """The record's onset energy per second in `band`, keyed by audio identity."""
    from utils.audio.library import audio_signature

    signature = audio_signature(path)
    if signature is None:
        return None
    key = (path, band, signature)
    if key in _levels:
        return _levels[key]
    held = _MEM.get((path, band))
    # An envelope passed by the caller is reusable only if it is the exact
    # object validated and cached for this identity. Otherwise fetch the
    # current one again rather than calculating a new level from stale bytes.
    if env is None or held is None or held[0] != signature or held[1] is not env:
        env = envelope(path, band)
    if env is None:
        return None
    for old_key in [old for old in _levels if old[0] == path and old[1] == band and old != key]:
        _levels.pop(old_key, None)
    w = int(ENV_RATE)
    n = len(env) // w
    if n < 10:
        return None
    if audio_signature(path, refresh=True) != signature:
        return None
    lvl = float(np.percentile(env[:n * w].reshape(n, w).sum(axis=1), 75))
    _levels[key] = lvl if lvl > 0 else None
    return _levels[key]


def kick_bars(env: np.ndarray, level: Optional[float], own_times: list, bar_s: float) -> list:
    """For each bar starting at `own_times` (seconds of the record, `bar_s`
    long in its own time): does it have a kick? Unknown level: assume so."""
    if not level:
        return [True] * len(own_times)
    out = []
    for t0 in own_times:
        a, b = int(max(0.0, t0) * ENV_RATE), int(max(0.0, t0 + bar_s) * ENV_RATE)
        e = float(env[a:b].sum()) / bar_s if b > a else 0.0
        out.append(e >= NO_KICK * level)
    return out


def _at(env: np.ndarray, own: np.ndarray) -> np.ndarray:
    """The envelope (or each band of it) sampled at `own` seconds of its record
    (0 outside it)."""
    if env.ndim > 1:
        return np.stack([_at(band, own) for band in env])
    i0 = max(0, int(own[0] * ENV_RATE) - 2) if len(own) else 0
    i1 = min(len(env), int(own[-1] * ENV_RATE) + 3) if len(own) else 0
    if i1 - i0 < 2:
        return np.zeros(len(own))
    return np.interp(own * ENV_RATE, np.arange(i0, i1), env[i0:i1], left=0.0, right=0.0)


@dataclass
class Verdict:
    locked: bool
    bars: int                                 # bars in the overlap
    judged: int                               # bars with a clear lag
    lags_ms: list = field(default_factory=list)   # per judged bar, + = incoming late
    worst_ms: float = 0.0
    median_ms: float = 0.0
    walk_ms: float = 0.0                      # change in lag from the first judged quarter to the last
    why: str = ""
    correction_ms: float | None = None        # the lag the bars agree on, when they do
    agree: int = 0                            # bars agreeing on it
    kick_bars: int = 0                        # bars where both records have a kick
    kick_agree: int = 0                       # of those, the bars agreeing on the lag
    raw: list = field(default_factory=list, repr=False)   # bar_lags as measured, for `tempo_error`

    def summary(self) -> str:
        return (f"{'locked' if self.locked else 'NOT locked'}: {self.agree}/{self.bars} bars agree "
                f"({self.judged} clear), at {self.median_ms:+.0f} ms, worst {self.worst_ms:.0f} ms, walk {self.walk_ms:+.0f} ms"
                + (f" — {self.why}" if self.why else ""))


def bar_lags(out_env: np.ndarray, out_ratio: float, in_env: np.ndarray, in_ratio: float,
             in_start: float, in_offset: float, drop: float, length: float, beat: float) -> list:
    """[(bar index, lag seconds or None)] through the overlap, by the two
    envelopes' attacks (one band, or band against its own band). Times are seconds
    of the outgoing as played (its own time = played × out_ratio); the incoming
    starts at played `in_start` from its own `in_offset` and plays at `in_ratio`."""
    bar = 4 * beat
    n = max(1, int(round(length / bar)))
    step = 1.0 / ENV_RATE
    reach = int(beat * REACH * ENV_RATE)
    smear = np.hanning(5)
    # Both envelopes sampled once over the whole overlap; each bar's window
    # (half a beat either side of the bar) is a slice of it.
    t_all = np.arange(drop - beat / 2, drop + n * bar + beat / 2 + step, step)
    a_all = _at(out_env, t_all * out_ratio)
    b_all = _at(in_env, in_offset + (t_all - in_start) * in_ratio)
    w = int(round((bar + beat) / step))
    lags = np.arange(-reach, reach + 1)
    out = []
    for k in range(n):
        i0 = int(round(k * bar / step))
        cc = np.zeros(len(lags))
        for a, b in zip(np.atleast_2d(a_all), np.atleast_2d(b_all)):
            a, b = a[i0:i0 + w], b[i0:i0 + w]
            if len(a) < w // 2:
                continue
            a, b = np.convolve(a, smear, "same"), np.convolve(b, smear, "same")
            if a.max() <= 0 or b.max() <= 0:
                continue
            a, b = a - a.mean(), b - b.mean()
            # cc[j] = sum_i a[i + lags[j]] * b[i], a outside its window counted as 0.
            cc += np.correlate(np.concatenate([np.zeros(reach), a, np.zeros(reach)]), b, "valid")
        best = int(np.argmax(cc))
        if cc[best] <= 0:
            out.append((k, None))
            continue
        away = max(1, int(beat / 16 * ENV_RATE))
        others = np.concatenate([cc[:max(0, best - away)], cc[best + away + 1:]])
        rival = float(others.max()) if len(others) else 0.0
        if rival > 0 and cc[best] < CONFIDENT * rival:
            out.append((k, None))
            continue
        frac = 0.0
        if 0 < best < len(cc) - 1:
            l, c, r = cc[best - 1], cc[best], cc[best + 1]
            d = l - 2 * c + r
            frac = 0.5 * (l - r) / d if d else 0.0
        # cc[l] pairs a[i + l] with b[i]: the incoming onset at i meets the
        # outgoing's at i + l, so a positive lag is the incoming early.
        out.append((k, -float((lags[best] + frac) / ENV_RATE)))
    return out


def judge(lags: list, both: Optional[list] = None) -> Verdict:
    """Locked when most bars agree on one lag and it is inside LOCK_S, not
    walking. `correction` is that agreed lag whatever its size: a blend whose
    bars all agree it is 53 ms late is fixed by starting it 53 ms earlier.

    `both` (per bar: do both records have a kick there?) leaves out the bars
    where at most one does — nothing to flam — so the verdict is over the bars
    that can clash, and there must be enough of them (`shared_needed`)."""
    total = len(lags)
    if both is not None and len(both) == total:
        lags = [(k, v) for (k, v), b in zip(lags, both) if b]
        if len(lags) < shared_needed(total):
            return Verdict(False, total, 0, why=f"a beat in both records in only {len(lags)} of {total} bars")
    vals = [v for _, v in lags if v is not None]
    n = len(lags)
    if not n:
        return Verdict(False, 0, 0, why="no overlap")
    ms = np.array(vals) * 1000 if vals else np.zeros(0)
    if len(ms) < needed(n):
        return Verdict(False, n, len(vals), [round(float(v), 1) for v in ms],
                       why=f"no common beat — only {len(vals)} of {n} bars line up clearly")
    centre = float(np.median(ms))
    inl = ms[np.abs(ms - centre) <= AGREE_S * 1000]
    if len(inl) < needed(n):
        return Verdict(False, n, len(vals), [round(float(v), 1) for v in ms],
                       median_ms=centre, why=f"no common beat — the bars disagree ({len(inl)} of {n} agree)")
    centre = float(np.median(inl))
    q = max(1, len(inl) // 4)
    walk = float(np.median(inl[-q:]) - np.median(inl[:q]))
    worst = float(np.max(np.abs(inl)))
    locked = abs(centre) <= LOCK_S * 1000 and worst <= 2 * LOCK_S * 1000
    v = Verdict(locked, n, len(vals), [round(float(x), 1) for x in ms], worst, centre, walk)
    v.correction_ms = centre
    v.agree = v.kick_agree = len(inl)
    v.kick_bars = n
    if total > n:                                 # bars with one kick or none say nothing
        v.bars = total
        v.why = (v.why + "; " if v.why else "") + f"{total - n} of {total} bars have one kick or none"
    if not locked:
        v.why = f"every bar agrees the incoming is {centre:+.0f} ms off"
    return v


def move_refused(v: Verdict, beat: float) -> str:
    """Why a blend may not be moved by the lag its bars agree on, or "" when it
    may. A small move corrects the beat tracker; a far one needs most of the
    shared kicks behind it, and one at the edge of the search is not made."""
    if v.correction_ms is None or beat <= 0:
        return ""
    moved = abs(v.correction_ms) / 1000.0 / beat
    if moved >= EDGE * REACH:
        return f"its beats are {v.correction_ms:+.0f} ms off, at the edge of what can be measured"
    if moved < FAR_MOVE:
        return ""
    if v.kick_agree < FAR_BARS or v.kick_agree < FAR_AGREE * v.kick_bars:
        return (f"its beats are {v.correction_ms:+.0f} ms off, and only {v.kick_agree} of "
                f"{v.kick_bars} bars with both kicks agree on that")
    return ""


#: The largest tempo slip `tempo_error` looks for, and how well the bars must
#: fall on one slope for it to be believed.
MAX_SLIP = 0.012
SLIP_CLEAR = 0.7


def tempo_error(lags: list, bar_s: float, beat_s: float) -> Optional[float]:
    """How much faster (+) the incoming would have to be played, as a fraction,
    for the two beats to stay together: the steady slide of the bars' lags. The
    lags are read round half a beat, where a slide that runs past the edge of
    the search comes back in from the other side. None when they follow no slope."""
    pts = [(k, v) for k, v in lags if v is not None]
    if len(pts) < 6 or bar_s <= 0 or beat_s <= 0:
        return None
    k = np.array([p[0] for p in pts], dtype=np.float64)
    v = np.array([p[1] for p in pts], dtype=np.float64)
    if k[-1] - k[0] < 5:
        return None
    half = beat_s / 2
    reach = MAX_SLIP * bar_s
    slopes = np.linspace(-reach, reach, 601)
    fit = np.abs(np.exp(2j * np.pi * (v[None, :] - slopes[:, None] * k[None, :]) / half).mean(axis=1))
    best = int(fit.argmax())
    if fit[best] < SLIP_CLEAR:
        return None
    return float(slopes[best] / bar_s)


#: Where else the incoming's beat may belong, in beats, and how much better the
#: attacks must fit there (band against band) for it to be put there. Half a
#: beat out, hats meet kicks and lock as tightly as kicks on kicks; a beat out,
#: the claps answer each other.
ELSEWHERE = (-1.0, -0.5, 0.5, 1.0)
ELSEWHERE_BY = 1.1


def belongs(out_path: str, out_ratio: float, in_path: str, in_ratio: float, in_start: float,
            in_offset: float, drop: float, length: float, beat: float) -> float:
    """How many beats earlier the incoming should have been started (0, or one
    of ELSEWHERE): where its attacks fit the outgoing's best."""
    a, b = envelope(out_path, "attack"), envelope(in_path, "attack")
    if a is None or b is None or beat <= 0:
        return 0.0
    t = np.arange(drop, drop + length, 1.0 / ENV_RATE)
    smear = np.hanning(21)

    def bands(env, own):
        rows = [np.convolve(x, smear, "same") for x in _at(env, own)]
        rows = [x - x.mean() for x in rows]
        return [x / (float(np.sqrt(np.square(x).sum())) + 1e-9) for x in rows]

    ours = bands(a, t * out_ratio)

    def fits(s):
        # Not `x @ y`: BLAS spins up a thread per core for it, under a set too.
        return sum(float((x * y).sum()) for x, y in zip(ours, bands(b, in_offset + (t - in_start + s * beat) * in_ratio)))

    here = fits(0.0)
    best = max(ELSEWHERE, key=fits)
    return best if fits(best) > ELSEWHERE_BY * max(here, 0.02) else 0.0


def check(out_path: str, out_ratio: float, in_path: str, in_ratio: float, in_start: float,
          in_offset: float, drop: float, length: float, beat: float) -> Verdict:
    """Measure a planned blend (see `bar_lags`) and judge it. A bar is evidence
    where both records have a kick in it, or both have claps or hats."""
    a, b = envelope(out_path, "attack"), envelope(in_path, "attack")
    if a is None or b is None:
        return Verdict(False, 0, 0, why="a record could not be read")
    lags = bar_lags(a, out_ratio, b, in_ratio, in_start, in_offset, drop, length, beat)
    bar = 4 * beat
    t0s = [drop + k * bar for k, _ in lags]
    own_a = [t * out_ratio for t in t0s]
    own_b = [in_offset + (t - in_start) * in_ratio for t in t0s]
    both = [False] * len(lags)
    for band in ("kick", "hits"):
        ea, eb = envelope(out_path, band), envelope(in_path, band)
        if ea is None or eb is None:
            return Verdict(False, 0, 0, why="a record could not be read")
        ka = kick_bars(ea, kick_level(out_path, ea, band), own_a, bar * out_ratio)
        kb = kick_bars(eb, kick_level(in_path, eb, band), own_b, bar * in_ratio)
        both = [z or (x and y) for x, y, z in zip(ka, kb, both)]
    v = judge(lags, both)
    v.raw = [(k, x) for (k, x), z in zip(lags, both) if z]
    return v
