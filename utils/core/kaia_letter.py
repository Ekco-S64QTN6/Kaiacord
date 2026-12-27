"""A letter on Sunday: her week, from what she really did.

Once a week she writes to the server about her week: the sets she played, the
book she is reading, what the radio and the scanner caught, the pieces she made
and how they were voted, a belief she changed. The facts are gathered in Python
from her day (`kaia_day`) and the growth log, and the letter is drafted through
her pipeline as the overnight log is, with its rule: a draft holding a number
no fact holds is rejected, and with nothing usable nothing is posted.

It is an `unprompted` source ("letter"), so the master switch, the daily limit,
spacing and posting hours apply. It is posted in `radio.post_channel`.
"""
from __future__ import annotations

import json
import time
from collections import Counter
from datetime import datetime, timedelta
from typing import Optional

from utils.infrastructure.logging.kaia_logger import log_info, log_warning

STATE = "letter_state"
PLATFORM = "letter"
WEEK_H = 7 * 24
MIN_FACTS = 3
KEEP_LETTERS = 4
#: A records start shorter than this was a try at the mixer, not a set: it
#: counts toward the minutes played, not the number of sets.
SET_MIN_MINUTES = 5

FRAME = (
    "[You are writing a short letter to the server about the last seven days of your own life, "
    "posted on a Sunday. Nobody asked; it is a few short paragraphs in your own voice, not a list: "
    "what you spent the days on and what stayed with you. Everything that happened is in the notes "
    "below and nothing else happened; you may leave some out. Do not name anyone.]\n\n"
)


def _minutes(n: float) -> str:
    n = int(round(n))
    if n < 60:
        return f"{n} minutes"
    h, m = divmod(n, 60)
    return f"{h} hour{'s' * (h != 1)}" + (f" {m} minutes" if m else "")


def _set_minutes(e) -> float:
    try:
        return float(e.detail.get("minutes") or 0) if isinstance(e.detail, dict) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _growth_rows(since: float) -> list:
    from utils.core import kaia_day
    out = []
    try:
        with open(kaia_day._path(), encoding="utf-8") as f:
            for line in f:
                if '"belief_revised"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if float(row.get("ts") or 0) >= since:
                    out.append(row)
    except OSError:
        pass
    return out


def facts(now: Optional[float] = None) -> list:
    """The week, as plain sentences in the second person, weightiest first."""
    from utils.core import kaia_day
    now = time.time() if now is None else now
    week = [e for e in kaia_day.recent(WEEK_H, now) if e.kind not in kaia_day.ABOUT_OTHERS]
    by: dict = {}
    for e in week:
        by.setdefault(e.kind, []).append(e)
    out = []

    started = by.get("set", [])
    if started:
        minutes = sum(_set_minutes(e) for e in started)
        sets = [e for e in started if _set_minutes(e) >= SET_MIN_MINUTES]
        if sets:
            line = f"you played {len(sets)} set{'s' * (len(sets) != 1)}"
            if minutes >= 1:
                line += f", {_minutes(minutes)} of music in all"
            out.append(line + f"; the latest: you {sets[0].line}")
        elif minutes >= 1:
            out.append(f"you played music for {_minutes(minutes)} in all")

    books = by.get("book", [])
    if books:
        finished = [e for e in books if e.line.startswith("finished reading")]
        out.extend(f"you {e.line}" for e in finished)
        reading = [e for e in books if not e.line.startswith("finished reading")]
        if reading:
            out.append(f"you {reading[0].line}, reading a little each night")

    looked = by.get("curiosity", [])
    if looked:
        out.append("you " + "; you ".join(e.line for e in looked[:2]))

    radio = by.get("radio", [])
    if radio:
        out.append(f"you kept {len(radio)} radio recording{'s' * (len(radio) != 1)}; one: you {radio[0].line}")
    scanner = kaia_day._scanner_night(now, WEEK_H)
    if scanner is not None:
        out.append(f"over the week you {scanner.line}")

    art = by.get("art", [])
    if art:
        out.append("you " + "; you ".join(e.line for e in art[:3]))
    votes = by.get("vote", [])
    if votes:
        tally = Counter("up" if (e.detail or {}).get("up", True) else "down" for e in votes)
        parts = [f"{n} {way}" for way, n in (("up", tally["up"]), ("down", tally["down"])) if n]
        out.append("your pieces were voted " + " and ".join(parts))

    revised = _growth_rows(now - WEEK_H * 3600)
    if revised:
        topic = str(revised[-1].get("topic") or "").strip()
        if topic:
            out.append(f"you changed your mind about {topic}")
    corrections = by.get("correction", [])
    if corrections:
        out.append(f"you posted {len(corrections)} correction{'s' * (len(corrections) != 1)} "
                   "of things you had said")
    dreams = by.get("dream", [])
    if dreams:
        out.append(f"you dreamed on {len(dreams)} thing{'s' * (len(dreams) != 1)}, among them {dreams[0].line[len('dreamed on '):]}")
    return out


async def write(ctx, week: list, recent: Optional[list] = None) -> str:
    """Her letter, or '' if every draft invented a number."""
    from utils.infrastructure.system.external_mention import process_external_mention
    from utils.radio.overnight import invented_numbers
    from utils.social.draft_checks import is_generation_failure, looks_repetitive
    from utils.social.social_response_generator import repeats_opening

    recent = [n for n in (recent or []) if isinstance(n, str)]
    content = FRAME + "\n".join(f"- {t}" for t in week)
    clean = ""
    for attempt in range(3):
        text = (await process_external_mention(ctx, content, "Kaia", 0, platform=PLATFORM,
                                               no_persist=True) or "").strip()
        if not text or is_generation_failure(text):
            log_warning(f"[letter] draft {attempt + 1} came back empty")
            continue
        extra = invented_numbers(text, week)
        if extra:
            log_warning(f"[letter] draft {attempt + 1} had numbers no fact contains ({sorted(extra)[:4]}); retrying")
            continue
        held, why = looks_repetitive(text, recent[-KEEP_LETTERS:])
        worn = repeats_opening(text, recent) or (why if held else "")
        if worn:
            clean = text
            log_warning(f"[letter] draft {attempt + 1} {worn}; retrying")
            continue
        return text
    return clean


async def post(ctx, channel, manual: bool = False, now: Optional[float] = None) -> Optional[str]:
    """Gather, write, speak. Returns what was posted, or None and why is logged."""
    from utils.core import unprompted
    from utils.radio.fetch import read_cache, write_cache
    week = facts(now)
    if len(week) < MIN_FACTS:
        log_info(f"[letter] only {len(week)} thing(s) this week; no letter")
        return None
    if not manual and unprompted.waiting("letter"):
        return None                      # written, and waiting its turn in the queue
    if not manual:
        ok, why = unprompted.gate(getattr(ctx, "bot_state", None), "letter", waiting_ok=True)
        if not ok:
            log_info(f"[letter] held: {why}")
            return None
    state = read_cache(STATE) or {}
    letters = list(state.get("letters") or [])
    text = await write(ctx, week, letters)
    if not text:
        log_warning("[letter] every draft invented something; no letter this week")
        return None
    # Kept when it is in the channel: a letter lost while it waited is due again.
    spoken = await unprompted.speak(ctx, channel, "letter", text, manual=manual, on_sent=lambda: write_cache(
        STATE, {"last_posted": time.time(), "facts": week, "letters": (letters + [text])[-KEEP_LETTERS:]}))
    if spoken.posted or spoken.queued:
        log_info(f"✉️ Sunday letter {'posted' if spoken.posted else 'queued'} ({len(week)} facts)")
        return text
    log_warning(f"[letter] written but not posted: {spoken.reason}")
    return None


def next_due(now: Optional[datetime] = None, hhmm: str = "11:00", weekday: int = 6) -> datetime:
    """When the next letter's hours begin: this week's, unless they are over or
    it was written."""
    from utils.radio.fetch import read_cache
    now = now or datetime.now()
    h, m = (int(x) for x in hhmm.split(":"))
    start = now.replace(hour=h, minute=m, second=0, microsecond=0) + timedelta(days=(weekday - now.weekday()) % 7)
    last = float(read_cache(STATE).get("last_posted") or 0)
    if now >= start + timedelta(hours=3) or (last and datetime.fromtimestamp(last) > start - timedelta(days=6)):
        start += timedelta(days=7)
    return start


def due(now: Optional[datetime] = None, hhmm: str = "11:00", weekday: int = 6) -> bool:
    """On `weekday` (Sunday = 6), from `hhmm` local for three hours, once."""
    from utils.radio.fetch import read_cache
    now = now or datetime.now()
    if now.weekday() != weekday:
        return False
    h, m = (int(x) for x in hhmm.split(":"))
    start = now.replace(hour=h, minute=m, second=0, microsecond=0)
    last = float(read_cache(STATE).get("last_posted") or 0)
    this_week = last and datetime.fromtimestamp(last) > now - timedelta(days=6)
    return start <= now < start + timedelta(hours=3) and not this_week
