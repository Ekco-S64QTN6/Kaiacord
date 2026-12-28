"""Records: a set from the local music library, mixed record to record.

`!music records` plays the crate in `library.py` the way a DJ would: each next
record chosen to sit with the last in key and tempo, stretched to its tempo
(ffmpeg's rubberband, which keeps the pitch and the kicks where they were), its
bar one dropped on a phrase of the record playing, and blended per band over
32–128 beats — or, where the beats cannot be laid over each other, faded over
eight bars. All of it is ffmpeg and NumPy on the CPU: no model, no VRAM.

The free deck can also be worked by hand from the DJ booth: a record loaded
onto it (`load`), its cue point moved (`set_cue`), played synced and on the
beat (`play_hand`) while the faders do the mix, taking over once the record on
air has gone quiet — or finished by Kaia (`finish`). The on-air jog platter
also offers a momentary live pitch/phase nudge: decoded PCM is resampled at a
bounded rate up to ±8%, the source clock advances at the actual consumed sample
rate, and release returns to the base rate over eight rendered frames. Its
selected PFL twin follows the same rate; this is a manual nudge, not a permanent
pitch setting or an autonomous DJ skill.

The mixer renders complete 20 ms PCM frames on a worker. A bounded
`BufferedRecordsSource` queue sits between it and discord.py, so the voice
callback only dequeues an already-mixed frame and returns promptly. Each
ffmpeg deck has its own decoder thread and buffer; choosing, measuring, and
starting incoming decks happen away from the voice callback.
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import math
import os
import queue
import random
import re
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Optional

import numpy as np
from pathlib import Path

try:
    import discord
    _AudioSource = discord.AudioSource
except Exception:                      # pragma: no cover
    _AudioSource = object

from utils.audio import library
from utils.infrastructure.logging.kaia_logger import log_action, log_debug, log_error, log_info, log_warning
from utils.infrastructure.system.gc_quiet import settle

if TYPE_CHECKING:
    from utils.audio import beatgrid

RATE = 48000
FRAME_MS = 20
FRAME_BYTES = RATE * 2 * 2 * FRAME_MS // 1000          # s16le stereo
FRAMES_PER_S = 1000 // FRAME_MS
SILENCE = b"\x00" * FRAME_BYTES
#: A record shorter than this is not crossfaded into: there is no room.
MIN_RECORD_S = 30.0


def probe_seconds(path: str) -> Optional[float]:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nokey=1:noprint_wrappers=1", path],
            capture_output=True, text=True, timeout=20)
        return float(out.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


#: Every record is brought to this integrated loudness (EBU R128, what the ear
#: hears as loud), so the next one is not louder than the last. A record is
#: raised only as far as its true peak allows under DECK_CEILING_DB, plus
#: BOOST_HEADROOM_DB its deck's limiter takes; it is lowered as far as needed
#: whatever its peak. Most of this library is mastered louder than this; a
#: louder target sends nearly every record's peaks into the master's clipper on
#: its own, and leaves the quieter records short of it, so the next record comes
#: in quieter than the last.
TARGET_LUFS = -14.0
BOOST_HEADROOM_DB = 3.0
#: Each deck's own look-ahead limiter (ffmpeg `alimiter`, in the decoder, before
#: its samples become 16-bit): nothing a deck plays goes over this, so a record
#: is never hard-clipped by its decoder and two of them together leave the
#: master's soft clipper (`LIMIT_FROM`) little to do. Its look-ahead is taken
#: back out (`latency=1`), so no beat moves.
DECK_CEILING_DB = -2.0
DECK_LIMITER = (f"alimiter=limit={10 ** (DECK_CEILING_DB / 20):.6f}:attack=5:release=50"
                ":level=0:latency=1")


def gain_db(path: str) -> float:
    """The gain for this exact audio payload, not merely this path."""
    signature = library.audio_signature(path)
    if signature is None:
        return 0.0
    return _gain_db_cached(path, signature)


@functools.lru_cache(maxsize=1024)
def _gain_db_cached(path: str, identity: str) -> float:
    """EBU R128/true-peak analysis cached by path and complete audio identity."""
    try:
        out = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", path,
                              "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"],
                             capture_output=True, text=True, timeout=90).stderr
        lufs = float(re.findall(r"I:\s*(-?[\d.]+) LUFS", out)[-1])
        peak = float(re.findall(r"Peak:\s*(-?[\d.]+) dBFS", out)[-1])
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        return 0.0
    if library.audio_signature(path, refresh=True) != identity:
        return 0.0
    gain = TARGET_LUFS - lufs
    if gain > 0:
        gain = min(gain, max(0.0, DECK_CEILING_DB - peak) + BOOST_HEADROOM_DB)
    return round(max(-12.0, min(gain, 12.0)), 1)


setattr(gain_db, "cache_clear", _gain_db_cached.cache_clear)
setattr(gain_db, "cache_info", _gain_db_cached.cache_info)


#: The record, its drums and bass, its melody and its voice, each in stereo:
#: what a deck whose record has been separated decodes (`open_pcm`).
STEM_STREAMS = 4
#: The parts go through the stretch as middle and side, and come back: rubberband
#: keeps left and right together for the first pair of channels only, and parts
#: stretched as left and right came out 1.3 dB thinner added up (0.8 this way).
_STEM_PAN = ("pan=7.1|c0=c0|c1=c1"
             "|c2=0.5*c0-0.5*c2-0.5*c4+0.5*c1-0.5*c3-0.5*c5|c3=0.5*c0-0.5*c2-0.5*c4-0.5*c1+0.5*c3+0.5*c5"
             "|c4=0.5*c2+0.5*c3|c5=0.5*c2-0.5*c3|c6=0.5*c4+0.5*c5|c7=0.5*c4-0.5*c5")
_STEM_UNPAN = "pan=7.1|c0=c0|c1=c1|c2=c2+c3|c3=c2-c3|c4=c4+c5|c5=c4-c5|c6=c6+c7|c7=c6-c7"


def open_pcm(path: str, ratio: float = 1.0, gain: float = 0.0, offset: float = 0.0,
             semitones: int = 0, stems: Optional[str] = None) -> subprocess.Popen:
    """ffmpeg decoding a record to 48 kHz stereo s16le from `offset` seconds
    of its own time, stretched by `ratio` (`beatgrid.stretch_filter`: tempo
    changed, pitch and kick timing kept), its key moved by `semitones`. With
    `stems` (`stems.audio`) it is eight channels instead: STEM_STREAMS, taken
    apart before the stretch and stretched as one, so they stay together."""
    from utils.audio.beatgrid import stretch_filter
    args = ["ffmpeg", "-nostdin", "-loglevel", "error"]
    seek = ["-ss", f"{offset:.4f}"] if offset > 0 else []
    args += seek + ["-i", path]
    filters = []
    if (stretch := stretch_filter(ratio, semitones)):
        filters.append(stretch)
    if abs(gain) >= 0.1:
        filters.append(f"volume={gain:.1f}dB")
    filters.append(DECK_LIMITER)
    if stems:
        # The stems run out where the record does, or are padded to it: the
        # record alone says how long a deck plays. Their four channels are taken
        # by number (`channelmap`): the file calls them 4.0, and `aformat` or a
        # `pan` to another layout mixes them into each other.
        both = (f"[0:a:0]aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=stereo[r];"
                f"[1:a:0]channelmap=map=0|1|2|3:channel_layout=quad,aresample={RATE},"
                f"aformat=sample_fmts=fltp:channel_layouts=quad,apad[s];"
                f"[r][s]amerge=inputs=2," + ",".join([_STEM_PAN, *filters, _STEM_UNPAN]) + "[o]")
        args += seek + ["-i", stems, "-filter_complex", both, "-map", "[o]", "-f", "s16le", "-ar", str(RATE), "pipe:1"]
    else:
        if filters:
            args += ["-af", ",".join(filters)]
        args += ["-f", "s16le", "-ar", str(RATE), "-ac", "2", "pipe:1"]
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)


def _stem_file(path: str) -> Optional[str]:
    try:
        from utils.audio import stems
        return stems.audio(path)
    except Exception as e:
        log_debug(f"[records] stems not read: {e}")
        return None


FRAME_SAMPLES = RATE * FRAME_MS // 1000
#: A voice or melody is on or off, not faded: this much of the way per frame,
#: 60 ms, which is short of a click and shorter than a syllable.
STEM_STEP = 1 / 3
_FRAME_RAMP = np.arange(1, FRAME_SAMPLES + 1, dtype=np.float32) / FRAME_SAMPLES
#: float64: the resampler adds these to a read cursor that grows all record;
#: in float32 it loses whole samples past 2**24 (under six minutes).
_FRAME_SAMPLE_OFFSETS = np.arange(FRAME_SAMPLES, dtype=np.float64)
#: The blend: this many beats from the incoming record's first downbeat to the
#: outgoing record gone. The bass swaps halfway, on a bar.
MIX_BEATS = 64
#: A skip moves the set on: its blend is at most this long, whatever the
#: booth's length. At 256 a skip rode both records together for two minutes,
#: from wherever the outgoing was, into an incoming's beatless opening.
SKIP_MAX_BEATS = 64
#: Cut transitions (no common tempo, or no clear beat): the outgoing record
#: fades over this many seconds, ending on its bar, and the next starts clean.
CUT_FADE_S = 1.5
#: Both records need a beat at least this clear (`beatgrid.Grid.contrast`) for
#: their grooves to be laid over each other. Four-on-the-floor dance records
#: measure 4.2 and up where they are mixed; rock, breaks and sparse intros
#: (Big Country, Evil Nine, an ambient opening) measure 1.8–3.3, and blending
#: those beat against beat is a clash. Below it the transition is a cut on the bar.
BLEND_CONTRAST = 3.5
#: A transition that cannot be beat-matched — a loose or beatless record on
#: either side, tempos too far apart — is a fade over this many bars: the new
#: record from its first sound, the two crossfaded equal-power, the basslines
#: handed over halfway. Halved where the outgoing has no room for it.
FADE_BARS = 8
#: When no blend locks anywhere, the transition is an echo-out, never a bare
#: cut: the outgoing stops on its bar and its last beat (mids and highs — no
#: low end to clash with the new kick) repeats on the beat, each repeat this
#: much quieter, under the incoming record's bar one.
ECHO_FEEDBACK = 0.55
ECHO_REPEATS = 6
#: The outgoing's own fade at the drop of an echo-out: an eighth of a beat.
ECHO_FADE_BEATS = 0.125
#: How long the planner looks for a place a blend locks (`setlist.find_blend`),
#: and then for another record that does (her own picks only), by mode: a
#: skip should land in seconds, the end of a record has minutes.
SEARCH_S = {"skip": 3.0, "end": 10.0}
ALTERNATIVE_S = {"skip": 6.0, "end": 30.0}
#: A blend leaves the incoming record at least this long to play on its own.
IN_LEFT_S = 30.0
#: The shortest blend: a blend planned without room for its length is halved
#: down to this, never to a quick crossfade.
MIN_BLEND_BEATS = 32
#: The furthest two tracked beats may be predicted to drift apart over a whole
#: blend before it is refused for a clean switch.
MAX_DRIFT_S = 0.025
#: How much of the incoming record before its first beat is decoded in a blend.
PREROLL_S = 1.0
#: A gap between frame requests longer than this is counted as late.
LATE_S = 0.06
#: Shorter gaps than LATE_S that a listener's jitter buffer may still not
#: hide when they repeat; counted apart, so "no late frames" is not the whole story.
JITTER_S = 0.04


#: The mixer's three bands: LOW under this, HIGH over MID_TOP_HZ, MID between.
#: The automix swaps the bass at LOW_TOP_HZ; the booth's EQ uses all three.
LOW_TOP_HZ = 180
MID_TOP_HZ = 2500
#: The HIGH band is two for the automix: up to here is a voice's presence — its
#: consonants, what makes a lyric a lyric — and above it is air: hats and
#: shimmer. The presence changes hands with the mids; only the air rides early
#: and leaves late. As one band, a record brought in "highs first" brought its
#: singer in with them, over the singer already there. The booth's HIGH knob
#: turns both.
PRESENCE_TOP_HZ = 6000


def _lr4(hz: float, kind: str) -> np.ndarray:
    """A Linkwitz-Riley 4th-order half of a crossover: two 2nd-order Butterworths."""
    from scipy.signal import butter
    s = butter(2, hz, btype=kind, fs=RATE, output="sos")
    return np.vstack([s, s])


def _allpass(hz: float) -> np.ndarray:
    """What an LR4 crossover at `hz` does to the phase of everything it passes
    (its two halves summed): a 2nd-order allpass, Q 1/√2."""
    w0 = 2 * np.pi * hz / RATE
    alpha, c = np.sin(w0) / np.sqrt(2.0), np.cos(w0)
    b, a = np.array([1 - alpha, -2 * c, 1 + alpha]), np.array([1 + alpha, -2 * c, 1 - alpha])
    return np.concatenate([b / a[0], a / a[0]])[None, :]


def _bands() -> dict:
    """The mixer's crossover: Linkwitz-Riley 4th order at LOW_TOP_HZ, MID_TOP_HZ
    and PRESENCE_TOP_HZ, each band given the phase of the crossovers it does not
    pass through, so the four add back to the record at an even level at every
    frequency (an allpass). A band at zero is gone, as on a DJ mixer's
    isolator: the low band killed leaves −38 dB at 60 Hz and −25 dB at 90 Hz.

    Bands taken apart by subtraction (mids = record − lows − highs) add back
    exactly but cannot kill: with the lows at zero a kick's 60 Hz is down 6 dB,
    a bassline's 90 Hz 3 dB, and 180–250 Hz comes up 2 dB, so a bass swap plays
    both kicks and both basslines."""
    return {
        "low": np.vstack([_lr4(LOW_TOP_HZ, "low"), _allpass(MID_TOP_HZ), _allpass(PRESENCE_TOP_HZ)]),
        "rest": _lr4(LOW_TOP_HZ, "high"),
        "mid": np.vstack([_lr4(MID_TOP_HZ, "low"), _allpass(PRESENCE_TOP_HZ)]),
        "high": _lr4(MID_TOP_HZ, "high"),
        "presence": _lr4(PRESENCE_TOP_HZ, "low"),
        "air": _lr4(PRESENCE_TOP_HZ, "high"),
    }


def _crossover() -> dict:
    """The crossover's filters (`_bands`), designed once."""
    global _SOS
    if _SOS is None:
        _SOS = _bands()
    return _SOS


#: The order Deck.split runs the crossover's filters in, each from what it
#: filters: the record itself (None) or another of them.
_BAND_ORDER = (("low", None), ("rest", None), ("mid", "rest"), ("high", "rest"),
               ("presence", "high"), ("air", "high"))


def _settled(first: np.ndarray) -> tuple:
    """The crossover's filter state as if the deck had been playing its first
    sample for ever, so a deck that starts mid-record (a cue, a headphone deck
    joining the one on air) starts without its filters ringing: the low band
    and the low cut's input hold `first`, every filter after the low cut has
    had nothing."""
    from scipy.signal import sosfilt_zi
    bands = _crossover()
    state = []
    for name, source in _BAND_ORDER:
        z = np.zeros((bands[name].shape[0], 2, 2))
        if source is None:
            z += sosfilt_zi(bands[name])[:, :, None] * np.asarray(first, dtype=np.float64)[None, None, :]
        state.append(z)
    return tuple(state)


_SOS: Optional[dict] = None


@dataclass(frozen=True)
class DeckLoop:
    """A bounded, predecoded beat loop and its independent source-time clock."""
    frames: tuple[bytes, ...]
    start_played: int
    start_own: float
    end_own: float
    beats: int
    start_index: int = 0


#: A momentary slip roll cannot pin a source decoder or manual hold indefinitely.
SLIP_ROLL_MAX_FRAMES = 600
SLIP_ROLL_RELEASE_FRAMES = 4

#: Temporary live jog bend: +/-8%, 10-second fail-safe hold, smooth 8-frame release.
PITCH_BEND_LIMIT = 0.08
PITCH_CONTROL_LIMIT = 0.08
PITCH_BEND_MAX_FRAMES = 500
PITCH_BEND_RAMP_FRAMES = 8
PITCH_BEND_BUFFER_FRAMES = 4
#: Source-frame headroom for the longest hold at maximum positive bend plus
#: its return ramp and a small safety margin.
PITCH_BEND_START_HEADROOM_FRAMES = math.ceil(
    (PITCH_BEND_MAX_FRAMES + PITCH_BEND_RAMP_FRAMES) * (1.0 + PITCH_BEND_LIMIT) + 10
)


@dataclass(frozen=True)
class DeckRoll:
    """A predecoded momentary roll while the underlying track clock keeps moving."""
    frames: tuple[bytes, ...]
    start_played: int
    start_own: float
    end_own: float
    beats: int
    max_frames: int = SLIP_ROLL_MAX_FRAMES
    release_played: Optional[int] = None


class Deck:
    """One record being decoded: frames pumped from a byte stream into a buffer.

    `pad` samples of silence go in front, so the record can start part-way
    through a 20 ms frame — which is how its first downbeat is put exactly on
    the outgoing record's bar rather than up to 20 ms off it."""

    def __init__(self, record: library.Record, ratio: float, seconds: float,
                 stream_factory: Callable[..., object] = open_pcm, buffer_frames: int = 150,
                 gain: float = 0.0, pad: int = 0, offset: float = 0.0, semitones: int = 0,
                 use_stems: bool = True):
        self.record = record
        self.ratio = ratio
        self.gain = gain
        self.semitones = int(semitones)                     # key moved by key sync
        self.grid = None                                    # beatgrid.Grid of its opening, for display
        #: Where it can be left before its end (`songmap.out_points`: own
        #: seconds, latest first), once found, and how long before its end the
        #: earliest of them is: the mix out of it is planned that much sooner.
        self.outs: Optional[list] = None
        self.out_lead = 0.0
        #: Where a blend out of it planned ahead of time starts (own seconds),
        #: once the record after it is known: planning begins early enough for it.
        self.script_start: Optional[float] = None
        self._scouting = False
        self.slot = 1                                       # which CDJ: records alternate 1, 2, 1…
        self.loaded_at = time.time()
        self.pad = max(0, int(pad))
        self.offset = max(0.0, offset)                      # seconds of the record skipped, own time
        self.total_frames = int(((seconds - self.offset) / ratio * RATE + self.pad) / FRAME_SAMPLES)
        self.played = 0                         # monotonic render-frame clock, even through loops and slip rolls
        # Source time is counted in decoded 48 kHz samples. It normally equals
        # played * 960, but live jog bend consumes source samples faster/slower.
        self._source_samples = 0.0
        self._bend_target = 1.0
        self._bend_rate = 1.0
        self._bend_ramp_remaining = 0
        # Persistent pitch-fader rate composes with the temporary jog multiplier.
        self._pitch_target = 1.0
        self._pitch_rate = 1.0
        self._pitch_ramp_remaining = 0
        self._bend_frames = 0
        self._bend_hold_active = False
        self._bend_expired = False
        self._bend_buffer_active = False
        self._bend_capacity = PITCH_BEND_BUFFER_FRAMES * FRAME_SAMPLES + FRAME_SAMPLES * 2
        self._bend_ring: Optional[np.ndarray] = None
        self._bend_setup_lock = threading.Lock()
        self._bend_read_pos = 0.0
        self._bend_write_pos = 0
        self._bend_pending_samples: Optional[np.ndarray] = None
        self._bend_pending_offset = 0
        self._loop: Optional[DeckLoop] = None
        self._roll: Optional[DeckRoll] = None
        extra: dict[str, Any] = {**({"gain": gain} if gain else {}), **({"offset": self.offset} if self.offset else {}),
                 **({"semitones": self.semitones} if self.semitones else {})}
        # Only the real decoder can hand over a record in parts.
        stem_file = _stem_file(record.path) if use_stems and stream_factory is open_pcm else None
        if stem_file:
            extra["stems"] = stem_file
        self.streams = STEM_STREAMS if stem_file else 1
        #: (voice, melody) wanted and as heard: each 1 up, 0 off. Both up is the
        #: record itself, untouched; anything else is its parts added up again.
        self.stem_target = (1.0, 1.0)
        self._stem_now: Optional[tuple[float, float]] = None
        self.heard_anything = False
        self._reopen = lambda: stream_factory(record.path, ratio, **{k: v for k, v in extra.items() if k != "stems"})
        self._proc = stream_factory(record.path, ratio, **extra)
        self._frames: deque[bytes] = deque()
        self._lock = threading.Lock()
        self._room = threading.Semaphore(buffer_frames)
        self._eof = False
        self._closed = False
        self._zi: Optional[tuple] = None
        self._pump_thread = threading.Thread(
            target=self._pump, daemon=True, name="kaia-records-deck"
        )
        self._pump_thread.start()

    def _pump(self) -> None:
        out = getattr(self._proc, "stdout", self._proc)
        size = FRAME_BYTES * self.streams
        carry = b"\x00" * (self.pad * 4 * self.streams)     # s16le stereo: 4 bytes a sample
        try:
            while not self._closed:
                self._room.acquire()
                if self._closed:
                    break
                need = size - len(carry)
                data = out.read(need) if need > 0 else b""
                if not data and self.streams > 1 and not self.heard_anything and not self._closed:
                    # The parts would not open: the record itself, whole.
                    log_warning(f"[records] {self.record.name}: its stems would not decode; played without them")
                    out = self._reopen_whole()
                    size = FRAME_BYTES
                    carry = b"\x00" * (self.pad * 4)
                    need = size - len(carry)
                    data = out.read(need) if need > 0 else b""
                self.heard_anything = True
                chunk = carry + data
                carry = b""
                if len(chunk) > size:
                    chunk, carry = chunk[:size], chunk[size:]
                if not chunk:
                    break
                if len(chunk) < size:
                    chunk = chunk + b"\x00" * (size - len(chunk))
                with self._lock:
                    self._frames.append(chunk)
        except Exception as e:
            log_debug(f"[records] deck read ended: {e}")
        self._eof = True

    def _reopen_whole(self):
        """The decoder again, without the stems; its stream."""
        from utils.audio.process_lifecycle import stop
        old = self._proc
        with self._lock:
            if self._closed:
                return getattr(old, "stdout", old)
            self._proc = self._reopen()
            self.streams = 1
        stop(old, "decoder")
        return getattr(self._proc, "stdout", self._proc)

    def ready(self, frames: int = 25) -> bool:
        with self._lock:
            return len(self._frames) >= frames or self._eof

    def _take_live_frame(self) -> Optional[bytes]:
        """Consume one decoder frame; b"" means temporarily starved, None means EOF."""
        with self._lock:
            frame = self._frames.popleft() if self._frames else None
        if frame is not None:
            self._room.release()
            return frame if self.streams == 1 else self._stemmed(frame)
        if self._eof:
            return None
        global DECKS_STARVED
        DECKS_STARVED += 1
        return b""

    def _stemmed(self, raw: bytes) -> bytes:
        """One stereo frame of a separated record, its voice and melody moved
        toward `stem_target`: the record as it is while both are up."""
        now = self._stem_now if self._stem_now is not None else self.stem_target
        step = lambda n, t: n + min(STEM_STEP, max(-STEM_STEP, t - n))
        then = (step(now[0], self.stem_target[0]), step(now[1], self.stem_target[1]))
        self._stem_now = then
        x = np.frombuffer(raw, dtype=np.int16).reshape(FRAME_SAMPLES, 2 * STEM_STREAMS)
        if now == then == (1.0, 1.0):
            return x[:, :2].tobytes()
        ramp = _FRAME_RAMP[:, None]
        voice, melody = (a + (b - a) * ramp for a, b in zip(now, then))
        apart = x[:, 2:4] + melody * x[:, 4:6] + voice * x[:, 6:8]
        # Crossfaded with the record itself where either end of the frame is it.
        w = float(now != (1.0, 1.0)) + (float(then != (1.0, 1.0)) - float(now != (1.0, 1.0))) * ramp
        y = x[:, :2] * (1.0 - w) + apart * w
        return np.clip(np.rint(y), -32768, 32767).astype(np.int16).tobytes()

    @property
    def stem_levels(self) -> Optional[tuple[float, float]]:
        """(voice, melody) as heard; None for a record not separated."""
        if self.streams == 1:
            return None
        return self._stem_now if self._stem_now is not None else self.stem_target

    def prepare_bend(self) -> bool:
        """Allocate the fixed resampler ring off the renderer's frame lock."""
        if self._bend_ring is not None:
            return True
        with self._bend_setup_lock:
            if self._bend_ring is not None:
                return True
            try:
                ring = np.zeros((self._bend_capacity, 2), dtype=np.float32)
            except MemoryError:
                return False
            self._bend_ring = ring
        return True

    def set_bend(self, rate: float, *, release: bool = False) -> bool:
        """Set a temporary playback-rate multiplier; 1.0 is the neutral jog position."""
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            return False
        try:
            target = float(rate)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(target) or not 1.0 - PITCH_BEND_LIMIT <= target <= 1.0 + PITCH_BEND_LIMIT:
            return False
        if target != 1.0 and (
            self._bend_expired or self._loop is not None or self._roll is not None
        ):
            return False
        if target != 1.0 and not self._bend_buffer_active:
            if not self.prepare_bend():
                return False
            self._bend_buffer_active = True
        if target != 1.0 and not self._bend_hold_active:
            self._bend_hold_active = True
            self._bend_frames = 0
        if release:
            # Only a real pointer-up / explicit hand-back opens a new hold.
            self._bend_hold_active = False
            self._bend_expired = False
            self._bend_frames = 0
        if not math.isclose(target, self._bend_target, abs_tol=1e-5):
            self._bend_target = target
            self._bend_ramp_remaining = PITCH_BEND_RAMP_FRAMES
        return True

    def set_pitch(self, rate: float, *, immediate: bool = False) -> bool:
        """Set the persistent CDJ pitch-fader multiplier, independent of jog."""
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            return False
        try:
            target = float(rate)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(target) or not 1.0 - PITCH_CONTROL_LIMIT <= target <= 1.0 + PITCH_CONTROL_LIMIT:
            return False
        if self._bend_hold_active or self._bend_expired or self._loop is not None or self._roll is not None:
            return False
        if not math.isclose(target, 1.0, abs_tol=1e-5) and not self._bend_buffer_active:
            if not self.prepare_bend():
                return False
            self._bend_buffer_active = True
        self._pitch_target = target
        if immediate:
            self._pitch_rate = target
            self._pitch_ramp_remaining = 0
        elif not math.isclose(target, self._pitch_rate, abs_tol=1e-5):
            self._pitch_ramp_remaining = PITCH_BEND_RAMP_FRAMES
        else:
            self._pitch_ramp_remaining = 0
        return True

    def _bend_ensure(self, through: int) -> Optional[bool]:
        """Append only the source samples required by the next output frame.

        Complete decoded frames arrive from the pump, but unused tails remain
        pending instead of entering the ring. This keeps a slow nudge from
        accumulating buffered samples across repeated gestures.
        """
        ring = self._bend_ring
        if ring is None:
            return False
        wanted = through + 1
        while self._bend_write_pos < wanted:
            pending = self._bend_pending_samples
            if pending is None or self._bend_pending_offset >= FRAME_SAMPLES:
                frame = self._take_live_frame()
                if frame is None:
                    return None
                if not frame:
                    return False
                pending = np.frombuffer(frame, dtype=np.int16).reshape(
                    FRAME_SAMPLES, 2
                ).astype(np.float32)
                self._bend_pending_samples = pending
                self._bend_pending_offset = 0

            free = int(self._bend_capacity - (self._bend_write_pos - self._bend_read_pos))
            if free <= 0:
                return False
            available = FRAME_SAMPLES - self._bend_pending_offset
            count = min(available, wanted - self._bend_write_pos, free)
            if count <= 0:
                return False

            start = self._bend_write_pos % self._bend_capacity
            end = start + count
            source_start = self._bend_pending_offset
            source_end = source_start + count
            if end <= self._bend_capacity:
                ring[start:end] = pending[source_start:source_end]
            else:
                first = self._bend_capacity - start
                ring[start:] = pending[source_start:source_start + first]
                ring[:end - self._bend_capacity] = pending[source_start + first:source_end]
            self._bend_write_pos += count
            self._bend_pending_offset = source_end
            if self._bend_pending_offset >= FRAME_SAMPLES:
                self._bend_pending_samples = None
                self._bend_pending_offset = 0
        return True

    def _bent_frame(self) -> Optional[bytes]:
        """Resample the live decoded stream at the temporary jog rate."""
        if self._bend_hold_active:
            self._bend_frames += 1
            if self._bend_frames >= PITCH_BEND_MAX_FRAMES:
                self._bend_expired = True
                self._bend_hold_active = False
                self._bend_target = 1.0
                self._bend_ramp_remaining = PITCH_BEND_RAMP_FRAMES
        if self._bend_ramp_remaining:
            remaining = self._bend_ramp_remaining
            self._bend_rate += (self._bend_target - self._bend_rate) / remaining
            self._bend_ramp_remaining -= 1
            if self._bend_ramp_remaining == 0:
                self._bend_rate = self._bend_target

        if self._pitch_ramp_remaining:
            remaining = self._pitch_ramp_remaining
            self._pitch_rate += (self._pitch_target - self._pitch_rate) / remaining
            self._pitch_ramp_remaining -= 1
            if self._pitch_ramp_remaining == 0:
                self._pitch_rate = self._pitch_target

        rate = self.playback_rate
        positions = self._bend_read_pos + _FRAME_SAMPLE_OFFSETS * rate
        indices = np.floor(positions).astype(np.int64)
        needed = int(indices[-1]) + 1
        available = self._bend_ensure(needed)
        if available is None:
            return None
        if not available:
            # b"" is temporary decoder starvation. The caller emits silence
            # without moving the source cursor or freezing a slip roll.
            return b""

        if self._bend_ring is None:
            return None
        fractions = positions - indices
        a = self._bend_ring[indices % self._bend_capacity]
        b = self._bend_ring[(indices + 1) % self._bend_capacity]
        mixed = a + (b - a) * fractions[:, None]
        out = np.clip(np.rint(mixed), -32768, 32767).astype(np.int16).tobytes()
        consumed = FRAME_SAMPLES * rate
        self._bend_read_pos += consumed
        self._source_samples += consumed
        self.played += 1
        return out

    def frame(self) -> Optional[bytes]:
        """The next PCM frame, including a slip roll or bounded live jog bend."""
        global DECKS_STARVED
        roll = self._roll
        if roll is not None and self.played >= roll.start_played:
            if roll.release_played is None and self.played - roll.start_played >= roll.max_frames:
                # Lost pointer-up / tab switch: release itself is bounded.
                roll = replace(roll, release_played=self.played)
                self._roll = roll
            index = (self.played - roll.start_played) % len(roll.frames)
            # A slip roll repeats the prepared phrase but consumes the matching
            # live decoder frame. On release, the live playhead is therefore
            # exactly where it would have been without the roll.
            if self._bend_buffer_active:
                live = self._bent_frame()
                if live is None:
                    self._roll = None
                    return None
                if not live:
                    return SILENCE
            else:
                live = self._take_live_frame()
                if live is None:
                    self._roll = None
                    return None
                if not live:
                    return SILENCE
                self.played += 1
                self._source_samples += FRAME_SAMPLES
            repeated = roll.frames[index]
            if roll.release_played is None:
                return repeated
            fade_frame = self.played - roll.release_played
            weight = min(1.0, max(0.0, fade_frame / SLIP_ROLL_RELEASE_FRAMES))
            if weight >= 1.0:
                self._roll = None
                return live
            repeated_samples = np.frombuffer(repeated, dtype=np.int16).astype(np.float32)
            live_samples = np.frombuffer(live, dtype=np.int16).astype(np.float32)
            mixed = repeated_samples * (1.0 - weight) + live_samples * weight
            return np.clip(np.rint(mixed), -32768, 32767).astype(np.int16).tobytes()

        loop = self._loop
        if loop is not None and self.played >= loop.start_played:
            index = (loop.start_index + self.played - loop.start_played) % len(loop.frames)
            self.played += 1
            return loop.frames[index]
        if self._bend_buffer_active:
            bent = self._bent_frame()
            return SILENCE if bent == b"" else bent
        live = self._take_live_frame()
        if live is None:
            return None
        if not live:
            return SILENCE
        self.played += 1
        self._source_samples += FRAME_SAMPLES
        return live

    def at(self, frames: Optional[int] = None) -> float:
        """Seconds into the record at the live decoded source cursor."""
        n = self.played if frames is None else frames
        loop = self._loop
        if loop is not None and n >= loop.start_played:
            index = (loop.start_index + n - loop.start_played) % len(loop.frames)
            return loop.start_own / self.ratio + index / FRAMES_PER_S
        roll = self._roll
        if roll is not None and n >= roll.start_played:
            index = (n - roll.start_played) % len(roll.frames)
            return roll.start_own / self.ratio + index / FRAMES_PER_S
        if frames is None or n == self.played:
            samples = self._source_samples
        elif self._bend_buffer_active:
            samples = self._source_samples + (n - self.played) * FRAME_SAMPLES * self.playback_rate
        else:
            samples = n * FRAME_SAMPLES
        return (samples - self.pad) / RATE + self.offset / self.ratio

    def frame_at(self, position: float) -> tuple[int, int]:
        """Map a decoded-source timestamp to the output frame and in-frame pad."""
        target = (float(position) - self.offset / self.ratio) * RATE + self.pad
        ahead = max(0.0, target - self._source_samples) / (FRAME_SAMPLES * self.playback_rate)
        whole = int(math.floor(ahead + 1e-9))
        pad = int(round((ahead - whole) * FRAME_SAMPLES))
        if pad >= FRAME_SAMPLES:
            whole += 1
            pad = 0
        return self.played + whole, pad

    @property
    def key(self) -> Optional[str]:
        """The key it is sounding in: its own, moved by any key sync."""
        return library.shift_key(self.record.key, self.semitones)

    @property
    def remaining(self) -> int:
        loop = self._loop
        if loop is not None:
            return max(0, int(round((self.end - loop.end_own / self.ratio) * FRAMES_PER_S)))
        samples_left = max(0.0, self.total_frames * FRAME_SAMPLES - self._source_samples)
        return int(samples_left // (FRAME_SAMPLES * self.playback_rate))

    @property
    def loop(self) -> Optional[dict]:
        loop = self._loop
        if loop is None:
            return None
        return {"beats": loop.beats, "active": self.played >= loop.start_played,
                "start": loop.start_own, "end": loop.end_own}

    @property
    def loop_active(self) -> bool:
        return self._loop is not None

    @property
    def roll(self) -> Optional[dict]:
        roll = self._roll
        if roll is None:
            return None
        armed = self.played < roll.start_played
        releasing = roll.release_played is not None
        return {
            "beats": roll.beats,
            "active": not armed and not releasing,
            "armed": armed,
            "releasing": releasing,
            "start": roll.start_own,
            "end": roll.end_own,
        }

    @property
    def roll_active(self) -> bool:
        return self._roll is not None

    def stop_roll(self) -> bool:
        """Release a slip roll at the next PCM boundary, or cancel an unstarted arm."""
        roll = self._roll
        if roll is None:
            return False
        if self.played < roll.start_played:
            self._roll = None
        elif roll.release_played is None:
            self._roll = replace(roll, release_played=self.played)
        return True

    @property
    def bend(self) -> dict:
        return {
            "active": self._bend_hold_active or self._bend_expired
                      or not math.isclose(self._bend_target, 1.0, abs_tol=1e-5)
                      or not math.isclose(self._bend_rate, 1.0, abs_tol=1e-5),
            "expired": self._bend_expired,
            "rate": round(self._bend_rate, 4),
            "target": round(self._bend_target, 4),
            "percent": round((self._bend_rate - 1.0) * 100.0, 2),
            "target_percent": round((self._bend_target - 1.0) * 100.0, 2),
        }

    @property
    def bend_active(self) -> bool:
        # An expired hold still needs a physical/UI release, but once its
        # sample rate has returned to unity it no longer owns the transport.
        return (
            self._bend_hold_active
            or not math.isclose(self._bend_target, 1.0, abs_tol=1e-5)
            or not math.isclose(self._bend_rate, 1.0, abs_tol=1e-5)
        )

    @property
    def pitch_rate(self) -> float:
        return self._pitch_rate

    @property
    def playback_rate(self) -> float:
        """Decoded-source samples consumed per output sample: pitch × jog."""
        return self._pitch_rate * self._bend_rate

    @property
    def pitch_ramping(self) -> bool:
        return self._pitch_ramp_remaining > 0

    @property
    def pitch_control_active(self) -> bool:
        return (self.pitch_ramping
                or not math.isclose(self._pitch_target, 1.0, abs_tol=1e-5)
                or not math.isclose(self._pitch_rate, 1.0, abs_tol=1e-5))

    @property
    def pitch_control(self) -> dict:
        return {
            "rate": round(self._pitch_rate, 4),
            "target": round(self._pitch_target, 4),
            "percent": round((self._pitch_target - 1.0) * 100.0, 2),
            "ramping": self.pitch_ramping,
            "active": self.pitch_control_active,
        }

    @property
    def end(self) -> float:
        # Fixed track end; at() is intentionally loop-relative while looping.
        return (self.total_frames * FRAME_SAMPLES - self.pad) / RATE + self.offset / self.ratio

    def split(self, frame: bytes) -> tuple:
        """(low, mid, presence, air) of a frame as float stereo, filtered with
        carried state so consecutive frames join without a seam. The four add
        back to the frame at an even level (`_bands`: an allpass, not a copy), so
        every frame a deck plays goes through here, alone or in a blend, and its
        sound does not change when a blend begins; presence and air together are
        the HIGH band."""
        from scipy.signal import sosfilt
        bands = _crossover()
        x = np.frombuffer(frame, dtype=np.int16).astype(np.float32).reshape(-1, 2)
        zi = self._zi
        if zi is None or len(zi) != len(_BAND_ORDER):
            zi = _settled(x[0])
        out: dict = {}
        state = []
        for (name, source), z in zip(_BAND_ORDER, zi):
            out[name], z = sosfilt(bands[name], x if source is None else out[source], axis=0, zi=z)
            state.append(z)
        self._zi = tuple(state)
        return out["low"], out["mid"], out["presence"], out["air"]

    def close(self) -> None:
        # A transition and session shutdown can both retire a deck.
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._room.release()
        # Kill (a retired decoder has nothing to flush), reap even one that
        # exited at EOF, close its stdout — or the stream itself when a test
        # factory hands one over: utils/audio/process_lifecycle.
        from utils.audio.process_lifecycle import stop
        stop(self._proc, "decoder")
        if self._pump_thread.is_alive() and threading.current_thread() is not self._pump_thread:
            self._pump_thread.join(timeout=0.5)
            if self._pump_thread.is_alive():
                log_warning("[records] decoder reader did not stop after cleanup")


#: Frames any deck has had to fill with silence because its decoder was
#: behind, across the process; a set reports what it added. The voice
#: thread's meters cannot see this: the frame is on time, and empty.
DECKS_STARVED = 0

#: Decoded frames the first record must have ready before a set starts (0.5 s).
FIRST_DECK_FRAMES = 25


def _wait_deck(deck, frames: int, timeout: float) -> bool:
    """Wait (off the event loop) until `deck` has `frames` decoded, or `timeout`."""
    ready = getattr(deck, "ready", None)
    if ready is None:
        return True
    deadline = time.monotonic() + timeout
    while not ready(frames) and time.monotonic() < deadline:
        time.sleep(0.01)
    return ready(frames)


#: Opus told what it is encoding. Left on "auto" it guesses speech or music
#: frame by frame and switches coding mode on a quiet bar or a breakdown,
#: which is heard as a hiccup; a set is music throughout.
OPUS_SIGNAL = "music"


@dataclass
class Next:
    """The record chosen to come next, analysed and waiting."""
    record: library.Record
    seconds: float
    gain: float = 0.0
    grid: Optional["beatgrid.Grid"] = None
    #: Seconds to its first sound: a fade starts it there, not in its silence.
    lead: float = 0.0
    #: The bar (from bar one) its bassline comes in on, if found: a blend
    #: starts it so that bar lands on the bass swap.
    bass_in: Optional[int] = None
    #: Who chose it: "hand" (loaded at the booth) and "request" (asked for, or
    #: the next of a set picked at the booth) are mixed in however they can be;
    #: her own picks ("set", "partner", "search", "pick") may be swapped for a
    #: record that locks when they do not.
    source: str = ""
    #: A user musical preference; consumed only after the transition planner
    #: successfully prepares this incoming deck.
    listener_intent_id: Optional[int] = None
    listener_intent_score: Optional[float] = None
    listener_intent_reason: Optional[str] = None


@dataclass
class Plan:
    """When and how the next record comes in, in seconds of the outgoing record
    as played. A blend: the incoming starts at `start` so its first downbeat
    lands on the outgoing bar at `drop`; its top end rises over `length/2`, the
    bass swaps on the bar halfway, the outgoing top falls away by
    `drop + length`. A cut: the outgoing fades out by `drop` and the next
    record starts there."""
    kind: str
    start: float
    drop: float
    length: float
    beat: float
    ratio: float
    nxt: Next
    #: Seconds of the incoming record (its own time) skipped: its muted run-up
    #: to the first beat, so a skip does not wait out a long intro.
    offset: float = 0.0
    mode: str = "skip"
    why: str = ""
    #: Why it is not a blend: "beat" (not steady or bar unknown), "tempo",
    #: "room" (the blend would not fit before the music ends), "unlocked" (planned,
    #: then measured on the two records and their beats do not lock), or "".
    fallback: str = ""
    #: What `mixcheck` measured of a blend before it was allowed, for the journal.
    check: str = ""
    #: Where in the outgoing record the bass swap was put: "outro" (as its
    #: outro starts), "break" (as it falls into its last breakdown), or ""
    #: (the last phrase the blend fits before its music ends).
    where: str = ""
    #: Outgoing source-clock multiplier; mixcheck converts plan times to wall time.
    playback_rate: float = 1.0
    #: Whose voice and melody are up when (`stems.arrange`), where the records
    #: have been separated; without it the bands are all there is to go by.
    voices: Any = None

    @property
    def done(self) -> float:
        if self.kind == "blend":
            return self.drop + self.length / 2 + tail(self)
        return self.drop + (self.length if self.kind in ("fade", "out", "echo") else 0.0)


def plan_transition(now: float, out_ratio: float, out_grid, out_end: float, nxt: Next,
                    mode: str = "skip", mix_beats: int = MIX_BEATS, lead: float = 0.4,
                    allow_blend: bool = True, in_bars: Optional[int] = None,
                    swap_at: Optional[float] = None, not_before: float = 0.0,
                    playback_rate: float = 1.0) -> Plan:
    """Plan the next transition from where the outgoing record is (`now`).
    `in_bars` cues the incoming that many bars past its bar one instead of where
    its bassline and steady beat put it (the search in `transition` tries several).
    `swap_at` (seconds of the outgoing as played) asks for the bass swap on the
    four-bar phrase nearest it — where the record's outro or breakdown starts —
    and the plan is a cut with fallback "room" when a blend cannot be put there.
    `not_before` (as played) is the earliest an end-of-record blend may drop: the
    walk back from the end to a phrase where the beat holds stops there.

    A blend needs both beats clear (BLEND_CONTRAST) and a common tempo within
    stretching range; otherwise it is a cut, which never overlaps two grooves."""
    in_grid = nxt.grid
    playback_rate = max(0.01, float(playback_rate))
    playing_bpm = out_grid.bpm * out_ratio * playback_rate if out_grid else None
    # Steady, and with both bars known: kicks on kicks is not enough, the
    # incoming's bar one has to fall on a bar one, or its claps land on the
    # outgoing's kicks and its phrases start mid-bar.
    steady = bool(out_grid and in_grid and min(out_grid.contrast, in_grid.contrast) >= BLEND_CONTRAST
                  and out_grid.bar_known and in_grid.bar_known)
    # With both records' beats tracked, a beat is lockable wherever its ticks
    # run straight, whatever its kick pattern, and bars are counted on the
    # ticks from bar one: a breakbeat that scores loose on the onset comb, or
    # whose bar the comb could not count, still blends beat on beat.
    tracked = bool(out_grid and in_grid and out_grid.tracked and in_grid.tracked)
    onset_steady = steady
    # The incoming is cued at the first phrase from its bar one where its beat
    # holds for the blend — past a loose intro, as a DJ scrubs to where the
    # record locks — and the outgoing is judged at each drop tried below, so a
    # blend mixes out before a beatless outro rather than being refused for one.
    in_phrase = None
    if tracked:
        n = min(64, mix_beats)
        for m in range(0, 65, 4):
            j = in_grid.bar_tick + 4 * m
            if j + n >= len(in_grid.ticks):
                break
            if in_grid.tick_steady(float(in_grid.ticks[j]), n=n):
                in_phrase = m
                break
    if tracked and not steady:
        steady = in_phrase is not None
    if not allow_blend:
        steady = False
    ratio = library.tempo_ratio(playing_bpm, in_grid.bpm) if steady else None
    drifts = no_phrase = False
    if ratio is not None:
        # Beat-grid locations remain in decoded-source time; the fader changes
        # how quickly that source clock advances in wall time.
        beat = 60.0 / (out_grid.bpm * out_ratio)
        length = mix_beats * beat
        # How long the outgoing is in it: to the swap, and its way out after.
        span = length / 2 + _tail(length, beat)
        # The bass swap lands where the incoming's bassline comes in: if that
        # is later than the swap's bar, the incoming starts that many bars into
        # its intro (always on a phrase), or the new low end would be a kick
        # alone. The incoming is started just short of the bar it drops on.
        swap_bars = mix_beats // 8
        late = (nxt.bass_in - swap_bars) if nxt.bass_in is not None and nxt.bass_in > swap_bars else 0
        if in_phrase:
            late = max(late, in_phrase)
        if in_bars is not None:
            late = max(0, int(in_bars))
        if tracked and in_grid.bar_tick + 4 * late < len(in_grid.ticks):
            bar_in = float(in_grid.ticks[in_grid.bar_tick + 4 * late])
        else:
            bar_in = in_grid.counted(in_grid.downbeat + late * 4 * in_grid.beat)
        offset = max(0.0, bar_in - PREROLL_S)
        lead_in = (bar_in - offset) / ratio * playback_rate
        earliest = now + lead_in + lead * playback_rate
        bar = 4 * beat

        def out_ok(d: float) -> bool:
            return onset_steady or out_grid.tick_steady(d * out_ratio, n=min(64, mix_beats))

        def next_bar(t_played: float, every: int = 1) -> float:
            """The outgoing's next phrase start at or after `t_played`: a real
            tracked beat counted from its bar one, where it has ticks."""
            if tracked:
                v = out_grid.tick_bar(t_played * out_ratio, every)
                return v / out_ratio if v is not None else float("inf")
            return out_grid.next_bar(t_played, out_ratio, every)
        drop = None
        if swap_at is not None:
            # The swap on the phrase nearest the asked-for point, the drop half
            # a blend before it; nowhere else will do.
            d = next_bar(swap_at - length / 2 - 2 * bar, 4)
            if d >= earliest and d + span <= out_end + 0.01 and out_ok(d):
                drop = d
            else:
                drop, no_phrase = float("inf"), False
        elif mode == "end":
            # The last phrase of eight bars (else four, else any bar) that
            # leaves room for the whole blend before the record ends.
            latest = out_end - span - 0.5
            # Further back a phrase at a time while the beat there will not
            # hold a blend.
            for every in (8, 4, 1):
                for back in range(1, 13):
                    d = next_bar(latest - back * every * bar, every)
                    if d < max(earliest, not_before):
                        break
                    if d <= latest + 0.01 and out_ok(d):
                        drop = d
                        break
                if drop is not None:
                    break
        else:
            # A skip comes in on the next four-bar phrase where the beat holds,
            # or the next bar if that would not leave room.
            for every in (4, 1):
                d = next_bar(earliest, every)
                for _ in range(8):
                    if d + span > out_end + 0.01:
                        break
                    if out_ok(d):
                        drop = d
                        break
                    d = next_bar(d + bar / 2, every)
                if drop is not None:
                    break
        if drop is None and onset_steady and swap_at is None and not not_before:
            drop = next_bar(earliest)
        if drop is None:
            drop, no_phrase = float("inf"), True   # no phrase where both beats hold: not a blend
        if not tracked and drop != float("inf"):
            # On the outgoing's real kick: the bar counted on its tracked beats.
            counted = out_grid.counted(drop * out_ratio) / out_ratio
            if abs(counted - drop) < beat / 2 and counted >= now + lead_in:
                drop = counted
        # The stretch from the two records' tempos over the blend itself, where
        # their beats were tracked: a whole-record figure let a record whose
        # tempo moves a little slide off the other's kick over a long ride.
        if out_grid.ticks is not None and in_grid.ticks is not None:
            out_beat = out_grid.local_beat(drop * out_ratio, mix_beats) / (out_ratio * playback_rate)
            local = library.tempo_ratio(60.0 / out_beat, 60.0 / in_grid.local_beat(bar_in, mix_beats))
            if local is not None and abs(local / ratio - 1.0) < 0.02:
                ratio = local
                lead_in = (bar_in - offset) / ratio * playback_rate
        # Decided before it starts: where both records' beats are tracked, the
        # two beats may not drift further apart than MAX_DRIFT_S over the whole
        # blend, or it is not a blend.
        if out_grid.ticks is not None and in_grid.ticks is not None:
            out_beat = out_grid.local_beat(drop * out_ratio, mix_beats) / (out_ratio * playback_rate)
            in_beat = in_grid.local_beat(bar_in, mix_beats) / ratio
            in_beat *= min((0.5, 1.0, 2.0), key=lambda k: abs(out_beat - in_beat * k))   # half/double time
            drifts = abs(out_beat - in_beat) * mix_beats > MAX_DRIFT_S
        # Room on both sides: the outgoing before its music ends, and the
        # incoming with IN_LEFT_S still to play once it is the record on air.
        if (not drifts and drop != float("inf") and drop + span <= out_end + 0.01
                and length <= (nxt.seconds - offset) / ratio - IN_LEFT_S):
            return Plan("blend", drop - lead_in, drop, length, beat, ratio, nxt, offset,
                        playback_rate=playback_rate)
    # Not beat-matched: a clean switch, never two grooves at once. The
    # outgoing fades over its last beat into a bar line and the incoming's first
    # beat lands exactly on it — at the playing tempo where it can be stretched
    # to it, so the pulse carries straight on.
    fallback = ("unlocked" if not allow_blend else "beat" if not steady or no_phrase else
                ("tempo" if ratio is None else ("drift" if drifts else "room")))
    beat = 60.0 / (out_grid.bpm * out_ratio) if out_grid else 0.5
    sw_ratio = (library.tempo_ratio(playing_bpm, in_grid.bpm) if out_grid and in_grid else None) or 1.0
    if mode == "end" and out_grid:
        drop = None
        for every in (8, 4, 1):
            d = out_grid.next_bar(out_end - beat - every * 4 * beat, out_ratio, every)
            if now + lead * playback_rate <= d <= out_end - 0.05:
                drop = d
                break
        drop = drop if drop is not None else max(now + lead * playback_rate, out_end - 0.05)
    elif out_grid:
        drop = out_grid.next_bar(now + lead * playback_rate, out_ratio)
        if drop > out_end - 0.05:
            drop = max(now + lead * playback_rate, out_end - 0.05)
    else:
        drop = min(now + lead * playback_rate, max(now, out_end - 0.05))
    if out_grid:
        counted = out_grid.counted(drop * out_ratio) / out_ratio
        if abs(counted - drop) < beat / 2 and now + lead * playback_rate / 2 <= counted <= out_end:
            drop = counted
    # The incoming from its first beat (its bar one where counted), else its first sound.
    offset = nxt.lead
    if in_grid is not None:
        first = in_grid.downbeat if in_grid.bar_known else in_grid.downbeat % in_grid.beat
        if in_grid.ticks is not None and len(in_grid.ticks):
            k = int(np.searchsorted(in_grid.ticks, max(nxt.lead, first) - 0.05))
            if k < len(in_grid.ticks):
                first = float(in_grid.ticks[k])
        offset = max(0.0, first)
    return Plan("cut", drop, drop, min(max(beat, 0.25), 0.8), beat, sw_ratio, nxt, offset,
                fallback=fallback, playback_rate=playback_rate)


def _apart(plan) -> tuple:
    """(the incoming's voice is held apart from its drums, when the outgoing's
    voice goes — None where its voice and drums are one)."""
    v = getattr(plan, "voices", None)
    return (False, None) if v is None else (v.in_on is not None, v.out_off)


def _ease(x):
    """0→1 along a cosine S: slow off the mark, slow into place."""
    return 0.5 - 0.5 * np.cos(np.pi * np.clip(x, 0.0, 1.0))


#: The incoming record's mids while the outgoing's are still up: enough that the
#: two are heard together (−9 dB), low enough that its vocal stays under the one
#: on air. At −14 dB nothing but its hats was heard until the swap.
MID_HOLD = 0.35
#: …and what they are held at where its voice and melody can be kept off
#: (`stems`): nothing is left in them but its drums, so they are let in.
RHYTHM_HOLD = 0.85
#: The mids change hands over this many beats, centred on the bass swap, equal
#: power (at most `ramp`). Four, with the bass going at the same time, was a switch
#: from one record to the other however long the blend around it.
MID_HANDOFF_BEATS = 16.0
#: The presence band — a singer's consonants — changes hands sooner, so one
#: voice is up at a time through the longer handoff of the mids.
PRESENCE_HANDOFF_BEATS = 8.0


#: The basslines hand over across this many beats, starting on the halfway bar
#: (where `bass_entry` puts the incoming's bassline), equal-power, and at most a
#: quarter of the blend. One beat was a switch — the old bass gone and the new one
#: in within half a second — which was heard as "way too jerky".
#: Equal-power, not complementary amplitude: two different basslines add by
#: power, and a linear pair dipped the low end 3 dB at its middle.
BASS_SWAP_BEATS = 8.0
#: After the swap the outgoing record is on its way out: gone within this many
#: beats, or a quarter of the blend if that is longer, and never later than the
#: blend's own second half. A long blend is a long ride *in*; the old record
#: held for as long again after its bass and its singer had gone was a record
#: played too long (a 256-beat blend kept it 64 s past the swap).
TAIL_BEATS = 32.0
#: The incoming record's presence band (`PRESENCE_TOP_HZ`) while the outgoing
#: still has the vocals, as a share of its air: its claps and snares stay in
#: the blend, its singer's consonants stay under the one on air.
PRESENCE_HOLD = 0.3


def _tail(length: float, beat: float) -> float:
    return min(length / 2, max(TAIL_BEATS * beat, length / 4))


def tail(plan: Plan) -> float:
    """Seconds from a blend's bass swap to the outgoing record gone."""
    return _tail(plan.length, plan.beat)


def gains(plan: Plan, t: np.ndarray) -> tuple:
    """(outgoing low, mid, high, incoming low, mid, high) gains at times t.

    A blend staged the way DJs ride an EQ mix: the incoming record comes in
    with its highs (hats, percussion) over the first ramp and its mids held at
    MID_HOLD, while the outgoing plays on whole, vocal and all — the ride, both
    up and locked. From the bar halfway the basslines hand over equal-power across
    BASS_SWAP_BEATS (never none) and the mids hand over, equal-power too, in
    MID_HANDOFF_BEATS around it; two vocals never play together at full. Then the outgoing's highs go, over
    the end of its `tail`. `ramp` is a quarter of a short blend, an eighth of a
    long one. The highs here are the air; `presence` is the band under it."""
    if plan.kind == "cut":
        out = np.clip((plan.drop - t) / plan.length, 0.0, 1.0)
        inc = (t >= plan.drop).astype(np.float32)
        return out, out, out, inc, inc, inc
    if plan.kind == "echo":
        # Full to the bar, out over `length` after it; the incoming from the bar.
        # Its last beat goes on repeating (`echo_tail`).
        out = np.clip((plan.drop + plan.length - t) / plan.length, 0.0, 1.0)
        inc = np.clip((t - plan.drop) / 0.005, 0.0, 1.0)
        return out, out, out, inc, inc, inc
    if plan.kind == "out":
        # The incoming is already playing (started by hand): only the outgoing
        # moves — its bass gone on the bar, the rest fading out equal-power.
        x = np.clip((t - plan.drop) / plan.length, 0.0, 1.0)
        out = np.cos(x * np.pi / 2)
        one = np.ones_like(out)
        return 1.0 - np.clip((t - plan.drop) / plan.beat, 0.0, 1.0), out, out, one, one, one
    if plan.kind == "fade":
        x = np.clip((t - plan.drop) / plan.length, 0.0, 1.0)
        out, inc = np.cos(x * np.pi / 2), np.sin(x * np.pi / 2)        # equal power
        bass = np.clip((t - (plan.drop + plan.length / 2)) / plan.beat, 0.0, 1.0)
        return 1.0 - bass, out, out, bass, inc, inc
    L, d = plan.length, plan.drop
    r = ramp(plan)
    swap = d + L / 2
    # The basslines hand over from the swap bar across BASS_SWAP_BEATS, equal-power.
    w = max(plan.beat, min(BASS_SWAP_BEATS * plan.beat, L / 4))
    x = _ease((t - swap) / w)
    out_low, in_low = np.cos(x * np.pi / 2), np.sin(x * np.pi / 2)
    in_high = _ease((t - d) / r)
    # The vocals change hands around the swap; until then the incoming's mids
    # wait at MID_HOLD, brought up with its highs.
    h = min(MID_HANDOFF_BEATS * plan.beat, r)
    handoff = _ease((t - (swap - h / 2)) / h)
    up = np.sin(handoff * np.pi / 2)
    in_apart, out_apart = _apart(plan)
    in_mid = np.maximum((RHYTHM_HOLD if in_apart else MID_HOLD) * _ease((t - d) / r), up)
    if out_apart is not None:                # its mids hold until its voice has gone, then they are only drums
        handoff = _ease((t - max(swap - h / 2, out_apart)) / h)
    out_mid = np.cos(handoff * np.pi / 2)
    gone, r2 = swap + tail(plan), min(r, tail(plan) / 2)
    out_high = 1.0 - _ease((t - (gone - r2)) / r2)
    return out_low, out_mid, out_high, in_low, in_mid, in_high


def presence(plan: Plan, t: np.ndarray, g: tuple) -> tuple:
    """(outgoing, incoming) gains of the presence band, given the automix
    gains `g` at the same times. In a blend it changes hands with the mids —
    the incoming's held under PRESENCE_HOLD of its air until the handoff, the
    outgoing's gone after it — so one record's voice is up at a time. In every
    other transition it is simply the high band."""
    if plan.kind != "blend":
        return g[2], g[5]
    h = min(PRESENCE_HANDOFF_BEATS * plan.beat, ramp(plan))
    at = plan.drop + plan.length / 2 - h / 2
    handoff = _ease((t - at) / h)
    in_apart, out_apart = _apart(plan)
    leaving = handoff if out_apart is None else _ease((t - max(at, out_apart)) / h)
    held = 1.0 if in_apart else PRESENCE_HOLD
    return g[2] * (1.0 - leaving), g[5] * (held * (1.0 - handoff) + handoff)


def _voices_row(plan: Plan) -> Optional[dict]:
    v = plan.voices
    if v is None:
        return None
    r = lambda x: None if x is None else round(x, 2)
    return {"out_off": r(v.out_off), "in_on": r(v.in_on), "agree": v.agree, "hold": v.hold, "note": v.note}


def blend_lengths(mix_beats: int, out_key: Optional[str], in_key: Optional[str]) -> list:
    """The blend lengths to try, in order, halving from the one asked for.
    Two records whose keys fight (more than a step apart on the wheel, as they
    will sound) are not ridden together for a minute: the shortest real blend
    comes first, and the long ones only if it locks nowhere."""
    lengths, b = [], int(mix_beats)
    while b >= 16:
        lengths.append(b)
        b //= 2
    step = library.key_step(out_key, in_key)
    if out_key and in_key and (step is None or step > 1) and MIN_BLEND_BEATS in lengths:
        lengths.remove(MIN_BLEND_BEATS)
        lengths.insert(0, MIN_BLEND_BEATS)
    return lengths


def as_echo(plan: Plan) -> Plan:
    """A planned cut made an echo-out on the same bar (see ECHO_FEEDBACK)."""
    if plan.kind == "cut":
        plan.kind = "echo"
        plan.length = max(0.02, ECHO_FADE_BEATS * plan.beat)
    return plan


def echo_tail(last_beat: np.ndarray, beat_s: float) -> np.ndarray:
    """The repeats of the outgoing's last beat (float stereo, mids and highs),
    from the drop on: one every beat, each ECHO_FEEDBACK quieter than the last
    and a little darker (a one-pole low-pass per repeat, as tape echo dulls)."""
    d = max(1, int(round(beat_s * RATE)))
    n = len(last_beat)
    if n == 0:
        return np.zeros((0, 2), dtype=np.float32)
    out = np.zeros((d * (ECHO_REPEATS - 1) + n, 2), dtype=np.float32)
    x = last_beat.astype(np.float32)
    # Each repeat fades in and out over a few ms so its edges do not click.
    edge = min(n // 4, int(0.004 * RATE))
    win = np.ones(n, dtype=np.float32)
    if edge > 0:
        win[:edge] = np.linspace(0, 1, edge)
        win[-edge:] = np.linspace(1, 0, edge)
    from scipy.signal import lfilter
    g = 1.0
    for k in range(ECHO_REPEATS):
        g *= ECHO_FEEDBACK
        x = lfilter([0.35], [1, -0.65], x, axis=0).astype(np.float32) if k else x
        out[k * d:k * d + n] += g * x * win[:, None]
    return out


def ramp(plan: Plan) -> float:
    """How long each stage of a blend's way in and way out takes: a quarter
    of a short blend, an eighth of a long one (never under four bars), so a
    long blend is mostly the ride — both records up, locked, the bass swapped
    halfway through it."""
    return min(plan.length / 4, max(plan.length / 8, 16 * plan.beat))


# ── Kaia's hands ─────────────────────────────────────────────────────
#
# On top of the automix she rides the mixer the way a DJ does, every move
# locked to the bars: while two records ride together she pulls both down a
# touch so they sit under the limiter, trades the mids between them phrase by
# phrase, and kills both basslines for the beat before the swap so the new
# one lands; with one record playing she reaches for the EQ into the end of a
# phrase — bass held back, air lifted, mids scooped — and lets go on the one.
# How deep and how often follows her energy. No model, no randomness: which
# gesture comes is a hash of the record and the phrase.

#: Both records while they ride together: about -1.5 dB each.
STAGE = 0.84
#: Bars in the phrases she gestures into, and trades mids over in a ride.
PHRASE_BARS = 16
TRADE_BARS = 8


def kaia_hands(plan: Optional[Plan], t: np.ndarray, energy: float = 0.5, grid=None,
               ratio: float = 1.0, seed: int = 0) -> tuple:
    """Multipliers on the automix — (outgoing low, mid, high, incoming low,
    mid, high), per sample — and a few words for what she is doing."""
    one = np.ones_like(t, dtype=np.float32)
    f = [one.copy() for _ in range(6)]
    e = min(1.0, max(0.0, float(energy)))
    label = ""
    if plan is not None and plan.kind == "blend":
        L, d, b = plan.length, plan.drop, plan.beat
        r = ramp(plan)
        swap = d + L / 2
        lo_w, hi_w = d + 2 * r, swap + tail(plan) - 2 * min(r, tail(plan) / 2)
        now = float(t[-1])
        if hi_w - lo_w >= 16 * b:
            inside = _ease((t - lo_w) / b) * (1 - _ease((t - (hi_w - b)) / b))
            stage = 1 - (1 - STAGE) * inside
            for i in range(6):
                f[i] = f[i] * stage
            # Trading the highs: one record's hats lead each TRADE_BARS, the
            # other's step back. Not the mids: those carry the vocals, and the
            # outgoing's are let run until the handoff.
            depth = 0.06 + 0.06 * e
            phrase = TRADE_BARS * 4 * b
            k = np.floor((t - lo_w) / phrase)
            lead = (k % 2 == 1).astype(np.float32)                   # 1: the incoming leads
            prev = np.where(k >= 1, 1 - lead, lead)
            lead = prev + (lead - prev) * _ease((t - (lo_w + k * phrase)) / b)
            swing = depth * (2 * lead - 1) * inside
            f[2] = f[2] * (1 - swing)
            f[5] = f[5] * (1 + swing)
            if lo_w <= now < hi_w:
                label = f"riding both, trading the hats — the {'new' if lead[-1] > 0.5 else 'old'} one leads"
        if e >= 0.45:
            # The old record's air eased back a little over the bar into the
            # swap. No bass kill: a beat with no bass at all, every blend, was a
            # trick played as a habit, and with the handoff it slammed the new
            # record in.
            bump = _ease((t - (swap - 4 * b)) / (3 * b)) * (1 - _ease((t - swap) / (2 * b)))
            f[2] = f[2] * (1 - 0.12 * e * bump)
            if swap - 4 * b <= now < swap:
                label = "easing the old one's air back into the swap"
    elif plan is None and grid is not None and getattr(grid, "bar_known", False) and e > 0.15:
        bar = 4 * grid.beat / ratio
        bi = (t - grid.downbeat / ratio) / bar + grid.bar0
        ph = int(np.floor(float(bi[-1]) / PHRASE_BARS))
        # Rare and small: a move into every phrase, released on the one, was
        # a beginner riding the EQ for something to do.
        every = 2 if e > 0.7 else 4 if e > 0.4 else 8
        depth = 0.3 + 0.2 * e

        def gesture(n):
            import zlib
            if n < 1 or n % every:
                return None
            return ("tension", "air", "scoop")[zlib.crc32(f"{seed}:{n}".encode()) % 3]

        pos = bi - ph * PHRASE_BARS                                 # bars into this phrase
        g = gesture(ph + 1)                                         # the one being built towards
        if g == "tension":
            f[0] = 1 - 0.4 * depth * _ease(pos - 14)
            label = "holding the bass back into the phrase"
        elif g == "air":
            f[2] = 1 + 0.18 * depth * _ease((pos - 12) / 4)
            label = "lifting the air into the phrase"
        elif g == "scoop":
            f[1] = 1 - 0.22 * depth * _ease((pos - 12) / 2)
            label = "scooping the mids into the phrase"
        # Let the last one go over the first bar of the phrase, not on the one.
        let_go = 1 - _ease(pos)
        if gesture(ph) == "air":
            f[2] = f[2] * (1 + 0.18 * depth * let_go)
        elif gesture(ph) == "tension":
            f[0] = f[0] * (1 - 0.4 * depth * let_go)
        elif gesture(ph) == "scoop":
            f[1] = f[1] * (1 - 0.22 * depth * let_go)
        if float(pos[-1]) < 12 and not (gesture(ph) and float(pos[-1]) < 2):
            label = ""
    return tuple(f), label


IDENTITY = (1.0, 1.0, 1.0, 1.0)
#: The automix with one record playing and nothing coming in.
SOLO = (1.0, 1.0, 1.0, 0.0, 0.0, 0.0)
#: Both decks open: the booth's hands are the whole mix.
BOTH = (1.0, 1.0, 1.0, 1.0, 1.0, 1.0)
#: A deck played by hand takes over once the record on air has been silent
#: (paused, faded down, crossfaded away) this long, or has ended.
HANDOVER_S = 2.0
#: Kaia finishing a mix that was started by hand: the outgoing's fade, in bars.
FINISH_BARS = 8
#: The tempo glide: a record stretched to the set's tempo is moved back toward
#: its own by this much of its tempo at a time, every GLIDE_BARS bars, starting
#: GLIDE_AFTER_BARS after it took over.
GLIDE_STEP = 0.005
#: With this much energy she leaves a record at its last breakdown rather than
#: its outro, and never more than BREAK_EARLY_S before its outro or its end.
BREAK_ENERGY = 0.65
BREAK_EARLY_S = 150.0
GLIDE_BARS = 8
GLIDE_AFTER_BARS = 16
#: Seconds before a blend planned ahead of time starts that the mixer plans it,
#: how long it waits for the incoming's decoder to fill, and how many times it
#: tries before the blend is searched for live.
SCRIPT_AHEAD_S = 15.0
SCRIPT_FILL_S = 4.0
SCRIPT_TRIES = 2


def mix_frames(out_parts, in_parts, g, uo=IDENTITY, ui=IDENTITY, master: float = 1.0, pres=None) -> bytes:
    """The two decks summed: each band times the automix gain (`g`: low, mid,
    high for each record, per sample or constant) times the hands on the
    mixer (`uo`/`ui`: low, mid, high, channel gain). `pres` is the automix
    gain of each record's presence band (`presence`); without it the presence
    follows the high gain. A deck split in three has no presence of its own."""
    gol, gom, goh, gil, gim, gih = (np.asarray(x, dtype=np.float32).reshape(-1, 1) for x in g)
    gop, gip = ((np.asarray(x, dtype=np.float32).reshape(-1, 1) for x in pres) if pres is not None
                else (goh, gih))
    y = np.zeros((FRAME_SAMPLES, 2), dtype=np.float32)
    if out_parts is not None:
        lo, mi, *hi = out_parts
        top = hi[0] * (goh * uo[2]) if len(hi) == 1 else hi[0] * (gop * uo[2]) + hi[1] * (goh * uo[2])
        y += (lo * (gol * uo[0]) + mi * (gom * uo[1]) + top) * uo[3]
    if in_parts is not None:
        lo, mi, *hi = in_parts
        top = hi[0] * (gih * ui[2]) if len(hi) == 1 else hi[0] * (gip * ui[2]) + hi[1] * (gih * ui[2])
        y += (lo * (gil * ui[0]) + mi * (gim * ui[1]) + top) * ui[3]
    if master != 1.0:
        y *= master
    return np.clip(np.rint(_soft_limit(y)), -32768, 32767).astype(np.int16).tobytes()


def headphone_frame(cue: Optional[bytes], master: bytes, mix: float, volume: float) -> bytes:
    """Mix the pre-fader cue and post-master program for the booth's headphones.

    `mix` is 0 (CUE) to 1 (MASTER); with no cue deck, the master remains audible
    regardless of the blend control. The final limiter protects the local output
    when two full-level signals meet in the centre of the blend.
    """
    program = master if len(master) == FRAME_BYTES else SILENCE
    m = np.frombuffer(program, dtype=np.int16).astype(np.float32).reshape(-1, 2)
    if cue is None:
        y = m
    else:
        c = np.frombuffer(cue if len(cue) == FRAME_BYTES else SILENCE,
                          dtype=np.int16).astype(np.float32).reshape(-1, 2)
        x = min(1.0, max(0.0, float(mix)))
        y = c * math.cos(x * math.pi / 2.0) + m * math.sin(x * math.pi / 2.0)
    gain = min(1.0, max(0.0, float(volume)))
    if gain != 1.0:
        y = y * gain
    return np.clip(np.rint(_soft_limit(y)), -32768, 32767).astype(np.int16).tobytes()


#: Above this level the sum is bent smoothly toward full scale rather than
#: clipped: two full records playing together run hot.
LIMIT_FROM = 0.80 * 32767


def _soft_limit(y: np.ndarray) -> np.ndarray:
    a = np.abs(y)
    if a.max() <= LIMIT_FROM:
        return y
    head = 32767 - LIMIT_FROM
    over = a > LIMIT_FROM
    out = y.copy()
    out[over] = np.sign(y[over]) * (LIMIT_FROM + head * np.tanh((a[over] - LIMIT_FROM) / head))
    return out


class Controls:
    """The mixer state under the automix.

    Channel 1/2 can be assigned to crossfader A, B or THRU. The default
    standard curve preserves the legacy overlap law; constant-power and cut
    are selectable. Configuration changes ramp over eight rendered frames.
    Direct crossfader movement remains immediate so the hand follows the
    fader rather than fighting a second automation lag.
    """

    LIMITS = {"trim": (-12.0, 12.0), "high": (0.0, 1.5), "mid": (0.0, 1.5), "low": (0.0, 1.5),
              "fader": (0.0, 1.0)}
    XFADER_CURVES = frozenset({"standard", "constant_power", "cut"})
    XFADER_ASSIGNMENTS = frozenset({"A", "B", "THRU"})
    XFADER_RAMP_FRAMES = 8

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.channels = {1: self._flat(), 2: self._flat()}
        self.xfader: Optional[float] = None
        self.xfader_curve = "standard"
        self.xfader_assignments = {1: "A", 2: "B"}
        self._xfader_gains = {1: 1.0, 2: 1.0}
        self._xfader_ramp: Optional[tuple[dict[int, float], dict[int, float], int]] = None
        self.master = 1.0
        #: VOCAL and MELODY of each channel: None is Kaia's, 1 on, 0 off.
        self.stems: dict[int, dict[str, Optional[float]]] = {1: self._no_stems(), 2: self._no_stems()}
        self.stem_owner: dict[int, str] = {}              # the record a hand set them for
        # Browser headphones are a separate monitor bus: output level and
        # CUE↔MASTER balance never alter the program sent to Discord.
        self.phones = 0.8
        self.phones_mix = 0.0

    @staticmethod
    def _flat() -> dict:
        return {"trim": 0.0, "high": 1.0, "mid": 1.0, "low": 1.0, "fader": 1.0}

    @staticmethod
    def _no_stems() -> dict:
        return {"vocal": None, "melody": None}

    def stem_levels(self, slot: int, kaia: tuple) -> tuple:
        """(voice, melody) for a channel: a hand's setting over Kaia's."""
        mine = self.stems.get(slot)
        if not mine:
            return kaia
        return tuple(k if m is None else m for m, k in zip((mine["vocal"], mine["melody"]), kaia))

    def release_stems(self, slot: int) -> None:
        """Back to Kaia's: the record a hand set them for has left the channel."""
        self.stems[slot] = self._no_stems()
        self.stem_owner.pop(slot, None)

    @staticmethod
    def _number(value: float | str | None) -> Optional[float]:
        if value is None or isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    def _xfader_target(self, slot: int) -> float:
        if self.xfader is None:
            return 1.0
        assignment = self.xfader_assignments.get(slot, "THRU")
        if assignment == "THRU":
            return 1.0
        x = self.xfader
        if self.xfader_curve == "standard":
            # Preserve the existing booth law exactly: both decks are full
            # around the centre and each attenuates linearly over its outer half.
            return min(1.0, 2.0 * (1.0 - x)) if assignment == "A" else min(1.0, 2.0 * x)
        if self.xfader_curve == "constant_power":
            return math.cos(x * math.pi / 2.0) if assignment == "A" else math.sin(x * math.pi / 2.0)
        # A cut curve hands the signal from A to B at the midpoint. At exactly
        # 0.5 the B side owns the signal, so there is no ambiguous double-on frame.
        return (1.0 if x < 0.5 else 0.0) if assignment == "A" else (0.0 if x < 0.5 else 1.0)

    def _start_xfader_config_ramp(self) -> None:
        start = dict(self._xfader_gains)
        target = {slot: self._xfader_target(slot) for slot in (1, 2)}
        if all(math.isclose(start[slot], target[slot], abs_tol=1e-9) for slot in (1, 2)):
            self._xfader_gains = target
            self._xfader_ramp = None
            return
        self._xfader_ramp = (start, target, 0)

    def advance_frame(self) -> None:
        """Advance configuration crossfades once per committed 20 ms PCM frame."""
        if self._xfader_ramp is None:
            return
        start, target, frame = self._xfader_ramp
        frame += 1
        phase = min(1.0, frame / self.XFADER_RAMP_FRAMES)
        weight = 0.5 - 0.5 * math.cos(math.pi * phase)
        self._xfader_gains = {
            slot: start[slot] + (target[slot] - start[slot]) * weight
            for slot in (1, 2)
        }
        if frame >= self.XFADER_RAMP_FRAMES:
            self._xfader_gains = target
            self._xfader_ramp = None
        else:
            self._xfader_ramp = (start, target, frame)

    def set(self, slot: Optional[int], name: str, value: float | str | None) -> bool:
        if name == "xfader":
            if value is None:
                self.xfader = None
            else:
                number = self._number(value)
                if number is None:
                    return False
                self.xfader = min(1.0, max(0.0, number))
            # The fader is a direct performance control; follow the hand now.
            self._xfader_ramp = None
            self._xfader_gains = {deck: self._xfader_target(deck) for deck in (1, 2)}
            return True
        if name == "xfader_curve":
            curve = value.lower() if isinstance(value, str) else ""
            if curve not in self.XFADER_CURVES:
                return False
            if curve != self.xfader_curve:
                self.xfader_curve = curve
                self._start_xfader_config_ramp()
            return True
        if name == "xfader_assignment":
            assignment = value.upper() if isinstance(value, str) else ""
            if slot is None or slot not in (1, 2) or assignment not in self.XFADER_ASSIGNMENTS:
                return False
            if assignment != self.xfader_assignments[slot]:
                self.xfader_assignments[slot] = assignment
                self._start_xfader_config_ramp()
            return True
        if name in ("phones", "phones_mix"):
            if slot is not None:
                return False
            number = self._number(value)
            if number is None:
                return False
            attr = "phones" if name == "phones" else "phones_mix"
            setattr(self, attr, min(1.0, max(0.0, number)))
            return True
        if name == "master":
            number = self._number(value)
            if number is None:
                return False
            self.master = min(1.5, max(0.0, number))
            return True
        if name in ("vocal", "melody"):
            if slot is None or slot not in self.stems or isinstance(value, bool) or value not in (None, 0, 1):
                return False
            self.stems[slot][name] = None if value is None else float(value)
            return True
        if slot is not None and slot in self.channels and name in self.LIMITS:
            number = self._number(value)
            if number is None:
                return False
            lo, hi = self.LIMITS[name]
            self.channels[slot][name] = min(hi, max(lo, number))
            return True
        return False

    def channel(self, slot: int) -> tuple:
        """(low, mid, high, gain) multipliers for one channel."""
        c = self.channels.get(slot) or self._flat()
        gain = c["fader"] * 10 ** (c["trim"] / 20)
        if self.xfader is not None:
            gain *= self._xfader_gains.get(slot, 1.0)
        return (c["low"], c["mid"], c["high"], gain)

    def channel_pre_fader(self, slot: int) -> tuple:
        """PFL path: channel EQ and trim, deliberately before fader/crossfader."""
        c = self.channels.get(slot) or self._flat()
        return (c["low"], c["mid"], c["high"], 10 ** (c["trim"] / 20))

    def flat(self) -> bool:
        return (self.xfader is None and self.master == 1.0
                and all(c == self._flat() for c in self.channels.values()))

    def state(self) -> dict:
        return {
            "channels": {str(k): dict(v) for k, v in self.channels.items()},
            "xfader": self.xfader,
            "xfader_curve": self.xfader_curve,
            "xfader_assignments": {str(k): v for k, v in self.xfader_assignments.items()},
            "master": self.master,
            "stems": {str(k): dict(v) for k, v in self.stems.items()},
            "phones": self.phones,
            "phones_mix": self.phones_mix,
        }


# ── bounded master effects ─────────────────────────────────────────
# First effect: tempo-synchronised echo. Keep the processor in this shared
# module so the standalone KaiaBooth copy needs no unsynchronised import.
FX_MAX_DELAY_S = 5.0
FX_MIN_BPM = 50.0
FX_MAX_BPM = 240.0
FX_ECHO_BEAT_CHOICES = (0.5, 1.0, 2.0, 4.0)
FX_MAX_FEEDBACK = 0.65
FX_MAX_WET = 0.50
FX_PARAMETER_RAMP_FRAMES = 8
FX_TAIL_REPEATS = 6
FX_TAIL_FADE_FRAMES = 8


def _fx_finite_number(value) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


class TempoEcho:
    """A finite feedback echo on the rendered master bus.

    The delay is selected from the on-air tempo when enabled. Delay length
    cannot change while an echo or its tail is active, avoiding a moving read
    head and discontinuous repeats. Feedback is always <= 0.65 and wet gain
    <= 0.50. Stopping closes the input gate but lets six repeats decay, with
    the final eight frames ramped to silence.
    """

    def __init__(self) -> None:
        capacity = int(FX_MAX_DELAY_S * RATE) + 1
        self._buffer = np.zeros((capacity, 2), dtype=np.float32)
        self._offsets = np.arange(FRAME_SAMPLES, dtype=np.int64)
        self._write = 0
        self._delay_samples = 0
        self._beats = 1.0
        self._bpm = 0.0
        self._feeding = False
        self._tail_frames = 0
        self._tail_fade_started = False
        self._feedback = 0.0
        self._wet = 0.0
        self._feedback_from = 0.0
        self._feedback_target = 0.0
        self._wet_from = 0.0
        self._wet_target = 0.0
        self._ramp_remaining = 0

    @property
    def active(self) -> bool:
        return self._feeding

    @property
    def tail_active(self) -> bool:
        return not self._feeding and self._tail_frames > 0

    def _start_ramp(self, feedback: float, wet: float) -> None:
        self._feedback_from = self._feedback
        self._feedback_target = feedback
        self._wet_from = self._wet
        self._wet_target = wet
        self._ramp_remaining = FX_PARAMETER_RAMP_FRAMES

    def set(
        self,
        enabled: bool,
        *,
        bpm: float | None = None,
        beats: float = 1.0,
        feedback: float = 0.35,
        wet: float = 0.30,
    ) -> bool:
        """Start/update the echo, or stop feeding it and release its finite tail.

        Invalid or unsupported parameters are rejected instead of silently
        widening the advertised range. Enabling requires a known, plausible
        playback BPM. A running delay can change its feedback/wet values, but
        not its beat length; a new length is accepted after the tail clears.
        """
        if not isinstance(enabled, bool):
            return False
        if not enabled:
            if self._feeding:
                self._feeding = False
                repeats = int(math.ceil(self._delay_samples / FRAME_SAMPLES))
                self._tail_frames = repeats * FX_TAIL_REPEATS
                self._tail_fade_started = False
            return True

        tempo = _fx_finite_number(bpm)
        beat_count = _fx_finite_number(beats)
        fb = _fx_finite_number(feedback)
        wet_gain = _fx_finite_number(wet)
        if (
            tempo is None or not FX_MIN_BPM <= tempo <= FX_MAX_BPM
            or beat_count not in FX_ECHO_BEAT_CHOICES
            or fb is None or not 0.0 <= fb <= FX_MAX_FEEDBACK
            or wet_gain is None or not 0.0 <= wet_gain <= FX_MAX_WET
        ):
            return False

        if (self._feeding or self.tail_active) and beat_count != self._beats:
            return False
        delay_samples = (
            self._delay_samples if self._feeding or self.tail_active
            else int(round(RATE * 60.0 / tempo * beat_count))
        )
        if not FRAME_SAMPLES < delay_samples < len(self._buffer) - FRAME_SAMPLES:
            return False

        if not self._feeding and not self.tail_active:
            self._buffer.fill(0.0)
            self._write = 0
            self._delay_samples = delay_samples
            self._bpm = tempo
        self._beats = beat_count
        self._feeding = True
        self._tail_frames = 0
        self._tail_fade_started = False
        self._start_ramp(fb, wet_gain)
        return True

    def process(self, frame: bytes) -> bytes:
        """Process exactly one 20 ms stereo s16le frame; no decode or allocation growth."""
        if len(frame) != FRAME_BYTES or (not self._feeding and not self.tail_active):
            return frame

        dry = np.frombuffer(frame, dtype=np.int16).astype(np.float32).reshape(FRAME_SAMPLES, 2)
        if self._ramp_remaining:
            elapsed = FX_PARAMETER_RAMP_FRAMES - self._ramp_remaining + 1
            phase = elapsed / FX_PARAMETER_RAMP_FRAMES
            weight = 0.5 - 0.5 * math.cos(math.pi * phase)
            self._feedback = self._feedback_from + (
                self._feedback_target - self._feedback_from
            ) * weight
            self._wet = self._wet_from + (self._wet_target - self._wet_from) * weight
            self._ramp_remaining -= 1

        write_indices = (self._write + self._offsets) % len(self._buffer)
        read_indices = (write_indices - self._delay_samples) % len(self._buffer)
        delayed = self._buffer[read_indices].copy()
        if self._feeding:
            self._buffer[write_indices] = dry + delayed * self._feedback
        else:
            self._buffer[write_indices] = delayed * self._feedback
        mixed = dry + delayed * self._wet
        self._write = (self._write + FRAME_SAMPLES) % len(self._buffer)

        if not self._feeding:
            self._tail_frames -= 1
            if self._tail_frames <= FX_TAIL_FADE_FRAMES and not self._tail_fade_started:
                self._tail_fade_started = True
                self._start_ramp(0.0, 0.0)
            if self._tail_frames <= 0:
                self.cancel()
        limited = _soft_limit(mixed)
        return np.clip(np.rint(limited), -32768, 32767).astype(np.int16).tobytes()

    def cancel(self) -> None:
        """Immediately clear all delay state for hand-back, skip reset or shutdown."""
        self._buffer.fill(0.0)
        self._write = 0
        self._delay_samples = 0
        self._beats = 1.0
        self._bpm = 0.0
        self._feeding = False
        self._tail_frames = 0
        self._tail_fade_started = False
        self._feedback = self._wet = 0.0
        self._feedback_from = self._feedback_target = 0.0
        self._wet_from = self._wet_target = 0.0
        self._ramp_remaining = 0

    def snapshot(self) -> dict:
        return {
            "enabled": self._feeding,
            "tail": self.tail_active,
            "beats": self._beats,
            "bpm": round(self._bpm, 2) if self._bpm else None,
            "delay_s": round(self._delay_samples / RATE, 4) if self._delay_samples else 0.0,
            "feedback": round(self._feedback_target, 3),
            "wet": round(self._wet_target, 3),
            "tail_remaining_s": round(self._tail_frames * FRAME_MS / 1000.0, 2),
        }


@dataclass(frozen=True)
class PendingLoopExit:
    """Prepared program/PFL decoders waiting for the next loop wrap."""
    old: Deck
    preview: Deck
    boundary: int
    after_skip: bool
    head_old: Optional[Deck]
    head_preview: Optional[Deck]


class CrossfadeSource(_AudioSource):
    """Plays decks one after another, mixing each into the next on the beat.

    `pick(deck)` returns the Next record for after `deck`, or None. `grid_at`
    finds the outgoing record's beat round a point, and `verify` measures a
    planned blend on the two records (both patched out in tests)."""

    def __init__(self, first: Deck, pick: Callable[[Deck], Optional[Next]],
                 stream_factory=open_pcm, on_change: Optional[Callable[[library.Record], None]] = None,
                 mix_beats: int = MIX_BEATS, grid_at: Optional[Callable] = None,
                 verify: Optional[Callable] = None,
                 scripted: Optional[Callable[[Deck, Next], Optional[Plan]]] = None,
                 stored: Optional[Callable[[Deck, Next, int], Optional[dict]]] = None):
        # Every frame goes through a deck's crossover from the first one on:
        # scipy and the filters are readied here, not on the render path.
        _crossover()
        self.current: Optional[Deck] = first
        self.incoming: Optional[Deck] = None
        self.plan: Optional[Plan] = None
        self._pick = pick
        self._factory = stream_factory
        self._on_change = on_change
        self._mix_beats = mix_beats
        self._grid_at = grid_at or _default_grid_at
        self._verify = verify
        self._on_picked: Optional[Callable[[Next], None]] = None
        self.say: Optional[Callable[[str, str], None]] = None     # the session's feed (`dj_voice`)
        #: Other records to try, readied, when her pick will not lock with the
        #: record on air (`RecordsSession._alternatives`).
        self.alternatives: Optional[Callable[[Deck, Next], Iterable[Next]]] = None
        #: The blend from the record on air into the one queued, planned ahead
        #: of time (`set_script.lookup`), or None: searched live as always.
        self.scripted = scripted
        self.unpicked: Optional[Callable[[Next], None]] = None   # a pick made and not used
        #: What was stored for that pair at a blend length (`set_script.stored_for`):
        #: a skip into it tries the incoming's planned cue first.
        self.stored = stored
        self._queued: Optional[Next] = None
        self._picking = False
        self._exhausted = False             # the last pick found nothing to play
        self._planning = False
        # Preserve an explicit NEXT requested while an end planner owns the slot.
        self._pending_planning_mode: Optional[str] = None
        self._start_frame: Optional[int] = None
        self.frames_sent = 0
        # What the mixer is doing, for the DJ dashboard: pre-fader levels of
        # each deck and the mix (dBFS), the band gains applied this frame, and
        # every transition planned.
        self.levels = {"a": -90.0, "b": -90.0, "master": -90.0}
        #: Every frame's levels, (frame number, slot on air, on-air dB, other dB,
        #: master dB): the booth's meters play these back frame by frame. One
        #: sample every 40 ms, polled at 20 Hz, missed most kicks.
        self.meter: deque = deque(maxlen=128)
        self.applied = SOLO
        #: Kaia's own hands this frame — her multipliers on (outgoing low, mid,
        #: high, incoming low, mid, high), apart from the automix — so the booth
        #: can show which knob she is turning and by how much.
        self.hands_now = (1.0,) * 6
        self.history: list[dict] = []
        self.planning_mode: Optional[str] = None
        self.controls = Controls()
        # The master FX bus runs on the buffered mixer worker, never in Discord's voice callback.
        self.effects = TempoEcho()
        # A private decoder feeds PFL without advancing, splitting or stealing
        # frames from either program deck. Stream clients receive bounded PCM.
        self._headphones_deck: Optional[Deck] = None
        self._headphones_slot: Optional[int] = None
        self._headphones_generation = 0
        self._headphone_streams: list[queue.Queue[bytes]] = []
        self._headphone_history: deque[bytes] = deque(maxlen=50)
        # A warmed post-loop decoder is committed at the next loop boundary.
        self._pending_loop_exit: Optional[PendingLoopExit] = None
        self.paused: set = set()                  # deck slots someone paused at the booth
        # The free deck at the booth: a record loaded by hand (`by_hand`), its
        # cue point (seconds of its own time; None: Kaia's choice), and a deck
        # played by hand (`hand`), started synced on the beat, mixed by the
        # faders until it takes over.
        self.cue: Optional[float] = None
        self.by_hand = False
        self.hand: Optional[Deck] = None
        self.hand_next: Optional[Next] = None
        self.hand_synced = False
        self._hand_k: Optional[int] = None        # the on-air deck's frame it starts on
        self._hand_on = False
        self._hand_quiet = 0
        self._hand_starting = False
        self._gen = 0                             # bumped by every hand on the free deck
        # Kaia's hands on the mixer (`kaia_hands`), how much energy she has
        # for them (0–1, from her mood), and what she is doing right now.
        self.rides = True
        self.key_sync = True                      # shift a clashing incoming a semitone to fit
        self.journal = True                       # off for a rehearsal: nothing it plays was played
        self.script_fill_s = SCRIPT_FILL_S        # how long a planned-ahead blend waits for its decoder
        # The tempo glide: the record on air respliced, a step nearer its own
        # tempo, onto a fresh decoder (`_splice`: deck, frame it starts on,
        # frame it takes over on), so every deck keeps one constant stretch.
        self.tempo_glide = True
        self._splice: Optional[tuple] = None
        self._gliding = False
        self._glide_next = int(GLIDE_AFTER_BARS * 2 * FRAMES_PER_S)
        self.energy = 0.5
        self.gesture = ""
        # An echo-out: the outgoing's last beat as it is captured (`_echo_cap`,
        # for the plan `_echo_for`), then its repeats playing out from the drop
        # (`_echo_tail` from sample `_echo_pos`), across the change of record.
        self._echo_for: Optional[Plan] = None
        self._echo_cap: list = []
        self._echo_tail: Optional[np.ndarray] = None
        self._echo_pos = 0
        from utils.audio.dj_skills import SkillScheduler
        self.skill_scheduler = SkillScheduler()
        self._lock = threading.RLock()
        self._prefetch()

    def is_opus(self) -> bool:
        return False

    def _scout(self, deck: Deck) -> None:
        """Find where `deck` can be left before its end (off the audio
        thread): the mix out of it is then planned early enough to be there."""
        if getattr(deck, "outs", ()) is not None or deck._scouting:
            return
        deck._scouting = True

        def run():
            outs: list = []
            lead = 0.0
            try:
                from utils.audio import songmap
                end_own = _music_end(deck) * deck.ratio
                outs = songmap.out_points(deck.record.path, end_own, deck.record.bpm, deck.end * deck.ratio)
                if outs:
                    lead = max(0.0, end_own - min(t for _, t in outs))
            except Exception as e:
                log_debug(f"[records] no way out found for {deck.record.name}: {e}")
            deck.outs, deck.out_lead = outs, lead
        threading.Thread(target=run, daemon=True, name="kaia-records-scout").start()

    def _plan_ahead(self, cur: Deck) -> float:
        """Seconds before the end of `cur` its way out is planned: room for the
        blend and the search, and for leaving at its outro or last breakdown —
        or for a blend planned ahead of time that starts earlier than that."""
        rate = cur.ratio * getattr(cur, "pitch_rate", 1.0)
        ahead = self._mix_beats * 0.6 + 90 + getattr(cur, "out_lead", 0.0) / rate
        own = getattr(cur, "script_start", None)
        if own is not None:
            ahead = max(ahead, cur.end - own / rate + SCRIPT_AHEAD_S)
        return ahead

    def _swaps(self, deck: Deck) -> list:
        """Where the bass swap out of `deck` is tried before the end of its
        music, in order: [(seconds as played, "outro" | "break")]. Its outro,
        where it has one. Its last breakdown first when she has the energy to
        skip the lull — or for one record in three, whatever her mood, so two
        sets are not mixed at the same places."""
        outs = dict(getattr(deck, "outs", None) or ())
        order = ["outro"]
        if "break" in outs:
            import zlib
            eager = self.energy >= BREAK_ENERGY or zlib.crc32(deck.record.path.encode("utf-8")) % 3 == 0
            end_own = (deck.end * deck.ratio) if "outro" not in outs else outs["outro"]
            if eager and end_own - outs["break"] <= BREAK_EARLY_S:
                order = ["break", "outro"]
        return [(outs[k] / deck.ratio, k) for k in order if k in outs]

    def _prefetch(self) -> None:
        if self.current is not None:
            self._scout(self.current)
        if self._picking or self._queued or self.current is None:
            return
        self._picking = True
        deck, gen = self.current, self._gen

        def run():
            picked = None
            start = None
            try:
                picked = self._pick(deck)
                if picked is not None and self.scripted is not None:
                    stored = self.scripted(deck, picked)
                    start = stored.start * deck.ratio if stored is not None else None
            except Exception as e:
                log_warning(f"[records] could not choose the next record: {e}")
            finally:
                with self._lock:
                    kept = gen == self._gen and deck is self.current and self._queued is None
                    if kept:
                        self._queued = picked
                        self._exhausted = picked is None
                        deck.script_start = start
                    self._picking = False
                if not kept:
                    # Something newer was asked for while this was being picked: a
                    # request it had taken goes back, and the pick is made again.
                    if picked is not None and self.unpicked is not None:
                        self.unpicked(picked)
                    if self.hand is None:
                        self._prefetch()
        threading.Thread(target=run, daemon=True, name="kaia-records-pick").start()

    def skip(self) -> None:
        """Bring the next record in at the next phrase it can land on. A blend
        planned for later (the end of the record) that has not started is
        called off and planned again from here; a skip already planned is kept.
        With a deck playing by hand, Kaia finishes that mix instead."""
        if self.hand is not None:
            self.finish()
            return
        with self._lock:
            loop_slot = (self.current.slot if self.current is not None and getattr(self.current, "loop_active", False)
                         else None)
        if loop_slot is not None:
            threading.Thread(target=lambda: self.set_loop(loop_slot, None, after_skip=True),
                             daemon=True, name="kaia-records-loop-skip").start()
            return
        with self._lock:
            rolling_slot = self.current.slot if self.current is not None and self.current.roll_active else None
        if rolling_slot is not None:
            self.set_roll(rolling_slot, 1, pressed=False)
        with self._lock:
            bending_slot = (
                self.current.slot if self.current is not None and self.current.bend["active"] else None
            )
        if bending_slot is not None:
            self.set_bend(bending_slot, 1.0, release=True)
        with self._lock:
            # A skip already on its way stays on its way. Planned again from now,
            # each press moved it a phrase later — and the planner's search and a
            # fresh decoder ran again every time: pressed repeatedly, each
            # press pushed the echo two seconds on.
            pending = self.plan if (self.plan is not None and not self.blend_started()) else None
            if (pending is not None and pending.mode == "skip") or \
                    (self._planning and self.planning_mode == "skip") or \
                    self._pending_planning_mode == "skip":
                log_debug("[records] skip pressed again; the one on its way stands")
                return
            if self._call_off_plan():
                log_debug("[records] the planned blend was called off for a skip")
        self._begin_planning("skip")

    # ── the free deck, by hand ──────────────────────────────────────

    def blend_started(self) -> bool:
        cur, plan = self.current, self.plan
        if plan is None or cur is None:
            return False
        return plan.kind == "out" or (self._start_frame is not None and cur.played >= self._start_frame - 10)

    def _call_off_plan(self) -> bool:
        """Call off a planned transition that has not started (and any being
        planned). True if one was."""
        self._gen += 1
        plan = self.plan
        if plan is None or self.blend_started():
            return False
        incoming, self.incoming = self.incoming, None
        self.plan, self._start_frame = None, None
        self.skill_scheduler.cancel_blend()
        if incoming:
            incoming.close()
        self._queued = self._queued or plan.nxt
        log_info(f"[records] the {plan.kind} into {plan.nxt.record.name} was called off before it began")
        self._journal_row({"status": "called_off", "kind": plan.kind, "to": plan.nxt.record.name})
        return True

    def free_slot(self) -> int:
        return 3 - self.current.slot if self.current else 2

    def hand_audible(self) -> bool:
        return self.hand is not None and self._hand_on and self.controls.channel(self.hand.slot)[3] > 1e-3

    def load(self, nxt: Next) -> str:
        """Put `nxt` on the free deck now, replacing whatever Kaia had lined up
        there (a blend not yet started is called off). Its channel fader goes
        down, as a DJ's would; Kaia brings it back up if she mixes it in.
        "loaded", "after" (a blend into that deck is under way: it can only
        come after), or "busy" (a deck playing by hand is up on its fader)."""
        with self._lock:
            if self.blend_started():
                return "after"
            if self.hand_audible():
                return "busy"
            self._drop_hand()
            self._call_off_plan()
            self._queued, self._exhausted = nxt, False
            self.cue, self.by_hand = None, True
            self.controls.set(self.free_slot(), "fader", 0.0)
        log_action(f"[records] {nxt.record.name} loaded on deck {self.free_slot()} from the booth")
        return "loaded"

    def default_cue(self, nxt: Optional[Next]) -> float:
        """Where Kaia would start a record: its bar one, else its first sound."""
        if nxt is None:
            return 0.0
        return nxt.grid.downbeat if nxt.grid and nxt.grid.bar_known else nxt.lead

    @staticmethod
    def snap(grid, pos: float) -> float:
        """`pos` on the nearest bar of `grid` (the nearest beat if the bar is not known)."""
        if grid is None:
            return max(0.0, pos)
        step = grid.beat * (4 if grid.bar_known else 1)
        k = round((pos - grid.downbeat) / step)
        out = grid.downbeat + k * step
        return out if out >= 0 else out + step

    def set_cue(self, pos: float) -> bool:
        """Move the free deck's cue point (snapped to a bar). A deck playing by
        hand jumps there, back on the beat."""
        with self._lock:
            replan = None
            if self.hand is None and self._queued is None and self.plan is not None and not self.blend_started():
                # The record on the free deck is already in Kaia's plan (she
                # plans the end of a record minutes ahead): take it back out,
                # or the cue was refused and the deck snapped to its start.
                replan = self.plan.mode
                self._call_off_plan()
            nxt = self.hand_next if self.hand is not None else self._queued
            if nxt is None:
                return False
            pos = min(max(0.0, float(pos)), max(0.0, nxt.seconds - 8.0))
            self.cue = self.snap(nxt.grid, pos)
            playing = self.hand is not None
            if playing:
                self._drop_hand(keep_cue=True)
            elif not self.blend_started():
                # A plan made, or being made, from the old cue is called off;
                # the next one is made from this one, for the same reason.
                replan = replan or (self.plan.mode if self.plan is not None else None)
                self._call_off_plan()
        if playing:
            self.play_hand()
        elif replan:
            self._begin_planning(replan)
        return True

    def _loop_bounds(self, grid, own: float, beats: int) -> Optional[tuple[float, float]]:
        """Choose a two-bar-ahead phrase start and a beat-counted end."""
        lead = own + 8 * grid.beat
        if grid.tracked:
            ticks = grid.ticks
            if ticks is None:
                return None
            start = grid.tick_bar(lead, every=2)
            if start is None:
                return None
            index = int(np.searchsorted(ticks, start - 1e-6))
            if index >= len(ticks) or abs(float(ticks[index]) - start) > 0.025:
                return None
            end_index = index + beats
            if end_index >= len(ticks):
                return None
            end = float(ticks[end_index])
        else:
            start = grid.next_bar(lead, 1.0, every=2)
            end = start + beats * grid.beat
        return (float(start), float(end)) if end > start else None

    def set_loop(self, slot: int, beats: Optional[int], *, after_skip: bool = False) -> bool:
        """Set a beat-quantized loop, or exit it at its next wrap boundary.

        Loop audio is decoded into a bounded PCM tuple on this request thread.
        The renderer only indexes that tuple; it never seeks, reads disk, or
        allocates the loop buffer. Its monotonic frame counter remains separate
        from the source-time playhead exposed by Deck.at().
        """
        if isinstance(slot, bool) or slot not in (1, 2):
            return False
        if beats is not None and (isinstance(beats, bool) or beats not in (1, 2, 4, 8)):
            return False

        if beats is None:
            with self._lock:
                deck = self.current if self.current is not None and self.current.slot == slot else None
                loop = deck._loop if deck is not None else None
                if deck is None or loop is None:
                    return False
                pending = self._pending_loop_exit
                if pending is not None and pending.old is deck:
                    if after_skip and not pending.after_skip:
                        self._pending_loop_exit = replace(pending, after_skip=True)
                    return True
                if (self.plan is not None or self.incoming is not None or self._planning
                        or self._pending_planning_mode is not None):
                    return False
                if deck.played < loop.start_played:
                    deck._loop = None
                    head = self._headphones_deck
                    if (head is not None and self._headphones_slot == slot
                            and head._loop is not None and head._loop.frames is loop.frames):
                        head._loop = None
                    plan_now = after_skip
                    preview_source = None
                else:
                    plan_now = False
                    head_old = (self._headphones_deck
                                if self._headphones_slot == slot else None)
                    preview_source = (deck, loop, deck.end * deck.ratio, deck.ratio,
                                      deck.gain, deck.semitones, deck.grid, head_old)
            if preview_source is None:
                if plan_now:
                    self._begin_planning("skip")
                return True
            old, loop, total_own, ratio, gain, semitones, grid, head_old = preview_source
            if loop.end_own >= total_own - 0.04:
                return False
            preview = None
            try:
                preview = Deck(old.record, ratio, total_own, self._factory, gain=gain,
                               offset=loop.end_own, semitones=semitones)
                if not _wait_deck(preview, 5, 2.0):
                    preview.close()
                    return False
            except Exception as exc:
                if preview is not None:
                    preview.close()
                log_warning(f"[records] loop exit decoder could not start: {exc}")
                return False
            head_preview = None
            if head_old is not None:
                try:
                    head_preview = Deck(old.record, ratio, total_own, self._factory, gain=gain,
                                        offset=loop.end_own, semitones=semitones)
                    if not _wait_deck(head_preview, 5, 2.0):
                        head_preview.close()
                        preview.close()
                        return False
                except Exception as exc:
                    if head_preview is not None:
                        head_preview.close()
                    preview.close()
                    log_warning(f"[records] headphone loop exit decoder could not start: {exc}")
                    return False
            assert preview is not None
            with self._lock:
                stale = (self.current is not old or old._loop is not loop
                         or self.plan is not None or self.incoming is not None
                         or self._planning or self._pending_planning_mode is not None)
                if not stale:
                    count = len(loop.frames)
                    elapsed = max(0, old.played - loop.start_played)
                    cycles = (elapsed + count - 1) // count
                    boundary = loop.start_played + cycles * count
                    if boundary < old.played:
                        boundary += count
                    if slot in self.paused:
                        boundary = old.played
                    self._pending_loop_exit = PendingLoopExit(
                        old, preview, boundary, after_skip, head_old, head_preview
                    )
            if stale:
                preview.close()
                if head_preview is not None:
                    head_preview.close()
                return False
            return True

        with self._lock:
            deck = self.current if self.current is not None and self.current.slot == slot else None
            if (deck is None or deck.loop_active or deck.roll_active or deck.bend["active"] or deck.pitch_control_active or deck.grid is None or not deck.grid.bar_known
                    or self.plan is not None or self.incoming is not None or self.hand is not None
                    or self._planning or self._pending_planning_mode is not None
                    or self._pending_loop_exit is not None or slot in self.paused):
                return False
            grid = deck.grid
            own = max(0.0, deck.at() * deck.ratio)
            bounds = self._loop_bounds(grid, own, beats)
            if bounds is None:
                return False
            start_own, end_own = bounds
            total_own = deck.end * deck.ratio
            if start_own < own or end_own >= total_own - 0.04:
                return False
            old = deck
            ratio, gain, semitones = deck.ratio, deck.gain, deck.semitones

        loop_frames = int(round((end_own - start_own) / ratio * FRAMES_PER_S))
        if not 1 <= loop_frames <= 500:
            return False
        preview = None
        pcm: list[bytes] = []
        try:
            preview = Deck(old.record, ratio, end_own, self._factory,
                           buffer_frames=max(150, loop_frames + 5), gain=gain,
                           offset=start_own, semitones=semitones)
            preview.stem_target = old.stem_target
            deadline = time.monotonic() + 20.0
            while len(pcm) < loop_frames and time.monotonic() < deadline:
                if preview.ready(1):
                    frame = preview.frame()
                    if frame is None:
                        break
                    pcm.append(frame)
                else:
                    time.sleep(0.005)
            if len(pcm) != loop_frames:
                return False
        except Exception as exc:
            log_warning(f"[records] loop buffer could not be prepared: {exc}")
            return False
        finally:
            if preview is not None:
                preview.close()

        with self._lock:
            head = (self._headphones_deck
                    if self._headphones_slot == slot else None)
            stale = (
                self.current is not old or old.loop_active or old.roll_active
                or old.bend["active"] or old.pitch_control_active
                or self.plan is not None or self.incoming is not None or self.hand is not None
                or self._planning or self._pending_planning_mode is not None
                or self._pending_loop_exit is not None or slot in self.paused
                or (head is not None and (
                    head.loop_active or head.roll_active
                    or head.bend["active"] or head.pitch_control_active
                ))
            )
            frames_until = int(round((start_own / ratio - old.at()) * FRAMES_PER_S))
            if not stale and frames_until >= 2:
                loop_frames_pcm = tuple(pcm)
                old._loop = DeckLoop(loop_frames_pcm, old.played + frames_until,
                                     start_own, end_own, beats)
                if head is not None:
                    head._loop = DeckLoop(loop_frames_pcm, head.played + frames_until,
                                          start_own, end_own, beats)
        if stale or frames_until < 2:
            return False
        log_info(f"[records] deck {slot} armed a {beats}-beat loop at {start_own:.3f}s")
        return True

    def _roll_bounds(self, grid, own: float, beats: int) -> Optional[tuple[float, float]]:
        """Choose the next counted bar and a bounded 1/2/4/8-beat roll segment."""
        if grid is None or not grid.bar_known:
            return None
        lead = own + 2 * grid.beat
        if grid.tracked:
            ticks = grid.ticks
            if ticks is None:
                return None
            start = grid.tick_bar(lead, every=1)
            if start is None:
                return None
            index = int(np.searchsorted(ticks, start - 1e-6))
            if index >= len(ticks) or abs(float(ticks[index]) - start) > 0.025:
                return None
            end_index = index + beats
            if end_index >= len(ticks):
                return None
            end = float(ticks[end_index])
        else:
            start = grid.next_bar(lead, 1.0, every=1)
            end = start + beats * grid.beat
        return (float(start), float(end)) if end > start else None

    def set_roll(self, slot: int, beats: int, *, pressed: bool) -> bool:
        """Arm or release a momentary slip roll on the on-air deck.

        The roll phrase is decoded on this request thread. While it repeats,
        each output frame also consumes the matching frame from the live deck
        decoder, keeping the underlying source clock moving. Release blends
        back to that live position over four frames. A hard hold timeout is
        enforced in Deck.frame() if the browser loses its pointer-up event.
        """
        if isinstance(slot, bool) or slot not in (1, 2) or not isinstance(pressed, bool):
            return False
        if pressed and (isinstance(beats, bool) or beats not in (1, 2, 4, 8)):
            return False

        if not pressed:
            with self._lock:
                deck = self.current if self.current is not None and self.current.slot == slot else None
                if deck is None:
                    return False
                if not deck.roll_active:
                    return True  # pointer-up after a failed/too-early arm is harmless
                deck.stop_roll()
                head = (self._headphones_deck
                        if self._headphones_slot == slot else None)
                if head is not None:
                    head.stop_roll()
            return True

        with self._lock:
            deck = self.current if self.current is not None and self.current.slot == slot else None
            if (deck is None or deck.loop_active or deck.roll_active or deck.bend["active"] or deck.pitch_control_active or deck.grid is None
                    or not deck.grid.bar_known or self.plan is not None or self.incoming is not None
                    or self.hand is not None or self._planning or self._pending_planning_mode is not None
                    or self._pending_loop_exit is not None or slot in self.paused):
                return False
            grid = deck.grid
            own = max(0.0, deck.at() * deck.ratio)
            bounds = self._roll_bounds(grid, own, beats)
            if bounds is None:
                return False
            start_own, end_own = bounds
            total_own = deck.end * deck.ratio
            if start_own < own or end_own >= total_own - 0.04:
                return False
            old = deck
            ratio, gain, semitones = deck.ratio, deck.gain, deck.semitones
            head_old = (
                self._headphones_deck
                if self._headphones_slot == slot
                else None
            )

        roll_frames = int(round((end_own - start_own) / ratio * FRAMES_PER_S))
        if not 1 <= roll_frames <= 500:
            return False

        preview = None
        pcm: list[bytes] = []
        try:
            preview = Deck(
                old.record, ratio, end_own, self._factory,
                buffer_frames=max(150, roll_frames + 5), gain=gain,
                offset=start_own, semitones=semitones,
            )
            preview.stem_target = old.stem_target
            deadline = time.monotonic() + 20.0
            while len(pcm) < roll_frames and time.monotonic() < deadline:
                if preview.ready(1):
                    frame = preview.frame()
                    if frame is None:
                        break
                    pcm.append(frame)
                else:
                    time.sleep(0.005)
            if len(pcm) != roll_frames:
                return False
        except Exception as exc:
            log_warning(f"[records] slip-roll PCM could not be prepared: {exc}")
            return False
        finally:
            if preview is not None:
                preview.close()

        with self._lock:
            stale = (
                self.current is not old or old.loop_active or old.roll_active
                or old.bend["active"] or old.pitch_control_active
                or self.plan is not None or self.incoming is not None or self.hand is not None
                or self._planning or self._pending_planning_mode is not None
                or self._pending_loop_exit is not None or slot in self.paused
            )
            frames_until = int(round((start_own / ratio - old.at()) * FRAMES_PER_S))
            head_frames_until = (
                int(round((start_own / ratio - head_old.at()) * FRAMES_PER_S))
                if head_old is not None else None
            )
            enough_live_audio = (
                old.remaining > frames_until + SLIP_ROLL_MAX_FRAMES + SLIP_ROLL_RELEASE_FRAMES + 5
            )
            head_stale = (
                head_old is not None
                and (self._headphones_deck is not head_old or self._headphones_slot != slot
                     or head_old.roll_active or head_old.loop_active
                     or head_old.bend["active"] or head_old.pitch_control_active)
            )
            if (not stale and not head_stale and frames_until >= 2 and enough_live_audio
                    and (head_frames_until is None or head_frames_until >= 2)):
                frames = tuple(pcm)
                old._roll = DeckRoll(
                    frames, old.played + frames_until, start_own, end_own, beats,
                )
                if head_old is not None and head_frames_until is not None:
                    head_old._roll = DeckRoll(
                        frames, head_old.played + head_frames_until, start_own, end_own, beats,
                    )
            else:
                stale = True

        if stale:
            return False
        log_info(f"[records] deck {slot} armed a {beats}-beat slip roll at {start_own:.3f}s")
        return True

    def jump_to_cue(self, slot: int, position: float, expected_path: Optional[str] = None) -> bool:
        """Jump a deck to a saved source-time cue without disturbing the voice clock.

        The replacement decoder is opened and warmed on the booth request thread.
        The swap itself is committed under the renderer lock at a 20 ms frame
        boundary; the retired decoder is closed after releasing that lock.
        A cue cannot take ownership away from an active transition, and an HTTP
        request can bind the jump to the record whose cue bank it just read.
        """
        if isinstance(slot, bool) or slot not in (1, 2):
            return False
        try:
            target = float(position)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(target) or target < 0:
            return False

        with self._lock:
            if self.blend_started():
                return False
            owner = ("current" if self.current is not None and self.current.slot == slot
                     else "hand" if self.hand is not None and self.hand.slot == slot else None)
            deck = self.current if owner == "current" else self.hand if owner == "hand" else None
            queued = self._queued if owner is None and self.free_slot() == slot else None
            if owner is None:
                # Do not cancel a plan just to edit a deck that is currently
                # incoming; its transition owns the free channel until release.
                if queued is None or self.plan is not None or self.incoming is not None:
                    return False
                assert queued is not None
                if expected_path is not None and queued.record.path != expected_path:
                    return False
                self._gen += 1
                self.cue = min(target, max(0.0, queued.seconds - 0.04))
                self.by_hand = True
                self.skill_scheduler.clear_active()
                self.gesture = ""
                return True
            if deck is None:
                return False
            if (deck.loop_active or deck.roll_active or deck.bend["active"] or deck.pitch_ramping
                    or (self._pending_loop_exit is not None and self._pending_loop_exit.old is deck)):
                return False
            if expected_path is not None and deck.record.path != expected_path:
                return False

            replan = self.plan.mode if self.plan is not None else self.planning_mode
            if self.plan is not None:
                self._call_off_plan()
            self._gen += 1
            generation = self._gen
            seconds = max(0.0, deck.end * deck.ratio)
            if seconds <= 0.04:
                return False
            target = min(target, seconds - 0.04)
            record, ratio, gain, semitones = deck.record, deck.ratio, deck.gain, deck.semitones
            pitch_rate = deck.pitch_rate
            old_deck = deck
            if self._splice is not None:
                self._cancel_splice()
            self.skill_scheduler.clear_active()
            self.gesture = ""

        preview = None
        try:
            preview = Deck(record, ratio, seconds, self._factory, gain=gain,
                           offset=target, semitones=semitones)
            if not preview.set_pitch(pitch_rate, immediate=True):
                preview.close()
                return False
            if not _wait_deck(preview, 5, 1.0):
                preview.close()
                return False
        except Exception as exc:
            if preview is not None:
                preview.close()
            log_warning(f"[records] hot cue decoder could not start: {exc}")
            return False

        with self._lock:
            active = (self.current is old_deck) if owner == "current" else (self.hand is old_deck)
            stale = (generation != self._gen or not active or self.blend_started()
                     or self._splice is not None
                     or not math.isclose(old_deck.pitch_rate, pitch_rate, rel_tol=1e-6, abs_tol=1e-6)
                     or old_deck.pitch_ramping
                     or (expected_path is not None and old_deck.record.path != expected_path))
            if not stale:
                preview.grid = old_deck.grid
                preview.slot = old_deck.slot
                preview.outs = old_deck.outs
                preview.out_lead = old_deck.out_lead
                preview._scouting = False
                if owner == "current":
                    self.current = preview
                else:
                    self.hand = preview
                    self.cue = target
        if stale:
            preview.close()
            return False

        assert preview is not None
        old_deck.close()
        # A selected PFL decoder belongs to the same deck/cue point. Rebuild it
        # from the committed on-air decoder so its source cursor and pitch agree.
        with self._lock:
            refresh_headphones = owner == "current" and self._headphones_slot == slot
        if refresh_headphones and not self.set_headphones(slot, force=True):
            log_warning(f"[records] PFL decoder could not follow deck {slot}'s hot cue")
        if replan:
            self._begin_planning(replan)
        log_info(f"[records] deck {slot} jumped to hot cue at {target:.3f}s")
        return True

    def _cued(self, nxt: Next) -> Next:
        """`nxt` as it comes in from the cue point: bar one at the cue. A cue
        set at the booth is kept whoever lined the record up."""
        if self.cue is None:
            return nxt
        from utils.audio import beatgrid
        g = self._grid_at(nxt.record, max(0.0, self.cue - 4.0), 30.0) or nxt.grid
        # Everything else about the record is kept: rebuilt field by field, its
        # source was lost, and a record loaded at the booth whose cue had been
        # moved became one of her picks — swapped for another when it did not lock.
        if g is None:
            return replace(nxt, grid=None, lead=self.cue)
        c = self.snap(g, self.cue)
        return replace(nxt, grid=beatgrid.Grid(g.bpm, c, g.contrast, bar_known=g.bar_known), lead=c)

    def play_hand(self) -> str:
        """Start the free deck by hand: at the record on air's tempo where it
        can be stretched to it, its cue landing on the beat — on the same beat
        of the bar — of the record on air. Faders do the mixing; it takes over
        when the record on air has gone quiet. "starting", or "nothing"."""
        with self._lock:
            if self.hand is not None or self._hand_starting:
                return "starting"
            if self.blend_started():
                return "nothing"
            self._call_off_plan()
            nxt, cur = self._queued, self.current
            if nxt is None or cur is None:
                return "nothing"
            self._hand_starting = True
            self.skill_scheduler.clear_active()
            gen = self._gen
            cue = self.cue if self.cue is not None else self.default_cue(nxt)

        def run():
            try:
                self._start_hand(nxt, cur, cue, gen)
            except Exception as e:
                log_warning(f"[records] the deck would not start: {e}")
            finally:
                self._hand_starting = False
        threading.Thread(target=run, daemon=True, name="kaia-records-hand").start()
        return "starting"

    def _semitones(self, playing: Deck, nxt: Next) -> int:
        from utils.audio.beatgrid import has_rubberband
        if not self.key_sync or not has_rubberband():
            return 0
        return library.key_sync(playing.key, nxt.record.key)

    def _start_hand(self, nxt: Next, cur: Deck, cue: float, gen: int) -> None:
        global _SOS
        if _SOS is None:
            _SOS = _bands()
        in_g = self._grid_at(nxt.record, max(0.0, cue - 4.0), 30.0) or nxt.grid
        out_g = self._grid_at(cur.record, max(0.0, cur.at() * cur.ratio - 8.0), 30.0) or cur.grid
        master_bpm = out_g.bpm * cur.ratio * cur.pitch_rate if out_g else None
        ratio = library.tempo_ratio(master_bpm, in_g.bpm if in_g else nxt.record.bpm)
        synced = ratio is not None and in_g is not None and out_g is not None
        ratio = ratio or 1.0
        c = self.snap(in_g, cue) if in_g else cue
        phase = None
        if synced and in_g.bar_known and out_g.bar_known:
            phase = int(round((c - in_g.downbeat) / in_g.beat)) % 4
        deck = None
        for attempt in range(4):
            lead = 0.8 + 0.5 * attempt
            if synced and cur.slot not in self.paused:
                bm, first = out_g.beat / cur.ratio, out_g.downbeat / cur.ratio
                j = int(np.ceil((cur.at() + lead * cur.pitch_rate - first) / bm))
                while phase is not None and j % 4 != phase:
                    j += 1
                when = first + j * bm
            else:
                when = cur.at() + lead * cur.pitch_rate
            k, pad = cur.frame_at(when)
            deck = Deck(nxt.record, ratio, nxt.seconds, self._factory, gain=nxt.gain, pad=max(0, pad), offset=c,
                        semitones=self._semitones(cur, nxt) if synced else 0)
            deadline = time.time() + 1.0
            while not deck.ready() and time.time() < deadline:
                time.sleep(0.02)
            if (k > cur.played + 1 or cur.slot in self.paused) and deck.ready():
                break
            deck.close()
            deck = None
        if deck is None:
            return
        with self._lock:
            if gen != self._gen or cur is not self.current or self.hand is not None or self.plan is not None:
                deck.close()
                return
            deck.grid = in_g
            deck.slot = 3 - cur.slot
            self.hand, self.hand_next, self.hand_synced = deck, nxt, synced
            self._hand_k, self._hand_on, self._hand_quiet = k, False, 0
            self._queued = None
            self.cue = c
        log_action(f"[records] {nxt.record.name} played by hand on deck {deck.slot} from {c:.1f}s"
                   + (f", synced ×{ratio:.4f}" if synced else ", not synced (tempo or beat)"))

    def _drop_hand(self, keep_cue: bool = False) -> None:
        """Take the deck playing by hand off: back to loaded, cued where it
        was (or at its cue point)."""
        hand, nxt, was_on = self.hand, self.hand_next, self._hand_on
        if hand is None:
            return
        pos = hand.at() * hand.ratio
        self.hand, self.hand_next, self._hand_k, self._hand_on = None, None, None, False
        self._gen += 1
        hand.close()
        if nxt is not None:
            self._queued, self.by_hand = nxt, True
            if not keep_cue and was_on:
                self.cue = min(max(0.0, pos), max(0.0, nxt.seconds - 8.0))

    def stop_hand(self, back_to_cue: bool = False) -> bool:
        """Pause the deck playing by hand (it holds its place) or, like a
        CDJ's CUE pressed while playing, stop it back at its cue point."""
        with self._lock:
            if self.hand is None:
                return False
            self._drop_hand(keep_cue=back_to_cue)
        return True

    def finish(self) -> bool:
        """Kaia finishes a mix started by hand: from the next bar the record on
        air loses its bass and fades out over FINISH_BARS; the faders go back
        up so nothing she leaves playing is silent."""
        with self._lock:
            cur, hand = self.current, self.hand
            if cur is None or hand is None or self.plan is not None:
                return False
            g = cur.grid
            beat = g.beat / cur.ratio if g else 0.5
            drop = g.next_bar(cur.at() + 0.3 * cur.pitch_rate, cur.ratio) if g else cur.at() + 0.3 * cur.pitch_rate
            length = max(beat, min(FINISH_BARS * 4 * beat, cur.end - drop - 0.05))
            nxt = self.hand_next or Next(hand.record, hand.total_frames / FRAMES_PER_S, source="hand")
            plan = Plan("out", drop, drop, length, beat, hand.ratio, nxt, mode="skip",
                        why="finishing the mix by hand", playback_rate=cur.pitch_rate)
            self.incoming, self.plan = hand, plan
            self._start_frame = 0 if self._hand_on else self._hand_k
            self.hand, self.hand_next, self._hand_k, self._hand_on = None, None, None, False
            for slot in (1, 2):
                self.controls.set(slot, "fader", 1.0)
            self.controls.xfader = None
            self.paused.discard(cur.slot)
            self.history.append({"ts": time.time(), "kind": "out", "mode": "skip", "from": cur.record.name,
                                 "to": hand.record.name, "at": round(drop, 2), "ratio": round(hand.ratio, 4),
                                 "why": plan.why})
        log_action(f"[records] finishing the hand mix into {hand.record.name} over {length:.1f}s")
        return True

    def _adopt_hand(self) -> None:
        """The deck played by hand is the record on air now."""
        old, hand = self.current, self.hand
        if hand is None:
            return
        self._cancel_splice()
        self._glide_next = self.frames_sent + int(GLIDE_AFTER_BARS * 2 * FRAMES_PER_S)
        self.current = hand
        self.hand, self.hand_next, self._hand_k, self._hand_on, self._hand_quiet = None, None, None, False, 0
        self.cue, self.by_hand = None, False
        if old is not None:
            self.paused.discard(old.slot)
            # The channel the next record comes in on starts flat; centring the
            # crossfader is silent now that one side is empty.
            self.controls.channels[old.slot] = Controls._flat()
            old.close()
            self.history.append({"ts": time.time(), "kind": "hand", "mode": "hand", "from": old.record.name,
                                 "to": hand.record.name, "at": round(old.at(), 2), "ratio": round(hand.ratio, 4),
                                 "why": "mixed by hand"})
            del self.history[:-50]
            self._journal_row({"status": "done", "kind": "hand", "from": old.record.name, "to": hand.record.name})
        self.controls.xfader = None
        if self._on_change:
            try:
                self._on_change(hand.record)
            except Exception as e:
                log_debug(f"[records] on_change: {e}")
        self._prefetch()

    #: The booth's blend lengths, in beats — at 125 bpm about 15 s, 30 s, and
    #: two minutes, a full minute of it both records up together.
    BLEND_CHOICES = (32, 64, 256)

    def set_mix_beats(self, beats: int) -> bool:
        """The length of the next blend (one already planned keeps its own)."""
        if int(beats) not in self.BLEND_CHOICES:
            return False
        with self._lock:
            self._mix_beats = int(beats)
            # A blend planned at the old length and not yet begun is planned
            # again at this one, for the same reason (a skip stays a skip).
            plan = self.plan
            if plan is not None and not self.blend_started() and plan.kind == "blend":
                self._call_off_plan()
                replan = plan.mode
            else:
                replan = None
        if replan:
            self._begin_planning(replan)
        return True

    def set_control(self, slot: Optional[int], name: str, value) -> bool:
        """Apply a booth control and transfer that lane's automation ownership to the user."""
        with self._lock:
            ok = self.controls.set(slot, name, value)
            if not ok:
                return False
            if name in ("vocal", "melody"):
                for deck in (self.current, self.incoming, self.hand):
                    if deck is not None and deck.slot == slot:
                        self.controls.stem_owner[slot] = deck.record.path
                return True
            current = self.current
            at = current.at() if current is not None else 0.0
            bar_s = (
                4.0 * current.grid.beat / max(0.01, current.ratio)
                if current is not None and current.grid is not None else 2.0
            )
            if (slot in self.controls.channels and name in self.controls.LIMITS
                    and isinstance(value, (int, float)) and not isinstance(value, bool)):
                self.skill_scheduler.manual_override(slot, name, at, bar_s, float(value))
            return True

    def set_bend(self, slot: int, rate: float, *, release: bool = False) -> bool:
        """Apply a live temporary jog rate to the on-air deck and its PFL twin.

        The rate is a playback multiplier (0.92–1.08). One is neutral. Release
        is always accepted for the current deck so a transition/skip can hand
        ownership back even after the initiating browser gesture ends.
        """
        if isinstance(slot, bool) or slot not in (1, 2):
            return False
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            return False
        try:
            target = float(rate)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(target) or not 1.0 - PITCH_BEND_LIMIT <= target <= 1.0 + PITCH_BEND_LIMIT:
            return False
        with self._lock:
            deck = self.current if self.current is not None and self.current.slot == slot else None
            if deck is None:
                return False
            head = self._headphones_deck if self._headphones_slot == slot else None
        if not math.isclose(target, 1.0, abs_tol=1e-5):
            # Allocate bounded DSP memory on the HTTP thread, not while holding
            # the frame-boundary lock needed by the audio renderer.
            if not deck.prepare_bend() or (head is not None and not head.prepare_bend()):
                return False
        with self._lock:
            current_head = self._headphones_deck if self._headphones_slot == slot else None
            if self.current is not deck or current_head is not head:
                return False
            if math.isclose(target, 1.0, abs_tol=1e-5):
                ok = deck.set_bend(1.0, release=release)
                if head is not None:
                    ok = head.set_bend(1.0, release=release) and ok
                return ok
            if (
                deck.loop_active or deck.roll_active
                or self.plan is not None or self.incoming is not None or self.hand is not None
                or self._planning or self._pending_planning_mode is not None or self._gliding
                or self._pending_loop_exit is not None or slot in self.paused
                or self._splice is not None
                or (not deck._bend_hold_active
                    and deck.remaining <= PITCH_BEND_START_HEADROOM_FRAMES)
            ):
                return False
            if head is not None and (head.loop_active or head.roll_active):
                return False
            if not deck.set_bend(target):
                return False
            if head is not None and not head.set_bend(target):
                deck.set_bend(1.0, release=True)
                return False
            return True

    def set_pitch(self, slot: int, rate: float) -> bool:
        """Set a persistent ±8% pitch ride on the on-air deck and its selected PFL twin."""
        if isinstance(slot, bool) or slot not in (1, 2):
            return False
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            return False
        try:
            target = float(rate)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(target) or not 1.0 - PITCH_CONTROL_LIMIT <= target <= 1.0 + PITCH_CONTROL_LIMIT:
            return False
        with self._lock:
            deck = self.current if self.current is not None and self.current.slot == slot else None
            if deck is None:
                return False
            head = self._headphones_deck if self._headphones_slot == slot else None
        if not math.isclose(target, 1.0, abs_tol=1e-5):
            if not deck.prepare_bend() or (head is not None and not head.prepare_bend()):
                return False
        with self._lock:
            current_head = self._headphones_deck if self._headphones_slot == slot else None
            if self.current is not deck or current_head is not head:
                return False
            if (deck.loop_active or deck.roll_active or deck.bend_active
                    or self.effects.active or self.effects.tail_active
                    or self.plan is not None or self.incoming is not None or self.hand is not None
                    or self._planning or self._pending_planning_mode is not None or self._gliding
                    or self._pending_loop_exit is not None or slot in self.paused or self._splice is not None):
                return False
            if head is not None and (head.loop_active or head.roll_active or head.bend_active):
                return False
            if not deck.set_pitch(target):
                return False
            if head is not None and not head.set_pitch(target):
                deck.set_pitch(1.0)
                return False
            return True

    def set_echo(self, enabled: bool, beats: float = 1.0,
                 feedback: float = 0.35, wet: float = 0.30) -> bool:
        """Control the real master echo using the current on-air playback tempo."""
        with self._lock:
            if not enabled:
                return self.effects.set(False)
            current = self.current
            if current is None:
                return False
            playback_rate = current.ratio * current.playback_rate
            bpm = (
                current.grid.bpm * playback_rate
                if current.grid is not None
                else (current.record.bpm or 0.0) * playback_rate
            )
            return self.effects.set(
                True, bpm=bpm, beats=beats, feedback=feedback, wet=wet
            )

    @staticmethod
    def _db(frame: Optional[bytes]) -> float:
        if not frame:
            return -90.0
        x = np.frombuffer(frame, dtype=np.int16)[::8].astype(np.float32)
        rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
        return round(20 * np.log10(rms / 32768.0), 1) if rms > 1 else -90.0

    def _begin_planning(self, mode: str) -> None:
        with self._lock:
            if self._planning:
                # NEXT supersedes a speculative end-of-record transition. The
                # current worker owns the planner slot until it releases it.
                # A caller may also have called off a published plan while its
                # worker is still unwinding (for example, a blend-length change).
                # Queue that replacement instead of dropping it on the floor.
                if mode == "skip":
                    self._pending_planning_mode = "skip"
                elif self.plan is None and self._pending_planning_mode is None:
                    self._pending_planning_mode = mode
                return
            # An exhausted picker has no transition to plan. Retrying here
            # would launch a planner for every remaining 20 ms of audio.
            if self._exhausted and self._queued is None and not self._picking:
                return
            if (self.plan or self.current is None or self.hand is not None or self._hand_starting
                    or getattr(self.current, "pitch_ramping", False)):
                return
            self._planning = True
            self.planning_mode = mode
            deck, gen = self.current, self._gen

        def run():
            try:
                deadline = time.time() + 30
                while self._queued is None and time.time() < deadline:
                    if not self._picking:
                        if self._exhausted:
                            break
                        self._prefetch()
                    time.sleep(0.05)
                nxt = self._queued
                if nxt is None or deck is not self.current:
                    return
                queued = nxt
                nxt = self._cued(nxt)
                # Nothing slow may happen on discord.py's audio thread, which
                # must hand over a frame every 20 ms: the filter (and scipy's
                # import) is readied here, and the incoming ffmpeg is started
                # and buffered here, before the plan is published.
                global _SOS
                if _SOS is None:
                    _SOS = _bands()
                # Where the outgoing's music ends: its last strong beat, a bar
                # on, not the end of the file. A blend is fitted before it.
                music_end = _music_end(deck)
                incoming_key = lambda n: library.shift_key(n.record.key, self._semitones(deck, n))
                here = (music_end - 60.0 if mode == "end" else deck.at()) * deck.ratio
                out_grid = self._grid_at(deck.record, max(0.0, here - 8.0), 45.0)
                if out_grid is not None:
                    deck.grid = out_grid                     # measured here, where it is mixed out
                from utils.audio import setlist
                verify = self._verify or _default_verify
                swapped_from = None
                mix_beats = self._mix_beats if mode == "end" else min(self._mix_beats, SKIP_MAX_BEATS)
                # A skip into the record a stored plan brings in tries that
                # plan's cue first (past a beatless opening, say), unless a cue
                # is set at the booth.
                cues = None
                if mode != "end" and self.cue is None and self.stored is not None:
                    try:
                        stored = self.stored(deck, nxt, mix_beats)
                        if stored is not None:
                            cues = setlist.cues_first(stored.get("cue"), nxt.source in ("hand", "request"))
                    except Exception as e:
                        log_debug(f"[records] stored cue not read: {e}")
                # Planned ahead of time, judged and heard (`set_script`): replayed
                # as it was planned, unless something has been touched since.
                scripted = None
                if mode == "end" and self.cue is None and self.scripted is not None:
                    try:
                        scripted = self.scripted(deck, nxt)
                    except Exception as e:
                        log_debug(f"[records] stored blend not read: {e}")
                replayed = False
                for attempt in range(4):
                    lead = 2.0 + attempt                     # room to check the kicks, start ffmpeg, fill
                    if attempt and replayed:
                        # Its decoder was slow to fill: the same plan, while it
                        # is still far enough ahead (a fresh copy: the last one
                        # carries its latency correction).
                        try:
                            scripted = self.scripted(deck, nxt) if attempt < SCRIPT_TRIES else None
                        except Exception:
                            scripted = None
                    replayed = scripted is not None
                    if replayed:
                        found = (scripted, None, 0.0, {})
                    else:
                        # Every place it could lock, measured: the planned spot, the
                        # incoming cued at another phrase, the outgoing mixed out
                        # earlier (a skip: later), a shorter blend.
                        found = setlist.find_blend(deck.at(), deck.record.path, deck.ratio, out_grid,
                                                   music_end, nxt, mode, mix_beats, lead=lead,
                                                   verify_fn=verify, budget_s=SEARCH_S.get(mode, 3.0),
                                                   lengths=blend_lengths(mix_beats, deck.key, incoming_key(nxt)),
                                                   swaps=self._swaps(deck) if mode == "end" else (),
                                                   out_rate=deck.pitch_rate, cues=cues)
                    if found is None and attempt == 0 and nxt.source not in ("hand", "request") and self.alternatives:
                        # Her own pick does not lock anywhere: another record that does.
                        until = time.time() + ALTERNATIVE_S.get(mode, 6.0)
                        try:
                            for alt in self.alternatives(deck, nxt):
                                if time.time() > until or deck is not self.current or gen != self._gen:
                                    break
                                f = setlist.find_blend(deck.at(), deck.record.path, deck.ratio, out_grid, music_end,
                                                       alt, mode, mix_beats, lead=lead, verify_fn=verify,
                                                       budget_s=max(0.5, until - time.time()),
                                                       lengths=blend_lengths(mix_beats, deck.key, incoming_key(alt)),
                                                       swaps=self._swaps(deck) if mode == "end" else (),
                                               out_rate=deck.pitch_rate)
                                if f is not None:
                                    swapped_from, nxt, found = nxt, alt, f
                                    break
                        except Exception as e:
                            log_debug(f"[records] no other record tried: {e}")
                    if found is not None:
                        plan = found[0]
                        how = found[3] or {}
                        if cues is not None and swapped_from is None and not replayed \
                                and "cue" in how and how["cue"] == cues[0]:
                            plan.check = (plan.check or "") + "; cued as planned ahead"
                    else:
                        # Nothing locks: an echo-out on the bar, never two grooves
                        # laid over each other and never a bare cut.
                        plan = plan_transition(deck.at(), deck.ratio, out_grid, music_end, nxt, mode,
                                               mix_beats, lead=lead,
                                               playback_rate=deck.pitch_rate)
                        if plan.kind == "blend":             # it fits, but locks nowhere
                            plan = plan_transition(deck.at(), deck.ratio, out_grid, music_end, nxt, mode,
                                                   mix_beats, lead=lead, allow_blend=False,
                                                   playback_rate=deck.pitch_rate)
                            plan.check = "no common beat anywhere it could be mixed"
                        plan = as_echo(plan)
                    # A stretch that moves onsets early is started that much
                    # later (only the atempo fallback does; rubberband does not).
                    from utils.audio.beatgrid import stretch_latency
                    plan.start += (stretch_latency(plan.ratio) - stretch_latency(deck.ratio)) * deck.pitch_rate
                    # A rate-controlled source cursor can cross a decoded frame boundary early.
                    k, pad = deck.frame_at(plan.start)
                    incoming = Deck(nxt.record, plan.ratio, nxt.seconds, self._factory,
                                    gain=nxt.gain, pad=max(0, pad), offset=plan.offset,
                                    semitones=self._semitones(deck, nxt))
                    # A plan made seconds ahead has a second to fill its decoder;
                    # one planned ahead of time usually starts far later, and
                    # waits longer for it rather than be searched for again.
                    wait = 1.0
                    if replayed:
                        wait = max(1.0, min(self.script_fill_s, (k - deck.played) * FRAME_MS / 1000.0 - 1.0))
                    deadline = time.time() + wait
                    while not incoming.ready() and time.time() < deadline:
                        time.sleep(0.02)
                    if k > deck.played + 2 and incoming.ready():
                        break
                    incoming.close()
                    incoming = None
                if incoming is None:
                    return
                voices = self._voices(deck, incoming, plan)
                with self._lock:
                    if (deck is not self.current or gen != self._gen or self._queued is not queued
                            or self.hand is not None or self.plan is not None):
                        incoming.close()
                        return
                    incoming.grid = nxt.grid
                    incoming.slot = 3 - deck.slot
                    plan.mode = mode
                    plan.voices = voices
                    self._queued = None
                    self._start_frame = k
                    self.incoming = incoming
                    self.plan = plan
                    self.skill_scheduler.plan_blend(plan, self.energy, ramp(plan), tail(plan))

                if nxt.listener_intent_id is not None and self._on_picked is not None:
                    try:
                        self._on_picked(nxt)
                    except Exception as e:
                        log_debug(f"[records] listener intent completion: {e}")

                why = ""
                if plan.kind != "blend":
                    why = ("; the beats don't lock — " + plan.check if plan.fallback == "unlocked" else
                           "; no clear beat" if not (out_grid and nxt.grid) else
                           f"; beat not steady enough to blend (contrast {out_grid.contrast:.1f} / "
                           f"{nxt.grid.contrast:.1f})" if min(out_grid.contrast, nxt.grid.contrast) < BLEND_CONTRAST
                           else "; bar not found" if not (out_grid.bar_known and nxt.grid.bar_known)
                           else "; tempos too far apart" if plan.fallback == "tempo"
                           else "; the beats would drift apart over the blend" if plan.fallback == "drift"
                           else "; no room left to blend")
                if swapped_from is not None:
                    why += f"; {swapped_from.record.name} locked nowhere, so {nxt.record.name} instead"
                plan.why = why.lstrip("; ")
                self._journal(deck, nxt, plan, out_grid, music_end, mode, scripted=replayed)
                self.history.append({"ts": time.time(), "kind": plan.kind, "mode": mode,
                                     "from": deck.record.name, "to": nxt.record.name,
                                     "at": round(plan.drop, 2), "ratio": round(plan.ratio, 4),
                                     "why": plan.why, "scripted": replayed})
                del self.history[:-50]
                shift = (f", key sync {incoming.semitones:+d} ({nxt.record.key} → {incoming.key} against {deck.key})"
                         if incoming.semitones else "")
                if self.say:
                    try:
                        from utils.audio import dj_voice
                        if swapped_from is not None:
                            self.say(dj_voice.swapped(swapped_from.record.title, nxt.record.title), "pick")
                        self.say(dj_voice.planned(plan, nxt.record.title), "plan")
                    except Exception as e:
                        log_debug(f"[records] chatter: {e}")
                line = (f"{plan.kind} into {nxt.record.name} at {plan.drop:.2f}s "
                        f"(stretch {plan.ratio:.4f}, {mode}{why}{shift}{', planned ahead' if replayed else ''})")
                if self.journal:
                    log_action(f"[records] planned: {line}")
                else:                           # a rehearsal (`set_script.audition`): nobody hears it
                    log_debug(f"[script] rehearsed, not played: {line}")
            except Exception as e:
                log_warning(f"[records] transition not planned: {e}")
            finally:
                with self._lock:
                    self._planning = False
                    self.planning_mode = None
                    pending_mode, self._pending_planning_mode = self._pending_planning_mode, None
                if pending_mode is not None:
                    self._begin_planning(pending_mode)
        threading.Thread(target=run, daemon=True, name="kaia-records-plan").start()

    def _journal_row(self, row: dict) -> None:
        if not self.journal:
            return
        try:
            import json
            from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
            path = Path(telemetry_path("memory/records/transitions.jsonl"))
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": time.time(), **row}, ensure_ascii=False) + "\n")
        except Exception as e:
            log_debug(f"[records] transition not journalled: {e}")

    def _journal(self, deck: Deck, nxt: Next, plan: Plan, out_grid, music_end: float, mode: str,
                 scripted: bool = False) -> None:
        """Every transition planned, with what it was decided from, in
        memory/records/transitions.jsonl — the record to read back when a mix
        sounded wrong. A plan is `planned`; a later row says it was `called_off`
        or `done`."""
        try:
            g = lambda x: {"bpm": round(x.bpm, 3), "contrast": round(x.contrast, 2), "bar_known": x.bar_known,
                           "downbeat": round(x.downbeat, 3), "bar0": x.bar0} if x else None
            row = {"status": "planned", "mode": mode, "kind": plan.kind, "why": plan.why, "fallback": plan.fallback,
                   "from": deck.record.name, "to": nxt.record.name, "out_at": round(deck.at(), 2),
                   "out_ratio": round(deck.ratio, 5), "drop": round(plan.drop, 3), "length": round(plan.length, 2),
                   "beats": round(plan.length / plan.beat) if plan.beat else None, "ratio": round(plan.ratio, 5),
                   "offset": round(plan.offset, 3), "music_end": round(music_end, 2), "file_end": round(deck.end, 2),
                   "out_grid": g(out_grid), "in_grid": g(nxt.grid), "controls_flat": self.controls.flat(),
                   "bass_in": nxt.bass_in, "keys": [deck.key, nxt.record.key], "rides": self.rides,
                   "semitones": self.incoming.semitones if self.incoming else 0, "check": plan.check,
                   "source": nxt.source, "where": plan.where, "scripted": scripted,
                   "swap": round(plan.drop + plan.length / 2, 2) if plan.kind == "blend" else None,
                   "gone": round(plan.done, 2), "voices": _voices_row(plan)}
            self._journal_row(row)
        except Exception as e:
            log_debug(f"[records] transition not journalled: {e}")

    def _voices(self, deck: Deck, incoming: Deck, plan: Plan):
        """Whose voice is up when in this blend, where the decks have their
        records in parts (`stems.arrange`). On the planner's thread."""
        try:
            from utils.audio import stems
            out_map, in_map = (stems.load(d.record.path) if d.streams > 1 else None for d in (deck, incoming))
            return stems.arrange(plan, deck.ratio, out_map, in_map, semitones=incoming.semitones - deck.semitones)
        except Exception as e:
            log_warning(f"[records] voices not arranged: {e}")
            return None

    def _headphone_descriptor_locked(self, slot: int):
        """Resolve a booth slot to an authoritative decoder description."""
        for deck in (self.current, self.incoming, self.hand):
            if deck is not None and deck.slot == slot:
                return (deck.record, deck.ratio, max(deck.end * deck.ratio, deck.at() * deck.ratio + 0.02),
                        deck.gain, max(0.0, deck.at() * deck.ratio), deck.semitones, deck.pitch_rate)
        queued = self._queued if self.free_slot() == slot else None
        if queued is None or self.current is None:
            return None
        from utils.audio import library
        current = self.current
        master_bpm = current.grid.bpm * current.ratio * current.pitch_rate if current.grid else (current.record.bpm or 0) * current.ratio * current.pitch_rate
        bpm = queued.grid.bpm if queued.grid else queued.record.bpm
        ratio = library.tempo_ratio(master_bpm, bpm) or 1.0
        offset = self.cue if self.cue is not None else self.default_cue(queued)
        return (queued.record, ratio, queued.seconds, queued.gain, max(0.0, offset), 0, 1.0)

    def set_headphones(self, slot: Optional[int], force: bool = False) -> bool:
        """Select a deck's independent PFL decoder, or turn CUE off.

        Decoder creation and warm-up happen on the HTTP request thread, never in
        the render worker. A generation token prevents a slow obsolete request
        from replacing a newer selection. Force rebuilds after a cue seek.
        """
        if slot is None:
            with self._lock:
                self._headphones_generation += 1
                old, self._headphones_deck = self._headphones_deck, None
                self._headphones_slot = None
            if old is not None:
                old.close()
            return True
        if isinstance(slot, bool) or slot not in (1, 2):
            return False
        with self._lock:
            pending_exit = self._pending_loop_exit
            if pending_exit is not None and pending_exit.old.slot == slot:
                return False
            if self.current is not None and self.current.slot == slot and (
                self.current.roll_active or self.current.bend["active"] or getattr(self.current, "pitch_ramping", False)
            ):
                # A new PFL decoder cannot inherit a live roll/jog cursor or a changing pitch ramp.
                return False
            desc = self._headphone_descriptor_locked(slot)
            if desc is None:
                return False
            if (not force and self._headphones_deck is not None and self._headphones_slot == slot
                    and self._headphones_deck.record.path == desc[0].path):
                return True
            self._headphones_generation += 1
            generation = self._headphones_generation
        record, ratio, seconds, gain, offset, semitones, pitch_rate = desc
        preview = None
        try:
            preview = Deck(record, ratio, seconds, self._factory, gain=gain,
                           offset=offset, semitones=semitones)
            if not preview.set_pitch(pitch_rate, immediate=True):
                preview.close()
                return False
            if not _wait_deck(preview, 5, 1.0):
                preview.close()
                return False
        except Exception as exc:
            if preview is not None:
                preview.close()
            log_warning(f"[records] headphone decoder could not start: {exc}")
            return False
        with self._lock:
            current = self._headphone_descriptor_locked(slot)
            program = self.current if self.current is not None and self.current.slot == slot else None
            stale = (generation != self._headphones_generation or current is None
                     or current[0].path != record.path
                     or not math.isclose(current[1], ratio, rel_tol=1e-6, abs_tol=1e-6)
                     or not math.isclose(current[6], pitch_rate, rel_tol=1e-6, abs_tol=1e-6)
                     # A target can change before the next render frame moves
                     # pitch_rate. The preview captured the old rate, so reject
                     # it while the program deck has any ramp still in flight.
                     or (program is not None and (program.pitch_ramping or program.bend_active)))
            target_at = max(0.0, current[4] / current[1]) if not stale else 0.0
            delta_frames = int(round((target_at - preview.at()) * FRAMES_PER_S / preview.playback_rate))
            if delta_frames < -1 or delta_frames > 145:
                stale = True
            skip_frames = max(0, delta_frames)
        # Catch up by rendering the preview through its own resampler. Popping
        # decoded frames directly would leave the ring's read cursor at zero and
        # make a newly selected PFL deck audibly jump back to its beginning.
        for _ in range(4):
            with self._lock:
                current = self._headphone_descriptor_locked(slot)
                program = self.current if self.current is not None and self.current.slot == slot else None
                stale = (generation != self._headphones_generation or current is None
                         or current[0].path != record.path
                         or not math.isclose(current[1], ratio, rel_tol=1e-6, abs_tol=1e-6)
                         or not math.isclose(current[6], pitch_rate, rel_tol=1e-6, abs_tol=1e-6)
                         or (program is not None and (program.pitch_ramping or program.bend_active)))
                if not stale:
                    target_at = max(0.0, current[4] / current[1])
                    delta_frames = int(round(
                        (target_at - preview.at()) * FRAMES_PER_S / preview.playback_rate
                    ))
                    if delta_frames < -1 or delta_frames > 145:
                        stale = True
                    else:
                        skip_frames = max(0, delta_frames)
            if stale or not skip_frames:
                break
            # _bend_ensure consumes approximately skip_frames × playback_rate
            # decoded frames, plus interpolation/look-ahead headroom.
            required = int(math.ceil(skip_frames * preview.playback_rate)) + 5
            if not _wait_deck(preview, required, 1.0):
                stale = True
                break
            for _frame in range(skip_frames):
                rendered = preview.frame()
                if not rendered:
                    stale = True
                    break
            if stale:
                break
        with self._lock:
            current = self._headphone_descriptor_locked(slot)
            program = self.current if self.current is not None and self.current.slot == slot else None
            stale = (stale or generation != self._headphones_generation or current is None
                     or current[0].path != record.path
                     or not math.isclose(current[1], ratio, rel_tol=1e-6, abs_tol=1e-6)
                     or not math.isclose(current[6], pitch_rate, rel_tol=1e-6, abs_tol=1e-6)
                     or (program is not None and (program.pitch_ramping or program.bend_active)))
            if not stale:
                target_at = max(0.0, current[4] / current[1])
                delta_frames = int(round(
                    (target_at - preview.at()) * FRAMES_PER_S / preview.playback_rate
                ))
                if delta_frames < -1 or delta_frames > 1:
                    stale = True
            if not stale:
                program = self.current if self.current is not None and self.current.slot == slot else None
                if program is not None:
                    loop = program._loop
                    if loop is not None:
                        if program.played >= loop.start_played:
                            loop_index = (program.played - loop.start_played) % len(loop.frames)
                            loop_start_frame = preview.played
                        else:
                            loop_index = 0
                            loop_start_frame = preview.played + loop.start_played - program.played
                        preview._loop = DeckLoop(loop.frames, loop_start_frame, loop.start_own,
                                                 loop.end_own, loop.beats, loop_index)
                old, self._headphones_deck = self._headphones_deck, preview
                self._headphones_slot = slot
        if stale:
            preview.close()
            return False
        if old is not None:
            old.close()
        return True

    def attach_headphone_stream(self, buffered_frames: int = 0) -> Optional[queue.Queue[bytes]]:
        """Attach one local PCM consumer, seeded to the same voice-buffer edge."""
        with self._lock:
            if len(self._headphone_streams) >= 2:
                return None
            stream: queue.Queue[bytes] = queue.Queue(maxsize=50)
            count = min(50, max(0, int(buffered_frames)))
            for frame in list(self._headphone_history)[-count:] if count else ():
                stream.put_nowait(frame)
            self._headphone_streams.append(stream)
            return stream

    def detach_headphone_stream(self, stream: queue.Queue[bytes]) -> None:
        old = None
        with self._lock:
            try:
                self._headphone_streams.remove(stream)
            except ValueError:
                pass
            # Atomically retire PFL when the final browser leaves. A concurrent
            # new listener cannot be stranded with its decoder cleared afterward.
            if not self._headphone_streams:
                # Also invalidate a preview still warming on the request thread.
                self._headphones_generation += 1
                old, self._headphones_deck = self._headphones_deck, None
                self._headphones_slot = None
        if old is not None:
            old.close()

    def read(self) -> bytes:
        """Render one program frame and publish its independent headphone mix."""
        retired = None
        retired_loop = None
        abandoned_loop_preview = None
        retired_head_loop = None
        abandoned_head_loop_preview = None
        with self._lock:
            pending = self._pending_loop_exit
            if pending is not None:
                old, preview = pending.old, pending.preview
                head_old, head_preview = pending.head_old, pending.head_preview
                if self.current is old and old.played >= pending.boundary:
                    preview._zi = old._zi
                    preview.grid, preview.slot = old.grid, old.slot
                    preview.outs, preview.out_lead = old.outs, old.out_lead
                    self.current = preview
                    old._loop = None
                    self._pending_loop_exit = None
                    retired_loop = old
                    if head_preview is not None:
                        if head_old is not None and self._headphones_deck is head_old and self._headphones_slot == old.slot:
                            head_preview._zi = head_old._zi
                            head_preview.grid, head_preview.slot = old.grid, old.slot
                            head_preview.outs, head_preview.out_lead = old.outs, old.out_lead
                            self._headphones_deck = head_preview
                            retired_head_loop = head_old
                        else:
                            abandoned_head_loop_preview = head_preview
                    if pending.after_skip:
                        self._begin_planning("skip")
                elif self.current is not old:
                    self._pending_loop_exit = None
                    abandoned_loop_preview = preview
                    abandoned_head_loop_preview = head_preview
            frame = self._read_locked()
            cue = None
            if self._headphones_deck is not None:
                # Keep the selected PFL decoder's source clock aligned with
                # the program deck even before a browser has attached a PCM
                # stream. Slip rolls depend on both decoders consuming exactly
                # one live frame per rendered program frame.
                deck = self._headphones_deck
                if self._headphones_slot is not None:
                    deck.stem_target = self.controls.stem_levels(self._headphones_slot, (1.0, 1.0))
                raw = deck.frame()
                if raw is None:
                    retired, self._headphones_deck = deck, None
                    self._headphones_slot = None
                elif self._headphone_streams:
                    slot = self._headphones_slot
                    if slot in (1, 2):
                        cue = mix_frames(deck.split(raw), None, SOLO,
                                         self.controls.channel_pre_fader(slot), IDENTITY, 1.0)
            phones = headphone_frame(cue, frame, self.controls.phones_mix, self.controls.phones)
            self._headphone_history.append(phones)
            for stream in tuple(self._headphone_streams):
                if stream.full():
                    try:
                        stream.get_nowait()
                    except queue.Empty:
                        pass
                try:
                    stream.put_nowait(phones)
                except queue.Full:
                    pass
        # Reap an EOF preview off the locked render path; close() can join its
        # decoder pump and must never hold the mixer lock while doing so.
        if retired is not None:
            retired.close()
        if retired_loop is not None:
            retired_loop.close()
        if abandoned_loop_preview is not None:
            abandoned_loop_preview.close()
        if retired_head_loop is not None:
            retired_head_loop.close()
        if abandoned_head_loop_preview is not None:
            abandoned_head_loop_preview.close()
        return frame

    def _read_locked(self) -> bytes:
        cur = self.current
        if cur is None:
            return b""
        self.controls.advance_frame()
        plan = self.plan
        # One consistent view per frame: a skip, a load or a cue from the
        # booth calls a plan off from another thread, and a frame that read
        # the plan before it and the incoming deck after it dereferenced None.
        incoming, start_frame = self.incoming, self._start_frame
        if plan is not None and incoming is None:
            plan = None
        # Early enough to fit a blend before a long outro: the plan places
        # itself on the last phrase that leaves room, however soon it is made.
        if (plan is None and self.hand is None and not getattr(cur, "loop_active", False)
                and not getattr(cur, "roll_active", False)
                and not getattr(cur, "bend_active", False) and not getattr(cur, "pitch_ramping", False) and not self._planning
                and cur.remaining <= int(self._plan_ahead(cur) * FRAMES_PER_S)):
            self._begin_planning("end")
        if self.hand is not None and plan is None:
            return self._read_hand(cur, self.hand)
        if cur.slot in self.paused:
            self.frames_sent += 1
            self.levels["a"] = self.levels["master"] = -90.0
            self.meter.append((self.frames_sent, cur.slot, -90.0, -90.0, -90.0))
            return SILENCE
        k = cur.played
        t0 = cur.at(k)
        self._aim_stems(cur, incoming, plan, t0)
        out = cur.frame()
        if self._splice is not None:
            out, cur = self._splice_frame(cur, k, out)
            t0 = cur.at(cur.played - 1)
        elif (plan is None and not getattr(cur, "loop_active", False)
              and not getattr(cur, "roll_active", False)
              and not getattr(cur, "bend_active", False) and not getattr(cur, "pitch_control_active", False)
              and self.tempo_glide and not self._gliding and not self._planning
              and self.frames_sent >= self._glide_next and abs(cur.ratio - 1.0) > 0.0015
              and cur.grid is not None and cur.grid.bar_known
              and cur.remaining > int((self._plan_ahead(cur) + 30) * FRAMES_PER_S)):
            self._begin_glide(cur)
        if out is None and incoming is None:
            # Ended with nothing planned: silence while the next is found, or stop.
            if self._planning or self._picking or self._queued:
                if not self._planning and self._queued:
                    self._begin_planning("skip")
                self.frames_sent += 1
                return SILENCE
            cur.close()
            self.current = None
            return b""
        inc = None
        if (incoming is not None and start_frame is not None and k >= start_frame
                and incoming.slot not in self.paused):
            if k == start_frame and self.by_hand and self.controls.channels[incoming.slot]["fader"] <= 0.0:
                self.controls.set(incoming.slot, "fader", 1.0)    # loaded with its fader down: she brings it in
            inc = incoming.frame() or SILENCE
        hands = self.controls
        solo = SOLO
        hands_now = (1.0,) * 6
        if (plan is None and not getattr(cur, "loop_active", False)
                and not getattr(cur, "bend_active", False)
                and self.rides and out is not None and cur.grid is not None):
            times = t0 + np.arange(FRAME_SAMPLES, dtype=np.float32) * getattr(cur, "playback_rate", 1.0) / RATE
            fac, label, _skill_id, handled = self.skill_scheduler.render_solo(times, cur.slot, cur.ratio)
            if not handled:
                # Preserve the old small phrase gesture only when no aligned
                # structural profile action can speak to this section. A stable
                # CRC fingerprint survives Python process restarts.
                fac, label = kaia_hands(
                    None, times, self.energy, cur.grid, cur.ratio,
                    seed=self.skill_scheduler.solo_fingerprint & 0xFFFF,
                )
                fac = self.skill_scheduler.mask_solo_fallback(fac, times, cur.slot)
                self.skill_scheduler.report_legacy(
                    label, float(times[0]), float(times[-1]), fac, cur.grid, cur.ratio,
                )
            self.gesture = label
            rendered_hands = tuple(round(float(np.asarray(x).reshape(-1)[-1]), 3) for x in fac)
            # Solo skills return only the on-air deck's three EQ lanes; the
            # dashboard contract always carries both decks' six lane values.
            hands_now = rendered_hands + (1.0, 1.0, 1.0) if len(rendered_hands) == 3 else rendered_hands
            if any(float(np.abs(x - 1).max()) > 1e-4 for x in fac[:3]):
                solo = tuple(fac[:3]) + (0.0, 0.0, 0.0)
        if plan is None:
            # Alone, flat or not, the record goes through its deck's crossover
            # (`Deck.split`): it adds back with the crossover's phase, and a
            # frame let past it would change the sound where a blend begins.
            frame = mix_frames(cur.split(out) if out is not None else None, None, solo,
                               hands.channel(cur.slot), IDENTITY, hands.master)
            self.applied = tuple(round(float(np.asarray(x).reshape(-1)[-1]), 3) for x in solo)
            self.hands_now = hands_now
            self.levels["b"] = -90.0
        else:
            # A published transition always owns a prepared incoming deck.
            # Narrow the optional reference for the renderer and type checker.
            assert incoming is not None
            times = t0 + np.arange(FRAME_SAMPLES, dtype=np.float32) * getattr(cur, "playback_rate", 1.0) / RATE
            g = gains(plan, times)
            if self.rides:
                fac, self.gesture, _skill_id = self.skill_scheduler.render_blend(
                    plan, times, cur.slot, incoming.slot
                )
                g = tuple(a * b for a, b in zip(g, fac))
                hands_now = tuple(round(float(np.asarray(x).reshape(-1)[-1]), 3) for x in fac)
            out_parts = cur.split(out) if out is not None else None
            in_parts = incoming.split(inc) if inc is not None else None
            frame = mix_frames(out_parts, in_parts, g, hands.channel(cur.slot),
                               hands.channel(incoming.slot), hands.master, pres=presence(plan, times, g))
            if plan.kind == "echo":
                self._echo_capture(plan, times, out_parts, hands.channel(cur.slot)[3] * hands.master)
            self.applied = tuple(round(float(x[-1]), 3) for x in g)
            self.hands_now = hands_now
            self.levels["b"] = self._db(inc)
            if out is None or t0 + FRAME_MS / 1000 * cur.playback_rate >= plan.done:
                with self._lock:
                    if self.incoming is incoming and self.plan is plan:
                        self._advance()
        if self._echo_tail is not None and frame:
            frame = self._echo_play(frame)
        # This is the audible, bounded master FX bus. PFL is mixed separately;
        # the local headphone MASTER leg receives the effected program frame.
        if frame:
            frame = self.effects.process(frame)
        self.levels["a"] = self._db(out)
        self.levels["master"] = self._db(frame)
        self.meter.append((self.frames_sent, cur.slot, self.levels["a"], self.levels["b"], self.levels["master"]))
        self.frames_sent += 1
        return frame or SILENCE

    def _aim_stems(self, cur: Deck, incoming: Optional[Deck], plan: Optional[Plan], t: float) -> None:
        """Whose voice and melody are up now: the plan's, or the booth's where a
        hand has set one. Takes effect on the next frame of each deck."""
        voices = getattr(plan, "voices", None) if plan is not None else None
        for deck, up in ((cur, voices.outgoing(t) if voices else (1.0, 1.0)),
                         (incoming, voices.incoming(t) if voices else (1.0, 1.0))):
            if deck is not None:
                if self.controls.stem_owner.get(deck.slot, deck.record.path) != deck.record.path:
                    self.controls.release_stems(deck.slot)      # set for the record that was here before
                deck.stem_target = self.controls.stem_levels(deck.slot, up)
        splice = self._splice
        if splice is not None:
            splice[0].stem_target = cur.stem_target

    # ── the echo-out ────────────────────────────────────────────────

    def _echo_capture(self, plan: Plan, times: np.ndarray, out_parts, level: float) -> None:
        """Keep the outgoing's last beat before the drop (mids and highs, at the
        level it was heard); on the frame of the drop, start its repeats."""
        if self._echo_for is not plan:
            self._echo_for, self._echo_cap = plan, []
        if out_parts is not None:
            keep = (times >= plan.drop - plan.beat) & (times < plan.drop)
            if keep.any():
                self._echo_cap.append((sum(out_parts[1:]) * level)[keep])
        if self._echo_cap and float(times[-1]) >= plan.drop and self._echo_tail is None:
            tail = echo_tail(np.concatenate(self._echo_cap), plan.beat / plan.playback_rate)
            self._echo_cap = []
            first = int(np.searchsorted(times, plan.drop))
            # Index 0 of the tail is the drop: in this frame, `first` samples in.
            self._echo_tail = np.concatenate([np.zeros((first, 2), dtype=np.float32), tail])
            self._echo_pos = 0

    def _echo_play(self, frame: bytes) -> bytes:
        tail, i = self._echo_tail, self._echo_pos
        chunk = tail[i:i + FRAME_SAMPLES]
        self._echo_pos = i + FRAME_SAMPLES
        if self._echo_pos >= len(tail):
            self._echo_tail = None
        if not len(chunk):
            return frame
        y = np.frombuffer(frame, dtype=np.int16).astype(np.float32).reshape(-1, 2)
        y[:len(chunk)] += chunk
        return np.rint(_soft_limit(y)).astype(np.int16).tobytes()

    # ── the tempo glide ─────────────────────────────────────────────

    def _begin_glide(self, cur: Deck) -> None:
        """Ready the record on air a step nearer its own tempo, to take over on
        its next bar (off the voice thread)."""
        from utils.audio.beatgrid import has_rubberband
        if not has_rubberband():
            self.tempo_glide = False
            return
        self._gliding = True

        def run():
            try:
                self._ready_splice(cur)
            except Exception as e:
                log_debug(f"[records] tempo glide step not made: {e}")
            finally:
                self._gliding = False
                bar = 4 * cur.grid.beat / cur.ratio
                self._glide_next = self.frames_sent + int(GLIDE_BARS * bar * FRAMES_PER_S)
        threading.Thread(target=run, daemon=True, name="kaia-records-glide").start()

    def _ready_splice(self, cur: Deck) -> None:
        ratio = cur.ratio + max(-GLIDE_STEP, min(GLIDE_STEP, 1.0 - cur.ratio))
        if abs(ratio - 1.0) < 0.0015:
            ratio = 1.0
        when = cur.grid.next_bar(cur.at() + 2.0, cur.ratio)            # on-air seconds
        own = when * cur.ratio                                          # the record's own seconds there
        start = max(0.0, own - PREROLL_S)
        at_cut = (when - cur.offset / cur.ratio) * RATE + cur.pad       # on-air samples
        at_pre = at_cut - (own - start) / ratio * RATE
        k_cut = int(np.floor(at_cut / FRAME_SAMPLES))
        k_pre = int(np.floor(at_pre / FRAME_SAMPLES))
        new = Deck(cur.record, ratio, cur.end * cur.ratio, self._factory, gain=cur.gain,
                   pad=int(round(at_pre - k_pre * FRAME_SAMPLES)), offset=start, semitones=cur.semitones)
        deadline = time.time() + 1.0
        while not new.ready() and time.time() < deadline:
            time.sleep(0.02)
        with self._lock:
            if (cur is not self.current or self.plan is not None or self.hand is not None or self._planning
                    or cur.bend_active or not new.ready() or k_pre <= cur.played + 1):
                new.close()
                return
            new.grid, new.slot = cur.grid, cur.slot
            new.outs, new.out_lead = getattr(cur, "outs", None), getattr(cur, "out_lead", 0.0)
            new.script_start = getattr(cur, "script_start", None)
            self._splice = (new, k_pre, k_cut)

    def _cancel_splice(self) -> None:
        splice, self._splice = self._splice, None
        if splice:
            splice[0].close()

    def _splice_frame(self, cur: Deck, k: int, out: Optional[bytes]) -> tuple:
        """The frame of the record on air, with a glide step under way: the new
        decoder runs in unheard from its start frame, and on its frame the two
        are crossfaded over the 20 ms and the new one is the record on air."""
        new, k_pre, k_cut = self._splice
        if self.plan is not None or self.hand is not None or self._planning or out is None:
            self._cancel_splice()
            return out, cur
        if k < k_pre:
            return out, cur
        nf = new.frame()
        if nf is None:
            self._cancel_splice()
            return out, cur
        if k < k_cut:
            return out, cur
        a = np.frombuffer(out, dtype=np.int16).astype(np.float32).reshape(-1, 2)
        b = np.frombuffer(nf, dtype=np.int16).astype(np.float32).reshape(-1, 2)
        w = np.linspace(0.0, 1.0, FRAME_SAMPLES, dtype=np.float32)[:, None]
        mixed = np.clip(np.rint(a * (1 - w) + b * w), -32768, 32767).astype(np.int16).tobytes()
        new._zi = cur._zi                         # the band filters carry on across the join
        self._splice = None
        self.current = new
        cur.close()
        log_debug(f"[records] tempo glide: {new.record.name} ×{cur.ratio:.4f} → ×{new.ratio:.4f}")
        return mixed, new

    def _read_hand(self, cur: Deck, hand: Deck) -> bytes:
        """Both decks open, mixed by the booth's hands: the record on air (unless
        paused) and the deck played by hand, from its frame on."""
        cur_paused = cur.slot in self.paused
        self._aim_stems(cur, hand, None, 0.0)
        out = None if cur_paused else cur.frame()
        ended = not cur_paused and out is None
        if not self._hand_on and (cur_paused or ended or cur.played >= (self._hand_k or 0)):
            self._hand_on = True
        hf = hand.frame() if self._hand_on else None
        if self._hand_on and hf is None:
            # The hand deck ran out before taking over: it comes off.
            with self._lock:
                self._drop_hand()
            self.frames_sent += 1
            return out or SILENCE
        hands = self.controls
        co, ch = hands.channel(cur.slot), hands.channel(hand.slot)
        frame = mix_frames(cur.split(out) if out is not None else None,
                           hand.split(hf) if hf is not None else None, BOTH, co, ch, hands.master)
        self.applied = BOTH if hf is not None else SOLO
        self.levels["a"] = self._db(out)
        self.levels["b"] = self._db(hf)
        self.levels["master"] = self._db(frame)
        self.meter.append((self.frames_sent, cur.slot, self.levels["a"], self.levels["b"], self.levels["master"]))
        if self._hand_on:
            quiet = ended or cur_paused or co[3] <= 1e-3
            self._hand_quiet = self._hand_quiet + 1 if quiet else 0
            if ended or self._hand_quiet >= int(HANDOVER_S * FRAMES_PER_S):
                with self._lock:
                    if self.hand is hand:
                        self._adopt_hand()
        self.frames_sent += 1
        return frame

    def _advance(self) -> None:
        self._cancel_splice()
        self._glide_next = self.frames_sent + int(GLIDE_AFTER_BARS * 2 * FRAMES_PER_S)
        if self.plan is not None and self.incoming is not None:
            self._journal_row({"status": "done", "kind": self.plan.kind, "to": self.incoming.record.name})
        old, self.current, self.incoming = self.current, self.incoming, None
        self.plan, self._start_frame = None, None
        self.cue, self.by_hand = None, False
        self.gesture = ""
        self.skill_scheduler.cancel_blend()
        self.skill_scheduler.clear_active()
        if old:
            self.controls.release_stems(old.slot)
            old.close()
        if self.current and self._on_change:
            try:
                self._on_change(self.current.record)
            except Exception as e:
                log_debug(f"[records] on_change: {e}")
        self._prefetch()

    def cleanup(self) -> None:
        """Retire decks only at a frame boundary."""
        with self._lock:
            self._cancel_splice()
            self.skill_scheduler.cancel_blend()
            self.skill_scheduler.clear_active()
            self.effects.cancel()
            pending_loop = self._pending_loop_exit
            self._pending_loop_exit = None
            for deck in (self.current, self.incoming, self.hand, self._headphones_deck,
                         pending_loop.preview if pending_loop is not None else None,
                         pending_loop.head_preview if pending_loop is not None else None):
                if deck:
                    deck.close()
            self.current = self.incoming = self.hand = None
            self._headphones_deck = None
            self._headphones_slot = None
            self._headphone_streams.clear()


class BufferedRecordsSource(_AudioSource):
    """Keep Discord's 20 ms audio callback to a non-blocking PCM dequeue.

    CrossfadeSource does the actual mixing (band filtering, gain curves and
    NumPy conversion). Those operations are bounded by CPU/GIL scheduling, so
    a short pause in analysis or the interpreter used to starve discord.py's
    voice thread. Render ahead on a worker and keep a small bounded queue of
    complete 20 ms frames; if the queue is temporarily empty, return silence
    rather than doing DSP or waiting in the voice callback.
    """

    def __init__(self, renderer: CrossfadeSource, buffer_frames: int = 15):
        self.renderer = renderer
        self.buffer_frames = max(3, min(50, int(buffer_frames)))
        self._frames: queue.Queue[bytes] = queue.Queue(maxsize=self.buffer_frames)
        self._stop = threading.Event()
        self._eof = threading.Event()
        self._last_read: Optional[float] = None
        # Keep a bounded sample for diagnostics and separate lifetime counts;
        # the voice callback must not perform synchronous logging or disk I/O.
        self.late: deque[float] = deque(maxlen=256)
        self.late_count = 0
        self.worst_late = 0.0
        self.underruns = 0
        self.jitter_count = 0
        #: The fewest frames ever waiting when the voice thread asked: how close
        #: the mixer came to running dry.
        self.low_water = self.buffer_frames
        self._thread = threading.Thread(
            target=self._produce, daemon=True, name="kaia-records-audio-buffer"
        )
        self._thread.start()

    def is_opus(self) -> bool:
        return False

    def _produce(self) -> None:
        try:
            while not self._stop.is_set():
                frame = self.renderer.read()
                if not frame:
                    return
                while not self._stop.is_set():
                    try:
                        self._frames.put(frame, timeout=0.05)
                        break
                    except queue.Full:
                        continue
        except Exception as exc:
            log_error(f"[records] mixer worker failed: {exc}")
        finally:
            self._eof.set()

    def wait_ready(self, frames: int = 5, timeout: float = 2.0) -> bool:
        """Wait off the event loop for enough initial PCM to avoid a cold start."""
        wanted = max(1, min(int(frames), self.buffer_frames))
        deadline = time.monotonic() + max(0.0, timeout)
        while time.monotonic() < deadline:
            if self._frames.qsize() >= wanted or self._eof.is_set():
                break
            time.sleep(0.005)
        return self._frames.qsize() >= wanted or self._eof.is_set()

    def read(self) -> bytes:
        """Return one complete frame immediately; never wait for the mixer."""
        now = time.perf_counter()
        if self._last_read is not None and now - self._last_read > JITTER_S:
            gap = now - self._last_read
            if gap > LATE_S:
                self.late.append(gap)
                self.late_count += 1
                self.worst_late = max(self.worst_late, gap)
            else:
                self.jitter_count += 1
        self._last_read = now
        depth = self._frames.qsize()
        if depth < self.low_water and not self._eof.is_set():
            self.low_water = depth
        try:
            return self._frames.get_nowait()
        except queue.Empty:
            if self._eof.is_set() or self._stop.is_set():
                return b""
            self.underruns += 1
            return SILENCE

    def cleanup(self) -> None:
        self._stop.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=0.25)
        while True:
            try:
                self._frames.get_nowait()
            except queue.Empty:
                break


def _music_end(deck: Deck) -> float:
    """Where the record's music ends, as played: its last strong beat a bar on,
    not the end of the file. A blend is fitted before it."""
    try:
        from utils.audio import beatgrid as _bg
        last = _bg.last_strong_beat(deck.record.path, deck.record.bpm, round(deck.end * deck.ratio, 1))
        if last:
            return min(deck.end, (last + 240.0 / max(1.0, deck.record.bpm)) / deck.ratio)
    except Exception as e:
        log_debug(f"[records] last beat not found: {e}")
    return deck.end


def _configured_key_sync() -> bool:
    try:
        from utils.infrastructure.system.yaml_config import config
        return bool(config.get("music.records_key_sync", True))
    except Exception:
        return True


def _out_side(deck: Deck, grid_at: Callable) -> tuple:
    """(where its music ends, its grid there) — what a blend at its end is planned from."""
    music_end = _music_end(deck)
    return music_end, grid_at(deck.record, max(0.0, (music_end - 60.0) * deck.ratio - 8.0), 45.0)


def _default_verify(out_path: str, out_ratio: float, in_path: str, plan):
    from utils.audio import setlist
    return setlist.verify(out_path, out_ratio, in_path, plan)


def _envelope(path: str) -> None:
    """The record's kick envelope and its map of sections, computed now (they
    are cached) so measuring a blend at plan time costs milliseconds, not a
    decode, and where it can be left is known as soon as it is on air."""
    try:
        from utils.audio import mixcheck, songmap
        mixcheck.envelope(path, "attack")
        songmap.get(path)
    except Exception as e:
        log_debug(f"[records] envelope not ready for {path}: {e}")


def _default_grid_at(record: library.Record, start: float, seconds: float):
    """The record's grid round `start`, its bars counted from its first beat."""
    from utils.audio import beatgrid
    return beatgrid.grid_at(record.path, record.bpm, start, seconds,
                            anchor=beatgrid.grid_for(record.path, record.bpm))


# ── Sessions ─────────────────────────────────────────────────────────

_sessions: dict[int, "RecordsSession"] = {}


def get_records(guild_id: int) -> Optional["RecordsSession"]:
    return _sessions.get(guild_id)


#: Whether what is new in the library is measured while a set plays. The bot waits for the
#: music to stop; a player that ends with its set has no quiet to wait for, and says so here.
MEASURE_UNDER_MUSIC = False
QUIET_POLL_S = 20.0
_to_measure: list = []                       # the newest set's crate, for the one check that waits
_check_waits = threading.Lock()


def _measure_when_quiet(crate: list) -> None:
    """Check and measure the library once the music stops: the check reads for
    seconds in this process, and a finished build is read back in one piece,
    which is a frame the voice thread does not get."""
    from utils.audio import set_script, setlist, voice_busy
    _to_measure[:] = [crate]
    if not _check_waits.acquire(blocking=False):
        return
    try:
        while voice_busy.playing():
            time.sleep(QUIET_POLL_S)
        _measure_library(_to_measure[0], setlist.load(), set_script.load())
    except Exception as e:
        log_warning(f"[records] library not measured: {type(e).__name__}: {e}")
    finally:
        _check_waits.release()


def _measure_library(crate: list, graph: dict, scripts: dict, on_done: Optional[Callable] = None,
                     under_music: bool = False) -> None:
    """Start whatever the library still needs, in a process of its own: voices
    apart, pairs measured, sets walked, their blends planned. Audio identity can
    require hashing each file in the crate, so this never runs on the event loop."""
    from utils.audio import set_script, setlist
    try:
        from utils.audio import stems
        stems.separate_in_background(crate, graph)
    except Exception as e:
        log_warning(f"[records] stems not checked: {e}")
    try:
        build = functools.partial(setlist.build_in_background, crate, on_done=on_done, under_music=under_music)
        if not setlist.needs_build(graph, crate):
            # The graph and its sets are current: any of the sets' blends not
            # yet planned ahead are planned now.
            if set_script.needs_build(scripts, graph, setlist.live_sets(graph, crate), {r.path: r for r in crate},
                                      set_script.LENGTHS, key_sync=_configured_key_sync()):
                build(scripts_only=True)
            return
        pending = setlist.pending(graph, crate)
        build(sets_only=graph.get("method", 2) >= setlist.METHOD and pending["records"] == 0 and pending["pairs"] == 0)
    except Exception as e:
        log_warning(f"[records] graph freshness check failed: {e}")


class RecordsSession:
    def __init__(self, vc, crate: list[library.Record], requested_by: str, text_channel=None,
                 alone_grace_s: float = 120.0, *, premixed: bool = False):
        self.premixed = premixed
        self.vc = vc
        self.crate = crate
        self.requested_by = requested_by
        self.text_channel = text_channel
        self.started_at = time.time()
        self.starved_at_start = DECKS_STARVED
        self.played: list[str] = []
        self.names: list[str] = []
        self.listeners_seen: set[str] = set()
        self.source: Optional[CrossfadeSource] = None
        self.voice_source: Optional[BufferedRecordsSource] = None
        self._alone_grace = alone_grace_s
        self._closing = False
        self._task: Optional[asyncio.Task] = None
        self._rng = random.Random()
        self.requests: list[str] = []             # track paths asked for at the booth, in order
        # Musical direction is separate from booth track requests and expires
        # after one successfully prepared autonomous pick or fifteen minutes.
        from utils.audio import records_intent
        self._listener_intent_lock = threading.Lock()
        self._listener_intent: Optional[records_intent.ListenerIntent] = None
        self._listener_intent_sequence = 0
        self._listener_pick_generation = 0
        self._listener_pick_active_generation: Optional[int] = None
        self._listener_intent_min_pick_generation = 1
        self._listener_profile_lock = threading.Lock()
        # Each path entry is paired with the complete source-audio identity.
        # A live crate replacement must not leave this session steering picks
        # from the previous file's phrase evidence.
        self._listener_profile_cache: dict[str, tuple[str, object]] = {}
        # One bounded worker compiles per-record skill timelines from cached
        # phrase profiles. A newer deck supersedes any queued older request.
        self._skill_profile_queue: queue.Queue[tuple[int, library.Record]] = queue.Queue(maxsize=1)
        self._skill_profile_stop = threading.Event()
        self._skill_profile_thread: Optional[threading.Thread] = None
        self._skill_profile_generation = 0
        self._skill_profile_queue_lock = threading.Lock()
        self.last_listener_intent: Optional[dict] = None
        # What she says about the set, for the booth (`dj_voice`), newest last.
        self.chatter: deque = deque(maxlen=40)
        self._why: dict = {}                      # path -> (edge, in_set) for the record picked next
        # Which records lock with which, measured (`setlist`), and the set being
        # played through it. Measured again in the background for anything new.
        from utils.audio import setlist
        self._by_path = {r.path: r for r in crate}
        self.graph = {} if premixed else setlist.load()
        sets_to_play = not premixed and bool(setlist.live_sets(self.graph, crate))
        try:
            from utils.audio import set_script
            self.scripts = {} if premixed else set_script.load()
        except Exception as e:
            log_debug(f"[records] stored blends not read: {e}")
            self.scripts = {}
        self.set_list: Optional[list] = None
        self._set_opener: Optional[str] = None   # the request that is a chosen set's way in, not a listener's
        # A single mastered performance must never replace the library graph
        # or trigger a separation job for an hour of already mixed audio.
        if not premixed:
            work = (functools.partial(_measure_when_quiet, crate) if sets_to_play and not MEASURE_UNDER_MUSIC else
                    functools.partial(_measure_library, crate, self.graph, self.scripts, self._graph_built, True))
            threading.Thread(target=work, daemon=True, name="kaia-records-graph-check").start()
        self.loading: Optional[str] = None        # the newest record being readied for the free deck
        # Loads are prepared off-thread. A generation token makes a newer
        # booth choice supersede an older preparation that finishes later.
        self._load_lock = threading.Lock()
        self._load_generation = 0
        self.last_load: Optional[dict] = None

    @property
    def guild_id(self) -> int:
        return self.vc.guild.id

    @property
    def channel_name(self) -> str:
        return getattr(self.vc.channel, "name", "voice")

    @property
    def now(self) -> Optional[library.Record]:
        return self.source.current.record if self.source and self.source.current else None

    INTENT_PROFILE_TRIES = 20
    INTENT_PROFILE_CACHE = 32

    async def request(self, text: str, who: str = ""):
        """Queue one bounded musical preference for the next autonomous pick.

        Track selections remain in self.requests; this API never mutates the
        mixer or another music session. The selected candidate and its
        explanation become visible after the transition planner prepares it.
        """
        from utils.audio import records_intent
        if self._closing or self.now is None:
            return records_intent.RecordsRequestResult(
                False, "There isn't an active records deck to steer right now."
            )
        with self._listener_intent_lock:
            self._listener_intent_sequence += 1
            request_id = self._listener_intent_sequence
        intent, reason = records_intent.create_request(text, who, request_id)
        if intent is None:
            return records_intent.RecordsRequestResult(False, reason)

        src = self.source
        picking = False
        queued = False
        if src is not None:
            # Commit the intent while holding the planner lock: a picker cannot
            # start between our busy-state snapshot and the eligibility choice.
            source_lock = getattr(src, "_lock", None)
            if source_lock is not None:
                with source_lock:
                    picking = bool(src._picking)
                    queued = bool(
                        src._queued is not None or src.incoming is not None
                        or src.plan is not None or src._planning
                    )
                    with self._listener_intent_lock:
                        self._listener_intent = intent
                        self.last_listener_intent = {
                            "status": "pending", "label": intent.label,
                            "requested_by": intent.requested_by, "expires_at": intent.expires_at,
                        }
                        defer_current_pick = picking and self._listener_pick_active_generation is None
                        self._listener_intent_min_pick_generation = (
                            self._listener_pick_generation + (2 if defer_current_pick else 1)
                        )
            else:
                picking = bool(src._picking)
                queued = bool(
                    src._queued is not None or src.incoming is not None
                    or src.plan is not None or src._planning
                )
                with self._listener_intent_lock:
                    self._listener_intent = intent
                    self.last_listener_intent = {
                        "status": "pending", "label": intent.label,
                        "requested_by": intent.requested_by, "expires_at": intent.expires_at,
                    }
                    defer_current_pick = picking and self._listener_pick_active_generation is None
                    self._listener_intent_min_pick_generation = (
                        self._listener_pick_generation + (2 if defer_current_pick else 1)
                    )
        else:
            with self._listener_intent_lock:
                self._listener_intent = intent
                self.last_listener_intent = {
                    "status": "pending", "label": intent.label,
                    "requested_by": intent.requested_by, "expires_at": intent.expires_at,
                }
                self._listener_intent_min_pick_generation = self._listener_pick_generation + 1
        queued = queued or picking
        reply = (
            f"Got it — I'll favour {intent.label} in the next records choice, "
            "where cached phrase evidence is available; it is a preference, not a guarantee."
        )
        if queued:
            reply += " The current next-record choice is already in progress, so this will steer the following choice."
        log_action(f"[records] listener direction from {who or 'someone'}: {intent.label}")
        return records_intent.RecordsRequestResult(True, reply, queued_after_current=queued)

    def _current_listener_intent(self):
        with self._listener_intent_lock:
            intent = self._listener_intent
            if intent is not None and time.time() >= intent.expires_at:
                self._listener_intent = None
                self.last_listener_intent = {
                    "status": "expired", "label": intent.label, "requested_by": intent.requested_by,
                }
                return None
            if self._listener_pick_generation < self._listener_intent_min_pick_generation:
                return None
            return intent

    def _listener_pick_started(self) -> int:
        """Mark which worker generation is currently choosing an autonomous pick."""
        with self._listener_intent_lock:
            self._listener_pick_generation += 1
            self._listener_pick_active_generation = self._listener_pick_generation
            return self._listener_pick_generation

    def _listener_pick_finished(self, generation: int) -> None:
        with self._listener_intent_lock:
            if self._listener_pick_active_generation == generation:
                self._listener_pick_active_generation = None

    def _listener_profile(self, record: library.Record):
        """Read/build a phrase profile on the picker worker, never the audio callback."""
        # Identity lookup is cheap on a stable stat tuple and performs the
        # shared complete-payload digest only when the file changes or its
        # bounded revalidation interval expires. This method is never called
        # from the 20 ms renderer.
        identity = library.audio_signature(record.path)
        if identity is None:
            return None
        with self._listener_profile_lock:
            cached = self._listener_profile_cache.get(record.path)
            if cached is not None and cached[0] == identity:
                return cached[1]
        try:
            from utils.audio import songmap
            profile = songmap.phrase_profile(record.path, record.bpm)
        except Exception as exc:
            log_debug(f"[records] no phrase evidence for listener preference on {record.path}: {exc}")
            return None
        if profile is None:
            return None
        # phrase_profile() refreshes the shared identity after its analysis.
        # Re-read that validated value so a file changed during construction
        # cannot be cached under the identity observed before the work began.
        if library.audio_signature(record.path) != identity:
            return None
        with self._listener_profile_lock:
            self._listener_profile_cache[record.path] = (identity, profile)
            while len(self._listener_profile_cache) > self.INTENT_PROFILE_CACHE:
                self._listener_profile_cache.pop(next(iter(self._listener_profile_cache)))
        return profile

    def _listener_candidate_score(self, deck: Deck, candidate: library.Record,
                                  edge: Optional[dict], intent=None):
        from utils.audio import records_intent
        intent = intent or self._current_listener_intent()
        if intent is None:
            return None
        current_profile = self._listener_profile(deck.record)
        candidate_profile = self._listener_profile(candidate)
        if current_profile is None or candidate_profile is None:
            return None
        # Phrase-profile coordinates are in each source record's own
        # seconds, not stretched playback seconds. Use the tracked source BPM
        # (or catalog fallback), never multiply by the deck's live stretch ratio.
        current_bpm = (
            getattr(current_profile, "grid_bpm", None)
            or (deck.grid.bpm if deck.grid is not None else None)
            or deck.record.bpm or 120.0
        )
        candidate_bpm = (
            getattr(candidate_profile, "grid_bpm", None)
            or candidate.bpm or 120.0
        )
        return records_intent.score_candidate(
            intent, current_profile, candidate_profile,
            current_bpm, candidate_bpm, edge,
        )

    def start_skill_profile_worker(self, record: library.Record) -> None:
        """Start the bounded profile worker after playback successfully registers."""
        if self._skill_profile_thread is not None and self._skill_profile_thread.is_alive():
            self._queue_skill_profile(record)
            return
        self._skill_profile_stop.clear()
        self._skill_profile_thread = threading.Thread(
            target=self._run_skill_profile_worker,
            daemon=True,
            name=f"kaia-records-skills-{self.guild_id}",
        )
        self._skill_profile_thread.start()
        self._queue_skill_profile(record)

    def _queue_skill_profile(self, record: library.Record) -> None:
        """Clear stale actions and enqueue a latest-deck-wins profile compilation."""
        if self.premixed or self._closing or self._skill_profile_stop.is_set():
            return
        src = self.source
        if src is not None:
            scheduler = getattr(src, "skill_scheduler", None)
            source_lock = getattr(src, "_lock", None)
            if scheduler is not None and source_lock is not None:
                # The callback can run under src._lock (RLock). Clear the
                # previous track's timeline before this frame can render.
                with source_lock:
                    if src.current is not None and src.current.record.path == record.path:
                        import zlib
                        fingerprint = zlib.crc32(record.path.encode("utf-8")) & 0xFFFFFFFF
                        scheduler.set_solo_profile(None, fingerprint)
        with self._skill_profile_queue_lock:
            self._skill_profile_generation += 1
            item = (self._skill_profile_generation, record)
            try:
                self._skill_profile_queue.put_nowait(item)
            except queue.Full:
                try:
                    self._skill_profile_queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._skill_profile_queue.put_nowait(item)
                except queue.Full:
                    # A racing worker already filled the one slot with a newer
                    # request; its generation check prevents stale installation.
                    return

    def _run_skill_profile_worker(self) -> None:
        """Build and compile profile actions away from the PCM renderer."""
        import zlib
        while not self._skill_profile_stop.is_set():
            try:
                generation, record = self._skill_profile_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            profile = self._listener_profile(record)
            if self._skill_profile_stop.is_set() or self._closing:
                continue
            src = self.source
            if src is None:
                continue
            scheduler = getattr(src, "skill_scheduler", None)
            source_lock = getattr(src, "_lock", None)
            if scheduler is None or source_lock is None:
                continue
            fingerprint = zlib.crc32(record.path.encode("utf-8")) & 0xFFFFFFFF
            with source_lock:
                with self._skill_profile_queue_lock:
                    current_generation = generation == self._skill_profile_generation
                if (not current_generation or self._closing or src.current is None
                        or src.current.record.path != record.path):
                    continue
                try:
                    scheduler.set_solo_profile(profile, fingerprint)
                    if profile is not None:
                        action_count = scheduler.snapshot()["solo_actions"]
                        log_debug(f"[records] compiled {action_count} phrase-skill actions for {record.name}")
                    else:
                        log_debug(f"[records] phrase profile unavailable for {record.name}; legacy fallback remains")
                except Exception as exc:
                    log_warning(f"[records] phrase-skill compilation failed for {record.name}: {exc}")
                    scheduler.set_solo_profile(None, fingerprint)

    def stop_skill_profile_worker(self) -> None:
        stop_event = getattr(self, "_skill_profile_stop", None)
        if stop_event is not None:
            stop_event.set()
        thread = getattr(self, "_skill_profile_thread", None)
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=0.25)
        if hasattr(self, "_skill_profile_thread"):
            self._skill_profile_thread = None

    def _listener_intent_selected(self, nxt: Next) -> None:
        """Consume the matching one-shot request only after a prepared plan exists."""
        request_id = nxt.listener_intent_id
        if request_id is None:
            return
        with self._listener_intent_lock:
            intent = self._listener_intent
            if intent is None or intent.request_id != request_id:
                return
            self._listener_intent = None
            self._listener_intent_min_pick_generation = 0
            self.last_listener_intent = {
                "status": "selected", "label": intent.label,
                "requested_by": intent.requested_by,
                "record": nxt.record.name,
                "score": nxt.listener_intent_score,
                "reason": nxt.listener_intent_reason,
                "selected_at": time.time(),
            }
        log_action(
            f"[records] selected {nxt.record.name} for {intent.label} listener preference "
            f"(score {nxt.listener_intent_score})"
        )

    #: How many fitting records are looked at for one that will blend with the
    #: record on air, before settling for one that can only be switched to.
    BLEND_TRIES = 20

    def _prepare(self, rec: library.Record) -> Optional[Next]:
        """A record made ready to come next, whatever its beat: the person
        asked for it."""
        from utils.audio import beatgrid
        seconds = probe_seconds(rec.path)
        if not seconds or seconds < MIN_RECORD_S:
            return None
        beatgrid.ensure_ticks(rec.path, rec.bpm)          # its beats, from the tracker, before its grid
        _envelope(rec.path)
        return Next(rec, seconds, gain_db(rec.path), beatgrid.grid_for(rec.path, rec.bpm),
                    beatgrid.first_sound(rec.path), beatgrid.bass_entry(rec.path, rec.bpm))

    def load(self, rec: library.Record) -> None:
        """Put the newest booth choice on the free deck after its analysis finishes.

        Preparations run off-thread. The commit uses the global nested lock order
        mixer lock -> session load lock. Dashboard handlers take the mixer lock
        before calling session operations, so a worker must never hold _load_lock
        while waiting for the mixer lock.
        """
        with self._load_lock:
            if self._closing:
                return
            self._load_generation += 1
            generation = self._load_generation
            self.loading = rec.name
        try:
            from utils.audio import dj_voice
            self.say(dj_voice.hand_load(self.requested_by, rec.title), "hand")
        except Exception:
            pass

        def run():
            try:
                nxt = self._prepare(rec)
                src = self.source
                if nxt is None or src is None:
                    with self._load_lock:
                        if generation != self._load_generation or self._closing:
                            return
                        log_warning(f"[records] {rec.name} could not be read; not loaded")
                        self.last_load = {"name": rec.name, "result": "unreadable", "ts": time.time()}
                    return
                nxt.source = "hand"
                # Acquire the mixer first. Once the load lock is acquired,
                # commit is atomic against newer requests and session stop.
                with src._lock:
                    with self._load_lock:
                        if generation != self._load_generation or self._closing:
                            return
                        result = src.load(nxt)  # CrossfadeSource uses an RLock.
                        if result == "after" and rec.path not in self.requests:
                            self.requests.append(rec.path)
                        self.last_load = {"name": rec.name, "result": result, "ts": time.time()}
            except Exception as exc:
                log_warning(f"[records] could not load {rec.name}: {type(exc).__name__}: {exc}")
                with self._load_lock:
                    if generation == self._load_generation and not self._closing:
                        self.last_load = {"name": rec.name, "result": "error", "ts": time.time()}
            finally:
                with self._load_lock:
                    if generation == self._load_generation:
                        self.loading = None
        threading.Thread(target=run, daemon=True, name="kaia-records-load").start()

    def _choose(self, deck: Deck) -> Optional[Next]:
        generation = self._listener_pick_started()
        try:
            return self._choose_impl(deck)
        finally:
            self._listener_pick_finished(generation)

    def _choose_impl(self, deck: Deck) -> Optional[Next]:
        from utils.audio import beatgrid
        _envelope(deck.record.path)                    # the record on air, measured against at plan time
        while self.requests:
            path = self.requests.pop(0)
            rec = next((r for r in self.crate if r.path == path), None)
            nxt = self._prepare(rec) if rec else None
            if nxt:
                nxt.source = "set" if path == self._set_opener else "request"
                return nxt
            if path == self._set_opener:
                self._set_opener = None
        # Her own pick is a record that will blend with the one on air: a steady
        # beat, bar one counted, its tempo within stretch of the tempo actually
        # playing. A pick that could only be switched to was most of the
        # pedestrian transitions (167 bpm DnB into an 80 bpm pop song).
        playing = (deck.grid.bpm * deck.ratio) if deck.grid else ((deck.record.bpm or 0) * deck.ratio or None)
        picked = self._partner(deck)
        if picked is not None:
            return picked
        # Nothing measured from this record: measure candidates against its end
        # now, as the graph would have, preferring ones with partners of their
        # own — the way back into the measured sets after a record with none.
        picked = self._measured_pick(deck)
        if picked is not None:
            return picked
        passed_over: list[str] = []
        fallback: Optional[Next] = None
        rec = library.next_record(deck.record, self.crate, self.played, self._rng)
        for _ in range(self.BLEND_TRIES):
            if rec is None:
                break
            seconds = probe_seconds(rec.path)
            if not seconds or seconds < MIN_RECORD_S:
                self.played.append(rec.path)
            else:
                grid = beatgrid.grid_for(rec.path, rec.bpm)
                steady = bool(grid and ((grid.contrast >= BLEND_CONTRAST and grid.bar_known)
                                        or (grid.tracked and grid.tick_steady(float(grid.ticks[grid.bar_tick])))))
                blends = steady and bool(library.tempo_ratio(playing, grid.bpm))
                if blends:
                    beatgrid.ensure_ticks(rec.path, rec.bpm)
                    return Next(rec, seconds, gain_db(rec.path), beatgrid.grid_for(rec.path, rec.bpm),
                                beatgrid.first_sound(rec.path), beatgrid.bass_entry(rec.path, rec.bpm),
                                source="pick")
                fallback = fallback or Next(rec, seconds, None, grid, beatgrid.first_sound(rec.path),
                                            beatgrid.bass_entry(rec.path, rec.bpm), source="pick")
                passed_over.append(rec.path)
            rec = library.next_record(deck.record, self.crate, self.played + passed_over, self._rng)
        # Second pass, over the whole crate: what can be stretched to the tempo
        # actually playing (a blend can leave a record well off its own), in key
        # order — the first pass follows the catalog tempo of the record alone.
        seen = set(self.played) | set(passed_over)
        pool = [r for r in self.crate if r.path not in seen and r.bpm and library.tempo_ratio(playing, r.bpm)]
        pool.sort(key=lambda r: (library.clash(deck.record, r), {0: 0, 1: 1, 2: 2}.get(library.key_step(deck.record.key, r.key), 3),
                                 abs(library.tempo_ratio(playing, r.bpm) - 1.0)))
        for rec in pool[:self.BLEND_TRIES]:
            seconds = probe_seconds(rec.path)
            if not seconds or seconds < MIN_RECORD_S:
                continue
            grid = beatgrid.grid_for(rec.path, rec.bpm)
            if grid and ((grid.contrast >= BLEND_CONTRAST and grid.bar_known)
                         or (grid.tracked and grid.tick_steady(float(grid.ticks[grid.bar_tick])))):
                beatgrid.ensure_ticks(rec.path, rec.bpm)
                return Next(rec, seconds, gain_db(rec.path), beatgrid.grid_for(rec.path, rec.bpm),
                            beatgrid.first_sound(rec.path), beatgrid.bass_entry(rec.path, rec.bpm),
                            source="pick")
        if fallback is not None:
            log_info(f"[records] nothing in {self.BLEND_TRIES} candidates blends with {deck.record.name}; "
                     f"{fallback.record.name} will be switched to on the bar")
            try:
                from utils.audio import dj_voice
                self.say(dj_voice.chose_next(deck.record, fallback.record, None, False), "pick")
            except Exception:
                pass
            fallback.gain = gain_db(fallback.record.path)
        return fallback

    def _graph_built(self, graph: dict) -> None:
        self.graph = graph
        try:
            from utils.audio import set_script
            self.scripts = set_script.load()
        except Exception as e:
            log_debug(f"[records] stored blends not read: {e}")

    def _scripted(self, deck: Deck, nxt: Next) -> Optional[Plan]:
        """The blend into `nxt` planned ahead of time for this pair, if there is
        one for these files at the blend length on the mixer now."""
        from utils.audio import set_script
        src = self.source
        return set_script.lookup(self.scripts, self.graph, deck, nxt,
                                 src._mix_beats if src is not None else MIX_BEATS,
                                 [deck.semitones, src._semitones(deck, nxt)] if src is not None else None)

    def _stored(self, deck: Deck, nxt: Next, mix_beats: int) -> Optional[dict]:
        """The blend stored for the record on air into `nxt` at `mix_beats`, if
        it was planned on these files (a skip reads its cue)."""
        if nxt is None or nxt.source == "hand":
            return None
        from utils.audio import set_script
        src = self.source
        shifts = [deck.semitones, src._semitones(deck, nxt)] if src is not None else None
        return set_script.stored_for(self.scripts, self.graph, deck.record.path, nxt.record.path, mix_beats, shifts)

    def _unpicked(self, nxt: Next) -> None:
        """A pick that was made and then dropped. What somebody asked for, and
        the way into the set chosen, go back to the front of the line."""
        path = nxt.record.path
        if (nxt.source == "request" or path == self._set_opener) and path not in self.requests and path not in self.played:
            self.requests.insert(1 if self.requests[:1] == [self._set_opener] and path != self._set_opener else 0, path)

    def play_set(self, index: int) -> Optional[tuple]:
        """Follow set `index` (of `setlist.live_sets`) from here on. With its
        record on air the set's next one follows it, whatever was lined up;
        otherwise its first record not yet played comes next, measured live
        like any blend. A blend already under way (or a deck being mixed in by
        hand) finishes first. (record name, already on air), or None."""
        from utils.audio import setlist
        sets = setlist.live_sets(self.graph, self.crate)
        if not 0 <= index < len(sets):
            return None
        chosen, number = sets[index], len(library.finished_mixes()) + index + 1
        src = self.source
        with src._lock if src is not None else contextlib.nullcontext():
            on_air = self.now.path if self.now else None
            if chosen == self.set_list and on_air in chosen:
                return self._by_path[on_air].name, True
            coming = None                                # the record already on its way in
            if src is not None and src.hand is not None:
                coming = src.hand.record.path
            elif src is not None and src.plan is not None and src.blend_started():
                coming = src.plan.nxt.record.path
            opener = None
            if (coming or on_air) not in chosen:
                after = chosen.index(on_air) + 1 if on_air in chosen else 0
                order = chosen[after:] + chosen[:after]
                played = set(self.played)
                opener = next((p for p in order if p not in played), order[0])
            self.requests = [p for p in self.requests if p not in (opener, self._set_opener)]
            if opener:
                self.requests.insert(0, opener)
            self.set_list, self._set_opener = chosen, opener
            if src is not None and coming is None:
                # The next record changed: a plan not yet begun is called off, and
                # the pick waiting (or still being made) is dropped.
                src._call_off_plan()
                dropped, src._queued = src._queued, None
                src._gen += 1
                src._exhausted = False
                if dropped is not None:
                    self._unpicked(dropped)
        if src is not None and coming is None:
            src._prefetch()
        if opener is None:
            name = self._by_path[coming or on_air].name
            log_action(f"[records] set {number} chosen at the booth; {name} is in it, and the set goes on from there")
            return name, coming is None
        log_action(f"[records] set {number} chosen at the booth; {self._by_path[opener].name} comes next"
                   + (" after the record already on its way in" if coming else ""))
        try:
            from utils.audio import dj_voice
            bpms = [self._by_path[p].bpm for p in chosen if self._by_path[p].bpm]
            self.say(dj_voice.set_started(number, len(chosen), min(bpms), max(bpms)), "set")
        except Exception as e:
            log_debug(f"[records] chatter: {e}")
        return self._by_path[opener].name, False

    def play_mix(self, index: int) -> Optional[str]:
        """Put finished mix `index` (of `library.finished_mixes`) on in this
        set's place, as `!music records <n>` does. Called from the booth's own
        thread; the start runs on the bot's loop. Its name, or None."""
        mixes = library.finished_mixes()
        if not 0 <= index < len(mixes) or not os.path.isfile(mixes[index].path) or self._task is None or self._closing:
            return None
        mix = mixes[index]
        if self.now is not None and self.now.path == mix.path:
            return mix.name
        if not probe_seconds(mix.path):                  # asked before the booth is told it is coming on
            log_warning(f"[records] {mix.name} chosen at the booth can't be read; the set stays on")
            return None

        async def start():
            try:
                await start_records(self.vc.channel, [mix], mix, requested_by=self.requested_by,
                                    text_channel=self.text_channel, alone_grace_s=self._alone_grace, premixed=True)
            except Exception as e:
                log_error(f"[records] {mix.name} chosen at the booth did not start: {type(e).__name__}: {e}")
        log_action(f"[records] {mix.name} chosen at the booth")
        self._mix_start = asyncio.run_coroutine_threadsafe(start(), self._task.get_loop())
        return mix.name

    def _partner(self, deck: Deck) -> Optional[Next]:
        """Pick a measured partner, optionally steering it with one listener intent."""
        from utils.audio import beatgrid, records_intent, setlist
        try:
            nbrs = setlist.partners(self.graph, deck.record.path)
        except Exception:
            return None
        played = set(self.played)
        heard = [self._by_path[p] for p in played if p in self._by_path] + [deck.record]
        options = [p for p in nbrs if p not in played and p in self._by_path
                   and not library.clash(deck.record, self._by_path[p])
                   and not any(library.same_song(self._by_path[p], h) for h in heard)]
        if not options:
            return None

        follow = self.set_list
        if follow and deck.record.path not in follow:
            follow = next((s for s in self.graph.get("sets", []) if deck.record.path in s), None)
            if self._set_opener is None:             # a set just chosen isn't left before its way in has played
                self.set_list = follow
        onward = lambda p: len([x for x in setlist.partners(self.graph, p) if x not in played])
        start_record = self._by_path.get(follow[0]) if follow else deck.record
        start_family = setlist.family(start_record or deck.record)
        ranked = sorted(options, key=lambda p: setlist.transition_rank(
            deck.record, self._by_path[p], nbrs.get(p),
            history=heard, start_family=start_family, onward=onward(p), rng=self._rng,
        ))

        intent = self._current_listener_intent()
        intent_scores: dict[str, tuple[float, str]] = {}
        if intent is not None:
            # Profile at most a bounded frontier; the profile cache is populated
            # by the graph builder where possible. Any cache miss stays on this
            # picker worker, never the 20 ms audio renderer.
            for path in ranked[:self.INTENT_PROFILE_TRIES]:
                scored = self._listener_candidate_score(
                    deck, self._by_path[path], nbrs.get(path), intent
                )
                if scored is not None:
                    intent_scores[path] = scored

        # Preserve the precomputed set path by default. A listener preference
        # may move a candidate ahead of it only when the profile evidence moves
        # in the requested direction by a meaningful amount.
        default_options = ranked
        if follow and deck.record.path in follow:
            i = follow.index(deck.record.path)
            ahead = [p for p in follow[i + 1:] if p not in played]
            if ahead and ahead[0] in ranked:
                default_options = [ahead[0]]
        preferred = {
            path: value for path, value in intent_scores.items()
            if value[0] >= records_intent.MIN_PREFERENCE_SCORE
        } if intent is not None else {}
        if preferred:
            preferred_paths = sorted(
                preferred, key=lambda path: (-preferred[path][0], ranked.index(path))
            )
            options = preferred_paths + [
                path for path in default_options if path not in preferred_paths
            ] + [
                path for path in ranked
                if path not in preferred_paths and path not in default_options
            ]
        else:
            options = default_options

        for path in options[:4]:
            rec = self._by_path[path]
            seconds = probe_seconds(rec.path)
            if not seconds or seconds < MIN_RECORD_S:
                continue
            beatgrid.ensure_ticks(rec.path, rec.bpm)
            _envelope(rec.path)
            log_info(f"[records] next: {rec.name} — measured to lock with {deck.record.name}")
            try:
                from utils.audio import dj_voice
                self.say(dj_voice.chose_next(deck.record, rec, nbrs.get(path),
                                             bool(follow and path in follow)), "pick")
            except Exception as e:
                log_debug(f"[records] chatter: {e}")
            nxt = Next(rec, seconds, gain_db(rec.path), beatgrid.grid_for(rec.path, rec.bpm),
                       beatgrid.first_sound(rec.path), beatgrid.bass_entry(rec.path, rec.bpm),
                       source="set" if follow and path in follow else "partner")
            if path in preferred and intent is not None:
                nxt.listener_intent_id = intent.request_id
                nxt.listener_intent_score, nxt.listener_intent_reason = preferred[path]
            return nxt
        return None

    #: Records measured against the one on air when the graph has nothing for
    #: it (`_measured_pick`), and how long that may take (it runs while the
    #: record plays, minutes before it ends).
    SEARCH_TRIES = 16
    SEARCH_BUDGET_S = 40.0

    def _candidates(self, deck: Deck, exclude: Optional[library.Record] = None) -> list:
        """Candidates for a fresh measured pick, with bounded intent preference."""
        from utils.audio import beatgrid, records_intent, setlist
        played = set(self.played)
        heard = [self._by_path[p] for p in played if p in self._by_path] + [deck.record]
        playing = (deck.grid.bpm * deck.ratio) if deck.grid else ((deck.record.bpm or 0) * deck.ratio or None)

        def fresh(r):
            return (r.path not in played and r.bpm and not library.clash(deck.record, r) and (exclude is None or not library.same_song(r, exclude))
                    and not any(library.same_song(r, h) for h in heard))
        nbrs = setlist.partners(self.graph, deck.record.path)
        onward = lambda r: len(setlist.partners(self.graph, r.path))
        start_family = setlist.family(deck.record)
        first = [self._by_path[p] for p in nbrs
                 if p in self._by_path and fresh(self._by_path[p])]
        first.sort(key=lambda r: setlist.transition_rank(
            deck.record, r, nbrs[r.path], history=heard,
            start_family=start_family, onward=onward(r), rng=self._rng,
        ))
        rest = [r for r in self.crate if fresh(r) and r not in first and library.tempo_ratio(playing, r.bpm)
                and beatgrid.ticks_available(r.path, r.bpm)]
        rest.sort(key=lambda r: (onward(r) == 0, -library.score(deck.record, r), self._rng.random()))
        ranked = first + rest

        intent = self._current_listener_intent()
        if intent is None:
            return ranked
        scored: dict[str, tuple[float, str]] = {}
        for rec in ranked[:self.INTENT_PROFILE_TRIES]:
            value = self._listener_candidate_score(
                deck, rec, nbrs.get(rec.path), intent
            )
            if value is not None:
                scored[rec.path] = value
        preferred = {
            path: value for path, value in scored.items()
            if value[0] >= records_intent.MIN_PREFERENCE_SCORE
        }
        if not preferred:
            return ranked
        position = {rec.path: i for i, rec in enumerate(ranked)}
        preferred_records = sorted(
            (rec for rec in ranked if rec.path in preferred),
            key=lambda rec: (-preferred[rec.path][0], position[rec.path]),
        )
        preferred_paths = {rec.path for rec in preferred_records}
        return preferred_records + [rec for rec in ranked if rec.path not in preferred_paths]

    def _alternatives(self, deck: Deck, rejected: Next):
        """Readied records to try when her pick will not lock with the outgoing."""
        from utils.audio import setlist
        intent = self._current_listener_intent()
        nbrs = setlist.partners(self.graph, deck.record.path)
        for rec in self._candidates(deck, exclude=rejected.record)[:self.SEARCH_TRIES]:
            nxt = self._prepare(rec)
            if nxt is None:
                continue
            nxt.source = "partner" if rec.path in nbrs else "search"
            if intent is not None:
                scored = self._listener_candidate_score(deck, rec, nbrs.get(rec.path), intent)
                from utils.audio import records_intent
                if scored is not None and scored[0] >= records_intent.MIN_PREFERENCE_SCORE:
                    nxt.listener_intent_id = intent.request_id
                    nxt.listener_intent_score, nxt.listener_intent_reason = scored
            yield nxt

    def _measured_pick(self, deck: Deck) -> Optional[Next]:
        """A record measured to lock with `deck` where it ends, found now."""
        from utils.audio import beatgrid, setlist
        started = time.time()
        try:
            music_end, out_grid = _out_side(deck, self.source._grid_at if self.source else _default_grid_at)
        except Exception as e:
            log_debug(f"[records] the end of {deck.record.name} not read: {e}")
            return None
        if out_grid is None:
            return None
        for nxt in self._alternatives(deck, Next(deck.record, 0.0)):
            if time.time() - started > self.SEARCH_BUDGET_S:
                break
            found = setlist.find_blend(max(deck.at(), music_end - 180.0), deck.record.path, deck.ratio, out_grid,
                                       music_end, nxt, "end", self.source._mix_beats if self.source else MIX_BEATS,
                                       budget_s=max(1.0, self.SEARCH_BUDGET_S - (time.time() - started)))
            if found is None:
                continue
            plan, verdict, shift, how = found
            edge = {"ms": round(shift * 1000, 1), "agree": verdict.agree, "bars": verdict.bars,
                    "ratio": round(plan.ratio, 5), **how}
            self.graph.setdefault("edges", {}).setdefault(deck.record.path, {})[nxt.record.path] = edge
            log_info(f"[records] next: {nxt.record.name} — measured just now to lock with {deck.record.name}")
            try:
                from utils.audio import dj_voice
                self.say(dj_voice.chose_next(deck.record, nxt.record, edge, False), "pick")
            except Exception as e:
                log_debug(f"[records] chatter: {e}")
            nxt.source = "search"
            return nxt
        return None

    def say(self, text: str, kind: str = "") -> None:
        if text:
            self.chatter.append({"ts": time.time(), "text": text, "kind": kind})

    def _changed(self, record: library.Record) -> None:
        self.played.append(record.path)
        self.names.append(record.name)
        if record.path == self._set_opener:
            self._set_opener = None
        try:
            from utils.audio import dj_voice
            pos = None
            if self.set_list and record.path in self.set_list:
                pos = (self.set_list.index(record.path) + 1, len(self.set_list))
            self.say(dj_voice.now_playing(record, set_pos=pos), "now")
        except Exception as e:
            log_debug(f"[records] chatter: {e}")
        log_action(f"[records] now playing {record.name} ({record.bpm or '?'} bpm, {record.key or '?'})")
        self._queue_skill_profile(record)

    def _humans(self) -> list[str]:
        return [m.display_name for m in getattr(self.vc.channel, "members", []) if not m.bot]

    def _feel(self) -> None:
        """Her energy for the mixer, from her mood (arousal and energy)."""
        try:
            from utils.core.kaia_art_intent import mood
            m = mood() or {}
            vals = [float(m[k]) for k in ("arousal", "energy") if isinstance(m.get(k), (int, float))]
            if vals and self.source is not None:
                self.source.energy = min(1.0, max(0.0, sum(vals) / len(vals)))
        except Exception as e:
            log_debug(f"[records] mood not read: {e}")

    async def _watch(self) -> None:
        alone_since = None
        await asyncio.to_thread(self._feel)
        while not self._closing:
            await asyncio.sleep(15)
            await asyncio.to_thread(self._feel)
            self._note_stalls()
            people = self._humans()
            self.listeners_seen.update(people)
            if people:
                alone_since = None
            elif alone_since is None:
                alone_since = time.time()
            elif time.time() - alone_since >= self._alone_grace:
                log_action("[records] the channel emptied; stopping.")
                await self.stop()
                return
            if not self.vc.is_playing() and not self._closing:
                await self.stop()
                return

    #: Last counts `_note_stalls` reported: (underruns, late callbacks).
    _stall_seen = (0, 0)

    def _note_stalls(self) -> None:
        """Log underruns and late voice callbacks since the last look, with the
        time, from the watcher (the voice callback must not log). The set's
        closing summary had only totals, with nothing to say when they
        happened or what else was running then."""
        vs = self.voice_source
        if vs is None:
            return
        under, late = getattr(vs, "underruns", 0), getattr(vs, "late_count", 0)
        seen_under, seen_late = self._stall_seen
        self._stall_seen = (under, late)
        if under > seen_under or late > seen_late:
            now = self.now.name if self.now else "?"
            log_warning(f"[records] stalled in the last 15 s: {under - seen_under} buffer underrun(s), "
                        f"{late - seen_late} late voice callback(s), worst {getattr(vs, 'worst_late', 0) * 1000:.0f} ms "
                        f"so far, buffer low {getattr(vs, 'low_water', '?')} frames; playing {now}")

    def skip(self) -> None:
        self.after_load(lambda: self.source.skip() if self.source else None)

    def after_load(self, fn) -> None:
        """Run `fn` now, or once the newest booth load has been committed."""
        with self._load_lock:
            pending = self.loading
        if not pending:
            fn()
            return

        def wait():
            # _prepare's external probes have their own bounded timeouts. Do
            # not run NEXT/PLAY against the old queue merely because a slow
            # decode or beat analysis exceeded an arbitrary booth wait window.
            while True:
                with self._load_lock:
                    pending_now = self.loading
                    closing = self._closing
                if not pending_now or closing:
                    break
                time.sleep(0.05)
            if not closing:
                fn()
        threading.Thread(target=wait, daemon=True, name="kaia-records-after-load").start()

    async def stop(self, disconnect: bool = True) -> None:
        """End the set. `disconnect=False` when something else is taking the
        voice connection over (radio, a live set)."""
        if self._closing:
            return
        self._closing = True
        with self._load_lock:
            self._load_generation += 1
            self.loading = None
        _sessions.pop(self.guild_id, None)
        try:
            if self.vc.is_playing():
                self.vc.stop()
        except Exception as e:
            log_debug(f"[records] stop playback: {e}")
        await asyncio.to_thread(self.stop_skill_profile_worker)
        if self.voice_source:
            self.voice_source.cleanup()
        if self.source:
            self.source.cleanup()
        if disconnect:
            try:
                await self.vc.disconnect(force=True)
            except Exception as e:
                log_debug(f"[records] disconnect: {e}")
        if self._task and not self._task.done() and self._task is not asyncio.current_task():
            self._task.cancel()
        if not _sessions:
            try:
                from utils.audio import now_playing
                await asyncio.to_thread(now_playing.close)
            except Exception as e:
                log_debug(f"[records] the desktop's media controls: {e}")
        # The booth window stays open when the set ends: it shows "no set
        # running" until the next !music records, which uses it again.
        minutes = (time.time() - self.started_at) / 60
        late_count = self.voice_source.late_count if self.voice_source else 0
        worst_late = self.voice_source.worst_late if self.voice_source else 0.0
        underruns = self.voice_source.underruns if self.voice_source else 0
        details = []
        if late_count:
            details.append(f"voice callback late {late_count} times, worst {worst_late * 1000:.0f} ms")
        if underruns:
            details.append(f"{underruns} PCM buffer underruns")
        vs = self.voice_source
        starved = DECKS_STARVED - getattr(self, "starved_at_start", DECKS_STARVED)
        if starved:
            details.append(f"decoders behind for {starved} frames ({starved * 20} ms of silence)")
        tail = (f" {getattr(vs, 'jitter_count', 0)} gaps of {JITTER_S * 1000:.0f}–{LATE_S * 1000:.0f} ms; the "
                f"buffer never fell below {getattr(vs, 'low_water', '?')} of {getattr(vs, 'buffer_frames', '?')} "
                f"frames.") if vs else ""
        log_action(f"[records] set ended after {minutes:.1f} min, {len(self.names)} records; "
                   + ("; ".join(details) if details else "no late frames or buffer underruns") + "." + tail)
        await self._remember(minutes)

    async def _remember(self, minutes: float) -> None:
        if minutes < 1 or not self.names:
            return
        try:
            from utils.core.kaia_expression import remember_async
            crowd = sorted(self.listeners_seen - {self.requested_by})
            who = ", ".join(([self.requested_by] if self.requested_by else []) + crowd[:5])
            some = ", ".join(self.names[:3]) + ("…" if len(self.names) > 3 else "")
            await remember_async(
                "music",
                f"[i played records in {self.channel_name} for {minutes:.0f} minutes — "
                f"{len(self.names)} of them, starting with {some}"
                f"{'; ' + who + ' listened' if who else ''}.]",
                channel_id=getattr(self.text_channel, "id", None),
                title="a records set",
                detail={"kind": "records", "minutes": round(minutes, 1), "records": self.names,
                        "listeners": sorted(self.listeners_seen)},
            )
        except Exception as e:
            log_debug(f"[records] set not remembered: {e}")

    def stats(self) -> dict:
        q = self.source._queued if self.source else None
        nxt = q.record.name if q else (self.source.incoming.record.name if self.source and self.source.incoming else None)
        now = self.now
        intent = self._current_listener_intent()
        if intent is None:
            # A pending request deferred behind the current pick is still
            # visible in the booth even though that in-flight worker cannot use it.
            with self._listener_intent_lock:
                intent = self._listener_intent
        listener_intent = None
        if intent is not None:
            from utils.audio import records_intent
            listener_intent = records_intent.pending_label(intent)
        elif self.last_listener_intent:
            last = self.last_listener_intent
            if last.get("status") == "selected":
                listener_intent = f"{last.get('label')} preference selected {last.get('record')}"
            elif last.get("status") == "expired":
                listener_intent = f"{last.get('label')} request expired unused"
        return {"now": now.name if now else None, "bpm": now.bpm if now else None,
                "key": now.key if now else None, "genre": now.genre if now else None,
                "next": nxt, "played": len(self.names), "channel": self.channel_name,
                "listener_intent": listener_intent,
                "uptime_min": round((time.time() - self.started_at) / 60), "listeners": len(self._humans())}


class AlreadyStarting(RuntimeError):
    """A records start is already under way in this guild."""


_starting: set[int] = set()


async def start_records(channel, crate: list[library.Record], first: library.Record, **kw) -> RecordsSession:
    """Join `channel` and start the set at `first`. Stops whatever was playing there.

    One start at a time per guild: two overlapping starts share one voice
    client, and the one that fails tears it down under the one that played."""
    guild_id = channel.guild.id
    if guild_id in _starting:
        raise AlreadyStarting()
    _starting.add(guild_id)
    try:
        return await _start_records(channel, crate, first, **kw)
    finally:
        _starting.discard(guild_id)


async def _start_records(channel, crate: list[library.Record], first: library.Record, *,
                         requested_by: str, text_channel=None, mix_beats: int = MIX_BEATS,
                         alone_grace_s: float = 120.0, set_list: Optional[list] = None,
                         premixed: bool = False) -> RecordsSession:
    guild = channel.guild
    # Before anything is stopped for it: a file that can't be read ends nobody's set.
    seconds = await asyncio.to_thread(probe_seconds, first.path)
    if not seconds:
        raise RuntimeError(f"could not read {first.name}")
    if (old := _sessions.get(guild.id)):
        await old.stop()
    try:
        from utils.audio.strudel_session import get_session
        if (synth := get_session(guild.id)):
            await synth.stop()
    except Exception as e:
        log_debug(f"[records] no live set to stop: {e}")
    try:
        from utils.radio import live
        await live.free_voice(guild)
    except Exception as e:
        log_debug(f"[records] radio not stopped: {e}")

    if not discord.opus.is_loaded():
        try:
            discord.opus._load_default()
        except Exception as exc:
            raise RuntimeError("libopus is not loaded") from exc

    vc = guild.voice_client
    if vc and vc.is_connected():
        await vc.move_to(channel)
    else:
        vc = await channel.connect(timeout=30.0, reconnect=True)

    session = RecordsSession(vc, crate, requested_by, text_channel, alone_grace_s, premixed=premixed)

    deck = None
    try:
        session.set_list = set_list
        if premixed:
            deck = Deck(first, 1.0, seconds, use_stems=False)
            deck.outs = []
        else:
            deck = Deck(first, 1.0, seconds, gain=await asyncio.to_thread(gain_db, first.path))
            from utils.audio import beatgrid
            await asyncio.to_thread(beatgrid.ensure_ticks, first.path, first.bpm)
            deck.grid = await asyncio.to_thread(beatgrid.grid_for, first.path, first.bpm)
        if set_list and first.path == set_list[0]:
            try:
                from utils.audio import dj_voice
                bpms = [r.bpm for r in crate if r.path in set_list and r.bpm]
                session.say(dj_voice.set_started(None, len(set_list), min(bpms), max(bpms)), "set")
            except Exception as e:
                log_debug(f"[records] chatter: {e}")
        session._changed(first)
        session.source = CrossfadeSource(deck, (lambda _: None) if premixed else session._choose,
                                         on_change=session._changed,
                                         mix_beats=int(mix_beats), scripted=session._scripted,
                                         stored=session._stored)
        session.source.say = session.say
        session.source.unpicked = session._unpicked
        session.source.alternatives = session._alternatives
        session.source._on_picked = session._listener_intent_selected
        try:
            from utils.infrastructure.system.yaml_config import config
            session.source.rides = not premixed and bool(config.get("music.records_kaia_hands", True))
            session.source.key_sync = bool(config.get("music.records_key_sync", True))
            session.source.tempo_glide = bool(config.get("music.records_tempo_glide", True))
        except Exception as e:
            log_debug(f"[records] records_kaia_hands not read: {e}")
        scheduler = getattr(session.source, "skill_scheduler", None)
        if scheduler is not None:
            scheduler.set_enabled(session.source.rides)
        session._queue_skill_profile(first)  # clear timeline and seed fallback before first PCM frame
        # The first record's decoder has to be ahead before the voice thread
        # starts asking: a set started while it was still spinning up (rubberband,
        # a busy machine) opened on frames of silence.
        await asyncio.to_thread(_wait_deck, deck, FIRST_DECK_FRAMES, 3.0)
        settle("a records set")
        from utils.infrastructure.system.yaml_config import config
        buffer_frames = int(config.get("music.records_audio_buffer_frames", 15))
        session.voice_source = BufferedRecordsSource(session.source, buffer_frames=buffer_frames)
        # Warm the renderer's first few frames before starting Discord's voice thread.
        # This keeps first-use imports/filter setup outside the 20 ms callback.
        primed = await asyncio.to_thread(session.voice_source.wait_ready, min(5, session.voice_source.buffer_frames), 2.0)
        if not primed:
            log_warning("[records] PCM buffer did not prime before playback; starting with underrun protection")
        vc.play(session.voice_source, after=lambda e: log_error(f"[records] playback error: {e}") if e else None,
                signal_type=OPUS_SIGNAL)
    except BaseException:
        # The deck, mixer, and PCM producer already own threads/processes at
        # this point, but the session is not registered until play succeeds.
        # Tear those down and release the voice connection before propagating
        # the original startup error to the command handler.
        if session.voice_source:
            try:
                session.voice_source.cleanup()
            except Exception as cleanup_exc:
                log_debug(f"[records] startup PCM cleanup failed: {cleanup_exc}")
        if session.source:
            try:
                session.source.cleanup()
            except Exception as cleanup_exc:
                log_debug(f"[records] startup mixer cleanup failed: {cleanup_exc}")
        elif deck is not None:
            try:
                deck.close()
            except Exception as cleanup_exc:
                log_debug(f"[records] startup deck cleanup failed: {cleanup_exc}")
        try:
            if vc.is_connected():
                await vc.disconnect(force=True)
        except Exception as cleanup_exc:
            log_debug(f"[records] startup voice disconnect failed: {cleanup_exc}")
        raise
    _sessions[guild.id] = session
    if not premixed:
        session.start_skill_profile_worker(first)
    try:
        from utils.audio import dj_dashboard
        await asyncio.to_thread(dj_dashboard.serve)
        session._booth = asyncio.create_task(asyncio.to_thread(dj_dashboard.open_window))
        session._booth.add_done_callback(
            lambda t: t.cancelled() or not t.exception() or log_warning(f"[records] DJ booth window: {t.exception()}"))
    except Exception as e:
        log_debug(f"[records] DJ booth not opened: {e}")
    try:
        from utils.audio import dj_dashboard, now_playing
        why = await asyncio.to_thread(now_playing.launch, dj_dashboard.url())
        if why:
            log_info(f"[records] the desktop's media controls won't show the set: {why}")
    except Exception as e:
        log_warning(f"[records] the desktop's media controls won't show the set: {type(e).__name__}: {e}")
    from utils.infrastructure.monitoring.async_task_registry import task_registry
    session._task = asyncio.create_task(session._watch())
    task_registry.register(f"records_watch_{guild.id}", session._task)
    return session


async def stop_all() -> None:
    for s in list(_sessions.values()):
        try:
            await s.stop()
        except Exception as e:
            log_debug(f"[records] stop_all: {e}")
