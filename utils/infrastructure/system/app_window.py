"""A dashboard as a desktop window, not a browser tab.

The DJ booth and KAIA//RX are pages served on 127.0.0.1. Opened in Chrome's app
mode they still behaved like a website: a "press Esc to show your cursor"
notice on every knob turn, page zoom on a touchpad pinch that cut the mixer in
half, a right-click menu, a browser in the taskbar. This opens them in a GTK
window holding a WebKitGTK view — its own title, window class and icon, none
of the browser around it.

Run by the *system* Python (`/usr/bin/python3`), which has GObject
introspection and WebKitGTK; the bot's venv has neither, and this file imports
nothing from the project so either interpreter can load it. `launch()` is what
the bot calls; it returns None when GTK/WebKit is not available, and the
caller falls back to a browser.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from typing import Optional

SYSTEM_PYTHON = "/usr/bin/python3"
_available: Optional[bool] = None

#: Draws WebKit's pages in software when set. The page is then repainted whole on
#: its main thread for every frame: the DJ booth ran at 7 frames a second, with
#: every click and drag waiting behind one.
SOFTWARE_ENV = "WEBKIT_DISABLE_DMABUF_RENDERER"
#: A window that fails this soon after opening failed to draw, rather than
#: being closed or crashing in use.
EARLY_FAILURE_S = 15.0


def available() -> bool:
    """Whether the system Python can open a WebKitGTK window."""
    global _available
    if _available is None:
        py = SYSTEM_PYTHON if os.path.exists(SYSTEM_PYTHON) else shutil.which("python3")
        try:
            # And GStreamer able to play sound: WebKitGTK's audio — media
            # elements and Web Audio alike — goes out through an audio sink from
            # gst-plugins-good. Without one the window opens and plays nothing
            # (the receiver's monitor, the booth's headphones), so a browser,
            # which plays, is better.
            out = subprocess.run([py, "-c", "import gi; gi.require_version('Gtk', '3.0'); "
                                  "gi.require_version('WebKit2', '4.1'); gi.require_version('Gst', '1.0'); "
                                  "from gi.repository import Gtk, WebKit2, Gst; Gst.init(None); "
                                  "import sys; sys.exit(0 if Gst.ElementFactory.find('autoaudiosink') else 3)"],
                                 capture_output=True, timeout=20)
            _available = out.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _available = False
    return _available


def launch(url: str, title: str, wm_class: str, size: str = "1600x1000", icon: str = "",
           preexec_fn=None) -> Optional[subprocess.Popen]:
    """Open `url` in its own window; None if this machine can't."""
    if not available():
        return None
    py = SYSTEM_PYTHON if os.path.exists(SYSTEM_PYTHON) else shutil.which("python3")
    try:
        return subprocess.Popen([py, os.path.abspath(__file__), "--url", url, "--title", title,
                                 "--class", wm_class, "--size", size, "--icon", icon],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                preexec_fn=preexec_fn, env={**os.environ})
    except OSError:
        return None


def _supervise(argv: list[str], run=None) -> int:
    """Open the window drawn by the GPU, and again in software if that fails at once.

    With some NVIDIA drivers the GPU path dies under Wayland ("Error 71 (Protocol
    error) dispatching to Wayland display") and takes the process with it, so it
    runs in a child: what cannot be caught can still be replaced. Anyone who has
    chosen software drawing already (`SOFTWARE_ENV` set) keeps it."""
    child: Optional[subprocess.Popen] = None
    stopping = False

    def stop(*_args):
        nonlocal stopping
        stopping = True
        if child is not None and child.poll() is None:
            child.terminate()

    if run is None:
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)

        def run(env: dict) -> int:
            nonlocal child
            child = subprocess.Popen([sys.executable, os.path.abspath(__file__), *argv, "--window"], env=env)
            if stopping:
                child.terminate()
            return child.wait()

    env = {**os.environ}
    started = time.monotonic()
    code = run(env)
    if code and not stopping and SOFTWARE_ENV not in env and time.monotonic() - started < EARLY_FAILURE_S:
        code = run({**env, SOFTWARE_ENV: "1"})
    return 0 if stopping else code


def _die_with_parent() -> None:
    """Close the window if the process that opened it is killed (Linux)."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM, 0, 0, 0)
    except (OSError, AttributeError):
        pass


def _window(a) -> int:
    _die_with_parent()
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import GLib, Gtk, WebKit2

    GLib.set_prgname(a.wm_class)                 # the window class the desktop groups it by
    GLib.set_application_name(a.title)
    w, h = (int(x) for x in a.size.lower().split("x"))
    win = Gtk.Window(title=a.title)
    win.set_default_size(w, h)
    if a.icon:
        win.set_icon_name(a.icon)

    view = WebKit2.WebView()
    s = view.get_settings()
    s.set_enable_webaudio(True)
    s.set_media_playback_requires_user_gesture(False)     # the headphones and the monitor play when asked
    s.set_enable_developer_extras(False)
    s.set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.ALWAYS)
    s.set_enable_smooth_scrolling(True)
    view.connect("context-menu", lambda *args: True)      # no browser menu on right-click

    started, code = time.monotonic(), 0

    def web_process_gone(_view, _reason):
        nonlocal code
        if time.monotonic() - started < EARLY_FAILURE_S:
            code = 3                                      # it cannot draw here: try without the GPU
            Gtk.main_quit()
        else:
            view.load_uri(a.url)

    view.connect("web-process-terminated", web_process_gone)
    view.load_uri(a.url)

    win.add(view)
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()
    return code


def _main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Open a local dashboard in its own window.")
    ap.add_argument("--url", required=True)
    ap.add_argument("--title", default="Kaia")
    ap.add_argument("--class", dest="wm_class", default="Kaia")
    ap.add_argument("--size", default="1600x1000")
    ap.add_argument("--icon", default="")
    ap.add_argument("--window", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    return _window(a) if a.window else _supervise([x for x in sys.argv[1:] if x != "--window"])


if __name__ == "__main__":
    sys.exit(_main())
