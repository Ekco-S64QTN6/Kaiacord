"""What happened with whom: a few concrete episodes from each day.

Her anchors were reflections: abstract sentences from her dreams, most of them
about nobody. Nothing kept what actually happened with a person ("starkind
showed me a picture of nala asleep on the router"), so "do you remember when…"
had nothing to answer from.

Nightly, after the dreams, one model call per person she talked with in public
over the last day (at most `MAX_PEOPLE`, the busiest first) writes up to
`PER_PERSON` short episodes from those turns. Each must quote a line that is
really in them, and every number, quoted phrase and person's name it uses must
appear there too, or it is dropped: the same check as the overnight log. One
that grades or diagnoses the person is dropped as well, as a dream impression
would be, and so is one that only says something was shared or asked. A kept
episode is a person-bound anchor (`memory_anchors`, kind "episode"), recalled
when that person talks to her about the same thing.

DMs and private threads are logged elsewhere (`memory/dm_logs/`) and are never
read here.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from utils.core import chat_turns
from utils.infrastructure.logging.kaia_logger import log_info, log_warning
from utils.infrastructure.logging.swallowed import swallowed

LOGS = Path(__file__).resolve().parents[2] / "knowledge_base" / "user_logs"
MAX_PEOPLE = 6
PER_PERSON = 3
MIN_THEIR_TURNS = 3
MAX_PROMPT_LINES = 60
MAX_PARTS = 4
#: Nights that can be caught up on at once.
MAX_NIGHTS = 3
_FOLDER = re.compile(r"^(?P<name>.+)_(?P<id>\d{15,20})$")
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_QUOTED = re.compile(r"\"([^\"]{4,})\"|“([^”]{4,})”")
_WORD = re.compile(r"[a-z0-9]+")
_CAPITAL = re.compile(r"\b[A-Z][\w'-]*")
_SHOUTED = re.compile(r"\b[A-Z]{3,}\b")
_POSSESSIVE = re.compile(r"['’]s\b|['’]$")
_TYPED = str.maketrans("‘’“”", "''\"\"")
#: What someone is said to have asked for, up to where it is described further.
_ASKED_FOR = re.compile(r"\b(?:asked|requested|wanted|begged|pressed)(?: (?:me|us|kaia))?(?: (?:for|to have))? "
                        r"((?:(?!for\b|about\b|on\b|from\b|with\b|to\b|if\b|whether\b|what\b|how\b|why\b|who\b|when\b|where\b)[\w'-]+ ?)+)", re.I)
#: Words that say a thing was passed over or asked for, and not what it was.
_HOLLOW = frozenset("""
i me my mine we us our you your they them their he him his she her it its a an the this that these those some something
anything someone one several few many more another other and or but so as at by for from in into of on out over to up with
about what which who how when where if is are was were be been being do does did have has had will would can could should
share shared shares sharing show showed shown showing send sent post posted give gave link links linked url video videos
image images picture pictures photo photos screenshot gif gifs meme memes file files clip thing things message messages
ask asked asking tell told say said saying mentioned talk talked thought thoughts opinion view question questions know
status again today yesterday x twitter youtube tweet
""".split())


def _folders() -> list:
    """(user id, name, folder) for each person's public log."""
    out: list = []
    if not LOGS.is_dir():
        return out
    for folder in LOGS.iterdir():
        m = _FOLDER.match(folder.name)
        if folder.is_dir() and m and not folder.name.startswith(("Kaia-", "social_", "_", ".")):
            out.append((m.group("id"), m.group("name"), folder))
    return out


def file_turns(path: Path) -> list:
    """[(ts, speaker, text)] in one public log, each turn whole."""
    return [(t.ts, t.who, t.line) for t in chat_turns.read(path) if t.text]


def last_turns(user_id: str, n: int) -> list:
    """The last `n` public lines between her and this person, however long ago."""
    folder = next((f for uid, _, f in _folders() if uid == str(user_id)), None)
    if folder is None:
        return []
    # A month's archive ("interactions_202610_archive") comes after its days.
    logs = sorted(((re.sub(r"\D", "", f.name).ljust(8, "9"), f) for f in folder.glob("interactions_*.md")), reverse=True)
    turns: list = []
    for _, f in logs:
        turns += file_turns(f)
        if len(turns) >= n:
            break
    return sorted(turns, key=lambda t: t[0])[-n:]


def day_turns(folder: Path, now: float, hours: float = 24.0) -> list:
    """[(ts, speaker, text)] said in the `hours` up to `now`."""
    return [(t.ts, t.who, t.line) for t in chat_turns.recent(folder, now - hours * 3600, now) if t.text]


def hours_missed(last_night: str, now: float) -> float:
    """How far back to look: to the last night this ran ("2026-12-30"), a day at least
    and MAX_NIGHTS at most. A night she was off for is a day nobody looks at again."""
    try:
        gap = (datetime.fromtimestamp(now).date() - datetime.strptime(last_night or "", "%Y-%m-%d").date()).days
    except ValueError:
        gap = 1
    return 24.0 * min(MAX_NIGHTS, max(1, gap))


def people_today(now: float, hours: float = 24.0) -> list:
    """[(user id, name, turns)] for the people she talked with in public over
    the last `hours`, at most MAX_PEOPLE, the most turns first. The name is the one
    their messages carry: a folder's has "_" for a space, or is an older one, and
    an episode naming them by it fails the check against what was said."""
    found = []
    for uid, _name, folder in _folders():
        turns = day_turns(folder, now, hours)
        theirs = [who for _, who, _ in turns if who != "Kaia"]
        if len(theirs) >= MIN_THEIR_TURNS and len(theirs) < len(turns):
            found.append((uid, max(theirs, key=theirs.count), turns))
    found.sort(key=lambda p: -len(p[2]))
    return found[:MAX_PEOPLE]


def _flat(text: str) -> str:
    """For comparing: one case, one space, and straight quotes, which the model turns curly."""
    return " ".join(str(text).translate(_TYPED).lower().split())


def says_something(text: str, people) -> bool:
    """False for "Ekco shared a link with me": nothing is left to remember once
    who it was and the handing over are taken out."""
    who = set(_WORD.findall(" ".join(people).lower())) | {"kaia"}
    return any(w not in _HOLLOW and w not in who for w in _WORD.findall(_POSSESSIVE.sub("", text.translate(_TYPED)).lower()))


def supported_by(text: str, quote: str, turns: list) -> Optional[tuple]:
    """The turn (ts, speaker, text) that shows `text` happened, or None.

    Who did it has to be who said the line: "Ada asked for book recommendations"
    does not rest on her own "try this book about astronomy". And a thing asked
    for has to be named in that person's words, not only in the answer they got."""
    first = _flat(text)
    people = {who for _, who, _ in turns}
    doer = "Kaia" if re.match(r"i(?:'\w+)?\b", first) else next(
        (p for p in people if p != "Kaia" and re.match(rf"{re.escape(_flat(p))}(?!\w)", first)), None)
    lines = [t for t in turns if _flat(quote) in _flat(f"{t[1]}: {t[2]}") and doer in (None, t[1])]
    if not lines:
        return None
    asked = _ASKED_FOR.search(first) if doer not in (None, "Kaia") else None
    if asked:
        wanted = [w for w in _WORD.findall(asked[1]) if w not in _HOLLOW]
        theirs = {w[:6] for _, who, t in turns if who == doer for w in _WORD.findall(_flat(t))}
        if wanted and wanted[-1][:6] not in theirs:
            return None
    return max(lines, key=lambda t: t[0])


def as_written(text: str, turns: list) -> str:
    """`text` with each name in full capitals put the way the day's messages put
    it: asked for capitalised names, the model writes "EKCO asked about PIXEL"."""
    seen = " ".join(f"{who} {said}" for _, who, said in turns)

    def put(m: re.Match) -> str:
        word = m.group()
        forms = re.findall(rf"\b{word}\b", seen, re.IGNORECASE)
        if not forms or word in forms:
            return word
        return next((f for f in forms if f != f.lower()), forms[0].capitalize())

    return _SHOUTED.sub(put, text)


def parts(turns: list) -> list:
    """A day's turns in even runs of at most MAX_PROMPT_LINES, oldest first, each
    asked about by itself: a long talk shown only its end lost everything before
    it. A day past MAX_PARTS runs keeps its latest ones."""
    turns = turns[-MAX_PROMPT_LINES * MAX_PARTS:]
    size = -(-len(turns) // max(1, -(-len(turns) // MAX_PROMPT_LINES))) or 1
    return [turns[i:i + size] for i in range(0, len(turns), size)]


def prompt_for(name: str, turns: list) -> str:
    try:
        from utils.core import pronouns
        people_line = pronouns.line({name})
    except Exception as _lost:
        swallowed(_lost)
        people_line = f"Refer to {name} by name, or as they/them."
    shown = "\n".join(f"{who}: {text[:400]}" for _, who, text in turns)
    return (
        f"These are the latest messages between you (Kaia) and {name}, in order.\n\n"
        f"{shown}\n\n"
        f"Write down up to {PER_PERSON} things that happened in this conversation that you would "
        "want to remember: something they told you, showed you, asked you for, or did together "
        "with you. Each is one plain sentence in the first person, in the past tense, naming them "
        "and what happened, with every name capitalised. Only what is in the messages above: no "
        "guess about who someone meant, or why, no judgement of them, nothing about how they feel "
        "unless they said it. Small talk and "
        "greetings are not worth remembering; if nothing is, return no episodes.\n"
        f"PEOPLE: {people_line}\n\n"
        "Answer in JSON: {\"episodes\": [{\"theme\": two to four words naming what it was about, "
        "\"text\": the sentence, \"quote\": a line copied exactly from the messages above that "
        "shows it happened, written by whoever the sentence says did it, \"names\": every person, place or thing the sentence names}]}"
    )


def _known_names() -> set:
    names = {n.lower() for _, n, _ in _folders()}
    try:
        from utils.infrastructure.system.bot_state import bot_state
        for rel in (getattr(bot_state, "relationships", {}) or {}).values():
            n = (rel or {}).get("display_name") or (rel or {}).get("name")
            if n:
                names.add(str(n).lower())
    except Exception as _lost:
        swallowed(_lost)
    return {n for n in names if len(n) >= 3}


def check(episode, turns: list, known: set) -> Optional[dict]:
    """The episode, cleaned, if everything it says can be found in `turns`; else None."""
    if not isinstance(episode, dict):
        return None
    text = " ".join(str(episode.get("text") or "").split())
    theme = " ".join(str(episode.get("theme") or "").lower().split()[:4])
    quote = " ".join(str(episode.get("quote") or "").split()).strip(" \"'“”")
    if not text or not theme or len(text) > 240 or len(quote) < 12:
        return None
    said = "\n".join(_flat(f"{who}: {t}") for _, who, t in turns)
    rests_on = supported_by(text, quote, turns)
    if rests_on is None:
        return None
    for m in _QUOTED.finditer(text):
        if _flat(m.group(1) or m.group(2)) not in said:
            return None
    if not set(_NUMBER.findall(text)).issubset(_NUMBER.findall(said)):
        return None

    def mentions(name: str, passage: str) -> bool:
        return bool(re.search(rf"(?<!\w){re.escape(_flat(name))}(?!\w)", passage))

    sentence = _flat(text)
    if any(mentions(n, sentence) and not mentions(n, said) for n in known):
        return None
    # A name not in the day's messages is a guess ("he" taken to be someone):
    # every listed name, and every capitalised word but the first and "I".
    listed = episode.get("names")
    names: list = listed if isinstance(listed, list) else []
    capitals = [_POSSESSIVE.sub("", m.group()) for m in _CAPITAL.finditer(text.translate(_TYPED))
                if m.start() > 0 and m.group() != "I"]
    if any(not mentions(str(n), said) for n in names + capitals if str(n).strip()):
        return None
    from utils.core.kaia_dream import DreamEngine
    if DreamEngine.DIAGNOSIS.search(text) or not says_something(text, {who for _, who, _ in turns}):
        return None
    return {"theme": theme, "text": as_written(text, turns), "quote": quote,
            "at": rests_on[0], "who": rests_on[1]}


async def _ask(ctx, prompt: str) -> list:
    from utils.infrastructure.gpu.gpu_manager import GPUTaskPriority, chat_options, gpu_memory_manager
    model = ctx.config.chat_model
    resp = await gpu_memory_manager.run_with_gpu_guard(
        model_name=model, priority=GPUTaskPriority.BACKGROUND,
        coro=lambda: asyncio.wait_for(ctx.ollama_client.chat(
            model=model, messages=[{"role": "user", "content": prompt}],
            options=chat_options(temperature=0.3, num_predict=600), format="json",
            keep_alive=-1), timeout=240),
        task_id=f"episodes_{uuid.uuid4().hex[:8]}")
    reply = json.loads(resp["message"]["content"])
    episodes = reply.get("episodes") if isinstance(reply, dict) else None
    return episodes if isinstance(episodes, list) else []


def keep(uid: str, name: str, episode: dict) -> Optional[str]:
    from utils.core import memory_anchors, pronouns
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline
    text = PostGenerationSafetyPipeline.undash(pronouns.settle(episode["text"], {name}))
    return memory_anchors.save_anchor(uid, episode["theme"], text, weight=0.8, user_name=name,
                                      salience=0.7, kind="episode", happened_at=episode["at"],
                                      said={"who": episode["who"], "at": episode["at"], "quote": episode["quote"][:200]})


async def nightly(ctx, now: Optional[float] = None) -> int:
    """Write the day's episodes. Returns how many were kept. Never raises."""
    now = time.time() if now is None else now
    try:
        hours = hours_missed(str(getattr(getattr(ctx, "bot_state", None), "last_dream_date", "") or ""), now)
        people = await asyncio.to_thread(people_today, now, hours)
        known = await asyncio.to_thread(_known_names)
    except Exception as e:
        log_warning(f"Episodes skipped: {type(e).__name__}: {e}")
        return 0
    kept_total = 0
    for uid, name, turns in people:
        kept = offered = unsaved = 0
        for part in parts(turns):
            # Asked twice: a run stopped part-way ("token repeat limit reached") or
            # broken JSON is that draw's, and the day is not looked at again.
            for attempt in (1, 2):
                try:
                    proposed = (await _ask(ctx, prompt_for(name, part)))[:PER_PERSON]
                    break
                except Exception as e:
                    log_warning(f"Episodes for {name} failed (attempt {attempt} of 2): {type(e).__name__}: {e}")
            else:
                continue
            offered += len(proposed)
            for raw in proposed:
                ep = check(raw, part, known)
                if ep is None:
                    continue
                if await asyncio.to_thread(keep, uid, name, ep):
                    kept += 1
                else:
                    unsaved += 1
        kept_total += kept
        log_info(f"📌 Episodes for {name}: {kept} kept, {offered - kept - unsaved} dropped by the fact check"
                 + (f", {unsaved} not saved" if unsaved else ""))
    return kept_total
