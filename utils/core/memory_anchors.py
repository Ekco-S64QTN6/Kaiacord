"""
Episodic Memory Anchors
=======================

Thematic tags extracted from dream processing that enable deep associative
callbacks. When a future conversation touches the same theme, the anchor
is injected as a system prompt hint — creating the illusion of deep
associative memory beyond raw keyword RAG retrieval.

Storage: memory/anchors.json — list of anchor dicts
Cap: 100 anchors max, the weakest (after decay) evicted first
Decay: weight reduces by 0.1 per 30 days
Writes: atomic, and every read-modify-write holds one lock — the dream engine
saves anchors on a worker thread while chat turns update access counts.
"""

import json
import os
import re
import threading
import time
from typing import Any, Optional, List, Dict

from utils.core import private_turn
from utils.core.atomic_write import write_atomic
from utils.core.written_style import breaks_off, whole_sentences
from utils.infrastructure.logging.kaia_logger import log_debug, log_info, log_warning
from utils.infrastructure.logging.swallowed import swallowed

ANCHORS_PATH = os.path.join("memory", "anchors.json")
MAX_ANCHORS = 100
DECAY_RATE = 0.1        # weight reduction per 30-day period
DECAY_PERIOD = 30 * 86400  # 30 days in seconds
MATCH_THRESHOLD = 0.15  # minimum overlap score to trigger injection
MIN_OVERLAP = 2         # distinct content words the message and anchor share
# Eviction takes old, rarely recalled anchors first, then new ones; old ones
# she keeps recalling go last, so a memory that keeps coming up survives long
# enough to fade (see _evict).
PROTECT_NEW_S = 14 * 86400
RECALLED = 2           # recalls that make an anchor worth keeping as it fades
#: Anchors tied to nobody are thoughts a dream left, several a night. Past this
#: many, the oldest goes first, so they can't crowd out what happened with people.
THOUGHTS_MAX = 40
FADED_BELOW = 0.4       # effective weight under which a recalled anchor is half-remembered

_lock = threading.RLock()

# Common stop words stripped before overlap matching
_STOP_WORDS = frozenset({
    'the', 'a', 'an', 'is', 'are', 'was', 'were', 'do', 'does', 'did',
    'i', 'you', 'we', 'they', 'it', 'to', 'of', 'in', 'for', 'on',
    'with', 'at', 'by', 'and', 'or', 'but', 'not', 'what', 'how',
    'why', 'when', 'where', 'who', 'that', 'this', 'my', 'your', 'me',
    'be', 'have', 'has', 'had', 'about', 'just', 'like', 'think',
    'know', 'really', 'so', 'can', 'been', 'some', 'would', 'could',
    'should', 'will', 'if', 'then', 'than', 'too', 'very', 'much',
})


def _load_anchors(strict: bool = False) -> List[Dict]:
    """Load anchors from disk; [] when there are none. A writer (`strict`) that
    finds the file unreadable sets it aside before starting fresh: saving one
    anchor on top of that [] replaced the other ninety-nine."""
    try:
        if os.path.exists(ANCHORS_PATH) and os.path.getsize(ANCHORS_PATH) > 0:
            with open(ANCHORS_PATH, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
            raise ValueError(f"expected a list, found {type(data).__name__}")
    except Exception as e:
        log_warning(f"Failed to load anchors: {e}")
        if strict:
            from utils.core.atomic_write import set_aside
            log_warning(f"Unreadable anchors kept as {set_aside(ANCHORS_PATH)}")
    return []


def _save_anchors(anchors: List[Dict]) -> bool:
    """Atomically save anchors to disk. False when they were not."""
    try:
        write_atomic(ANCHORS_PATH, json.dumps(anchors, indent=2))
        return True
    except Exception as e:
        log_warning(f"Failed to save anchors: {e}")
        return False


_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def _tokenize(text: str) -> set:
    """Meaningful words, stop words removed.

    Words, not whitespace runs: splitting on spaces kept the punctuation, so
    "points." in an anchor never met "points" in a message, and a theme like
    "systems_awareness" was one token nothing could match.
    """
    words = _WORD.findall((text or "").lower().replace("\u2019", "'").replace("_", " "))
    # Contractions and short words are function words whatever the list says.
    return {w for w in words if len(w) >= 4 and "'" not in w} - _STOP_WORDS


def _anchor_words(anchor: Dict) -> set:
    return _tokenize(f"{anchor.get('theme', '')} {anchor.get('anchor_text', '')}")


def _apply_decay(anchors: List[Dict]) -> List[Dict]:
    """Apply time-based weight decay and prune dead anchors.
    
    Salient anchors decay slower to preserve important relational memories.
    Includes access-reinforcement heuristics (Item 8).
    """
    now = time.time()
    live = []
    for a in anchors:
        # An old theme that says something new is as old as what it says now.
        created = a.get('reworded_at') or a.get('created_at', now)
        age_periods = (now - created) / DECAY_PERIOD
        
        # Access count reinforcement: each access boosts weight by +0.05 (capped at 1.0)
        access_count = a.get('access_count', 0)
        base_weight = min(1.0, a.get('weight', 0.5) + (0.05 * access_count))
        
        # Double decay if anchor is older than 30 days and has never been accessed
        age_seconds = now - created
        if access_count == 0 and age_seconds > 30 * 86400:
            decay_rate = DECAY_RATE * 2.0
        else:
            decay_rate = DECAY_RATE
            
        # Salience-modulated decay multiplier: high salience = slower decay
        salience = a.get('salience', 0.5)
        decay_mult = max(0.2, 1.5 - salience)
        
        decayed_weight = base_weight - (decay_rate * age_periods * decay_mult)
        if decayed_weight > 0:
            a['effective_weight'] = max(0.05, decayed_weight)
            live.append(a)
    return live


def save_anchor(
    user_id: Optional[str],
    theme: str,
    anchor_text: str,
    weight: float = 0.7,
    user_name: Optional[str] = None,
    salience: float = 0.5,
    kind: Optional[str] = None,
    happened_at: Optional[float] = None,
    said: Optional[Dict] = None,
    from_talk: bool = False,
) -> Optional[str]:
    """Save a new thematic anchor extracted from dream processing. Returns
    "formed", "updated" (same theme and person: the anchor there now says this)
    or None if nothing was kept: no text, a text that breaks off, or a save that
    failed (which warns).

    Args:
        user_id: The user this anchor is associated with (or None for general).
        theme: Short thematic label (e.g., "career_frustration", "ai_ethics").
        anchor_text: The concrete memory snippet (e.g., "feeling stuck at work").
        weight: Initial importance weight (0.0-1.0).
        user_name: Human-readable name for prompt injection.
        salience: Emotional importance factor (0.0-1.0) to modulate decay speed.
        kind: "episode" for something that happened with the person
            (`kaia_episodes`); None for a dream's thematic anchor.
        happened_at: When an episode happened, for how she places it in time.
        said: The line an episode rests on, {"who", "at", "quote"}.
        from_talk: It came of people talking to her, and stays where they did.
    """
    if not theme or not anchor_text:
        return None

    # The dream engine's salience is an open-ended triage score (0.5 for
    # reading, 1.0 and up for user logs); decay wants 0–1.
    salience = max(0.0, min(1.0, float(salience)))
    theme = theme.lower().strip()
    anchor_text = whole_sentences(anchor_text, 200)
    if breaks_off(anchor_text):
        log_info(f"⚓ Anchor not kept: it breaks off ({anchor_text[-40:]!r})")
        return None

    with _lock:
        anchors = _load_anchors(strict=True)

        # Keep dream reflections separate from dated episodes, even on the
        # same theme. Only an episode can supply the facts and time of one.
        for existing in anchors:
            if (existing.get('theme', '').lower() == theme
                    and existing.get('user_id') == user_id and existing.get('kind') == kind
                    and _same_event(existing, happened_at)):
                if existing.get('anchor_text') != anchor_text:
                    existing['reworded_at'], existing['access_count'] = time.time(), 0
                existing['anchor_text'] = anchor_text
                existing['from_talk'] = from_talk or kind == "episode"
                existing['weight'] = weight
                existing['salience'] = salience
                existing['updated_at'] = time.time()
                existing['keywords'] = sorted(_tokenize(f"{theme} {anchor_text}"))
                if user_name:
                    existing['user_name'] = user_name
                if kind:
                    existing['kind'] = kind
                if happened_at:
                    existing['happened_at'] = float(happened_at)
                if said:
                    existing['said'] = said
                if not _save_anchors(anchors):
                    return None
                log_debug(f"Updated existing anchor: {theme} for user {user_name or user_id}")
                return "updated"

        now = time.time()
        written: Dict[str, Any] = {
            'theme': theme,
            'anchor_text': anchor_text,
            'user_id': user_id,
            'user_name': user_name,
            'weight': weight,
            'salience': salience,
            'created_at': now,
            'updated_at': now,
            'keywords': sorted(_tokenize(f"{theme} {anchor_text}")),
            'from_talk': from_talk or kind == "episode",
        }
        if kind:
            written['kind'] = kind
        if happened_at:
            written['happened_at'] = float(happened_at)
        if said:
            written['said'] = said
        anchors.append(written)

        if len(anchors) > MAX_ANCHORS:
            anchors = _evict(_apply_decay(anchors), now, keep=written)

        if not _save_anchors(anchors):
            return None
    log_debug(f"Saved new anchor: {theme} for user {user_name or user_id}")
    return "formed"


def _same_event(anchor: Dict, happened_at: Optional[float]) -> bool:
    """Two dated episodes on one theme are one event only within a day of each
    other: talking about books again a month later is another evening."""
    before = anchor.get('happened_at')
    return not (before and happened_at) or abs(float(before) - float(happened_at)) < 86400


def _evict(anchors: List[Dict], now: float, keep: Optional[Dict] = None) -> List[Dict]:
    """Down to MAX_ANCHORS. While more than THOUGHTS_MAX belong to nobody, the
    oldest of those; then, in this order: old anchors she has rarely
    recalled, then new ones, weakest first; old ones she keeps recalling go
    last of all. Never `keep`, the one being written: once every old anchor had
    been recalled, a new anchor about something she read was the weakest in the
    store and was removed as it was added.

    Evicting the weakest outright turned the store over every two weeks —
    the oldest of 100 was 16 days old against a 30-day decay period — so no
    anchor ever lived long enough to fade, and faded recall could not happen.
    """
    excess = len(anchors) - MAX_ANCHORS
    if excess <= 0:
        return anchors
    weight = lambda a: a.get('effective_weight', 0)
    is_old = lambda a: now - a.get('created_at', now) >= PROTECT_NEW_S
    recalled = lambda a: a.get('access_count', 0) >= RECALLED
    order = (sorted([a for a in anchors if is_old(a) and not recalled(a)], key=weight)
             + sorted([a for a in anchors if not is_old(a)], key=weight)
             + sorted([a for a in anchors if is_old(a) and recalled(a)], key=weight))
    thoughts = sorted((a for a in anchors if not a.get('user_id')), key=lambda a: a.get('created_at', now))
    passing = thoughts[:max(0, len(thoughts) - THOUGHTS_MAX)]
    first = {id(a) for a in passing}
    order = [a for a in passing + [a for a in order if id(a) not in first] if a is not keep]
    drop = {id(a) for a in order[:excess]}
    return [a for a in anchors if id(a) not in drop]


def _named(text: str):
    try:
        from utils.core.relationship_manager import named_user
        return named_user(text)
    except Exception as _lost:
        swallowed(_lost)
        return None


def find_matching_anchors(
    message_text: str,
    user_id: Optional[str] = None,
    max_results: int = 2,
) -> List[Dict]:
    """Find anchors that thematically match the current message.

    Uses keyword overlap scoring with stop-word filtering.
    Boosts score for anchors tied to the current user.

    Args:
        message_text: The user's current message content.
        user_id: The current user's ID (for user-specific boosting).
        max_results: Maximum number of matching anchors to return.

    Returns:
        List of matching anchor dicts, sorted by score descending.
    """
    message_words = _tokenize(message_text)
    if len(message_words) < 2:
        return []

    with _lock:
        anchors = _load_anchors(strict=True)       # this path saves access counts
        if not anchors:
            return []
        anchors = _apply_decay(anchors)

        scored = []
        for anchor in anchors:
            # Always from the text: stored keyword lists predate the tokenizer
            # fix and were an arbitrary 20 of a set, punctuation included.
            anchor_keywords = _anchor_words(anchor)
            overlap = message_words & anchor_keywords
            # One shared word is coincidence: against a six-word anchor it
            # cleared the threshold alone. And the message has to touch what
            # the anchor is *about* — two filler words ("being", "little")
            # shared with its text matched a tenth of all chat.
            if len(overlap) < MIN_OVERLAP or not (overlap & _tokenize(anchor.get('theme', ''))):
                continue
            # A global anchor that names someone is about them; recalled
            # while she talks to someone else, it is gossip.
            if not anchor.get('user_id'):
                named = _named(anchor.get('anchor_text', ''))
                if named and named[0] != str(user_id):
                    continue
            # Nor is one tied to someone else: "you remember Starkind talking
            # about…" belongs in a conversation with Starkind.
            elif user_id is not None and str(anchor.get('user_id')) != str(user_id):
                continue

            # Share of the anchor's words the message touches
            score = len(overlap) / max(len(anchor_keywords), 1)
            if user_id and anchor.get('user_id') == str(user_id):
                score *= 1.5
            score *= anchor.get('effective_weight', anchor.get('weight', 0.5))

            if score >= MATCH_THRESHOLD:
                scored.append((score, anchor))

        scored.sort(key=lambda x: x[0], reverse=True)
        results = [anchor for _, anchor in scored[:max_results]]
        if results and not private_turn.active():
            # The matched dicts are elements of `anchors`, so this updates
            # what is saved. Decay has also dropped anchors whose weight ran
            # out; saving here is what prunes them.
            for matched in results:
                matched['access_count'] = matched.get('access_count', 0) + 1
            _save_anchors(anchors)

    return results


def format_anchor_injection(anchor: Dict) -> str:
    """Format an anchor match for system prompt injection.

    Returns a bracketed directive that guides Kaia to make an
    associative callback without forcing it.
    """
    theme = (anchor.get('theme') or 'something').replace('_', ' ')
    text = anchor.get('anchor_text', '')
    user_name = anchor.get('user_name')
    # When its text was last written: an updated anchor carries new words.
    # An episode is placed by when it happened.
    created = (anchor.get('happened_at') or anchor.get('updated_at')
               or anchor.get('created_at', time.time()))

    # Human-readable time delta
    days_ago = int((time.time() - created) / 86400)
    if days_ago < 1:
        time_ref = "earlier today"
    elif days_ago == 1:
        time_ref = "yesterday"
    elif days_ago < 7:
        time_ref = "a few days ago"
    elif days_ago < 30:
        time_ref = "a couple weeks ago"
    else:
        time_ref = f"about {days_ago // 30} month{'s' if days_ago > 60 else ''} ago"

    # Faded: an old anchor she has let go of. Only a fragment is offered, so
    # what she says is the half-memory, not a reconstruction of the rest.
    if anchor.get('effective_weight', 1.0) < FADED_BELOW:
        words = text.split()
        fragment = " ".join(words[:6]) + ("…" if len(words) > 6 else "")
        who = f" with {user_name}" if user_name else ""
        return (
            f"[faded memory: something about {theme}{who}, {time_ref}. most of it is gone — "
            f"all that's left is \"{fragment}\". if it connects, say it the way a person half-remembers "
            f"something, and don't fill in the rest.]"
        )

    if anchor.get('kind') == 'episode':
        if days_ago < 7:
            try:
                from utils.core.kaia_day import when
                time_ref = when(created)
            except Exception as _lost:
                swallowed(_lost)
        return (
            f"[something that happened {time_ref}: \"{text.rstrip('.')}\". if it connects to what "
            f"they're saying now, you can bring it up. don't force it.]"
        )

    # Most anchors come from dreams about reading, not about a person, and
    # have no user. Those printed "you remember None talking about ...".
    if user_name:
        return (
            f"[memory anchor: you remember {user_name} talking about {theme} "
            f"{time_ref} — \"{text}\". if it connects to what they're saying now, "
            f"reference it naturally. don't force it.]"
        )
    return (
        f"[memory anchor: {time_ref} you were thinking about {theme} — "
        f"\"{text}\". if it connects to what they're saying now, "
        f"reference it naturally. don't force it.]"
    )
