"""What a request to be caught up is asking for: whether it is about the chat at all,
which stretch of time, whose talk, and that talk as it was said.

Read from the logs through `chat_turns`, not from the index. An index chunk carries one
time for six turns, so an evening's talk filed under the afternoon it began in was left
out of "the last five hours"; and a log's generated summary is not something said.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

from utils.core import chat_turns

#: The words of asking for a recap, which say how much is wanted and not what of.
#: Searched for, "can i get a recap of the past 72 hours" brought back whatever
#: held "get", "past" and "hours" in place of the last three days.
_FILLER = frozenset("""
i me my we us you your can could would will please get got give gimme want need like hey hi ok kaia
recap recaps summary summaries summarise summarize summarised summarized overview rundown digest report status brief
update updates verbose detailed detail full short brief quick complete catch caught fill
what whats what's who anything something everything any all some much many more most far back as well
happened happening happen happens been being went going goes doing done did does do was were is are has have had
said say talked talking talk discussed discussing discussion discussions chat chats chatter chatting conversation
conversations message messages interaction interactions user users people everyone everybody anyone folks server
discord channel channels here there while away gone missed miss since until between during
past last previous prior recent recently latest lately today today's yesterday yesterday's tonight morning afternoon evening night
hour hours hr hrs minute minutes min mins day days week weeks weekend month months timeframe window period time
remember recall see seen saw notice noticed observe observed watch watched tell show know
the a an of in on at for to and or but with from by about up out over this that these those it its so just
""".split())

_CHAT = re.compile(
    r"\b(?:chat(?:s|ter|ting)?|conversations?|messages?|interactions?|activity|discuss\w*|talk\w*|said|saying|asking|"
    r"users?|people|everyone|everybody|anyone|they|folks|members?|server|discord|twitch|bluesky|channels?|room|miss|missed)\b"
    r"|<?#[a-z\d]|\b(?:kaia-opolis|general|lobby|off-topic)\b", re.IGNORECASE)
_DOCUMENT = re.compile(
    r"\b[\w-]+\.(?:md|txt|pdf|docx|json|ya?ml|epub|rtf)\b"
    r"|\b(?:the|that|this|your|an?|my)\s+(?:[\w'-]+\s+){0,2}(?:file|doc|document|article|paper|whitepaper|book|chapter|"
    r"page|link|pdf|video|report|story|novel)\b", re.IGNORECASE)


def topic(query: str) -> List[str]:
    """What a recap request asks *about*, or [] when it asks for everything.
    Channel tags are not a topic: a log line does not say which channel it was in."""
    words = re.findall(r"[a-z0-9_'\u2019-]+", re.sub(r"#[\w-]+", " ", query.lower()))
    from utils.core.kaia_rag_retriever import SimpleBM25Retriever
    return [w for w in dict.fromkeys(words)
            if len(w) > 2 and not w.isdigit() and w not in _FILLER
            and w not in SimpleBM25Retriever.CONVERSATIONAL_STOPWORDS]


def about_the_chat(text: str) -> bool:
    """Whether "give me a summary", "an update", "what's happening" is about what was
    said here. "A summary of report.pdf" and "an update on linux" name something else,
    and were answered out of whatever people had been talking about."""
    if _DOCUMENT.search(text or ""):
        return False
    return bool(_CHAT.search(text or "")) or not topic(text or "")


_SPAN = re.compile(r"\b(?:(\d+)|an?|one|(?:a\s+)?couple(?:\s+of)?|(?:a\s+)?few)\s*(minute|min|hour|hr|day|week|month)s?\b", re.I)
_LAST = re.compile(r"\b(?:past|last|this)\s+(minute|hour|day|week|month)\b", re.I)
_UNIT = {"minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400, "week": 7 * 86400, "month": 30 * 86400}


def window(text: str, now: Optional[float] = None) -> Tuple[float, float]:
    """(from, until) of the time a request names; the last day when it names none."""
    now = time.time() if now is None else now
    words = (text or "").lower()
    m = _SPAN.search(words)
    if m:
        n = int(m[1]) if m[1] else 2 if "couple" in m[0] else 3 if "few" in m[0] else 1
        return now - n * _UNIT[m[2]], now
    m = _LAST.search(words)
    if m:
        return now - _UNIT[m[1]], now
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    clock = datetime.fromtimestamp(now)
    at = lambda day, hour: (day + timedelta(hours=hour)).timestamp()
    yesterday = today - timedelta(days=1)
    if re.search(r"\blast night\b|\byesterday (?:evening|night)\b", words):
        return at(yesterday, 17), min(now, at(today, 5))
    if "yesterday" in words:
        return yesterday.timestamp(), today.timestamp()
    if re.search(r"\btonight\b|\bthis evening\b", words):
        return at(yesterday if clock.hour < 5 else today, 17) if clock.hour < 5 or clock.hour >= 17 else today.timestamp(), now
    if re.search(r"\bthis (?:morning|am)\b", words):
        return today.timestamp(), min(now, at(today, 12))
    if re.search(r"\btoday\b", words):          # before dawn it is still the day they have been up
        return at(yesterday, 5) if clock.hour < 5 else today.timestamp(), now
    if re.search(r"\bweek\b", words):
        return now - 7 * 86400, now
    return now - 86400, now


def span(since: float, until: float) -> str:
    return f"{datetime.fromtimestamp(since):%Y-%m-%d %H:%M} to {datetime.fromtimestamp(until):%Y-%m-%d %H:%M}"


def whose(logs: Path, query: str, uid: Optional[str] = None) -> List[Path]:
    """The logs a recap may read. Asked on the server, the server's; a platform's when
    the request names it. Asked from another platform (`uid`), the asker's own."""
    from utils.core.rag_utils import LINKED_ACCOUNTS, log_owner
    try:
        folders = sorted(d for d in Path(logs).iterdir() if d.is_dir() and d.name[0] not in "._" and "_" in d.name)
    except OSError:
        return []
    if uid is not None:
        mine = {str(uid), LINKED_ACCOUNTS.get(str(uid), str(uid))}
        return [d for d in folders if log_owner(d.name)[0] in mine]
    named = [p for p in ("twitch", "bluesky") if re.search(rf"\b{p}\b", query or "", re.I)]
    if named:
        return [d for d in folders if d.name.startswith(tuple(f"social_{p}_" for p in named))]
    return [d for d in folders if not d.name.startswith(("social_", "Kaia-"))]


#: A passage: talk with no pause longer than this, and no more of it than fits.
PAUSE_S, PASSAGE_TURNS, PASSAGE_CHARS, TURN_CHARS = 3600, 6, 2000, 1000


def passages(folder: Path, since: float, until: float) -> List[Tuple[float, str, Path]]:
    """(when it ended, the talk, its log) for one person's talk in the window, oldest first."""
    from utils.core.sanitizer import excerpt
    out: List[Tuple[float, str, Path]] = []
    held: List[chat_turns.Turn] = []
    size, last = 0, 0.0

    def close():
        if held:
            day = datetime.fromtimestamp(held[0].ts)
            log = next((p for p in (folder / f"interactions_{day:%Y%m%d}.md", folder / f"interactions_{day:%Y%m}_archive.md")
                        if p.exists()), folder)
            out.append((held[-1].ts, "\n".join(f"[{t.stamp}] {t.who}: {excerpt(t.text, TURN_CHARS)}" for t in held), log))
            held.clear()
    for turn in chat_turns.recent(folder, since, until):
        if not turn.text:
            continue
        # A pair stays together: her answer goes with the message it answers.
        full = len(held) >= PASSAGE_TURNS or size + len(turn.text) > PASSAGE_CHARS
        if held and (turn.ts - last > PAUSE_S or (full and not turn.hers)):
            close()
            size = 0
        held.append(turn)
        size, last = size + min(len(turn.text), TURN_CHARS), turn.ts
    close()
    return out
