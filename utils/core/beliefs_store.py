"""memory/beliefs.json, read and written in one place.

Two writers change it: the dream engine forms and revises beliefs, and every
chat turn that touches one bumps its access count. Each used to read the whole
file, change its copy and write the whole copy back, from different threads —
so a turn that read the file before a dream wrote it put its stale copy back
afterwards and the new belief was gone. Every change now goes through
`update()`, which re-reads under a lock, applies the change and writes
atomically.
"""
from __future__ import annotations

import json
import re
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable, List, Optional, TypeVar

from utils.infrastructure.logging.kaia_logger import log_info
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

BELIEFS_PATH = Path(telemetry_path("memory/beliefs.json"))
USER_LOGS = Path("knowledge_base/user_logs")

_lock = threading.RLock()
T = TypeVar("T")

MAX_BELIEFS = 100
#: A belief this new is not up for eviction. A dream's new belief starts at a
#: confidence below what almost every older one scores, so with the store full
#: the weakest was always the one just written: it evicted itself on the spot.
PROTECT_NEW_S = 7 * 86400
#: How many beliefs may be inside that week at once. Past it, a new belief
#: displaces the weakest of the other new ones, not a settled one: a dream forms
#: about nine a night, and with every new belief protected the only ones left to
#: evict were her oldest and most recalled. A settled belief makes room only when
#: a new one lasts its week, by being recalled or reached again.
PROBATION_SLOTS = 20


#: More settled beliefs than this on one subject and the subject is full: a new one
#: on it takes the place of the weakest of them. Most of what she reads is about
#: technology, and it crowded out everything else she has a view on.
SUBJECT_FULL = 8

#: A note on what she thinks, in a third person's words, where the thought should
#: be: "Skeptical; views claims of…", "Shifted from believing…".
_NOTE_ABOUT_HER = re.compile(
    r"^\s*(?:(?:strongly|critically|deeply|highly|increasingly|somewhat|generally)\s+\w+(?:ing|ed|ive|al|ous)\b"
    r"|(?:significant|increased|growing|strong)\s+(?:and\s+\w+\s+)?(?:concern|skepticism|caution|doubt|awareness|challenge|distrust)\b"
    r"|(?:shift(?:s|ed|ing)?\s+(?:from|to)|rejects?|rejecting|rejection\s+of|recogni[sz](?:es|ing|ed)|acknowledg(?:es|ing|ed)"
    r"|believes|believing|agrees|disagrees|views|values|favou?rs|favou?ring|prefers|emphasi[sz](?:es|ing)|questions|finds"
    r"|concerned|skeptical|opposed\s+to|supportive\s+of|critical\s+of|wary|ineffective|need\s+to|acceptance\s+of)\b)",
    re.IGNORECASE)
#: "it's become a series of walled gardens", "those felt immediate": a sentence
#: cut from its paragraph, about something only the paragraph named.
_CUT_LOOSE = re.compile(
    r"^\s*(?:and|but|so|or|because)?\s*(?:(?:it|they|those|these|he|she)\b|(?:that|this)(?:['’]s|\s+(?:is|was|has|had|felt|feels|seems|makes|made))\b"
    r"|(?:the|this|that)\s+(?:book|novel|story|article|text|passage|paper|essay|report|episode|video|author|writer|speaker|narrator)(?:['’]s\b|\s+(?:is|was|has|had|seems|feels|makes|gets)\b))",
    re.IGNORECASE)
#: "it's easy to lose track of…" names its own subject after the fact.
_IT_STANDS = re.compile(
    r"^\s*(?:and|but|so)?\s*it(?:['’]s|\s+is|\s+was|\s+takes|\s+gets?)\s+(?:\w+\s+){0,3}(?:to|that|when|if|how|who|what)\b(?!\s+(?:is|was)\b)",
    re.IGNORECASE)
#: "the potential for technology to both liberate and enslave" says nothing of it.
_NO_VERB = re.compile(r"^\s*(?:the|an?|that|this)\s+(?:potential|possibility|idea|notion|importance|need|danger|feeling|value|role|"
                      r"power|risk|rise|loss|lack)\s+(?:of|for|that|to)\b", re.IGNORECASE)
_FINITE = re.compile(r"\b(?:is|are|was|were|has|have|had|does|do|did|can|could|will|would|should|must|may|might|matters?|isn|aren|"
                     r"doesn|don|won|feels?|seems?|makes?|means?|gets?|comes?|goes)\b", re.IGNORECASE)


#: "I wonder if we just accelerated…", "building a society around dairy products?
#: That's just me…": what she was asking herself, with no answer in it.
_ASKING = re.compile(
    r"\?|^\s*(?:(?:and|but|so|maybe|sometimes)\s+)?(?:i(?:['’]m|\s+am)?\s+(?:(?:just|still|often)\s+)?wonder(?:ing)?"
    r"|(?:(?:it|that)\s+)?(?:makes?|made|leaves|left|got|gets)\s+(?:me|you)\s+(?:wonder|think)(?:ing)?)\b", re.IGNORECASE)


def names_nothing(text: str) -> bool:
    """Whether this is a sentence about something only its paragraph named."""
    return bool(_CUT_LOOSE.match(text or "")) and not _IT_STANDS.match(text or "")


def not_a_position(position: str) -> str:
    """Why this is no belief she could say out loud, or "". A belief is put in
    front of her a month later as her own view, with none of what it came from."""
    text = " ".join((position or "").split())
    if len(text.split()) < 4:
        return "too short to say anything"
    if _NOTE_ABOUT_HER.match(text):
        return "a note about her view, not the view"
    if names_nothing(text):
        return "about something it doesn't name"
    if _NO_VERB.match(text) and not _FINITE.search(text):
        return "not a whole sentence"
    if _ASKING.search(text):
        return "a question, not an answer to it"
    return ""


_ABOUT_SOMEBODY = re.compile(
    r"^\s*(?:the|this)\s+(?:individual|user|person)(?:\s*\([^)]*\))?\s+(?:is|was|has|had|\w+ed)\b", re.IGNORECASE)


@lru_cache(maxsize=4)
def _people(_stamp: int) -> tuple:
    from utils.core.rag_utils import name_now
    names: list = []
    for folder in USER_LOGS.iterdir() if USER_LOGS.is_dir() else ():
        if folder.is_dir() and not folder.name.startswith((".", "social_", "Kaia")):
            called = {folder.name.rsplit("_", 1)[0].replace("_", " ").strip(), name_now(folder)}
            names += [n for n in called if len(n) >= 4]
    return tuple(names)


def about_a_person(position: str) -> bool:
    """Whether a belief's position is a claim about somebody she knows ("The
    individual (Ekco) was attempting to exert control…"). What she thinks of a
    person belongs to her notes on them; held as an opinion it is recalled in
    front of everybody and can be posted as a musing."""
    text = position or ""
    if _ABOUT_SOMEBODY.match(text):
        return True
    try:
        names = _people(USER_LOGS.stat().st_mtime_ns)
    except OSError:
        return False
    return any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.IGNORECASE) for n in names)


def can_recall(belief: dict) -> bool:
    """Older stores contain questions as well as genuine, sometimes terse, views."""
    if not isinstance(belief, dict) or not belief.get("topic"):
        return False
    text = belief.get("position")
    return (isinstance(text, str) and bool(text.strip())
            and not _ASKING.search(text) and not about_a_person(text))


def retention_score(belief: dict, now: float) -> float:
    """Confidence reinforced by use and decayed by age: +0.05 per recall (capped),
    -0.01 per day untouched (capped), so an unused belief takes about a month to
    fall a full band. Confidence alone would never let a fresh view outrank a
    fortnight-old one nothing has referenced since."""
    conf = float(belief.get("confidence", 0.5) or 0.5)
    accesses = int(belief.get("access_count", 0) or 0)
    age_days = max(0.0, (now - float(belief.get("last_updated", now) or now)) / 86400.0)
    return conf + min(0.25, 0.05 * accesses) - min(0.30, 0.01 * age_days)


def _subject_words(topic: str) -> set:
    from utils.core.belief_recall import content_words
    return set(content_words((topic or "").replace("/", " ").replace("&", " ")))


def crowded(beliefs: List[dict], topic: str, among: List[int]) -> List[int]:
    """Which of `among` are on the fullest subject `topic` belongs to, when more
    than SUBJECT_FULL of them are; else []."""
    held = {i: _subject_words(str(beliefs[i].get("topic", ""))) for i in among}
    full = [[i for i in among if w in held[i]] for w in _subject_words(topic)]
    return max((f for f in full if len(f) > SUBJECT_FULL), key=len, default=[])


def evict_weakest(beliefs: List[dict], keep_topic: str = "", now: Optional[float] = None) -> Optional[dict]:
    """Over the cap, drop the single weakest belief and return it. While fewer than
    PROBATION_SLOTS beliefs are inside their protection, that is the weakest
    settled one; past that, the weakest of the new. When more than
    SUBJECT_FULL of those are on the subject of `keep_topic`, the one being written,
    it is the weakest of them. Never `keep_topic` itself. A burst of new beliefs cannot wipe a
    block, and file order stays."""
    if len(beliefs) <= MAX_BELIEFS:
        return None
    now = time.time() if now is None else now
    keep = keep_topic.strip().lower()
    candidates = [i for i, b in enumerate(beliefs) if str(b.get("topic", "")).lower() != keep]
    if not candidates:
        return None
    settled = [i for i in candidates
               if now - float(beliefs[i].get("last_updated", 0) or 0) >= PROTECT_NEW_S]
    new = [i for i in candidates if i not in set(settled)]
    pool = new if (len(new) >= PROBATION_SLOTS or not settled) else settled
    pool = crowded(beliefs, keep_topic, pool) or pool
    weakest = min(pool, key=lambda i: retention_score(beliefs[i], now))
    evicted = beliefs.pop(weakest)
    log_info(f"🧠 Belief evicted (store at cap): '{str(evicted.get('topic', '?'))[:40]}' "
             f"conf={evicted.get('confidence')} accesses={evicted.get('access_count', 0)}")
    return evicted


def load() -> List[dict]:
    """The current beliefs; [] when the file is missing or unreadable."""
    with _lock:
        try:
            with open(BELIEFS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []


def update(change: Callable[[List[dict]], T]) -> T:
    """Apply `change` to a fresh read of the beliefs and save the result.

    `change` mutates the list in place and may return a value, which is
    passed back. Nothing is written if it raises — or if the file exists and
    can't be read: `load()` answers [] then, and saving the change on top of
    that would replace every belief with it.
    """
    from utils.core.atomic_write import write_atomic
    with _lock:
        beliefs = load()
        if not beliefs and BELIEFS_PATH.exists() and BELIEFS_PATH.stat().st_size > 2:
            raise ValueError(f"{BELIEFS_PATH} is unreadable; not overwriting it")
        result = change(beliefs)
        write_atomic(BELIEFS_PATH, json.dumps(beliefs, indent=2))
        return result


def bump_access(topics) -> None:
    """Count one use of each named belief."""
    wanted = {str(t).lower() for t in topics if t}
    if not wanted:
        return

    def _bump(beliefs):
        for b in beliefs:
            if str(b.get("topic", "")).lower() in wanted:
                b["access_count"] = b.get("access_count", 0) + 1

    update(_bump)
