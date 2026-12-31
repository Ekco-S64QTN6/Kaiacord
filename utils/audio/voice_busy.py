"""Whether Kaia is playing something in a voice channel right now.

discord.py's voice thread has to hand over a frame every 20 ms, and anything
in the bot's process that holds the GIL for tens of milliseconds makes it late
— which listeners hear as the music lagging out. The dream cycle is the worst
of it: each reflection it writes is indexed and the index persisted, and a
records set running into it had the voice thread back 60–170 ms late again and
again. Background work that can wait asks this first and waits.

The other way round, music waits for what cannot (`loading`): a set started into
the boot's index load opened on 674 dropped buffers. Whatever holds the
interpreter says so here, and a set is not started until it is done.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

_loading: dict[str, dict] = {}
_loading_lock = threading.Lock()
#: A loader that died without saying so holds the music back no longer than this.
LOADING_STALE_S = 180.0


def loading_step(key: str, label: str, done: int = 0, total: int = 0) -> None:
    """Something heavy is running: `label` to show, `done` of `total` parts of
    it (0 of 0: no telling)."""
    with _loading_lock:
        _loading[key] = {"label": label, "done": int(done), "total": int(total), "at": time.monotonic()}


def loading_done(key: str) -> None:
    with _loading_lock:
        _loading.pop(key, None)


def loading() -> dict:
    """What is loading now ({"label", "done", "total"}), or {} when nothing is."""
    now = time.monotonic()
    with _loading_lock:
        for key in [k for k, v in _loading.items() if now - v["at"] > LOADING_STALE_S]:
            _loading.pop(key)
        for v in _loading.values():
            return {"label": v["label"], "done": v["done"], "total": v["total"]}
    return {}


def _channel_of(session) -> str:
    return getattr(getattr(getattr(session, "vc", None), "channel", None), "name", "voice")


def _records_set() -> str:
    from utils.audio import records
    for s in list(records._sessions.values()):
        if not getattr(s, "_closing", False):
            return f"records in {s.channel_name}"
    return "a records set about to start" if records._starting else ""


def _live_set() -> str:
    from utils.audio import strudel_session
    return next((f"a live set in {_channel_of(s)}" for s in strudel_session.active_sessions()), "")


def _radio() -> str:
    from utils.radio import live
    return next((f"the radio in {_channel_of(s)}" for s in live.active()), "")


#: The answer when a player could not be asked: work that can wait does, as for music.
UNREADABLE = "something that could not be asked"
_said_unreadable: set = set()


def playing() -> str:
    """What is playing ("records in General"), or "" if nothing is."""
    for ask in (_records_set, _live_set, _radio):
        try:
            busy = ask()
        except ImportError:
            continue                    # a player this project does not have
        except Exception as e:
            kind = f"{ask.__name__}: {type(e).__name__}"
            if kind not in _said_unreadable:
                _said_unreadable.add(kind)
                from utils.infrastructure.logging.kaia_logger import log_warning
                log_warning(f"[voice] whether anything is playing is not known ({kind}: {e}); background work waits")
            return UNREADABLE
        if busy:
            return busy
    return ""


def music() -> str:
    """A records set or a live set playing ("records in General"), or "" —
    what the radio's own background listening yields to (the radio playing in
    voice is that listening itself)."""
    busy = playing()
    return "" if busy.startswith("the radio") else busy


def set_decoding() -> bool:
    """A record being decoded for a set, seen from any process: an ffmpeg of the
    bot's or KaiaBooth's, feeding a deck."""
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            args = (proc / "cmdline").read_bytes().split(b"\0")
            if not args or not args[0].endswith(b"ffmpeg") or b"s16le" not in args or b"48000" not in args:
                continue
            parent = (proc / "stat").read_text().rsplit(")", 1)[1].split()[1]
            player = (Path("/proc") / parent / "cmdline").read_bytes()
            if b"Kaiacord.py" in player or b"kaiabooth.py" in player:
                return True
        except (OSError, IndexError):
            continue
    return False


_looked = 0.0


def hold_for_music(every_s: float = 5.0) -> None:
    """For work in a process of its own, called before each piece of it: comes
    back at once while nothing plays, else when the set is over."""
    global _looked
    if time.monotonic() - _looked < every_s:
        return
    while set_decoding():
        time.sleep(every_s)
    _looked = time.monotonic()


async def wait_until_quiet(what: str, max_wait_s: float, poll_s: float = 120.0) -> bool:
    """Wait (polling) until nothing is playing; True when quiet, False if still
    playing after `max_wait_s`. Says once that it is waiting, and why."""
    import asyncio
    import time
    from utils.infrastructure.logging.kaia_logger import log_info
    busy = playing()
    if not busy:
        return True
    log_info(f"{what} waiting: {busy} is playing; it runs when the music stops")
    deadline = time.time() + max_wait_s
    while time.time() < deadline:
        await asyncio.sleep(poll_s)
        if not playing():
            log_info(f"{what}: the music stopped, starting now")
            return True
    log_info(f"{what} skipped: {playing() or 'music'} was still playing after {max_wait_s / 3600:.0f} h")
    return False
