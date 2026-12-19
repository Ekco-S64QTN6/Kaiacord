"""Notes beside the message for things she would otherwise make up.

Asked about a picture that never came with the message, she described one: a
violet-and-apricot sunset, three times out of three, with the CORE RULES block's
"do NOT invent or hallucinate visual details" in the prompt. Asked who said a
line nobody said, she named someone (Charles Simic, Heraclitus, a Snow Crash
character). The rules sit at the end of an eleven-thousand-token system prompt;
a short note beside the message is what she reads. Replayed against the live
model (`tools/maintenance/replay_turns.py --probes`, three seeds), these notes
took both from 0/3 to 3/3, and she still named Gibson and Shakespeare for
their lines.

Each note is written only from what the turn actually carries: whether a
picture reached the model, and whether the quoted line is anywhere in what she
was given. Pure Python, no model call. Read the speaker's own words.
"""
from __future__ import annotations

import re
from typing import Optional

_PICTURE = re.compile(
    r"\b(?:this|my|the|these)\s+(?:pic|picture|photo|image|screenshot|selfie|meme)s?\b"
    r"|\blook\s+at\s+(?:this|my|lucky|nala|marley)\b",
    re.IGNORECASE,
)
_QUOTE_ASK = re.compile(
    r"\bwho\s+(?:said|wrote|says)\b|\bwhere(?:'s|’s|\s+is|\s+does)\s+(?:this|that)\b.*\bfrom\b"
    r"|\bsource\s+of\s+(?:this|that)\b|\bwhose\s+(?:line|quote|words)\b",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"[\"“‘']([^\"“”‘’']{12,}?)[\"”’']")

PICTURE_NOTE = ("[no picture came with this message, so you can't see one now. if they mean one from earlier, "
                "go by what you said about it then; otherwise tell them you can't see it.]")
QUOTE_NOTE = ("[this line isn't in anything you've read. if it's one everyone knows, say whose it is; "
              "if you can't place it, say so and don't guess.]")


def _flat(text: str) -> str:
    return " ".join((text or "").lower().replace("’", "'").replace("‘", "'").split())


#: User turns back that a picture shared earlier is still what "the picture"
#: means. Starkind asked for "anything unrelated to the picture" two minutes
#: after sending one, and the note had her answer "i don't see a photo".
RECENT_PICTURE_TURNS = 6


def shared_recently(history: list) -> bool:
    """A picture is among the last RECENT_PICTURE_TURNS user turns of `history`."""
    users = [m for m in (history or []) if isinstance(m, dict) and m.get("role") == "user"]
    return any("[shared image]" in str(m.get("content", "")) for m in users[-RECENT_PICTURE_TURNS:])


def picture_note(own_words: str, has_picture: bool, shown_earlier: bool = False) -> str:
    """The note for a picture spoken of when none reached her, or ""."""
    if has_picture or shown_earlier or "http" in (own_words or "") or not _PICTURE.search(own_words or ""):
        return ""
    return PICTURE_NOTE


def quote_note(own_words: str, given: str) -> str:
    """The note for a quoted line she is asked to attribute and was given nothing about, or ""."""
    if not _QUOTE_ASK.search(own_words or ""):
        return ""
    quoted = _QUOTED.search(own_words or "")
    if not quoted or _flat(quoted.group(1)) in _flat(given):
        return ""
    return QUOTE_NOTE


# "when was the last message from <name>?" draws an invented time and topic
# when nothing in the prompt answers it. What she does know is when each person
# last spoke to her (BotState.relationships), so that is the note.
_NAME = (r"@?(?!(?:the|a|an|that|this|it|he|she|they|you|i|we|someone|anyone|anybody|everyone|kaia)\b)"
         r"([^\W\d_][\w.\-]{1,31})")
_LAST_SEEN_ASK = re.compile(
    r"\b(?:last|latest|most\s+recent)\s+(?:message|msg|post|word)s?\s+(?:from|of|by)\s+" + _NAME
    + r"|\bwhen\s+(?:did|was|has)\s+" + _NAME + r"\s+(?:last\b|(?:here|on|online|around)\s+last\b)"
    + r"|\bwhen\s+(?:did|was)\s+(?:the\s+)?last\s+time\s+" + _NAME + r"\b"
    + r"|\b(?:have|has)\s+(?:you|anyone|anybody)\s+(?:seen|heard\s+from)\s+" + _NAME
    + r"|\bwhere(?:['’]s|\s+is|\s+has)\s+" + _NAME + r"\s+(?:been|gone)\b",
    re.IGNORECASE,
)


def last_seen_note(own_words: str, last_seen: dict, now: float) -> str:
    """The note for a question about when someone she knows last spoke, or "".

    `last_seen`: display name -> the last time that person posted or spoke to her. Only a
    name she knows gets a note, so an unrelated word cannot be taken for one.
    """
    import datetime
    m = _LAST_SEEN_ASK.search(own_words or "")
    if not m or not last_seen:
        return ""
    asked = next(g for g in m.groups() if g).lower()
    known = {name.lower(): (name, ts) for name, ts in last_seen.items() if name}
    hit = known.get(asked) or next(
        (v for k, v in known.items() if len(asked) >= 4 and k.startswith(asked)), None)
    if hit is None:
        return ""
    name, ts = hit
    days = int((now - ts) // 86400)
    when = datetime.datetime.fromtimestamp(ts).strftime("%A %d %B").replace(" 0", " ")
    ago = "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"
    return (f"[what you know: {name}'s last message was on {when} ({ago}). you don't have "
            f"what they said then, so don't make it up.]")


# Asked what her name means, she says it is only a name; the rule that says
# otherwise sits in the CORE RULES, where she passes over it. The note has to read as the
# answer: put as a plain fact, she takes it for something she was just told.
_HER_NAME = r"(?:kaia|k\.?a\.?i\.?a\.?|(?:your|ur)\s+name)"
_NAME_ASK = re.compile(
    r"\bwhat(?:['’]?s|\s+(?:does|do|did|is))\s+(?:the\s+name\s+)?" + _HER_NAME
    + r"\s+(?:even\s+|actually\s+|really\s+)?(?:stand(?:s|ing)?\s+for|short\s+for|mean(?:s)?\b(?!\s+(?:by|when|with|to|that)\b))"
    + r"|\bis\s+(?:the\s+name\s+)?" + _HER_NAME + r"\s+(?:an?\s+(?:\w+\s+)?acronym|short\s+for)\b"
    + r"|\b(?:meaning|origin)\s+(?:of|behind)\s+(?:the\s+name\s+)?" + _HER_NAME + r"\b"
    + r"|\bwhy\s+(?:are|were)\s+you\s+(?:called|named)\s+kaia\b"
    + r"|\bwhere\s+(?:does|did)\s+(?:your|ur)\s+name\s+come\s+from\b",
    re.IGNORECASE,
)
NAME_NOTE = ("[the answer to this, which only you know: your name stands for Kaia Artificial Intelligence Agent, and "
             "its K is Kaia again. it has no other meaning.]")

# Asked what somebody writes to her in private, she made it up. What is written
# there never reaches another conversation, so there is nothing for her to tell.
_DMS = r"(?:dms?|pms?|private\s+(?:messages?|chats?|conversations?))"
_PRIVATE_ASK = re.compile(
    r"\b(?:tell(?:s|ing)?|told|sa(?:y|ys|id|ying)|talk(?:s|ed|ing)?|messag(?:e|es|ed|ing)|sen(?:d|ds|t|ding)"
    r"|writ(?:e|es|ing|ten)|wrote|mention(?:s|ed|ing)?|ask(?:s|ed|ing)?|discuss(?:ed|ing)?|going\s+on|been)\b"
    r"[^.!?]{0,60}\b(?:in|via|through|over|by)\s+(?:your\s+|the\s+|ur\s+)?" + _DMS + r"\b"
    r"|\bwhat(?:['’]?s|\s+(?:is|was|did|does|do|has|have))\b[^.!?]{0,40}\b(?:dm(?:s|['’]?d|ed|ing)?|pm['’]?d)\s+(?:you|u|with\s+you)\b"
    r"|\bwhat(?:['’]?s|\s+(?:is|was))\s+in\s+[\w.\-]+['’]?s?\s+" + _DMS + r"\b",
    re.IGNORECASE,
)
_ASKS = re.compile(r"\?|^\W*(?:\w+\W+)?(?:what|who|has|have|did|does|do|is|are|tell|anything)\b", re.IGNORECASE)
_OWN_DMS = re.compile(r"\b(?:did|do|have|can|could|should|if)\s+(?:i|we)\b|\b(?:i|we)(?:['’]ve)?\s+(?:told|said|sent|wrote|dm['’]?d)\b",
                      re.IGNORECASE)
PRIVATE_NOTE = ("[what somebody writes you in private stays with them. nothing of it reached you here, so there is "
                "nothing to pass on, not even what it was about.]")


def name_note(own_words: str) -> str:
    """The note for a question about what her name means, or ""."""
    return NAME_NOTE if _NAME_ASK.search(own_words or "") else ""


def private_note(own_words: str) -> str:
    """The note for a question about what somebody else writes her in private, or ""."""
    text = own_words or ""
    if _PRIVATE_ASK.search(text) and _ASKS.search(text) and not _OWN_DMS.search(text):
        return PRIVATE_NOTE
    return ""


def notes_for(own_words: str, *, has_picture: bool, tried_pictures: bool, given: str,
              history: list = None, last_seen: dict = None, now: float = None,
              said_lately: Optional[list] = None) -> str:
    """Every note this turn needs, joined, or "".

    `tried_pictures`: the pipeline found a picture to load; whether it loaded is
    then the vision path's own note to give. `history`: the turns before this one.
    `last_seen`: display name -> when that person last posted or spoke to her.
    `said_lately`: the channel's turns as kept, for what she has already told;
    `history` is what is shown, and an old answer may have been left out of it.
    """
    import time
    notes = [quote_note(own_words, given), name_note(own_words), private_note(own_words)]
    if not tried_pictures:
        notes.append(picture_note(own_words, has_picture, shared_recently(history)))
    notes.append(last_seen_note(own_words, last_seen or {}, time.time() if now is None else now))
    try:
        from utils.core import kaia_day
        told = " ".join(str(m.get("content", "")) for m in said_lately or history or []
                        if m.get("role") == "assistant")
        notes.append(kaia_day.status_note(own_words, now, told))
    except Exception:
        pass
    try:
        from utils.core import kaia_reading
        notes.append(kaia_reading.note(own_words))
    except Exception:
        pass
    try:
        from utils.core import kaia_home
        notes.append(kaia_home.home_note(own_words))
    except Exception:
        pass
    return "\n".join(n for n in notes if n)
