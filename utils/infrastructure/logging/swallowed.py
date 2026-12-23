"""What a feature swallowed, said once.

Most of what is added to a reply is wrapped so that it can never break the
reply. Wrapped with a bare `pass`, a feature that raises on every turn is
indistinguishable from one that had nothing to add: it is simply absent, and
its tests, which run the same wrapper, pass. `swallowed(exc)` in the handler
keeps the reply safe and says what was lost:

    try:
        notes.append(her_set.note(words))
    except Exception as _e:
        swallowed(_e)

The first failure of each kind at each place is a warning; the same one again
is counted, and said again at the 10th, the 100th and so on.

A mistake in the code (`MISTAKES`) is kept in `mistakes`, and the test suite
fails a test that swallowed one (`tools/tests/conftest.py`).
"""
from __future__ import annotations

import os
import threading
from collections import Counter

#: Raised by code that is wrong, not by data that is missing or a service that is down.
MISTAKES = (NameError, AttributeError, TypeError, ImportError)
#: Distinct failures remembered; past this the counts start again.
MAX_KINDS = 2000

_lock = threading.Lock()
_seen: Counter = Counter()
#: (where, message) of each mistake swallowed since the list was last emptied.
mistakes: list[tuple[str, str]] = []

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def _place(exc: BaseException) -> tuple[str, str]:
    """(the function and line that swallowed it, the deepest line of ours it came from)."""
    tb, frames = exc.__traceback__, []
    while tb is not None:
        frames.append((tb.tb_frame.f_code, tb.tb_lineno))
        tb = tb.tb_next
    if not frames:
        return "unknown", ""
    ours = [f for f in frames if f[0].co_filename.startswith(_ROOT + os.sep) and "/venv/" not in f[0].co_filename]
    name = lambda f: f"{os.path.relpath(f[0].co_filename, _ROOT)}:{f[1]}"
    top, deep = frames[0], (ours or frames)[-1]
    return f"{name(top)} {top[0].co_name}", "" if deep == top else name(deep)


def _said(exc: BaseException) -> str:
    """The error's own words, without a private turn's text or a URL's credentials."""
    try:
        from utils.core.private_turn import diagnostic_detail
        return " ".join(diagnostic_detail(exc).split())[:200]
    except Exception:
        return ""


def swallowed(exc: BaseException) -> None:
    """Record an exception a feature caught so that it could be left out. Never raises."""
    try:
        where, source = _place(exc)
        kind, detail = type(exc).__name__, _said(exc)
        with _lock:
            if len(_seen) > MAX_KINDS:
                _seen.clear()
            _seen[(where, kind)] += 1
            n = _seen[(where, kind)]
            if isinstance(exc, MISTAKES):
                mistakes.append((where, f"{kind}: {detail}" + (f" (from {source})" if source else "")))
                del mistakes[:-200]
        from utils.infrastructure.logging.kaia_logger import log_debug, log_warning
        again = f" ({n} times)" if n > 1 else ""
        line = (f"[left out] {where}: {kind}" + (f": {detail}" if detail else "")
                + (f" (from {source})" if source else "") + again)
        (log_warning if n == 1 or (n >= 10 and str(n).strip("0") == "1") else log_debug)(line)
    except Exception:
        pass
