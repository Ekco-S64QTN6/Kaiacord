"""The record she is spinning, on the desktop's media controls: the helper itself, on
a session bus of its own, beside a booth that answers as the real one does."""
import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from utils.audio import now_playing as np_
from utils.infrastructure.system import app_window

HELPER = Path(np_.__file__)


def _state(rid="ab12", title="Greece 2000", slot=1, pos=61.0, paused=(), **more):
    deck = {"id": rid, "title": title, "name": f"Three Drives - {title}", "artist": "Three Drives", "tempo": 137.6, "bpm": 136,
            "key": "8A", "key_now": "9A", "genre": "Trance", "length": 480.0, "pos": pos, **more}
    return {"live": True, "on_air": slot, "decks": {str(slot): deck, str(3 - slot): {"id": "zz", "title": "next"}}, "paused": list(paused)}


def test_the_record_on_air_and_not_the_one_waiting():
    got = np_.on_air(_state(slot=2))
    assert (got["title"], got["artist"], got["line"]) == ("Greece 2000", "Three Drives", "Kaia's set · 138 BPM · 9A · Trance")
    assert got["playing"] and got["slot"] == 2 and got["length"] == 480.0
    assert np_.on_air(_state(slot=2, paused=[2]))["playing"] is False
    bare = np_.on_air(_state(title="", artist="", tempo=None, bpm=None, key="", key_now="", genre="", length=None))
    assert bare["title"] == "Three Drives - " and bare["artist"] == "" and bare["line"] == "Kaia's set" and bare["length"] == 0.0


@pytest.mark.parametrize("state", [{"live": False, "loading": {}}, {}, {"live": True, "on_air": None, "decks": {}}])
def test_no_set_is_no_record(state):
    assert np_.on_air(state) is None


def test_without_a_desktop_nothing_is_started(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("started"))
    assert "served" in np_.launch("")
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    assert "desktop" in np_.launch("http://127.0.0.1:1/")
    np_.close()


def _has_gobject():
    try:
        return subprocess.run([app_window.SYSTEM_PYTHON, "-c", "from gi.repository import Gio"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


needs_a_bus = pytest.mark.skipif(not (shutil.which("dbus-daemon") and shutil.which("gdbus") and _has_gobject()),
                                 reason="no session bus or GObject here")


@pytest.fixture
def booth():
    """A booth holding whatever `state` says; `posts` is what was pressed."""
    class Booth(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _answer(self, body=b"{}"):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._answer(json.dumps(server.state).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            server.posts.append((self.path, body))
            if self.path == "/pause":
                server.state["paused"] = [] if server.state["paused"] else [body["slot"]]
            self._answer()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Booth)
    server.state, server.posts = _state(), []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def bus(monkeypatch):
    """A session bus of its own, so nothing shows up on the desktop the tests run on."""
    daemon = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address"], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", daemon.stdout.readline().strip())
    yield
    np_.close()
    daemon.terminate()
    daemon.wait(timeout=5)


def _bus(*args):
    return subprocess.run(["gdbus", "call", "--session", "--dest", np_.NAME, "--object-path", np_.PATH, "--method", *args],
                          capture_output=True, text=True, timeout=10, env={**os.environ, "LC_ALL": "C.UTF-8"}).stdout


def _get(name):
    return _bus("org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2.Player", name)


def _until(what, said, seconds=6.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if said in (got := _get(what)):
            return got
        time.sleep(0.1)
    raise AssertionError(f"{what} never said {said!r}: {got}")


@needs_a_bus
def test_the_desktop_sees_the_record_and_its_buttons_work_the_booth(booth, bus):
    url = f"http://127.0.0.1:{booth.server_address[1]}/"
    assert np_.launch(url) == ""
    got = _until("Metadata", "Greece 2000")
    assert "Three Drives" in got and "138 BPM" in got and "480000000" in got and f"{url}cover/ab12" in got
    assert "Playing" in _get("PlaybackStatus")
    assert 61_000_000 <= int(_get("Position").split("int64 ")[1].split(">")[0]) < 75_000_000

    _bus("org.mpris.MediaPlayer2.Player.Play")                       # playing already: nothing to press
    _bus("org.mpris.MediaPlayer2.Player.PlayPause")
    _until("PlaybackStatus", "Paused")
    _bus("org.mpris.MediaPlayer2.Player.Pause")
    _bus("org.mpris.MediaPlayer2.Player.Play")
    _until("PlaybackStatus", "Playing")
    _bus("org.mpris.MediaPlayer2.Player.Next")
    booth.state = _state("cd34", "Cafe Del Mar", slot=2, pos=2.0)
    assert "cover/cd34" in _until("Metadata", "Cafe Del Mar")
    assert booth.posts == [("/pause", {"slot": 1}), ("/pause", {"slot": 1}), ("/skip", {})]

    proc = np_._proc
    assert np_.launch(url) == "" and np_._proc is proc                # one at a time
    np_.close()
    assert proc.returncode is not None and not _get("PlaybackStatus")


@needs_a_bus
def test_it_leaves_by_itself_when_the_set_is_over(booth, bus, monkeypatch):
    np_.launch(f"http://127.0.0.1:{booth.server_address[1]}/")
    _until("PlaybackStatus", "Playing")
    booth.state = {"live": False}
    assert np_._proc.wait(timeout=np_.GONE_AFTER + 6) == 0


@needs_a_bus
def test_a_helper_that_cannot_start_says_why(bus, monkeypatch):
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nowhere/at/all")
    assert "connect" in np_.launch("http://127.0.0.1:9/")
