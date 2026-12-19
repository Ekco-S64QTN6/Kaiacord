"""How she sees each person, in prose.

Each night after the dream cycle she writes a short first-person impression of
a person, and the chat turn injects it on every turn with them. It is written
from what passed between them: the last public lines (`kaia_episodes.last_turns`)
and the moments recorded as they happened (a correction, a disagreement). A
dream's insight about someone is a guess and is not evidence here: fed back, it
told her what people were like from what she had dreamed they were like. A wrong
impression is fixed by regenerating it, never by editing it.

Stored beside the events as memory/relationships/<id>.impression.json. A
person is rewritten only when something has passed since, and only people seen
in the last IMPRESSION_ACTIVE_DAYS, or once when the prompt changes.
"""
import asyncio
import json
import os
import re
import time
import uuid
from typing import List, Optional

from utils.core import relationship_manager as rm
from utils.core.atomic_write import write_atomic
from utils.infrastructure.logging.kaia_logger import log_info, log_warning

IMPRESSION_ACTIVE_DAYS = 30
MAX_PER_NIGHT = 12
TURNS_SHOWN = 40
MOMENTS_SHOWN = 8
#: With fewer lines of theirs than this, and fewer moments, there is nobody to describe:
#: one thank-you became "we mostly talk about systems and sometimes music".
MIN_THEIR_TURNS = 6
MIN_MOMENTS = 3
#: Bumped when the prompt changes, so every impression is rewritten under it.
PROMPT_VERSION = 5
# "Okay, here's my characterization of Lune, as Kaia, based on…" is the model
# talking about the task, not an impression.
_PREAMBLE = re.compile(r"^\W*(?:okay|ok|sure|certainly|here(?:'|’)?s|here is|as kaia)\b|characteri[sz]ation|"
                       r"based on the (?:provided|events|interactions)", re.I)


def _path(user_id: str) -> str:
    return rm._user_file(user_id).replace(".json", ".impression.json")


def load(user_id: str) -> Optional[dict]:
    try:
        with open(_path(user_id), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def impression_note(user_id: str, user_name: str) -> str:
    """The prompt line for this person, or "" when none has been written yet."""
    imp = load(str(user_id))
    text = (imp or {}).get("text", "").strip()
    if _PREAMBLE.search(text):
        return ""                     # written before the check; rewritten next night
    return f"[how you see {user_name}: {text}]" if text else ""


def _event_lines(events: List[rm.RelationshipEvent]) -> str:
    marks = {"positive": "+", "friction": "~", "repair": "!", "milestone": "*",
             "disagreement": "≠", "neutral": "·"}
    return "\n".join(
        f"{time.strftime('%Y-%m-%d', time.localtime(e.timestamp))} "
        f"({marks.get(e.event_type, '·')} {e.event_type}) {e.summary[:160]}"
        for e in events)


def evidence(user_id: str, events: List[rm.RelationshipEvent]) -> tuple:
    """(lines between them, recorded moments, when the newest of these was)."""
    from utils.core import kaia_episodes
    turns = kaia_episodes.last_turns(user_id, TURNS_SHOWN)
    if sum(who != "Kaia" for _, who, _ in turns) < MIN_THEIR_TURNS:
        turns = []
    moments = [e for e in events if e.event_type != "insight"][-MOMENTS_SHOWN:]
    if not turns and len(moments) < MIN_MOMENTS:
        return [], [], 0.0
    latest = max([t[0] for t in turns[-1:]] + [e.timestamp for e in moments[-1:]], default=0.0)
    return turns, moments, latest


def build_prompt(name: str, turns: list, moments: List[rm.RelationshipEvent], stage: str) -> str:
    """The impression is written with her persona as the system prompt (`_messages`),
    so it is in her voice rather than the model's, and asks what the two of them do
    rather than what she values in them: that invited grading the person, and the
    line is shown on every turn with them."""
    from utils.core import pronouns
    from utils.core.sanitizer import excerpt
    said = "\n".join(f"{'You' if who == 'Kaia' else who}: {excerpt(text, 120 if who == 'Kaia' else 220)}"
                     for _, who, text in turns)
    return (
        (f"The last messages between you and {name} (relationship stage: {stage}), oldest first:\n\n"
         f"{said}\n\n" if said else "")
        + (f"Moments between you and {name} you kept, + good, ~ friction, ! they corrected you, "
           f"≠ you disagreed and held, * milestones:\n\n{_event_lines(moments)}\n\n" if moments else "") +
        f"In one or two sentences, lowercase, first person, say how {name} is with you, the way you'd "
        "mention them to a friend: what the two of you usually talk about or do, and how it tends to go. "
        "Speak of all of it together, not of one message, and don't quote or give dates. Only what is "
        f"shown above: no guess at why {name} says things or what they want from you. Mention something "
        "you find hard only if an argument or a correction is shown. "
        f"{pronouns.line([name])} Reply with the impression only."
    )


def _messages(prompt: str) -> list:
    from utils.social.kaia_social_responder import load_persona
    return [{"role": "system", "content": load_persona()}, {"role": "user", "content": prompt}]


def register_hits(text: str) -> int:
    """How much of the register her persona bans an impression carries."""
    from utils.core.persona_register import _ANALYTIC, PERSONA_REJECT
    hits = len(_ANALYTIC.findall(text or ""))
    return hits + sum(bool(PERSONA_REJECT[k].search(text or "")) for k in
                      ("sycophancy", "grades_the_user", "essay_register", "robotic_vocabulary", "phantom_hardware"))


_IMAGE = re.compile(r"\b(?:is|are|'s|’s)\s+(?:an?|such\s+an?)\s+(?:[a-z\-]+ly\s+)?([a-z\-]+)")
#: Words of a stock description, not of a person: impressions written minutes apart,
#: with no sight of each other, opened "<name> is a whirlwind" alike.
_NOT_AN_IMAGE = frozenset(("person", "bit", "lot", "little", "kind", "sort", "good", "great", "real", "friend"))


def stock_image(text: str, others) -> str:
    """The word `text` calls someone that another impression already calls someone
    else, or ""."""
    def image(t):
        m = _IMAGE.search((t or "").lower())
        return m.group(1) if m and m.group(1) not in _NOT_AN_IMAGE else ""
    word = image(text)
    return word if word and any(image(o) == word for o in others) else ""


def _needs_refresh(user_id: str, latest: float, now: float) -> bool:
    """`latest` is when something last passed between them (0: nothing to write from)."""
    if not latest:
        return False
    imp = load(user_id)
    if imp and imp.get("v") != PROMPT_VERSION:
        return True
    return now - latest <= IMPRESSION_ACTIVE_DAYS * 86400 and (not imp or imp.get("latest_event", 0) < latest)


async def refresh_all(ctx) -> int:
    """Rewrite the impressions that are out of date. Returns how many were written."""
    from utils.core import pronouns
    from utils.infrastructure.gpu.gpu_manager import GPUTaskPriority, chat_options, gpu_memory_manager, voice_sampling
    bot_state, model = ctx.bot_state, ctx.config.chat_model
    now = time.time()
    due = []
    for fname in os.listdir(rm.RELATIONSHIPS_DIR) if os.path.isdir(rm.RELATIONSHIPS_DIR) else []:
        if not fname.endswith(".json") or fname.endswith(".impression.json"):
            continue
        uid = fname[:-5]
        name = (bot_state.relationships.get(uid) or {}).get("display_name") or "them"
        events = await asyncio.to_thread(rm.load_events, uid)
        turns, moments, latest = await asyncio.to_thread(evidence, uid, events)
        stale = await asyncio.to_thread(load, uid)
        if not latest and stale and stale.get("text") and stale.get("v") != PROMPT_VERSION:
            # Written under an older prompt from what is no evidence now.
            await asyncio.to_thread(write_atomic, _path(uid), json.dumps(
                {"text": "", "written": now, "latest_event": 0, "v": PROMPT_VERSION, "events_used": 0}, indent=1))
        if _needs_refresh(uid, latest, now):
            due.append((latest, uid, name, turns, moments))
    written = 0
    taken = [(load(f[:-len(".impression.json")]) or {}).get("text", "") for f in os.listdir(rm.RELATIONSHIPS_DIR)
             if f.endswith(".impression.json")] if os.path.isdir(rm.RELATIONSHIPS_DIR) else []

    async def _write(prompt):
        resp = await gpu_memory_manager.run_with_gpu_guard(
            model_name=model, priority=GPUTaskPriority.BACKGROUND,
            coro=lambda: asyncio.wait_for(ctx.ollama_client.chat(
                model=model, messages=_messages(prompt),
                options=chat_options(temperature=0.4, num_predict=120, **voice_sampling()), keep_alive=-1), timeout=120),
            task_id=f"impression_{uuid.uuid4().hex[:8]}")
        text = " ".join(resp["message"]["content"].split()).strip('"')
        return text[:1].lower() + text[1:]

    for latest, uid, name, turns, moments in sorted(due, key=lambda d: -d[0])[:MAX_PER_NIGHT]:
        prompt = build_prompt(name, turns, moments, bot_state.get_relationship_stage(uid))
        own = (load(uid) or {}).get("text", "")
        others = [t for t in taken if t and t != own]
        try:
            text = await _write(prompt)
            if register_hits(text) >= 2:
                # Written once more; the one in her voice is kept.
                again = await _write(prompt)
                if again and register_hits(again) < register_hits(text):
                    text = again
            worn = stock_image(text, others)
            if worn:
                retry = await _write(prompt + f" You have called someone else \"{worn}\": say what is particular to {name} instead.")
                if retry and not stock_image(retry, others):
                    text = retry
        except Exception as e:
            log_warning(f"Relationship impression for {name} failed: {type(e).__name__}: {e}")
            continue
        text = pronouns.settle(text, about=name)
        if len(text) < 20 or _PREAMBLE.search(text):
            log_warning(f"Relationship impression for {name} discarded: {text[:80]}")
            continue
        await asyncio.to_thread(write_atomic, _path(uid), json.dumps({
            "text": text[:400], "written": now, "latest_event": latest, "v": PROMPT_VERSION,
            "events_used": len(turns) + len(moments)}, indent=1, ensure_ascii=False))
        written += 1
        taken = [t for t in taken if t != own] + [text]
        log_info(f"👥 Impression of {name} rewritten: {text[:80]}")
    return written
