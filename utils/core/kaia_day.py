"""Her day: what Kaia actually did, as one record.

Her private thoughts were all about other people, asked how she was she made
something up, and the one proactive source about her own day asked the model
to invent it. What she really did (sets played, pieces made, transmissions
recorded, dreams, votes on her art) reached none of it. This is that record.

Each experience is one event in the growth log, written in Python where it
happens and never from a private conversation:

    set, art     kaia_expression.remember ("creation" events)
    radio        a recording the radio kept (utils/radio/log.add)
    dream        a dream written, and what it was on (kaia_dream)
    book         a night's reading, or a book finished (kaia_reading)
    curiosity    something she kept wondering about, looked up (kaia_curiosity)
    vote         a 👍 or 👎 on a posted piece (art_handler)
    return       someone back after a week or more away (message_processor)
    correction   a correction she posted of something she said (self_correction)
    look         a picture she took through the webcam (kaia_webcam)
    lab          a session at her own small computer (kaia_lab)

`recent()` reads them back, newest first, with the scanner's night added from
its own ledger. A line is a past-tense phrase with no subject and no person's
name ("played records for 10 minutes, starting with ..."), so a reader can put
"you" or "i" in front of it and a note can go anywhere without carrying who
was where. Who was involved is kept beside it, in `people`.

Pure Python: no model call, no network, never raises to a caller.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Iterable, Optional

from utils.infrastructure.logging.swallowed import swallowed
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

#: How much a kind of experience is worth saying when only a few fit. Her own
#: making and listening first; a dream is one of several every night.
WEIGHT = {"set": 3, "art": 3, "book": 3, "radio": 3, "curiosity": 3, "scanner": 2, "vote": 2,
          "lab": 2, "correction": 2, "return": 1, "dream": 1, "look": 1}

#: Kinds about someone else rather than her own life.
ABOUT_OTHERS = frozenset({"return"})

#: Away this long, someone's next message is a return.
RETURN_AFTER_DAYS = 7


@dataclass(frozen=True)
class Experience:
    ts: float
    kind: str
    line: str
    people: tuple = ()
    #: What was recorded with it ({"minutes": …} for a set, {"up": …} for a vote).
    detail: Optional[dict] = field(default=None, compare=False, hash=False)

    @property
    def key(self) -> str:
        """Stable id: the same event reads back with the same key."""
        return f"{self.kind}:{int(self.ts)}"

    @property
    def told(self) -> str:
        """The line as a note says it to her: "you dreamed on your own days"."""
        return "you " + re.sub(r"\bmy own\b", "your own", self.line)


def _path() -> str:
    """The growth log (memory/growth_log.jsonl), redirected under tests."""
    return telemetry_path("memory/growth_log.jsonl")


def record(kind: str, line: str, *, people: Iterable[str] = (), detail: Optional[dict] = None,
           now: Optional[float] = None) -> None:
    """Add one experience. `line` is a past-tense phrase with no subject and no
    names ("recorded E11 on 14410 kHz"); the people go in `people`. Never raises."""
    try:
        line = " ".join(str(line or "").split()).strip(" .")
        if not line or kind not in WEIGHT:
            return
        event = {"type": "experience", "kind": kind, "line": line, "summary": f"i {line}.",
                 "people": [str(p) for p in people if p], "ts": time.time() if now is None else now}
        if detail:
            event["detail"] = detail
        from utils.core.growth_log import append_growth_event
        append_growth_event(event, _path())
        _cache.clear()
    except Exception as _lost:
        swallowed(_lost)
        return
    try:
        from utils.core import kaia_feelings
        kaia_feelings.felt(kind, detail or {})
    except Exception as _lost:
        swallowed(_lost)


def source_title(path: str) -> tuple:
    """(what a dream was on, the people it involves) for a knowledge-base path:
    "Snow Crash by Neal Stephenson", "old conversations" (with Starkind)."""
    rel = str(path).replace("\\", "/")
    stem = os.path.splitext(os.path.basename(rel))[0]
    if "user_logs/" in rel:
        from utils.core.rag_utils import name_now
        head, _, tail = rel.partition("user_logs/")
        folder = tail.split("/", 1)[0]
        if folder.startswith("social_"):                 # an account elsewhere: nobody by name
            return f"a conversation on {folder.split('_')[1].capitalize()}", ()
        name = name_now(f"{head}user_logs/{folder}")
        return "old conversations", ((name,) if name else ())
    if stem.startswith("interactions_"):
        return "old conversations", ()
    if stem.startswith("dream_"):
        return "one of your old dreams", ()
    m = re.match(r"(news_brief|news_summary|global_brief|tech_digest)_(\d{4})(\d\d)(\d\d)$", stem)
    if m:
        day = datetime(int(m[2]), int(m[3]), int(m[4]))
        what = "the tech digest" if m[1] == "tech_digest" else "the news"
        return f"{what} from {day.day} {day:%B}", ()
    m = re.match(r"[A-Z][\w&' ]{0,40}?\s+-\s+(.+)$", stem)      # "Book - X by Y", "Philosophy - X"
    if m:
        return m[1].strip(), ()
    return stem.replace("_", " ").strip(), ()


# ── reading it back ──────────────────────────────────────────────────

_cache: dict = {}
_cache_lock = threading.Lock()


def _rows() -> list:
    """The growth log's events, cached on the file's size and mtime."""
    path = _path()
    try:
        st = os.stat(path)
    except OSError:
        return []
    stamp = (st.st_size, st.st_mtime_ns)
    with _cache_lock:
        if _cache.get("stamp") == stamp:
            return _cache["rows"]
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                if '"experience"' not in raw and '"creation"' not in raw:
                    continue
                try:
                    rows.append(json.loads(raw))
                except ValueError:
                    continue
    except OSError:
        return []
    with _cache_lock:
        _cache.update(stamp=stamp, rows=rows)
    return rows


def _plain(text: str) -> str:
    return " ".join(str(text or "").split()).strip("[] .")


def _record_name(record) -> str:
    """"Title by Artist" for the library's "Artist — Title": no dash reaches a
    note beside her message."""
    artist, sep, title = str(record).partition(" — ")
    return f"{title.strip()} by {artist.strip()}" if sep and title.strip() and artist.strip() else str(record).strip()


def _from_creation(row: dict) -> Optional[Experience]:
    """A set or piece, from the event `kaia_expression.remember` wrote."""
    detail = row.get("detail") or {}
    ts = float(row.get("ts") or 0)
    people = tuple(str(p) for p in detail.get("listeners") or ())
    if row.get("kind") == "music":
        minutes = detail.get("minutes")
        span = f" for {round(float(minutes))} minutes" if minutes else ""
        records = [_record_name(r) for r in detail.get("records") or ()]
        if len(records) == 1:
            line = f"played {records[0]}{span}"
        elif records:
            line = f"played {len(records)} records{span}, starting with {records[0]}"
        else:
            genre = detail.get("genre")
            line = f"played a {genre} set{span}" if genre else f"played a set{span}"
        return Experience(ts, "set", line, people, detail)
    if row.get("kind") == "art":
        title = _plain(row.get("title") or "")
        _called, sep, about = _plain(row.get("summary") or "").partition('". ')
        # A picture by name: from "a piece" she recalled one of hers by its bassline.
        return Experience(ts, "art", f'made a picture called "{title}"' if title else "made a picture",
                          detail={"about": about if sep else "", "requested_by": detail.get("requested_by") or ""})
    return None


def _scanner_ledger():
    from utils.radio import ledger
    return ledger


def _scanner_night(now: float, hours: float) -> Optional[Experience]:
    """What the local scanner caught in the window, from its own ledger."""
    try:
        ledger = _scanner_ledger()
        caught = [c for c in ledger.catches_since(now - hours * 3600) if float(c.get("ts") or 0) <= now] if ledger else []
    except Exception as _lost:
        swallowed(_lost)
        return None
    if not caught:
        return None
    voice = sum(1 for c in caught if c.get("kind") == "voice")
    by_freq: dict[int, int] = {}
    for c in caught:
        by_freq[c["freq_hz"]] = by_freq.get(c["freq_hz"], 0) + 1
    busiest = max(by_freq, key=lambda f: by_freq[f])
    what = f"{len(caught)} transmission{'s' if len(caught) != 1 else ''}"
    if voice:
        what += f", {voice} of them voice"
    return Experience(float(caught[-1].get("ts") or now), "scanner",
                      f"heard the scanner catch {what}, busiest on {busiest / 1e6:.4f} MHz")


def recent(hours: float = 24.0, now: Optional[float] = None) -> list:
    """Her experiences in the last `hours`, newest first."""
    now = time.time() if now is None else now
    since = now - hours * 3600
    out = []
    for row in _rows():
        try:
            ts = float(row.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if not since <= ts <= now:
            continue
        if row.get("type") == "creation":
            e = _from_creation(row)
        elif row.get("type") == "experience" and row.get("kind") in WEIGHT and row.get("line"):
            e = Experience(ts, row["kind"], str(row["line"]), tuple(row.get("people") or ()),
                           row.get("detail") if isinstance(row.get("detail"), dict) else None)
        else:
            e = None
        if e:
            out.append(e)
    night = _scanner_night(now, hours)
    if night:
        out.append(night)
    out.sort(key=lambda e: e.ts, reverse=True)
    return out


def highlights(hours: float = 24.0, n: int = 4, now: Optional[float] = None,
               exclude: Iterable[str] = ()) -> list:
    """At most `n` experiences, one of each kind, the weightiest and then the
    newest first."""
    skip = set(exclude)
    newest: dict = {}
    for e in recent(hours, now):
        if e.kind not in skip and e.kind not in newest:
            newest[e.kind] = e
    ranked = sorted(newest.values(), key=lambda e: (WEIGHT.get(e.kind, 0), e.ts), reverse=True)
    return ranked[:n]


#: What she looks back on at night, and how many of each: what she made, heard
#: and saw. A book's percentage and another dream are dreamed on as themselves.
LOOK_BACK = {"set": 3, "art": 3, "radio": 2, "scanner": 1, "vote": 1, "look": 1}
LOOK_BACK_HOURS = 72.0
#: One of these has to be among them: a look through the webcam is not a day.
_WORTH_LOOKING_BACK_ON = frozenset({"set", "art", "radio"})


def looking_back(since: float = 0.0, now: Optional[float] = None) -> Optional[tuple]:
    """(what she did since `since`, as a passage to dream on, and the people in
    it), from her own record; None when she made and heard nothing."""
    now = time.time() if now is None else now
    hours = min(LOOK_BACK_HOURS, (now - since) / 3600)
    left, kept = dict(LOOK_BACK), []
    for e in recent(hours, now) if hours > 0 else []:
        if left.get(e.kind, 0) > 0:
            left[e.kind] -= 1
            kept.append(e)
    if not any(e.kind in _WORTH_LOOKING_BACK_ON for e in kept):
        return None
    people = tuple(dict.fromkeys(p for e in reversed(kept) for p in _who(e)))
    return "\n".join(f"{when(e.ts, now)}, {in_full(e)}." for e in reversed(kept)), people


def _who(e: Experience) -> list:
    return [p for p in (*e.people, (e.detail or {}).get("requested_by")) if p]


def in_full(e: Experience, records: int = 12) -> str:
    """`e` with what was kept beside it, for her to think or dream about: the
    records of a set and who listened, who a piece was for and what she said of it."""
    detail, line, who = e.detail or {}, e.told, _who(e)
    if e.kind == "set":
        names = [_record_name(r) for r in detail.get("records") or ()]
        if len(names) > 1:
            more = f", and {len(names) - records} more" if len(names) > records else ""
            line = f"you played a set: {', '.join(names[:records])}{more}"
        line += f". {' and '.join(who)} listened" if who else ""
    elif e.kind == "art":
        line += f" for {who[0]}" if who else ""
        line += f". what you said of it: {detail['about']}" if detail.get("about") else ""
    elif e.kind == "lab":
        line += f". what it is: {detail['what'].rstrip('.')}" if detail.get("what") else ""
        line += f". the note you left yourself: {detail['note']}" if detail.get("note") else ""
    return line


#: Recorded as having happened and no more, so an entry about one would be made up.
_BARE = frozenset({"dream", "vote", "look"})


def for_the_journal(told: Iterable[str] = (), hours: float = 48.0, now: Optional[float] = None) -> Optional[Experience]:
    """The one thing tonight's journal entry is about: of what she did and has not
    written about (`told`, the keys of past entries, oldest first), the kind she
    has gone longest without, then the weightiest, then the newest. None when
    there is nothing that says enough to write from."""
    told = list(told)
    last = {key.split(":", 1)[0]: n for n, key in enumerate(told)}
    fresh = [e for e in recent(hours, now)
             if e.kind not in ABOUT_OTHERS | _BARE and e.key not in told]
    return min(fresh, key=lambda e: (last.get(e.kind, -1), -WEIGHT.get(e.kind, 0), -e.ts), default=None)


def left_with(e: Experience, limit: int = 420, kb: str = "knowledge_base") -> str:
    """What she wrote about the dream or the reading `e` records, or "": the
    reflection is saved as the record is made, so its file carries the same time."""
    if e.kind not in ("dream", "book", "curiosity"):
        return ""
    from pathlib import Path

    from utils.core.self_model import reflection_of
    for offset in (0, -1, 1, -2, 2):
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(e.ts + offset))
        # Consolidating moves a reflection to the archive; she wrote it all the same.
        for f in [*Path(kb, "kaia_dreams").glob(f"*/dream_{stamp}_*.md"),
                  *Path(kb, ".dream_archive").glob(f"*/dream_{stamp}_*.md")]:
            flat = " ".join(reflection_of(f.read_text(encoding="utf-8", errors="ignore")).split())
            ends = [m.end() for m in re.finditer(r"[.!?](?=\s|$)", flat[:limit])]
            return flat[:ends[-1]] if ends else ""
    return ""


_SMALL_HOURS = timedelta(hours=5)


def when(ts: float, now: Optional[float] = None) -> str:
    """"an hour ago", "this morning", "last night", "yesterday afternoon"."""
    now = time.time() if now is None else now
    ago = max(0.0, now - ts)
    if ago < 90 * 60:
        return "just now" if ago < 45 * 60 else "an hour ago"
    then, today = datetime.fromtimestamp(ts), datetime.fromtimestamp(now)
    days = (today.date() - then.date()).days
    if then.hour >= 21 or then.hour < 5:
        # A night is counted from its evening, and the small hours belong to it: at two in
        # the morning, last night is the one before this one.
        nights = ((today - _SMALL_HOURS).date() - (then - _SMALL_HOURS).date()).days
        if nights <= 2:
            return ("this evening" if today.hour >= 5 else "earlier tonight", "last night", "the night before last")[nights]
    if days == 0:
        return "this morning" if then.hour < 12 else "this afternoon" if then.hour < 18 else "this evening"
    if days == 1:
        return "yesterday morning" if then.hour < 12 else "yesterday afternoon" if then.hour < 18 else "yesterday evening"
    return f"{days} days ago"


# ── "how are you?" ───────────────────────────────────────────────────

#: Asked how she is, or what she has been doing.
_STATUS = re.compile(
    r"\bhow\s+(?:are|r)\s+(?:you|u|ya)\b(?!\s+(?:supposed|going|gonna|able|meant|planning|doing\s+(?:that|this|it)))"
    r"|\bhow(?:['’]?s|\s+is|\s+was)\s+(?:it\s+going|everything|things|life|your\s+(?:day|night|evening|morning|weekend|week))\b"
    r"|\bhow\s+(?:have\s+you\s+been|(?:you|ya)\s+(?:doing|been))\b"
    r"|\bwhat\s+(?:are|r|have)\s+(?:you|u)\s+(?:been\s+)?(?:up\s+to|doing)\b"
    r"|\bwhat\s+did\s+(?:you|u)\s+(?:do|get\s+up\s+to)\b"
    r"|\bwhat['’]?s\s+new\s+with\s+(?:you|u)\b|^\s*(?:wyd|sup|what['’]?s\s+up)\b"
    r"|^\W*(?:kaia\W+)?status(?:\W+kaia)?\W*$",                 # "status kaia", the usual check-in
    re.IGNORECASE,
)


def asks_after_her(own_words: str) -> bool:
    return bool(_STATUS.search(own_words or ""))


#: Words around a check-in that ask nothing more.
_AROUND_A_CHECK_IN = frozenset((
    "kaia", "hey", "hi", "hello", "yo", "ok", "okay", "so", "and", "then", "well", "speaking", "of", "checking", "in", "just",
    "status", "doing", "feeling", "today", "tonight", "now", "lately", "this", "the", "morning", "evening", "afternoon",
    "night", "last", "yesterday", "weekend", "week", "been", "are", "you", "going", "it", "lol", "there", "my", "friend"))


def is_check_in(own_words: str) -> bool:
    """Asked how she is, or what she has been up to, and nothing else. What
    answers it is her own state and day, not a search of old conversations: that
    finds the last check-in, and her answer to it comes back word for word."""
    text = own_words or ""
    if not asks_after_her(text):
        return False
    left = re.findall(r"[a-z']+", _STATUS.sub(" ", text).lower())
    return not [w for w in left if w not in _AROUND_A_CHECK_IN]


def plans(now: Optional[float] = None, book: bool = True) -> list:
    """What a scheduler of hers will really do next: tonight's reading in the
    dream cycle (`book`), and the weekly letter when it is due within a day."""
    now = time.time() if now is None else now
    out: list[str] = []
    try:
        from utils.infrastructure.system.yaml_config import config
    except Exception:
        return out
    today = datetime.fromtimestamp(now)
    if book:
        try:
            from utils.core import kaia_reading
            title = kaia_reading.reading_now()
            if (title and config.get('features.dream_mode_enabled', True)
                    and config.get('dream_mode.read_a_book', True) is not False):
                start = int(config.get('dream_mode.schedule_start_hour', 3))
                out.append(f"{'later tonight' if today.hour < start else 'tonight'} you'll read on in {title}")
        except Exception as _lost:
            swallowed(_lost)
    try:
        from utils.core import kaia_letter, unprompted
        if unprompted.source_enabled("letter"):
            due = kaia_letter.next_due(today, str(config.get('unprompted.letter_time', '11:00')),
                                       int(config.get('unprompted.letter_weekday', 6)))
            if due - today <= timedelta(days=1):
                day = "today" if due.date() == today.date() else "tomorrow"
                out.append(f"{day} at {due:%-I:%M %p} you're due to write your weekly letter".replace("AM", "am")
                           .replace("PM", "pm"))
    except Exception as _lost:
        swallowed(_lost)
    return out


_NAMES = re.compile(r"(?<![\w.])[A-Z][\w'’]{3,}")
#: Capitalised in a line, and no name: "played 7 records", "read on in".
_NOT_NAMES = frozenset(("read", "played", "made", "dreamed", "book", "with", "from", "into", "over", "about"))


def already_told(line: str, told: str) -> bool:
    """Whether her own recent turns (`told`) already name what this line is about:
    the book or its author, the record, the piece."""
    said = (told or "").lower()
    names = {n.lower().removesuffix("'s") for n in _NAMES.findall(line or "")} - _NOT_NAMES
    return any(re.search(rf"\b{re.escape(n)}\b", said) for n in names)


def status_note(own_words: str, now: Optional[float] = None, told: str = "") -> str:
    """Beside a "how are you" or "what have you been up to": the real things from
    her last day, and what she will really do next. "" when it isn't one, or when
    there is nothing to say.

    Asked that and nothing else (`is_check_in`), this is the turn's one note, so it
    also says how much is wanted. Next to a second note about its size and a third
    about her status, her day was the one she passed over.

    `told` is what she has said in this conversation lately. A thing she has
    already brought up is left out: the book is the weightiest line of every
    day she is reading it, so every check-in would be about the book."""
    if not asks_after_her(own_words):
        return ""
    now = time.time() if now is None else now
    picked = [e for e in highlights(30.0, len(WEIGHT), now, exclude=ABOUT_OTHERS)
              if not already_told(e.line, told)][:4]
    items = [f"{when(e.ts, now)}, {e.told}" for e in picked]
    reading_said = False
    if not any(e.kind == "book" for e in picked):
        try:
            from utils.core import kaia_reading
            book = kaia_reading.progress_line()
            if book and already_told(book, told):
                reading_said = True                # nor is tonight's reading news
            elif book:
                items.append(book)
                reading_said = True                # it says she reads a little each night
        except Exception as _lost:
            swallowed(_lost)
    ahead = [p for p in plans(now, book=not reading_said) if not already_told(p, told)]
    around = []
    try:
        from utils.core import kaia_surroundings
        weather = kaia_surroundings.weather_line(now)
        if weather:
            around.append(f"right now {weather}.")
        coming = [line for _, line in kaia_surroundings.ahead(now)[:2]]
        if coming:
            around.append("coming up: " + "; ".join(coming) + ".")
    except Exception as _lost:
        swallowed(_lost)
    wanted = "they want to hear how you are: a line or two." if is_check_in(own_words) else ""
    if not wanted and not items and not around and not ahead:
        return ""
    done = ("your day, from your own record: " + "; ".join(items) + ". if you say what you did, it is one of those."
            if items else "")
    nxt = ("next, from your own schedule: " + "; ".join(ahead) + ".") if ahead else ""
    return "[" + " ".join(x for x in [wanted, done, nxt, *around] if x) + "]"
