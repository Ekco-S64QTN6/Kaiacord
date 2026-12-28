"""The book she is reading: one at a time, in order, a little each night.

Her dreams took a different source every time: in thirty days, 269 sources and
a handful of book passages, each from a different book and none continued.
Asked what she was reading, she named something she had made up. This keeps a
current book and a place in it. The dream cycle reads on from that place,
`PASSAGES_PER_NIGHT` passages of about `PASSAGE_WORDS` words, cut on paragraph
breaks (inside a paragraph only when it is longer than `MOST_WORDS`), in place
of other sources, so it costs no extra model call. When a book ends she starts another she hasn't finished.

What she read goes into her day (`kaia_day`), so "what are you reading" and
"how are you" have a true answer that carries on from night to night.

    memory/reading.json   {"book": path, "offset": chars read, "started": ts,
                           "last": a line of last night's reflection,
                           "finished": [paths]}
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Optional

from utils.core.atomic_write import write_atomic
from utils.infrastructure.logging.kaia_logger import log_info
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

STATE = "memory/reading.json"
BOOKS = Path(__file__).resolve().parents[2] / "knowledge_base" / "books"
#: Two sittings a night, sized so a novel takes two or three weeks: what she is
#: reading comes up every day, and a book that lasts months is all she talks about.
PASSAGE_WORDS = 2500
PASSAGES_PER_NIGHT = 2
#: The most in one sitting. A paragraph can run for a hundred pages, and a passage
#: longer than the model's window is refused every night, or read only in part.
MOST_WORDS = 4000
_lock = threading.Lock()


def _state_path() -> str:
    return telemetry_path(STATE)


def _load() -> dict:
    try:
        data = json.loads(Path(_state_path()).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(state: dict) -> None:
    write_atomic(_state_path(), json.dumps(state, indent=1))


def title_of(path) -> str:
    stem = Path(path).stem
    return stem[len("Book - "):] if stem.startswith("Book - ") else stem


def library(books_dir: Optional[Path] = None) -> list:
    """Books with an author ("Book - <Title> by <Author>.md"): the novels and
    essays she owns, not the game's own reference documents."""
    d = books_dir or BOOKS
    return sorted(p for p in d.glob("Book - *.md") if " by " in p.stem)


def body(path) -> str:
    """The book's text without its frontmatter."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4:]
    return text


def _choose(finished: list, books_dir: Optional[Path] = None) -> Optional[Path]:
    unread = [p for p in library(books_dir) if str(p) not in finished]
    if not unread:                                   # read them all: start again
        unread = library(books_dir)
    return secrets.choice(unread) if unread else None


def passage(text: str, offset: int, words: int = PASSAGE_WORDS) -> tuple:
    """(passage, end offset): whole paragraphs from `offset` until at least
    `words` words; past `MOST_WORDS`, up to the last sentence that ends before it.
    ("", offset) at the end."""
    rest = text[offset:]
    lead = len(rest) - len(rest.lstrip())
    pos, end = offset + lead, len(text)
    for m in re.finditer(r"\n\s*\n", text[pos:]):
        if len(text[offset:pos + m.end()].split()) >= words:
            end = pos + m.end()
            break
    most = next((m.end() for i, m in enumerate(re.finditer(r"\S+", text[pos:end]), 1) if i == MOST_WORDS), None)
    if most and text[pos + most:end].strip():
        ends = [m.end() for m in re.finditer(r"[.!?][\"'”’)\]]*\s", text[pos:pos + most + 1])]
        end = pos + (ends[-1] if ends and ends[-1] > most // 2 else most)
    chunk = text[offset:end].strip()
    return (chunk, end) if chunk else ("", offset)


def tonight(books_dir: Optional[Path] = None, n: int = PASSAGES_PER_NIGHT) -> list:
    """The next `n` passages of the current book, in order, as
    [(display path, passage, end offset)], starting a book if none is open.
    Nothing moves until `advance` is called for a passage she reflected on."""
    with _lock:
        state = _load()
        book = state.get("book")
        if not book or not os.path.exists(book):
            chosen = _choose(state.get("finished", []), books_dir)
            if chosen is None:
                return []
            state.update(book=str(chosen), offset=0, started=time.time(), last="")
            _save(state)
            log_info(f"📖 Started reading {title_of(chosen)}.")
        text = body(state["book"])
        out, offset = [], int(state.get("offset") or 0)
        for _ in range(n):
            chunk, end = passage(text, offset)
            if not chunk:
                break
            out.append((f"books/{Path(state['book']).name}", chunk, end))
            offset = end
        return out


_LEAD_IN = re.compile(r"\A\(Where you left off last night: .*?\)\n\n", re.S)


def without_lead_in(text: str) -> str:
    """The passage alone: what she thought last night is not the book's."""
    return _LEAD_IN.sub("", text or "", count=1)


def lead_in() -> str:
    """Where she left off, for the first passage of the night."""
    last = _load().get("last") or ""
    return f"(Where you left off last night: {last})\n\n" if last else ""


def advance(end: int, reflection: str = "", shown: str = "") -> None:
    """She read up to `end`: move the bookmark, and finish the book at its end. `shown` is
    the passage's book as `tonight` named it: an offset into one is nothing in another."""
    from utils.core import kaia_day
    from utils.core.written_style import whole_sentences
    with _lock:
        state = _load()
        book = state.get("book")
        if shown and (not book or Path(book).name != Path(shown).name):
            raise ValueError(f"the open book is {Path(book).name if book else 'none'}, not {Path(shown).name}")
        if not book:
            return
        total = len(body(book))
        state["offset"] = max(int(state.get("offset") or 0), int(end))
        if reflection:
            state["last"] = whole_sentences(" ".join(reflection.split()), 300)
        title = title_of(book)
        if state["offset"] >= total - 50:
            state.setdefault("finished", []).append(book)
            state.update(book=None, offset=0, last="")
            _save(state)
            log_info(f"📖 Finished reading {title}.")
            kaia_day.record("book", f"finished reading {title}", detail={"book": title, "finished": True})
            return
        _save(state)
    kaia_day.record("book", f"read on in {title}, about {round(100 * state['offset'] / max(1, total))}% through",
                    detail={"book": title})


def progress_line() -> str:
    """"you're partway through Snow Crash by Neal Stephenson (about 40%)", or ""."""
    state = _load()
    book = state.get("book")
    if not book:
        return ""
    try:
        total = len(body(book))
    except OSError:
        return ""
    pct = round(100 * int(state.get("offset") or 0) / max(1, total))
    if pct <= 0:
        return f"you've just started reading {title_of(book)}"
    return f"you're partway through {title_of(book)} (about {pct}%), reading a little each night"


#: A question about her reading, not about books: "what are you reading",
#: "how's the book", "how long till you finish that one". "the best book on
#: linux" and "which book should i read" are not.
_ABOUT_BOOK = re.compile(
    r"\b(?:you(?:['’]re|\s+are|\s+been|\s+still)?|still)\s+reading\b"
    r"(?!\s+(?:my|this|these\s+(?!days)|me|our|us|messages?|chat|the\s+(?:chat|room|logs?|messages?)))"
    r"|\bhow(?:['’]?s|\s+is|\s+was)\s+(?:the|that|your)\s+(?:book|novel|reading)\b"
    r"|\byour\s+(?:book|novel)\b"
    r"|\byou\s+(?:\w+\s+)?finish(?:ed|ing)?\s+(?:(?:that|the|this|your)\s+)?(?:one|book|novel|reading)\b", re.IGNORECASE)
_ANYONE_ELSES = re.compile(r"\b(?:i['’]m|i\s+am|i['’]ve\s+been|my)\s+(?:\w+\s+)?(?:reading|book|novel)\b", re.IGNORECASE)


def _first_sentences(text: str, limit: int = 260) -> str:
    """Whole sentences of `text` within `limit`, or ""."""
    flat = " ".join((text or "").split())
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s|$)", flat[:limit])]
    return flat[:ends[-1]] if ends else ""


def note(own_words: str) -> str:
    """Beside a question about what she is reading: the book, how far in, and
    what last night's part left her with. "" for anything else."""
    words = own_words or ""
    state = _load()
    book = state.get("book")
    if not book:
        return ""
    title, _, author = title_of(book).partition(" by ")
    named = any(re.search(rf"\b{re.escape(n)}\b", words, re.IGNORECASE)
                for n in (title, author.split()[-1] if author else "") if len(n) > 3)
    if not named and (not _ABOUT_BOOK.search(words) or _ANYONE_ELSES.search(words)):
        return ""
    where = progress_line().replace("you're partway through", "you're reading").replace("you've just started reading",
                                                                                       "you've just started")
    if not where:
        return ""
    days = int((time.time() - float(state.get("started") or time.time())) // 86400)
    parts = [f"{where}. it's your first time through it" + (f", and you started it {days} days ago" if days > 1 else "")]
    stayed = _first_sentences(state.get("last") or "")
    if stayed:
        parts.append(f"what you thought of last night's part: {stayed}")
    done = [title_of(p) for p in (state.get("finished") or [])[-1:]]
    if done:
        parts.append(f"the one before it was {done[0]}")
    return f"[{'. '.join(p.rstrip('.') for p in parts)}.]"


def reading_now() -> Optional[str]:
    book = _load().get("book")
    return title_of(book) if book else None
