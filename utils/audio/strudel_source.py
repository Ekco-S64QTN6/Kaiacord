"""
Discord audio source fed by the Strudel engine's ffmpeg capture.

Same contract as the synth source it replaces: read() returns exactly one 20 ms
frame every 20 ms and never blocks discord.py's sender thread. The difference
is where the bytes come from — an ffmpeg pipe rather than numpy — so the
failure modes are pipe failure modes: a short read means ffmpeg is behind, and
EOF means it died and the stream needs restarting.
"""

from __future__ import annotations

import threading
import time
from collections import deque

try:
    import discord
    _AudioSource = discord.AudioSource
except Exception:                      # pragma: no cover
    _AudioSource = object

from utils.audio.strudel_engine import FRAME_BYTES, StrudelEngine
from utils.infrastructure.logging.kaia_logger import log_debug, log_warning

SILENCE = b"\x00" * FRAME_BYTES
MAX_RESTARTS = 20

#: Capture deaths are forgotten after this long without another one.
RESTART_FORGET_S = 300.0


class StrudelAudioSource(_AudioSource):
    def __init__(self, engine: StrudelEngine, buffer_frames: int = 100):
        self.engine = engine
        self._frames: deque[bytes] = deque()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        # Serialize capture restarts against cleanup. Otherwise cleanup can
        # close the old process while _pump is opening its replacement, leaving
        # that replacement alive after the source has stopped.
        self._capture_lock = threading.Lock()
        self._target = max(1, buffer_frames)  # 100 frames = 2 s
        self.frames_sent = 0
        self.underruns = 0
        self.restarts = 0
        self._last_restart = 0.0
        self.failure: str | None = None

        self._proc = engine.open_capture()
        self._thread = threading.Thread(target=self._pump, daemon=True,
                                        name="kaia-strudel-capture")
        self._thread.start()
        # Let the ring fill before discord.py pulls the first frame. ffmpeg
        # takes a moment to open the pulse source, and without this the very
        # first reads are underruns — harmless, but they are the first thing
        # in the log after a successful join and read as a fault.
        deadline = time.monotonic() + 3.0
        while not self.failure and time.monotonic() < deadline:
            with self._lock:
                if len(self._frames) >= min(25, self._target) and any(f != SILENCE for f in self._frames):
                    break
            time.sleep(0.05)
        with self._lock:
            if not self.failure and not any(f != SILENCE for f in self._frames):
                self.failure = ("ffmpeg captured only silence" if self._frames else
                                "ffmpeg produced no audio frames during startup")

    def _pump(self) -> None:
        while not self._stop.is_set():
            proc = self._proc
            if proc is None or proc.stdout is None:
                self.failure = "ffmpeg capture has no output pipe"
                return
            try:
                # readexactly semantics: a pulse capture can return short reads
                # and a partial frame would desynchronise the whole stream.
                buf = b""
                while len(buf) < FRAME_BYTES and not self._stop.is_set():
                    chunk = proc.stdout.read(FRAME_BYTES - len(buf))
                    if not chunk:
                        raise EOFError("ffmpeg capture ended")
                    buf += chunk
            except Exception as exc:
                if self._stop.is_set():
                    return
                self.restarts += 1
                self._last_restart = time.monotonic()
                if self.restarts > MAX_RESTARTS:
                    self.failure = f"capture died {self.restarts} times"
                    log_warning(f"[music] {self.failure}")
                    return
                log_warning(f"[music] capture died ({exc}); restarting (#{self.restarts})")
                # A capture that dies as soon as it opens would otherwise be
                # restarted in a tight loop, a warning per turn, forever.
                if self._stop.wait(min(2 ** (self.restarts - 1), 10)):
                    return
                try:
                    if not self._restart_capture():
                        return
                except Exception as exc2:
                    self.failure = f"could not restart capture: {exc2}"
                    log_warning(f"[music] {self.failure}")
                    return
                continue

            if self._stop.is_set():
                return
            if self.restarts and time.monotonic() - self._last_restart > RESTART_FORGET_S:
                self.restarts = 0           # it has been steady since: count deaths in a window, not for life
            with self._lock:
                self._frames.append(buf)
                # Drop the oldest rather than grow without bound: this is a
                # live feed, so falling behind should cost latency once, not
                # accumulate a delay that keeps growing.
                while len(self._frames) > self._target * 3:
                    self._frames.popleft()

    def _restart_capture(self) -> bool:
        """Start a replacement only while the source is still live.

        Cleanup sets _stop before taking this lock. If shutdown begins during
        open_capture(), close the just-created process instead of publishing it
        to a source whose reader thread is about to exit.
        """
        with self._capture_lock:
            if self._stop.is_set():
                return False
            proc = self.engine.open_capture()
            if self._stop.is_set():
                self.engine.close_capture()
                return False
            self._proc = proc
            return True

    def is_opus(self) -> bool:
        return False

    def read(self) -> bytes:
        with self._lock:
            if self._frames:
                self.frames_sent += 1
                return self._frames.popleft()
        self.underruns += 1
        if self.underruns in (1, 50, 500, 5000):
            log_warning(f"[music] capture underrun #{self.underruns}")
        return SILENCE

    def cleanup(self) -> None:
        self._stop.set()
        try:
            with self._capture_lock:
                self.engine.close_capture()
        except Exception as exc:
            log_debug(f"[music] capture cleanup failed: {exc}")
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)
        log_debug(f"[music] source cleaned up: {self.frames_sent} frames, "
                  f"{self.underruns} underruns, {self.restarts} restarts")

    def stats(self) -> dict:
        with self._lock:
            buffered = len(self._frames)
        return {
            "played_s": round(self.frames_sent * 0.02, 1),
            "buffered_s": round(buffered * 0.02, 2),
            "underruns": self.underruns,
            "capture_restarts": self.restarts,
        }
