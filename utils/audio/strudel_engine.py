"""
Strudel-backed music engine.

Kaia's own numpy synthesiser could hold a 20 ms deadline comfortably but could
not sound good: it was a sawtooth through a ladder filter, and no amount of
tuning made that musical. Strudel is a mature live-coding environment whose
sound design is the work of a lot of people over several years, so this drives
Strudel instead of competing with it.

    local HTTP server (assets/strudel/)
        -> Chromium via Playwright, audio routed to a PipeWire null sink
            -> ffmpeg captures the sink monitor as s16le
                -> StrudelAudioSource hands 20 ms frames to discord.py

Strudel is AGPL-3.0 (https://codeberg.org/uzu/strudel). It is fetched as its own
unmodified bundle by tools/maintenance/fetch_music_assets.py and only driven
from here — no Strudel source is copied into this project, so its copyleft does
not reach Kaiacord.

Two behaviours here look like bugs and are not:

* The browser runs *headed*. Headless Chromium opens an audio stream and emits
  pure silence — routing looks perfect, the sink-input is present, uncorked and
  at full volume, and the capture is 0.0 RMS. Only headed mode makes sound. The
  window is parked off-screen unless music.show_window is set.
* Patterns are applied by clicking a real button. `evaluate()` called through
  Playwright is not a user gesture: it returns true, logs "[cyclist] start",
  reports a running AudioContext, and produces nothing.
"""

from __future__ import annotations

import functools
import http.server
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
import os
import socketserver
import subprocess
import threading
import time
from pathlib import Path

from utils.infrastructure.logging.kaia_logger import log_debug, log_error, log_info, log_warning

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ASSET_DIR = PROJECT_ROOT / "assets" / "strudel"
SINK_NAME = "kaia_music"
FRAME_BYTES = 960 * 2 * 2          # 20 ms, 48 kHz, stereo, s16le

# Several guilds share this null sink. One loopback is enough; a lease count
# prevents duplicate local playback and prevents one guild stopping another.
_MONITOR_LOCK = threading.Lock()
_MONITOR_USERS = 0

def _browser_environment(base_env=None) -> dict[str, str]:
    """Return Chromium's environment without changing the bot's process env."""
    env = dict(os.environ if base_env is None else base_env)
    env["PULSE_SINK"] = SINK_NAME
    return env


def assets_present() -> bool:
    return (ASSET_DIR / "strudel-repl.js").is_file() and (ASSET_DIR / "player.html").is_file()


# ── PipeWire / PulseAudio sink ───────────────────────────────────────

def _pactl(*args: str) -> str:
    return subprocess.run(["pactl", *args], capture_output=True, text=True,
                          timeout=10).stdout


def ensure_sink() -> bool:
    """Create the null sink Chromium plays into, if it is not already there.

    A dedicated sink keeps the capture clean: reading the default monitor would
    pull in everything else on the machine, so a YouTube tab would go out over
    Discord alongside the music.
    """
    try:
        def exists():
            return any(row[1:2] == [SINK_NAME] for row in
                       (line.split() for line in _pactl("list", "short", "sinks").splitlines()))
        if exists():
            return True
        _pactl("load-module", "module-null-sink", f"sink_name={SINK_NAME}",
               "sink_properties=device.description=KaiaMusic")
        ok = exists()
        log_info(f"[music] created null sink '{SINK_NAME}'" if ok
                 else f"[music] could not create sink '{SINK_NAME}'")
        return ok
    except Exception as exc:
        log_error(f"[music] sink setup failed: {exc}")
        return False


def _monitor_module_ids() -> list[str]:
    rows = _pactl("list", "short", "modules").splitlines()
    return [
        line.split(None, 1)[0]
        for line in rows
        if "module-loopback" in line and f"source={SINK_NAME}.monitor" in line
    ]


def monitor_to_speakers(enable: bool = True) -> bool:
    """Acquire/release a shared loopback from Kaia's sink to local speakers.

    The null sink is shared by every guild. The first live session removes
    stale Kaia loopbacks left by an interrupted process and creates one; more
    sessions share it. Only the last matching release unloads it.
    """
    global _MONITOR_USERS
    with _MONITOR_LOCK:
        try:
            if enable:
                if _MONITOR_USERS:
                    _MONITOR_USERS += 1
                    return True

                # The sink is dedicated to Kaia. Matching modules found at the
                # first acquisition are residue from a prior bot process.
                for module_id in _monitor_module_ids():
                    _pactl("unload-module", module_id)

                loaded = _pactl("load-module", "module-loopback",
                                f"source={SINK_NAME}.monitor", "latency_msec=60").strip()
                if not _monitor_module_ids():
                    raise RuntimeError(f"pactl did not create a loopback (reply: {loaded!r})")
                _MONITOR_USERS = 1
                return True

            if _MONITOR_USERS == 0:
                return False
            _MONITOR_USERS -= 1
            if _MONITOR_USERS:
                return True

            for module_id in _monitor_module_ids():
                _pactl("unload-module", module_id)
            return True
        except Exception as exc:
            log_debug(f"[music] loopback toggle failed: {exc}")
            return False


# ── the engine ───────────────────────────────────────────────────────

class StrudelEngine:
    """Owns the local server, the browser and the ffmpeg capture."""

    def __init__(self, show_window: bool = False):
        self.show_window = show_window
        self._srv = None
        self._srv_thread = None
        self._pw = None
        self._context = None
        self._page = None
        self._ffmpeg: subprocess.Popen | None = None
        self.port = 0
        self.current_code: str | None = None
        # Set when the page goes away under us. With show_window on the operator
        # can simply close the window, so this is an ordinary end to the set —
        # not a pattern failure to log and retry against a dead page.
        self.page_closed = False
        # Playwright's sync API is pinned to the thread that created it, and
        # raises "Cannot switch to a different thread" anywhere else. The
        # session starts the engine on an executor thread and then drives it
        # from the event loop thread, so every Playwright call is marshalled
        # onto this single worker instead.
        self._pool = ThreadPoolExecutor(max_workers=1,
                                        thread_name_prefix="kaia-strudel-pw")

    #: How long a call may keep the owning thread. Chromium launch and the
    #: warm-up are slow and get the long limit; the probes the session makes
    #: every few seconds get the short one. A renderer that hangs used to block
    #: the caller (and, from the event loop, every other coroutine) for good.
    CALL_TIMEOUT_S = 180.0
    PROBE_TIMEOUT_S = 10.0

    def _call(self, fn, *args, timeout: float | None = None):
        """Run `fn` on the one thread that owns the Playwright objects."""
        future = self._pool.submit(fn, *args)
        try:
            return future.result(timeout=self.CALL_TIMEOUT_S if timeout is None else timeout)
        except FutureTimeout:
            future.cancel()
            raise RuntimeError("the Strudel renderer stopped responding") from None

    # ── lifecycle ────────────────────────────────────────────────────

    def _serve(self) -> None:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                    directory=str(ASSET_DIR))
        # Quiet: SimpleHTTPRequestHandler logs every asset fetch to stderr.
        handler_cls = type("QuietHandler", (handler.func,),
                           {"log_message": lambda *a, **k: None})
        # Let the OS choose and bind the port in one operation. Reserving a
        # temporary socket, closing it and binding a second server left a race
        # in which another local process could steal the selected port.
        self._srv = socketserver.TCPServer(
            ("127.0.0.1", 0),
            functools.partial(handler_cls, directory=str(ASSET_DIR)))
        self.port = int(self._srv.server_address[1])
        self._srv_thread = threading.Thread(target=self._srv.serve_forever,
                                            daemon=True, name="kaia-strudel-http")
        try:
            self._srv_thread.start()
        except BaseException:
            self._srv.server_close()
            self._srv = None
            self._srv_thread = None
            self.port = 0
            raise

    def start(self) -> None:
        self._call(self._start_impl)

    def _start_impl(self) -> None:
        if not assets_present():
            raise RuntimeError(
                "Strudel assets missing — run tools/maintenance/fetch_music_assets.py")
        if not ensure_sink():
            raise RuntimeError(f"could not create the '{SINK_NAME}' audio sink")

        self._serve()
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        url = f"http://127.0.0.1:{self.port}/player.html"
        args = [f"--app={url}", "--class=KaiaStrudel", "--window-size=1160,800",
                "--autoplay-policy=no-user-gesture-required"]
        if not self.show_window:
            args.append("--window-position=-32000,-32000")
        # Use the Booth's app mode. Strudel needs Playwright to drive its real
        # audio-producing editor. Attach to the app's startup page: new_page()
        # would open a second, ordinary tabbed window. The empty profile path
        # gives each set its own temporary profile, removed on context.close().
        self._context = self._pw.chromium.launch_persistent_context(
            user_data_dir="", headless=False, no_viewport=True,
            args=args, ignore_default_args=["about:blank", "--enable-automation"],
            chromium_sandbox=True, env=_browser_environment())
        self._page = self._context.pages[0]
        # Strudel reports a pattern it cannot evaluate only to the console
        # ("[eval] error: ..."); the REPL catches the exception, so nothing
        # reaches __kaia.error and the previous pattern simply keeps playing.
        # A program with a double-quoted sample URL failed that way and read as
        # a success. The console is the only place the failure is said.
        self._eval_errors: list[str] = []
        self._page.on("console", self._on_console)
        self._page.wait_for_url(url, wait_until="load", timeout=45000)
        self._page.wait_for_function("() => window.__kaia && window.__kaia.ready",
                                     timeout=30000)
        log_info(f"[music] Strudel engine up on port {self.port} "
                 f"(window {'visible' if self.show_window else 'off-screen'})")

    def warm_up(self, code: str, timeout: float = 25.0) -> None:
        """Play a silent program until its samples are loaded, then stop.

        Loading samples on first use cost real bars: a set that opened on a
        break genre never started at all, because the download ran past the
        gesture that unlocks audio.
        """
        # Start the clock with something that needs nothing loaded: a first
        # program that waits on a download never gets its clock started.
        if not self.play("setcpm(60/4)\n$: s(\"~\")"):
            raise RuntimeError("Strudel could not start the audio clock")
        time.sleep(1.0)
        if not self.play(code):
            raise RuntimeError("Strudel rejected the sample warm-up")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            c = self.cycle()
            if c is not None and c >= 2.0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Strudel's audio clock did not advance during warm-up")
        self.stop()
        self._settle_downloads(deadline=time.monotonic() + 60.0)

    def _settle_downloads(self, deadline: float) -> None:
        """Wait until the warm-up's sample fetches have finished.

        They all come from one host, so while they are in flight the browser's
        per-host connection limit queues every other fetch behind them — and the
        first program of a set, whose kick loads from that host too, played its
        opening bars silent. Done when no resource has finished for 3 s.
        """
        count, quiet_since = -1, time.monotonic()
        try:    # the default buffer stops counting at 250 entries
            self._call(lambda: self._page.evaluate(
                "() => performance.setResourceTimingBufferSize(100000)"))
        except Exception:
            return
        while time.monotonic() < deadline:
            try:
                n = int(self._call(lambda: self._page.evaluate(
                    "() => performance.getEntriesByType('resource').length")))
            except Exception:
                return
            if n != count:
                count, quiet_since = n, time.monotonic()
            elif time.monotonic() - quiet_since >= 3.0:
                return
            time.sleep(0.5)

    def play(self, program) -> bool:
        """Accept raw Strudel or a performance with its matching dashboard."""
        if isinstance(program, str):
            return self._call(self._play_impl, program)
        return self._call(self._play_impl, program.code(), program.dashboard())

    def _on_console(self, msg) -> None:
        text = getattr(msg, "text", "") or ""
        if "[eval] error" in text:
            import re as _re
            m = _re.search(r"\[eval\] error: (.*?)(?:\s+background-color|$)", text)
            self._eval_errors.append(m.group(1) if m else text[:200])

    def _play_impl(self, code: str, track: dict | None = None) -> bool:
        if self._page is None or self.page_closed:
            return False
        try:
            self._eval_errors.clear()
            self._page.evaluate(
                "([code, track]) => { window.__kaia.pending = code; window.__kaia.nextTrack = track;"
                " window.__kaia.staged = true; }", [code, track])
            self._page.click("#apply", timeout=15000)
            # Sample loads can outlive a fixed delay. Wait for this specific
            # click to be consumed and its async evaluation to settle.
            self._page.wait_for_function(
                "() => !window.__kaia.staged && !window.__kaia.applying", timeout=30000)
            err = self._page.evaluate("() => window.__kaia.error") or (
                self._eval_errors[-1] if self._eval_errors else None)
            if err:
                log_warning(f"[music] Strudel rejected the pattern: {err}")
                return False
            if not self._page.evaluate("c => window.__kaia.current === c", code):
                log_warning("[music] the editor did not activate the submitted program")
                return False
            self.current_code = code
            return True
        except Exception as exc:
            if self._note_if_gone(exc):
                return False
            log_error(f"[music] failed to apply pattern: {exc}")
            return False

    # ── has the page gone away? ──────────────────────────────────────

    @staticmethod
    def _is_gone(exc: Exception) -> bool:
        """True for the family of Playwright errors that mean 'no page left'."""
        m = str(exc).lower()
        return ("has been closed" in m or "target closed" in m
                or "browser has been closed" in m or "target crashed" in m)

    def _note_if_gone(self, exc: Exception) -> bool:
        """Record a vanished page once, quietly. Returns True if it is gone."""
        if not self._is_gone(exc):
            return False
        if not self.page_closed:
            self.page_closed = True
            log_warning("[music] the Strudel player window was closed; "
                        "ending the session.")
        return True

    def alive(self) -> bool:
        """False once the page is gone, so a session can stop cleanly."""
        if self._page is None or self.page_closed:
            return False
        try:
            if self._call(lambda: self._page.is_closed(), timeout=self.PROBE_TIMEOUT_S):
                self.page_closed = True
                log_warning("[music] the Strudel player window was closed; "
                            "ending the session.")
                return False
            return True
        except Exception as exc:
            self._note_if_gone(exc)
            return False

    def last_error(self) -> str | None:
        """Whatever Strudel last reported, via the owning thread.

        Reaching for `engine._page` from outside raises greenlet's "Cannot
        switch to a different thread"; every caller needs this instead.
        """
        if self._page is None:
            return None
        try:
            return self._call(lambda: self._page.evaluate("() => window.__kaia.error"),
                              timeout=self.PROBE_TIMEOUT_S) or (
                self._eval_errors[-1] if getattr(self, "_eval_errors", None) else None)
        except Exception:
            return None

    def set_label(self, genre: str, section: str) -> None:
        """Show what is playing in the editor's header."""
        if self._page is None:
            return
        try:
            self._call(lambda: self._page.evaluate(
                "a => window.__kaiaSetLabel && window.__kaiaSetLabel(a[0], a[1])",
                [genre, section]), timeout=self.PROBE_TIMEOUT_S)
        except Exception as exc:
            log_debug(f"[music] label update failed: {exc}")

    def cycle(self) -> float | None:
        """Strudel's own position, in cycles (one cycle is one bar here).

        The arrangement is anchored to this clock, so Python knows which bar is
        playing without keeping a timer of its own that could drift from it.
        """
        if self._page is None:
            return None
        try:
            return float(self._call(lambda: self._page.evaluate(
                "() => { const r = document.getElementById('ed').editor.repl;"
                " return r && r.scheduler ? r.scheduler.now() : null; }"),
                timeout=self.PROBE_TIMEOUT_S))
        except Exception as exc:
            log_debug(f"[music] cycle read failed: {exc}")
            return None

    def human_edited(self) -> bool:
        """True if somebody has typed in the editor since Kaia last applied.

        Kaia holds her next edit while this is set, so a human who is part-way
        through changing something does not have it yanked out from under them.
        """
        if self._page is None:
            return False
        try:
            return bool(self._call(
                lambda: self._page.evaluate("() => !!(window.__kaia.dirty || window.__kaia.manual)"),
                timeout=self.PROBE_TIMEOUT_S))
        except Exception:
            return False

    def stop(self) -> None:
        self._call(self._stop_impl)

    def _stop_impl(self) -> None:
        if self._page is None or self.page_closed:
            return
        try:
            self._page.evaluate(
                "() => { window.__kaia.pending = null; window.__kaia.staged = true; }")
            self._page.click("#apply", timeout=10000)
            self.current_code = None
        except Exception as exc:
            if not self._is_gone(exc):
                log_debug(f"[music] stop: {exc}")

    # ── capture ──────────────────────────────────────────────────────

    def open_capture(self) -> subprocess.Popen:
        """ffmpeg reading the sink monitor, writing raw s16le to stdout."""
        self.close_capture()
        # Loudness control lives here rather than in the patterns. Measured
        # across the genre set, raw output ran 0.05 to 0.29 RMS with three
        # genres peaking at full scale — so switching genre was a level jump
        # and the loudest ones clipped. A compressor plus a true-peak limiter
        # normalises all of them without needing a hand-tuned gain per pattern
        # that would drift the moment a pattern is edited.
        self._ffmpeg = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error",
             "-f", "pulse", "-i", f"{SINK_NAME}.monitor",
             "-af", "volume=1.5,acompressor=threshold=0.18:ratio=2:attack=18:release=250,"
                    "alimiter=limit=0.89:attack=5:release=65:level=false",
             "-f", "s16le", "-ar", "48000", "-ac", "2", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=FRAME_BYTES * 8)
        return self._ffmpeg

    def close_capture(self) -> None:
        # Detach the owned handle first so concurrent/repeated cleanup cannot
        # race against this process or try to reap it a second time. The stop
        # sequence (terminate, bounded wait, kill, reap, close the pipe that
        # StrudelAudioSource._pump reads) is shared: utils/audio/process_lifecycle.
        proc, self._ffmpeg = self._ffmpeg, None
        if proc is None:
            return
        from utils.audio.process_lifecycle import stop
        stop(proc, "capture")

    def close(self) -> None:
        try:
            self._call(self._close_impl)
        finally:
            self._pool.shutdown(wait=False)

    def _close_server(self) -> None:
        """Stop the HTTP worker and close its listening socket exactly once."""
        server, self._srv = self._srv, None
        thread, self._srv_thread = self._srv_thread, None
        if server is not None:
            try:
                # shutdown() waits for serve_forever() to leave its loop.
                server.shutdown()
            except Exception as exc:
                log_debug(f"[music] stopping HTTP server: {exc}")
            finally:
                try:
                    server.server_close()
                except Exception as exc:
                    log_debug(f"[music] closing HTTP server socket: {exc}")
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
            if thread.is_alive():
                log_warning("[music] HTTP server thread did not stop within 2s")
        self.port = 0

    def _close_impl(self) -> None:
        self.close_capture()
        for shut, what in ((lambda: self._context and self._context.close(), "browser"),
                           (lambda: self._pw and self._pw.stop(), "playwright")):
            try:
                shut()
            except Exception as exc:
                log_debug(f"[music] closing {what}: {exc}")
        self._close_server()
        self._context = self._pw = self._page = None
