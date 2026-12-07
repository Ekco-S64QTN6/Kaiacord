"""What she's been into lately: her last two weeks against the time before.

Her tastes (`kaia_tastes`) are all-time counts, so nothing told her what had
changed: an artist she has only just started playing weighed nothing against
one she played all autumn. This compares the last `WINDOW_DAYS` of her own
record (the growth log's sets, pieces and reading) with everything before it:

- the artists she has played more lately than she used to, or for the first
  time (at least `MIN_PLAYS` records lately, at `RISE` times their old share);
- whether she has played or made more or less than her usual for two weeks;
- the book she is in, and what she has looked up.

Nothing comes from a conversation. A finding needs enough before it to be a
change (`MIN_HISTORY_DAYS`), so a new install has no "lately". Pure Python; no
model call, no network, never raises to a caller.
"""
from __future__ import annotations

import time
from collections import Counter
from typing import Optional

from utils.infrastructure.logging.kaia_logger import log_debug

#: What "lately" means.
WINDOW_DAYS = 14
#: An artist played this many times lately ...
MIN_PLAYS = 3
#: ... at this multiple of their share of everything she played before.
RISE = 2.0
#: How many artists to name.
TOP_ARTISTS = 3
#: Without this much record before the window there is nothing to compare.
MIN_HISTORY_DAYS = 28
#: Her output lately at this multiple of her usual, or below its inverse, is a change.
CHANGE = 1.6
#: Not a change worth saying below this many in a usual fortnight.
MIN_USUAL = 2.0


def _artist(record) -> str:
    """The library's "Artist — Title" gives the artist; a record named
    without one gives nothing."""
    artist, sep, title = str(record).partition(" — ")
    return artist.strip() if sep and artist.strip() and title.strip() else ""


def _pace(lately: int, before: int, before_days: float) -> str:
    """"more", "less" or "" against her usual per WINDOW_DAYS."""
    usual = before * WINDOW_DAYS / before_days if before_days > 0 else 0.0
    if usual < MIN_USUAL:
        return ""
    if lately >= usual * CHANGE:
        return "more"
    if lately <= usual / CHANGE:
        return "less"
    return ""


def lately(now: Optional[float] = None) -> dict:
    """{"artists": [(artist, plays lately, new?)], "sets": (n, "more"|"less"|""),
    "art": (n, "more"|"less"|""), "reading": title or None, "finished": [titles],
    "looked_into": [lines]}, or {} when there is too little record to compare."""
    from utils.core import kaia_day
    now = time.time() if now is None else now
    cut = now - WINDOW_DAYS * 86400
    rows = [r for r in kaia_day._rows() if float(r.get("ts") or 0) <= now]
    creations = [r for r in rows if r.get("type") == "creation"]
    if not creations:
        return {}
    first = min(float(r.get("ts") or now) for r in creations)
    before_days = (cut - first) / 86400
    if before_days < MIN_HISTORY_DAYS:
        return {}

    played: dict[bool, Counter[str]] = {True: Counter(), False: Counter()}
    sets = {True: 0, False: 0}
    art = {True: 0, False: 0}
    for r in creations:
        recent = float(r.get("ts") or 0) > cut
        if r.get("kind") == "music":
            sets[recent] += 1
            for record in (r.get("detail") or {}).get("records") or ():
                name = _artist(record)
                if name:
                    played[recent][name] += 1
        elif r.get("kind") == "art":
            art[recent] += 1

    artists = []
    total_now, total_before = sum(played[True].values()), sum(played[False].values())
    for name, n in played[True].items():
        if n < MIN_PLAYS or not total_before:
            continue
        share_now = n / max(1, total_now)
        share_before = played[False][name] / total_before
        if share_now >= RISE * share_before:
            artists.append((name, n, played[False][name] == 0))
    artists.sort(key=lambda a: (-a[1], a[0].lower()))

    finished, looked = [], []
    for e in kaia_day.recent(WINDOW_DAYS * 24.0, now):
        detail = e.detail or {}
        if e.kind == "book" and detail.get("finished") and detail.get("book"):
            finished.append(str(detail["book"]))
        elif e.kind == "curiosity":
            looked.append(e.line)
    reading = None
    try:
        from utils.core import kaia_reading
        reading = kaia_reading.reading_now()
    except Exception as e:
        log_debug(f"[lately] reading state unreadable: {type(e).__name__}: {e}")

    return {"artists": artists[:TOP_ARTISTS],
            "sets": (sets[True], _pace(sets[True], sets[False], before_days)),
            "art": (art[True], _pace(art[True], art[False], before_days)),
            "reading": reading, "finished": finished, "looked_into": looked[:2]}


def _named(artists) -> str:
    names = [a for a, _, _ in artists]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def lines(now: Optional[float] = None) -> list:
    """Second-person facts about what has changed lately, or []. Never raises."""
    try:
        seen = lately(now)
    except Exception as e:
        log_debug(f"[lately] not read: {type(e).__name__}: {e}")
        return []
    if not seen:
        return []
    out = []
    artists = seen["artists"]
    new = [a for a in artists if a[2]]
    more = [a for a in artists if not a[2]]
    if more:
        out.append(f"you've been playing {_named(more)} more than you used to")
    if new:
        out.append(f"you've started playing {_named(new)}, who you'd never played before")
    n, pace = seen["sets"]
    if pace:
        out.append(f"you've played {n} set{'s' if n != 1 else ''} in the last two weeks, "
                   f"{'more' if pace == 'more' else 'fewer'} than usual for you")
    n, pace = seen["art"]
    if pace:
        out.append(f"you've made {n} piece{'s' if n != 1 else ''} of art in the last two weeks, "
                   f"{'more' if pace == 'more' else 'fewer'} than usual for you")
    for title in seen["finished"][:2]:
        out.append(f"you finished reading {title}")
    if seen["reading"]:
        out.append(f"you've been reading {seen['reading']} a little each night")
    for line in seen["looked_into"]:
        out.append(f"you {line}")
    return out


def thought(now: Optional[float] = None, done=()) -> Optional[tuple]:
    """(key, fact) for the inner monologue: a change she hasn't thought about
    yet (keys in `done`), keyed by fortnight so each is thought about once."""
    fortnight = int((time.time() if now is None else now) // (WINDOW_DAYS * 86400))
    for line in lines(now):
        if line.startswith(("you've been reading", "you went looking")):
            continue                     # her day already brings these up
        key = f"lately:{fortnight}:{line[:60]}"
        if key not in done:
            return key, f"Something you've noticed about yourself lately: {line}."
    return None
