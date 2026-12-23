"""The record she is spinning, on the desktop's media controls.

The mix goes to Discord and never through a media player, so nothing on the
desktop knew a record was on. This announces it the way a player does (MPRIS, on
the session bus): title, artist, cover, how far in, and next / pause, which do
what the booth's own buttons do.

    the bot      `launch()` when a set starts, `close()` when it ends
    the helper   this file, run by the *system* Python, which has GObject
                 introspection. It reads the booth's `/state` once a second and
                 imports nothing from the project

The helper leaves by itself when the set is over or the booth stops answering.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from typing import Optional

NAME = "org.mpris.MediaPlayer2.KaiaBooth"
PATH = "/org/mpris/MediaPlayer2"
#: Reads in a row without a set, or without an answer, before it leaves.
GONE_AFTER = 8
#: A record that stands further than this from where it should be was moved.
MOVED_S = 2.0

_proc: Optional[subprocess.Popen] = None
_lock = threading.Lock()


# ── the bot's side ───────────────────────────────────────────────────

def launch(url: str) -> str:
    """Start the helper unless it runs. Returns why there is none, or "".
    Blocks for the second it takes to see that it stays up."""
    global _proc
    from utils.infrastructure.system import app_window
    from utils.radio.kiwi import _die_with_parent
    if not url:
        return "the booth isn't being served"
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return "there is no desktop session"
    with _lock:
        if _proc is not None and _proc.poll() is None:
            return ""
        try:
            _proc = subprocess.Popen([app_window.SYSTEM_PYTHON, os.path.abspath(__file__), url], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True,
                                     preexec_fn=_die_with_parent)
            _, said = _proc.communicate(timeout=1.0)
        except subprocess.TimeoutExpired:
            return ""                                     # up, and staying
        except OSError as e:
            return f"{e.strerror}"
        return (said.strip().splitlines() or [f"it ended with {_proc.returncode}"])[-1][:200]


def close() -> None:
    """End the helper, so the desktop lets go of the record at once."""
    global _proc
    with _lock:
        proc, _proc = _proc, None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


# ── what the booth says, as a player would put it ────────────────────

def on_air(state: dict) -> Optional[dict]:
    """The record being heard, from the booth's state; None when no set is on."""
    slot = state.get("on_air")
    deck = (state.get("decks") or {}).get(str(slot)) if state.get("live") else None
    if not deck:
        return None
    tempo, key, genre = deck.get("tempo") or deck.get("bpm"), deck.get("key_now") or deck.get("key"), deck.get("genre")
    return {"id": str(deck.get("id") or ""), "slot": slot, "title": deck.get("title") or deck.get("name") or "a record",
            "artist": deck.get("artist") or "",
            "line": " · ".join(["Kaia's set"] + ([f"{tempo:.0f} BPM"] if tempo else []) + [str(x) for x in (key, genre) if x]),
            "length": max(0.0, float(deck.get("length") or 0)), "pos": max(0.0, float(deck.get("pos") or 0)),
            "playing": slot not in (state.get("paused") or [])}


# ── the helper ───────────────────────────────────────────────────────

XML = """<node>
 <interface name="org.mpris.MediaPlayer2">
  <method name="Raise"/><method name="Quit"/>
  <property name="CanQuit" type="b" access="read"/><property name="CanRaise" type="b" access="read"/>
  <property name="HasTrackList" type="b" access="read"/><property name="Identity" type="s" access="read"/>
  <property name="SupportedUriSchemes" type="as" access="read"/><property name="SupportedMimeTypes" type="as" access="read"/>
 </interface>
 <interface name="org.mpris.MediaPlayer2.Player">
  <method name="Next"/><method name="Previous"/><method name="Pause"/><method name="PlayPause"/><method name="Stop"/><method name="Play"/>
  <method name="Seek"><arg type="x" direction="in"/></method>
  <method name="SetPosition"><arg type="o" direction="in"/><arg type="x" direction="in"/></method>
  <method name="OpenUri"><arg type="s" direction="in"/></method>
  <signal name="Seeked"><arg type="x"/></signal>
  <property name="PlaybackStatus" type="s" access="read"/><property name="Rate" type="d" access="read"/>
  <property name="MinimumRate" type="d" access="read"/><property name="MaximumRate" type="d" access="read"/>
  <property name="Volume" type="d" access="read"/><property name="Position" type="x" access="read"/>
  <property name="Metadata" type="a{sv}" access="read"/>
  <property name="CanGoNext" type="b" access="read"/><property name="CanGoPrevious" type="b" access="read"/>
  <property name="CanPlay" type="b" access="read"/><property name="CanPause" type="b" access="read"/>
  <property name="CanSeek" type="b" access="read"/><property name="CanControl" type="b" access="read"/>
 </interface>
</node>"""


def _helper(url: str) -> int:
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception as e:                                  # no GObject for this Python, or no bus to talk to
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 3
    V = GLib.Variant
    loop = GLib.MainLoop()
    now: dict = {}                                          # the record as last read, and when
    missed = 0

    def ask(path: str, body: Optional[dict] = None) -> bytes:
        data = None if body is None else json.dumps(body).encode()
        with urllib.request.urlopen(urllib.request.Request(url + path, data=data), timeout=3) as r:
            return r.read()

    def position() -> int:
        gone = time.monotonic() - now["read"] if now.get("playing") else 0.0
        at = now.get("pos", 0.0) + gone
        return int(min(at, now["length"]) if now.get("length") else at) * 1_000_000 if now else 0

    def value(name: str):
        fixed = {"CanQuit": V("b", False), "CanRaise": V("b", False), "HasTrackList": V("b", False),
                 "Identity": V("s", "Kaia"), "SupportedUriSchemes": V("as", []), "SupportedMimeTypes": V("as", []),
                 "Rate": V("d", 1.0), "MinimumRate": V("d", 1.0), "MaximumRate": V("d", 1.0), "Volume": V("d", 1.0),
                 "CanGoPrevious": V("b", False), "CanSeek": V("b", False), "CanControl": V("b", True)}
        if name in fixed:
            return fixed[name]
        if name in ("CanGoNext", "CanPlay", "CanPause"):
            return V("b", bool(now))
        if name == "PlaybackStatus":
            return V("s", "Stopped" if not now else "Playing" if now["playing"] else "Paused")
        if name == "Position":
            return V("x", position())
        if name == "Metadata":
            if not now:
                return V("a{sv}", {})
            track = re.sub(r"[^A-Za-z0-9_]", "_", now["id"]) or "record"
            return V("a{sv}", {"mpris:trackid": V("o", f"/org/kaia/record/{track}"), "xesam:title": V("s", now["title"]),
                               "xesam:artist": V("as", [now["artist"]] if now["artist"] else []),
                               "xesam:album": V("s", now["line"]), "mpris:length": V("x", int(now["length"] * 1_000_000)),
                               "mpris:artUrl": V("s", f"{url}cover/{now['id']}")})
        return None

    def told(names) -> None:
        bus.emit_signal(None, PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                        V("(sa{sv}as)", ("org.mpris.MediaPlayer2.Player", {n: value(n) for n in names}, [])))

    def read(*_again) -> bool:
        nonlocal now, missed
        try:
            new = on_air(json.loads(ask("state")))
        except (OSError, ValueError):
            new = None
        if new is None:
            missed += 1
            if missed >= GONE_AFTER:
                loop.quit()
            return True
        missed, was, expected = 0, now, position() / 1_000_000
        now = {**new, "read": time.monotonic()}
        changed = [] if was else ["CanGoNext", "CanPlay", "CanPause"]
        # The tempo in the line moves with every pitch ride: told with the next record, not each second.
        if was and was["id"] == now["id"]:
            now["line"] = was["line"]
        else:
            changed.append("Metadata")
        if not was or was["playing"] != now["playing"]:
            changed.append("PlaybackStatus")
        if changed:
            told(changed)
        elif abs(now["pos"] - expected) > MOVED_S:
            bus.emit_signal(None, PATH, "org.mpris.MediaPlayer2.Player", "Seeked", V("(x)", (position(),)))
        return True

    def called(_bus, _sender, _path, _iface, method, _args, call) -> None:
        call.return_value(None)
        try:
            if method == "Next":
                ask("skip", {})
            elif method in ("PlayPause", "Play", "Pause"):
                read()                                      # the button is a toggle: from where it stands now
                if now and (method == "PlayPause" or (method == "Pause") == now["playing"]):
                    ask("pause", {"slot": now["slot"]})
            else:
                return
        except OSError:
            pass                                            # the set ended under the button
        GLib.timeout_add(150, lambda: read() and False)

    def lost(*_args) -> None:
        print("the session bus wouldn't give it the name", file=sys.stderr)
        loop.quit()

    for iface in Gio.DBusNodeInfo.new_for_xml(XML).interfaces:
        bus.register_object(PATH, iface, called, lambda _b, _s, _p, _i, name: value(name), None)
    read()
    Gio.bus_own_name_on_connection(bus, NAME, Gio.BusNameOwnerFlags.NONE, None, lost)
    GLib.timeout_add(1000, read)
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(_helper(sys.argv[1]))
