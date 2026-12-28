"""Keep the interpreter itself from stalling the voice thread.

discord.py's audio thread must hand over a frame every 20 ms. A full (gen-2)
collection walks every tracked object while holding the GIL, and the bot holds
hundreds of thousands of long-lived ones — the RAG docstores above all — so
each one was a 200–250 ms pause that collected nothing and broke up whatever
was playing. `settle()` collects once and then freezes what survives
(`gc.freeze`), so later collections walk only what is new.

Called once the indices are loaded, and just before any voice playback starts,
where the one collection it costs falls before the first frame. Frozen objects
are still freed by reference counting; only a cycle among them would outlive
its use, and what is frozen here is the long-lived state that is never dropped.

It also shortens the turn a busy thread may keep the interpreter for
(`SWITCH_S`). Rendering 20 ms of a mix gives the interpreter up many times, for
every NumPy call and lock, and against Python's 5 ms each of those waits 5 ms to
get it back: while a search built its keyword index the mixer fell behind and
its buffer ran dry, on 27 frames in a second and a half where 1 ms loses none.
"""
from __future__ import annotations

import gc
import sys
import threading
import time
from contextlib import contextmanager

from utils.infrastructure.logging.kaia_logger import log_debug


#: The longest a thread keeps the interpreter while another one waits for it.
SWITCH_S = 0.001

_holding = 0
_holding_lock = threading.Lock()


@contextmanager
def no_collection():
    """Around the making of many objects that stay (an index): no collection walks
    them half made, and they are frozen like the rest once they are."""
    global _holding
    with _holding_lock:
        _holding += 1
        gc.disable()
    try:
        yield
    finally:
        with _holding_lock:
            _holding -= 1
            if not _holding:
                gc.freeze()
                gc.enable()


def settle(why: str) -> None:
    sys.setswitchinterval(SWITCH_S)
    t = time.perf_counter()
    gc.collect()
    gc.freeze()
    log_debug(f"[gc] settled for {why}: {gc.get_freeze_count():,} objects frozen "
              f"in {(time.perf_counter() - t) * 1000:.0f} ms")
