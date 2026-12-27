"""One reader for the public chat logs, `user_logs/<person>/interactions_*.md`.

A turn starts at a line "[2026-09-22 03:09:07] Name: words" and runs, blank lines
and all, to the next such line. Everything that asks who said what, when, and
whether she answered reads it here: a reader that took one line for a turn lost
the rest of what was said, and one that split on blank lines took the opening
paragraph of a message she answered for something she only overheard.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

_HEAD = re.compile(r"(?m)^[ \t]*\[(?P<stamp>\d{4}-\d\d-\d\d \d\d:\d\d(?::\d\d)?)\] (?P<who>[^:\n]{1,64}):[ \t]?")
_FRONT = re.compile(r"\A---\n.*?\n---\n", re.S)
KAIA = "Kaia"


@dataclass(frozen=True)
class Turn:
    ts: float
    stamp: str
    who: str
    text: str
    #: A person's turn that she answered, or her answer to one.
    direct: bool = False

    @property
    def hers(self) -> bool:
        return self.who == KAIA

    @property
    def line(self) -> str:
        """The whole of it on one line, for a prompt that lists turns."""
        return " ".join(self.text.split())


def parse(content: str) -> List[Turn]:
    """The turns of one log, in the order they were written."""
    body = _FRONT.sub("", content or "")
    heads = list(_HEAD.finditer(body))
    raw = []
    for head, after in zip(heads, heads[1:] + [None]):
        stamp = head["stamp"] if len(head["stamp"]) > 16 else head["stamp"] + ":00"
        try:
            ts = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            continue
        text = body[head.end():after.start() if after else len(body)].strip()
        raw.append((ts, stamp, head["who"].strip(), text))
    turns = []
    for i, (ts, stamp, who, text) in enumerate(raw):
        # An exchange is written as one piece: the message, then her answer.
        if who == KAIA:
            direct = i > 0 and raw[i - 1][2] != KAIA
        else:
            direct = i + 1 < len(raw) and raw[i + 1][2] == KAIA
        turns.append(Turn(ts, stamp, who, text, direct))
    return turns


def read(path: Path) -> List[Turn]:
    try:
        return parse(Path(path).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return []


def _may_hold(name: str, since: float) -> bool:
    """Whether a log so named can hold anything said after `since`: a day's log by
    its day, a month's archive by its month. Maintenance rewrites old files, so
    when a file was last changed says nothing about when its words were said."""
    digits = re.sub(r"\D", "", name)
    return not digits or digits >= datetime.fromtimestamp(since).strftime("%Y%m%d")[:len(digits)]


def last_day(name: str) -> Optional[float]:
    """When the talk in a log so named was over: the end of its day, or of its month
    for an archive. None for a name with no date."""
    m = re.search(r"interactions_(\d{4})(\d\d)(\d\d)?", name)
    if not m:
        return None
    try:
        first = datetime(int(m[1]), int(m[2]), int(m[3] or 1))
    except ValueError:
        return None
    after = first + timedelta(days=1) if m[3] else (first + timedelta(days=32)).replace(day=1)
    return after.timestamp()


def recent(folder: Path, since: float, until: float) -> List[Turn]:
    """One person's turns said from `since` up to and including `until`, oldest first."""
    turns: List[Turn] = []
    for log in Path(folder).glob("interactions_*.md"):
        if _may_hold(log.stem, since):
            turns += [t for t in read(log) if since <= t.ts <= until]
    return sorted(turns, key=lambda t: t.ts)
