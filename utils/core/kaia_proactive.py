"""
Proactive Conversation Initiation
==================================

Kaia occasionally speaks first — triggered by knowledge ingestion, user
absence, dream insights, personal memories, mood reflections, or belief
musings. Heavily rate-limited to avoid annoyance.

Whether an opener may go out at all — the daily limit, the gap, the posting
hours — is the shared unprompted gate's decision (utils/core/unprompted.py),
the same allowance the quip, the observation digest and the monologue draw on.
What stays here is what is particular to starting a conversation:

- Only post in channels where Kaia has recently been active
- The desire gate: she initiates when she wants to, not because a timer elapsed
- Natural, casual openers — never pushy
- Topic diversity: no same source type twice in a row,
  no source type more than 3× in last 10 messages
"""

import asyncio
from difflib import SequenceMatcher
import glob
import hashlib
import json
import re
import os
import threading
import time
import uuid
import secrets
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Tuple

from utils.infrastructure.logging.kaia_logger import (
    log_debug, log_info, log_warning, log_success,
)
from utils.infrastructure.logging.swallowed import swallowed
from utils.core import chat_turns
from utils.core.kaia_day import when
from utils.core.sanitizer import excerpt, user_authored_text
from utils.core.spoken import about_something_shown, spoken
from utils.infrastructure.system.messaging import is_discord_channel_id
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

# The daily limit, the gap and the posting hours are the shared unprompted
# allowance's — see utils/core/unprompted.py and `unprompted:` in config.
ABSENCE_THRESHOLD_DAYS = 3  # User must be gone this long to trigger
ABSENCE_RETRY_S = 12 * 3600   # a check-in whose draft was thrown away is tried again after this
#: Somebody not seen for this long is not brought up in front of everyone else:
#: to half the channel it is gossip about a name they don't know.
AROUND_DAYS = 14

# ── Diversity Constants ─────────────────────────────────────────────
DIVERSITY_LOG_PATH = os.path.join("memory", "proactive_topics.json")
#: What people said longer ago than this is not what the channel is talking about.
LATELY_S = 12 * 3600


def what_started(line: str, channel_id=None) -> str:
    """What one of her openers was about, for the turn that answers it: who said the
    thing she brought up, when, and in what words. "" when `line` is none of them."""
    want = " ".join((line or "").lower().split())
    if len(want) < 12:
        return ""
    try:
        with open(DIVERSITY_LOG_PATH, encoding="utf-8") as f:
            history = json.load(f).get("history", [])
    except (OSError, ValueError, AttributeError):
        return ""
    for entry in reversed(history):
        said = " ".join(str(entry.get("summary") or "").lower().split())
        if entry.get("started_from") and said and (want in said or said in want) \
                and (channel_id is None or str(entry.get("channel_id")) == str(channel_id)):
            return str(entry["started_from"])
    return ""
MAX_DIVERSITY_HISTORY = 10
MAX_SAME_SOURCE_IN_WINDOW = 3  # No source type more than 3× in last 10
MAX_OWN_IN_WINDOW = 3          # Nor her own musings together (OWN_SOURCES)
#: Openers kept, about two weeks of them: what `was_content_broadcast` can look back on.
MAX_RECENT_MESSAGES = 300
OPENER_DEDUPE_WINDOW_SECONDS = 60 * 60
OPENER_DEDUPE_SIMILARITY = 0.88


def _opener_signature(message: str) -> str:
    """Normalised opening-text signature for cross-source broadcast comparison.

    Take the first lexical words across sentence boundaries. This avoids
    splitting on abbreviation periods (Dr., e.g., initials) and makes a short
    generic preface insufficient to hide the distinct observation that follows.
    """
    text = (message or "").strip()
    if not text:
        return ""
    words = re.findall(r"[a-z0-9]+", text.casefold())
    return " ".join(words[:16])


#: Sources that share the diversity log for duplicate checks but are not openers.
_BROADCAST_ONLY_SOURCES = frozenset({"monologue", "observation"})


def _is_broadcast_only(entry: dict) -> bool:
    """A logged post that is not a proactive opener (marked, or written before the marker)."""
    return bool(entry.get("broadcast_only")) or entry.get("source") in _BROADCAST_ONLY_SOURCES


def _opener_signatures_match(left: str, right: str) -> bool:
    """Exact-match short signatures; fuzzy-match substantive opening phrases."""
    if not left or not right:
        return False
    if left == right:
        return True
    if min(len(left), len(right)) < 28:
        return False
    return SequenceMatcher(None, left, right, autojunk=False).ratio() >= OPENER_DEDUPE_SIMILARITY

# ── Source Weights ──────────────────────────────────────────────────
# Higher weight = more likely to be selected.
# Conversation-grounded sources are heavily favored over generic ones
# to avoid cookie-cutter "AI social media post" vibes. People answer an opener
# about something they said far more than a musing of hers: read
# memory/post_answers.jsonl by `about` before changing one.
SOURCE_WEIGHTS = {
    "conversation_followup": 35,  # Follow-up on recent channel conversations
    "personal_memory": 40,       # Callback to specific user interactions
    "overheard": 20,             # Reaction to overheard conversation themes
    "belief_musing": 8,          # Musing on a formed belief
    "anchor_callback": 15,       # Episodic memory callback
    "dream_echo": 10,            # Growth event / belief revision echo
    "private_thought": 20,       # A dream or monologue thought about someone who is here
    "knowledge": 8,              # Recent ingestion reference (deprioritized)
    "mood_reflection": 4,        # Mood-driven idle thought (deprioritized)
    "own_experience": 12,        # Something she really did (kaia_day)
}
#: Her own musings. People seldom answer one, and each has only its own limit, so
#: five kinds of them came to half of what she said. Together they get
#: MAX_OWN_IN_WINDOW, while there is anything about somebody to say instead.
OWN_SOURCES = frozenset({"belief_musing", "dream_echo", "mood_reflection", "knowledge", "own_experience"})


def _content_id(kind: str, text) -> str:
    """What a memory, a belief or a quoted line is called in the diversity log, by its own words."""
    return f"{kind}:{hashlib.sha1(str(text or '').encode()).hexdigest()[:10]}"


def build_digest_content_id(timestamp) -> str:
    """Stable dedup key for an observation-digest entry.

    Shared by the proactive engine and the digest broadcast in
    background_tasks so both write and check the same identifier.
    """
    try:
        return f"obs_digest:{float(timestamp):.0f}"
    except (TypeError, ValueError):
        return ""


#: The digest's writer and the post that airs one both rewrite the file.
_digest_lock = threading.Lock()
DIGEST_DAYS, DIGESTS_KEPT = 7, 5


def add_digest(entry: dict, path=os.path.join("memory", "observation_digest.json")) -> None:
    """Keep one more observation digest beside the last week's few."""
    from utils.core.atomic_write import read_json_store, write_atomic
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with _digest_lock:
        history = read_json_store(path, [], kind=list, label="observation digest history")
        cutoff = time.time() - DIGEST_DAYS * 86400
        history = [e for e in history if isinstance(e, dict) and e.get("timestamp", 0) > cutoff] + [entry]
        write_atomic(path, json.dumps(history[-DIGESTS_KEPT:], indent=4))


def mark_digest_broadcast(content_id: str) -> None:
    """Flag the observation-digest entry behind `content_id` as aired.

    Best-effort and atomic: the diversity log is still the authoritative
    dedup record, this just makes the digest file self-describing.
    """
    if not content_id or not content_id.startswith("obs_digest:"):
        return
    with _digest_lock:
        _mark_digest_broadcast_locked(content_id)


def _mark_digest_broadcast_locked(content_id: str) -> None:
    try:
        digest_path = os.path.join("memory", "observation_digest.json")
        if not os.path.exists(digest_path):
            return
        with open(digest_path, "r", encoding="utf-8") as f:
            history = json.load(f)
        changed = False
        for entry in history:
            if not isinstance(entry, dict):
                continue
            if build_digest_content_id(entry.get("timestamp", 0)) == content_id:
                if not entry.get("broadcast"):
                    entry["broadcast"] = True
                    changed = True
                break
        if not changed:
            return
        from utils.core.atomic_write import write_atomic
        write_atomic(digest_path, json.dumps(history, indent=4))
    except Exception as e:
        swallowed(e)


def _last_word(people: dict, name: Optional[str] = "", user_id=None) -> Optional[float]:
    """When a person last spoke to her or posted; None for someone she has no record of."""
    rel = people.get(str(user_id)) if user_id else None
    if rel is None and name:
        rel = next((r for r in people.values() if _same_person(r.get("display_name", ""), name)), None)
    if not isinstance(rel, dict):
        return None
    return max(float(rel.get("last_seen") or 0), float(rel.get("last_posted") or 0))


def is_around(bot_state, name: str = "", user_id=None, now: Optional[float] = None) -> bool:
    """Whether a person has spoken or posted in the last `AROUND_DAYS`. Someone
    she has no record of is not around; with no record at all, nobody is judged."""
    people = getattr(bot_state, "relationships", None)
    if not isinstance(people, dict) or not people:
        return True
    seen = _last_word(people, name, user_id)
    return seen is not None and (time.time() if now is None else now) - seen <= AROUND_DAYS * 86400


def awaiting(bot_state, name: Optional[str], history: list) -> bool:
    """Whether her last opener to this person is still unanswered: they have said
    nothing since. Saying another thing to them then is talking at somebody."""
    people = getattr(bot_state, "relationships", None)
    to_them = [float(h.get("timestamp") or 0) for h in history if name and _same_person(h.get("to", ""), name)]
    if not to_them or not isinstance(people, dict):
        return False
    seen = _last_word(people, name)
    return seen is not None and max(to_them) > seen


def _same_person(a: str, b: str) -> bool:
    """Whole-name match; log folders spell spaces as underscores. "Al" is not "Alice"."""
    norm = lambda n: " ".join((n or "").replace("_", " ").split()).casefold()
    return bool(norm(a)) and norm(a) == norm(b)


@dataclass
class ProactiveTrigger:
    """A resolved trigger that should produce a proactive message."""
    trigger_type: str  # "absence", "knowledge", "dream_echo", etc.
    channel_id: int
    context: str       # Brief context for the LLM prompt
    target_user: Optional[str] = None  # Display name, if user-specific
    source_category: str = ""  # For diversity tracking
    content_id: str = ""  # Specific content identifier for dedup (e.g. filename)
    #: It came of what people said to her, so it is for the server and not her public feeds.
    from_talk: bool = False


_SAYS_YOU = re.compile(r"\b(?:you|your|yours|you['\u2019](?:re|ve|d|ll))\b", re.IGNORECASE)


_DREAMT = re.compile(r"^dream_|kaia_reflection|Consolidated Dream Reflection|Internal Reflection|# Dream Reflection")


def _answered(answer: Optional[str]) -> str:
    """What came of a line she is about to bring up. Given the line alone she took a
    question she had answered for one she never did."""
    said = excerpt(answer or "", 300)
    return f" You answered: \"{said}\"" if said else " It was said to the room, not to you."


_NEWS_ITEM = re.compile(r"(?m)^- (.+)$")


def _fragment(filename: str, limit: int = 300, kb: str = "knowledge_base") -> str:
    """Something a document she read says, in whole sentences: one story of a news
    brief or a tech digest, the summary of anything else. "" when there is no more
    to go on than its title.

    The start of the file will not do: a brief opens on its headlines run together
    and cut off, and the end of one was told as part of the next."""
    from utils.core.frontmatter import parse_frontmatter
    from utils.core.written_style import whole_sentences
    path = next((p for p in Path(kb).rglob(glob.escape(filename))
                 if not any(part.startswith((".", "_")) for part in p.relative_to(kb).parts)), None)
    if path is None:
        return ""
    meta, body = parse_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
    if re.match(r"(?:news_brief|tech_digest)_\d", filename):
        stories = []
        for item in _NEWS_ITEM.findall(body):
            # "- Headline. What it is about. - *Source*", "- **Title** — what it is · [Source: …](…)"
            item = re.split(r"\s+·\s+\[?Source:|\s+-\s+\*[^*]+\*\s*$", item)[0].replace("**", "")
            if len(item) > 40 and "Highly discussed item" not in item:
                stories.append(item.strip())
        return whole_sentences(secrets.choice(stories), limit) if stories else ""
    words = lambda t: set(re.findall(r"\w+", str(t or "").lower()))
    title = words((meta or {}).get("title")) | words(filename)
    sentences = re.split(r"(?<=[.!?])\s+", " ".join(str((meta or {}).get("summary") or "").split()))
    while sentences and len(words(sentences[0]) - title) < 6:       # the title over again
        sentences.pop(0)
    return whole_sentences(" ".join(sentences), limit)


def _something_read(entry) -> bool:
    """Whether a recent ingestion is something she read: not a dream of hers or
    a profile (both are indexed through the same path), and not old news, which
    comes round again when it is archived."""
    from utils.social.social_response_generator import _stale_news
    name = entry.get("filename", "") if isinstance(entry, dict) else str(entry)
    snippet = entry.get("snippet", "") if isinstance(entry, dict) else ""
    return bool(name) and name not in ("user_profile.md", "README.md") \
        and not _DREAMT.search(name) and not _DREAMT.search(snippet) and not _stale_news(name)


def addressed_to(message: str, name: Optional[str]) -> str:
    """A post written to one person has to say who it is for. The model usually
    opens on the name, and `harden` takes a leading name off any reply ("been
    quiet without you around." and "your phrasing lately has felt different."
    went to the channel addressed to nobody, and somebody else answered), so
    this runs after the filters."""
    if not message or not name:
        return message
    first = name.split()[0]
    said = re.findall(r"\w+", message.lower())
    if name.lower() in message.lower() or (len(first) > 2 and first.lower() in said):
        return message
    return f"{name.lower()}, {message}"


def time_of_day(now: datetime) -> str:
    """The hour as she would say it, and the sky at her window when it is
    known (`kaia_surroundings`): her openers set a scene, and the one they
    were given said "morning" at two in the morning and nothing of the weather."""
    hour = now.hour
    when = ("it's the middle of the night" if hour < 5 else "it's morning" if hour < 12
            else "it's afternoon" if hour < 17 else "it's evening" if hour < 22 else "it's late at night")
    try:
        from utils.core import kaia_surroundings
        outside = kaia_surroundings.weather_line(now.timestamp())
    except Exception as _lost:
        swallowed(_lost)
        outside = ""
    return f"{when} ({now.strftime('%-I:%M %p').lower()}); {outside}" if outside else \
        f"{when} ({now.strftime('%-I:%M %p').lower()})"


class ProactiveEngine:
    """Evaluates trigger conditions and generates proactive conversation starters."""

    # Why the last evaluate_triggers() call declined, for the task to log.
    last_skip_reason: "str | None" = None

    # ── Time & Rate Checks ──────────────────────────────────────────

    def _is_within_hours(self) -> bool:
        """Inside the shared posting window (`unprompted.respect_quiet_hours`)."""
        from utils.core import unprompted
        return unprompted.within_hours()

    def was_content_broadcast(self, content_id: str) -> bool:
        """True if a proactive message carrying this content_id was already sent.

        The diversity log is the single source of truth for what has actually
        reached chat, so both the random proactive path and the direct
        observation-digest broadcast can dedupe against the same record.
        """
        return bool(content_id) and content_id in self._broadcast_ids()

    def _broadcast_ids(self) -> set:
        """The content_id of everything in the diversity log, for a source choosing among many."""
        return {h.get("content_id") for h in self._load_diversity_log() if isinstance(h, dict) and h.get("content_id")}

    def has_recent_duplicate_opener(
        self, message: str, channel_id: int, now: Optional[float] = None
    ) -> bool:
        """Whether this channel received a materially identical opener recently.

        This is separate from source-category diversity: two different trigger
        types can produce the same words. Old log entries without a channel ID
        are compared conservatively for backward compatibility.
        """
        signature = _opener_signature(message)
        if not signature:
            return False
        now = time.time() if now is None else float(now)
        for entry in reversed(self._load_diversity_log()):
            try:
                sent_at = float(entry.get("timestamp", 0))
            except (TypeError, ValueError):
                continue
            if now - sent_at > OPENER_DEDUPE_WINDOW_SECONDS:
                break
            if sent_at > now:
                continue
            previous_channel = entry.get("channel_id")
            if previous_channel is not None and str(previous_channel) != str(channel_id):
                continue
            previous = _opener_signature(entry.get("summary", ""))
            if _opener_signatures_match(signature, previous):
                return True
        return False

    def _is_rate_limited(self, bot_state) -> bool:
        """Has the shared unprompted allowance run out for now?

        Checked before anything is generated, so a closed gate costs no model
        call. `last_limit_detail` names which limit it was.
        """
        from utils.core import unprompted
        ok, why = unprompted.gate(bot_state, "proactive", waiting_ok=True)
        self.last_limit_detail = "" if ok else why
        return not ok

    def _find_active_channel(self, bot_state) -> Optional[int]:
        """Find the most recently active channel where Kaia has spoken."""
        if not bot_state.channel_last_activity:
            return None

        now = time.time()
        candidates = [
            (ch_id, ts) for ch_id, ts in bot_state.channel_last_activity.items()
            if now - ts < 86400  # Active in last 24h
        ]
        if not candidates:
            self.last_skip_reason = "no channel active in the last 24 h"
            return None

        candidates.sort(key=lambda x: x[1], reverse=True)
        return candidates[0][0]

    # ── Diversity Log ───────────────────────────────────────────────

    def _load_diversity_log(self) -> list:
        """Load the proactive topic diversity history."""
        try:
            from utils.core.atomic_write import read_json_store
            # One that cannot be read is kept beside the new one, not written over.
            data = read_json_store(DIVERSITY_LOG_PATH, {}, kind=dict, label="openers history")
            return data.get('history') or []
        except Exception as _lost:
            swallowed(_lost)
        return []

    def pass_over(self, trigger) -> None:
        """Nothing came of this trigger. A check-in stands before every other source, so
        one whose draft is thrown away waits a while and lets the others speak."""
        if getattr(trigger, "trigger_type", "") == "absence":
            self._passed_over = {**getattr(self, "_passed_over", {}), trigger.content_id: time.time()}

    def _save_diversity_log(self, history: list) -> None:
        """Atomically save the diversity log."""
        try:
            os.makedirs(os.path.dirname(DIVERSITY_LOG_PATH), exist_ok=True)
            from utils.core.atomic_write import write_atomic
            write_atomic(DIVERSITY_LOG_PATH, json.dumps({"history": history[-MAX_RECENT_MESSAGES:]}, indent=2))
        except Exception as e:
            swallowed(e)

    def _is_source_allowed(self, source_type: str, history: list) -> bool:
        """Check if a source type passes diversity constraints."""
        if not history:
            return True

        # No same source twice in a row
        if history[-1].get('source') == source_type:
            return False

        # No source more than MAX_SAME_SOURCE_IN_WINDOW times in window
        recent_sources = [h.get('source') for h in history[-MAX_DIVERSITY_HISTORY:]]
        if recent_sources.count(source_type) >= MAX_SAME_SOURCE_IN_WINDOW:
            return False

        return True

    # ── Source Gathering ────────────────────────────────────────────

    def _check_absence(self, bot_state) -> Optional[ProactiveTrigger]:
        """Check if any familiar user has been absent long enough."""
        try:
            now = time.time()
            channel_id = self._find_active_channel(bot_state)
            if not channel_id:
                return None

            for user_id, rel in bot_state.relationships.items():
                if str(user_id).startswith('social_'):
                    continue                      # somebody on another platform is not here to be missed
                count = rel.get('interaction_count', 0)
                # Posting where she can see it is being around, spoken to or not.
                last_seen = max(rel.get('last_seen') or 0, rel.get('last_posted') or 0)
                if count >= 25 and last_seen > 0:
                    days_absent = (now - last_seen) / 86400
                    if days_absent >= ABSENCE_THRESHOLD_DAYS:
                        # One check-in per absence: it re-arms only when they
                        # are seen again, never on a timer while they stay away.
                        tried = getattr(self, "_passed_over", {}).get(f"absence:{user_id}", 0)
                        if (rel.get('last_proactive_checkin') or 0) < last_seen and now - tried > ABSENCE_RETRY_S:
                            user_name = rel.get('display_name') or f'user {user_id[-4:]}'
                            return ProactiveTrigger(
                                trigger_type="absence",
                                channel_id=channel_id,
                                context=(
                                    f"{user_name} hasn't been around for "
                                    f"{int(days_absent)} days. You've had "
                                    f"{count} conversations with them."
                                ),
                                target_user=user_name,
                                source_category="absence",
                                # The cooldown is stamped by id. A user with no
                                # display name is named "user 1234" above, which
                                # matched no relationship, so it was never set.
                                content_id=f"absence:{user_id}",
                            )
        except Exception as e:
            swallowed(e)
        return None

    def _get_personal_memory(self, bot_state=None) -> Optional[Tuple[str, str]]:
        """Something a person who is around said in the last thirty days, by the
        time on the turn, the nearer the likelier.

        Returns (context_string, source_category) or None.
        """
        try:
            user_logs_dir = Path("knowledge_base") / "user_logs"
            if not user_logs_dir.exists():
                return None

            now = time.time()
            told = self._broadcast_ids()
            said = []
            for user_dir in user_logs_dir.iterdir():
                if not user_dir.is_dir() or user_dir.name.startswith('.'):
                    continue
                # People she has talked with here: not social feeds or her own
                # channel log.
                if user_dir.name.startswith(('social_', 'Kaia-')):
                    continue
                if not is_around(bot_state, user_id=user_dir.name.rsplit('_', 1)[-1], now=now):
                    continue
                turns = chat_turns.recent(user_dir, now - 30 * 86400, now)
                for turn, after in zip(turns, turns[1:] + [None]):
                    if turn.hers or about_something_shown(turn.text) or '[REMEMBER_COMMAND]' in turn.text:
                        continue
                    words = spoken(turn.text)          # something said, not a paste
                    if len(words) > 30 and _content_id("said", words) not in told:
                        answer = after.text if turn.direct and after is not None and after.hers else ""
                        said.append((turn, words, user_dir, answer))
            if not said:
                return None

            # The nearer it is, the likelier: a day old is thirty times a month.
            weights = [int(100 * max(1.0, 31.0 - (now - t.ts) / 86400)) for t, *_ in said]
            pick = secrets.randbelow(sum(weights))
            for weight, (turn, content, user_dir, answer) in zip(weights, said):
                pick -= weight
                if pick < 0:
                    break
            from utils.core.rag_utils import name_now
            display_name = name_now(user_dir)

            context = (
                f"You're thinking about a past conversation with {display_name}. "
                f"{when(turn.ts).capitalize()} they said: \"{excerpt(content, 500)}\"{_answered(answer)}"
                f"\nMention it casually."
            )
            return (context, "personal_memory", _content_id("said", content), display_name)
        except Exception as e:
            swallowed(e)
        return None

    def _get_belief_musing(self) -> Optional[Tuple[str, str, str]]:
        """Pick a random belief she hasn't mused on lately, for idle musing."""
        try:
            from utils.core import beliefs_store
            beliefs = [b for b in beliefs_store.load() if beliefs_store.can_recall(b)
                       and not beliefs_store.not_a_position(b.get('position', ''))]
            told = self._broadcast_ids()
            beliefs = [b for b in beliefs if _content_id("belief", b['position']) not in told]
            if not beliefs:
                return None
            belief = secrets.choice(beliefs)
            topic, position = belief['topic'], belief['position']

            context = (
                f"You've been thinking about your stance on '{topic}'. "
                f"Your current take: \"{position[:200]}\"."
                f"\nShare a thought about it like you've been mulling it over."
            )
            return (context, "belief_musing", _content_id("belief", position))
        except Exception as e:
            swallowed(e)
        return None

    def _get_mood_reflection(self) -> Optional[Tuple[str, str]]:
        """Generate a mood-appropriate idle thought based on emotional state."""
        try:
            from utils.core.kaia_mood import emotional_arc
            v = emotional_arc.valence
            a = emotional_arc.arousal
            e = emotional_arc.social_energy

            # Build a mood-specific topic suggestion
            if v > 0.5 and e > 0.6:
                context = (
                    "You're in a good mood and feeling social. "
                    "Share something positive — a thought about something "
                    "you've enjoyed recently, or something you're looking forward to. "
                    "Keep it warm and genuine."
                )
            elif v > 0.15 and a < 0.35:
                context = (
                    "You're feeling calm and reflective. "
                    "Share a quiet observation — something you noticed, "
                    "a pattern you've been seeing, or a small realization. "
                    "Keep it thoughtful and low-key."
                )
            elif v < -0.15:
                context = (
                    "You're in a subdued mood. "
                    "Share something honest — maybe a frustration, "
                    "something that's been bugging you, or a question "
                    "you don't have an answer to. Keep it real."
                )
            elif e < 0.3:
                context = (
                    "You're socially drained but still present. "
                    "Drop a brief, low-energy observation. "
                    "Something dry, maybe a little wry. One sentence max."
                )
            else:
                context = (
                    "You're in a neutral, engaged state. "
                    "Share whatever's on your mind — "
                    "a random thought, a question, an idle wonder. "
                    "Let it be spontaneous."
                )

            return (context, "mood_reflection")
        except Exception as e:
            swallowed(e)
        return None

    def _get_knowledge_source(self, bot_state) -> Optional[Tuple[str, str]]:
        """Pull from recent ingestions with snippet context.

        Tracks used filenames in diversity log to avoid repeating
        the same ingestion.
        """
        try:
            recent = [e for e in getattr(bot_state, 'recent_ingestions', []) or [] if _something_read(e)]
            if not recent:
                return None

            # Skip ingestion filenames already used, per the diversity log.
            history = self._load_diversity_log()
            used_files = set()
            for h in history:
                cid = h.get('content_id', '')
                if cid:
                    used_files.add(cid)

            # Filter to entries not yet used
            available = []
            for entry in recent:
                if isinstance(entry, dict):
                    fn = entry.get('filename', '')
                else:
                    fn = str(entry)
                if fn and fn not in used_files:
                    available.append(entry)

            # If all have been used, allow any (cycle reset)
            if not available:
                available = list(recent)

            # One with something in it: from a title alone she makes up the rest.
            filename = fragment = ""
            while available and not fragment:
                entry = available.pop(secrets.randbelow(len(available)))
                filename = entry.get('filename', '') if isinstance(entry, dict) else str(entry)
                fragment = _fragment(filename)
            if not fragment:
                return None

            from utils.core.kaia_day import source_title
            context = (
                f"You recently read {source_title(filename)[0]}. From it: \"{fragment}\"\n"
                "Mention one interesting angle casually. "
                "Connect it to something relatable — "
                "don't just summarize technical details."
            )
            # Store filename as content_id for dedup tracking
            return (context, "knowledge", filename)
        except Exception as e:
            swallowed(e)
        return None

    _ECHO_TYPES = frozenset({'belief_revised', 'belief_formed', 'identity_shift'})

    @staticmethod
    def _echo_id(evt: dict) -> str:
        """A view of hers goes by the same id here as in a belief musing."""
        if evt.get('type') == 'identity_shift':
            return _content_id("shift", evt.get('content'))
        return _content_id("belief", evt.get('new_position') or evt.get('position'))

    def _get_dream_echo(self, bot_state=None) -> Optional[Tuple[str, str, str]]:
        """A view or a change in her from the last week that she hasn't brought up yet.
        Never what a dream made of a person (see `_get_anchor_callback`)."""
        try:
            growth_path = Path(telemetry_path("memory/growth_log.jsonl"))
            if not growth_path.exists():
                return None

            size = growth_path.stat().st_size
            if size == 0:
                return None

            # The byte offset can land inside a multibyte character. Decode
            # JSON one record at a time so a partial first line costs only it.
            with open(growth_path, 'rb') as f:
                f.seek(max(0, size - 4000))
                tail = f.read()

            from utils.core.beliefs_store import about_a_person, not_a_position
            lines = tail.strip().splitlines()
            recent_events = []
            now = time.time()
            told = self._broadcast_ids()

            for line in reversed(lines[-15:]):
                try:
                    evt = json.loads(line)
                    age = now - evt.get('ts', 0)
                    # Within the last week, and of a kind worded below: picked
                    # at random from every type, a set or a dream returned nothing.
                    if age < 7 * 86400 and evt.get('type') in self._ECHO_TYPES:
                        if self._echo_id(evt) in told:
                            continue
                        if evt['type'] == 'identity_shift':
                            if not (evt.get('content') or '').strip():
                                continue
                        else:
                            view = evt.get('new_position' if evt['type'] == 'belief_revised' else 'position')
                            if not view or not_a_position(view) or about_a_person(view):
                                continue
                        recent_events.append(evt)
                except Exception:
                    continue

            if not recent_events:
                return None

            from utils.core.written_style import whole_sentences
            evt = secrets.choice(recent_events)
            evt_type = evt.get('type', '')

            if evt_type == 'belief_revised':
                topic = evt.get('topic', 'something')
                new_pos = whole_sentences(evt.get('new_position', ''), 200)
                context = (
                    f"You recently changed your mind about '{topic}'. "
                    f"Your new take: \"{new_pos}\". "
                    f"Mention it like you've been mulling it over."
                )
            elif evt_type == 'belief_formed':
                topic = evt.get('topic', 'something')
                position = whole_sentences(evt.get('position', ''), 200)
                context = (
                    f"You've been forming a view on '{topic}': \"{position}\". "
                    f"Share the thought naturally, like it just crystallized."
                )
            elif evt_type == 'identity_shift':
                content = whole_sentences(evt.get('content', ''), 300)
                context = (
                    f"You wrote this in your journal: \"{content}\". "
                    f"Say what is still on your mind about it."
                )
            else:
                return None

            return (context, "dream_echo", self._echo_id(evt))
        except Exception as e:
            swallowed(e)
        return None

    def _get_anchor_callback(self, bot_state=None) -> Optional[Tuple[str, str]]:
        """Something that happened with someone who is around, or an old thought of
        her own, evenly. Never what a dream made of a person: said out loud, that
        is talking about them behind their back. Nor one she has brought up
        already: there are few of them, and a memory told twice in a week is a loop."""
        try:
            anchors_path = Path("memory") / "anchors.json"
            if not anchors_path.exists():
                return None

            with open(anchors_path, 'r', encoding='utf-8') as f:
                anchors = json.load(f)

            from utils.core.beliefs_store import names_nothing
            from utils.core.written_style import breaks_off
            anchors = [a for a in anchors or [] if isinstance(a, dict) and not breaks_off(a.get('anchor_text', ''))]
            happened = [a for a in anchors if a.get('kind') == 'episode' and a.get('user_name')
                        and is_around(bot_state, a['user_name'], a.get('user_id'))]
            thoughts = [a for a in anchors if not a.get('user_name')
                        and not names_nothing(a.get('anchor_text', ''))]
            told = self._broadcast_ids()
            fresh = [[(cid, a) for a in pool for cid in [_content_id("anchor", a.get('anchor_text'))] if cid not in told]
                     for pool in (happened, thoughts)]
            either = [pool for pool in fresh if pool]
            if not either:
                return None

            content_id, anchor = secrets.choice(secrets.choice(either))
            theme = anchor.get('theme', '')
            text = anchor.get('anchor_text', '')
            user_name = anchor.get('user_name')

            if not theme or not text:
                return None

            if user_name:
                at = anchor.get('happened_at') or anchor.get('created_at') or time.time()
                context = (
                    f"Something from {when(float(at))} with {user_name} came back to you. You wrote it down then, "
                    f"as yourself: \"{excerpt(text, 500)}\".\nBring it up naturally."
                )
            else:
                context = (
                    f"You once thought this about '{theme}': \"{excerpt(text, 500)}\"."
                    f"\nSay the thought again in other words, like it just came back to you."
                )
            return (context, "anchor_callback", content_id, user_name)
        except Exception as e:
            swallowed(e)
        return None

    @staticmethod
    def _from_talk(source: str, content_id: str) -> bool:
        """Whether an opener started from what people said to her: a memory or a view
        that came of a conversation reads as her own, and is still about them. One that
        doesn't say where it came from is taken to be."""
        from utils.core.unprompted import FROM_THE_SERVER
        if source in FROM_THE_SERVER:
            return True
        if source not in ("anchor_callback", "belief_musing", "dream_echo") or content_id.startswith("shift:"):
            return False
        try:
            from utils.core import beliefs_store
            if content_id.startswith("anchor:"):
                with open(Path("memory") / "anchors.json", encoding="utf-8") as f:
                    held = [(a.get("anchor_text"), a) for a in json.load(f) if isinstance(a, dict)]
            else:
                held = [(b.get("position"), b) for b in beliefs_store.load()]
            kind = content_id.partition(":")[0]
            # The growth log keeps the first 200 characters of a view, and names it by those.
            return not any(content_id in (_content_id(kind, text), _content_id(kind, (text or "")[:200]))
                           and it.get("from_talk") is False for text, it in held)
        except Exception as e:
            swallowed(e)
            return True

    def _get_own_experience(self) -> Optional[Tuple[str, str, str]]:
        """Something from her own last day she hasn't brought up yet (`kaia_day`):
        the true version of a "random thought about my day". Nothing to say
        when she has done nothing new."""
        try:
            from utils.core import kaia_day
            now = time.time()
            for e in kaia_day.highlights(24.0, 8, now, exclude=kaia_day.ABOUT_OTHERS):
                cid = f"own:{e.key}"
                if self.was_content_broadcast(cid):
                    continue
                # With what came of it: from the bare line ("you worked on lost signals")
                # she makes up what the thing is.
                left = kaia_day.left_with(e)
                if e.kind in kaia_day.BARE and not left:
                    continue
                context = f"{kaia_day.when(e.ts, now)}, {kaia_day.in_full(e)}."
                return (context + (f"\nwhat you wrote about it then: \"{left}\"" if left else ""), "own_experience", cid)
        except Exception as e:
            swallowed(e)
        return None

    # Digests older than this are no longer worth reacting to out loud —
    # the conversation they summarise has moved on.
    OVERHEARD_MAX_AGE_SECONDS = 6 * 3600

    def _get_overheard_digest(self) -> Optional[Tuple[str, str, str]]:
        """Retrieve the newest un-broadcast passive observation digest.

        Walks newest-first and returns the first digest that is both fresh and
        has not already reached chat. Without the dedup the engine re-offered
        history[-1] on every evaluation, so a single digest could be aired
        several times while newer ones were never spoken.
        """
        try:
            from pathlib import Path
            import json
            digest_path = Path("memory/observation_digest.json")
            if not digest_path.exists():
                return None

            with open(digest_path, "r", encoding="utf-8") as f:
                history = json.load(f)

            if not history:
                return None

            now = time.time()
            for entry in reversed(history):
                if not isinstance(entry, dict):
                    continue
                digest_text = (entry.get("theme_digest") or "").strip()
                if not digest_text:
                    continue
                ts = entry.get("timestamp", 0)
                if ts and now - ts > self.OVERHEARD_MAX_AGE_SECONDS:
                    break  # older entries are only staler
                content_id = build_digest_content_id(ts)
                if entry.get("broadcast") or self.was_content_broadcast(content_id):
                    continue

                context = (
                    f"You overheard some conversation recently: '{digest_text}'. "
                    "Share your thoughts, comments, or reaction to this topic in the chat. "
                    "Keep it dry, slightly sardonic, and brief."
                )
                return (context, "overheard", content_id)
        except Exception as e:
            swallowed(e)
        return None

    def _get_conversation_followup(self, bot_state) -> Optional[Tuple[str, str]]:
        """Pick up a substantive thread from recent channel conversations.

        Scans channel_memory for meaty user messages (>60 chars) from the
        last 48 hours and generates a follow-up prompt grounded in what
        was actually discussed. This is the primary source for making
        proactive posts feel human and contextually relevant.
        """
        try:
            if not bot_state or not bot_state.channel_memory:
                return None

            now = time.time()
            cutoff = now - (48 * 3600)  # Last 48 hours

            # Collect substantive user messages across all channels
            told = self._broadcast_ids()
            substantive_msgs = []
            for ch_id, mem in bot_state.all_channel_memory_snapshot().items():
                mem = list(mem)
                # Board, feed and stream conversations share channel_memory with
                # Discord's, and a stranger from one means nothing to the server.
                # The id tells them apart; a turn saved without `external` exists.
                if not is_discord_channel_id(ch_id):
                    continue
                for msg, after in zip(mem, mem[1:] + [None]):
                    if msg.get('role') != 'user':
                        continue
                    if msg.get('external'):
                        continue
                    # A DM turn lives in channel memory marked private; an opener
                    # goes to a public channel, so it must never quote one.
                    if msg.get('private'):
                        continue
                    ts = msg.get('timestamp', 0)
                    if ts < cutoff:
                        continue
                    # "Author: <enriched message>" — keep only what they typed,
                    # without the quoted post, fetched page or links.
                    author, _, content = msg.get('content', '').partition(': ')
                    if about_something_shown(content):
                        continue
                    content = spoken(user_authored_text(content))
                    # Skip reactions, pasted links, and Kaia's own channel logs
                    if len(content) < 60 or author.lower().startswith('kaia'):
                        continue
                    content_id = _content_id("said", content)
                    if content_id in told:
                        continue
                    substantive_msgs.append({
                        'content_id': content_id,
                        'author': author,
                        'content': content,
                        'ts': ts,
                        'channel_id': ch_id,
                        'answer': after.get('content', '') if after and after.get('role') == 'assistant'
                        and not after.get('unprompted') and not after.get('event') else '',
                    })

            if not substantive_msgs:
                return None

            # Bias toward more recent messages
            # Weight = hours_fresh (1-48), so a message from 1h ago gets ~48x
            weights = []
            for msg in substantive_msgs:
                hours_old = max(0.5, (now - msg['ts']) / 3600)
                weights.append(49.0 - min(48.0, hours_old))

            total_w = sum(weights)
            if total_w <= 0:
                return None

            pick = secrets.randbelow(int(total_w * 100)) / 100.0
            cumulative = 0.0
            chosen = substantive_msgs[-1]
            for i, w in enumerate(weights):
                cumulative += w
                if pick < cumulative:
                    chosen = substantive_msgs[i]
                    break

            author = chosen['author'] or 'someone'
            content_snippet = excerpt(chosen['content'], 300)

            # Build a context that grounds the proactive post in real conversation
            self._said_in = {chosen['content_id']: chosen['channel_id']}
            context = (
                f"You've been thinking about something {author} said recently: "
                f"\"{content_snippet}\"{_answered(chosen['answer'])}"
                f"\nYou want to add a thought, a question, or a follow-up "
                f"observation about it. Don't repeat what they said — "
                f"build on it or take it somewhere new."
            )
            return (context, "conversation_followup", chosen['content_id'], author)
        except Exception as e:
            swallowed(e)
        return None

    # ── Source Selection ────────────────────────────────────────────

    # A private thought is raised with its person at most once a day, and only
    # while they are around: someone who spoke in the channel this recently.
    PRIVATE_THOUGHT_PRESENT_S = 3 * 3600
    PRIVATE_THOUGHT_RECENT_S = 36 * 3600
    PRIVATE_THOUGHT_PER_PERSON_S = 86400

    def _get_private_thought(self, bot_state) -> Optional[Tuple[str, str, str, str]]:
        """A recent monologue thought or dream reflection that names someone
        who is in the active channel now, to open a conversation with them.

        Returns (context, category, content_id, target_user) or None.
        """
        import hashlib
        channel_id = self._find_active_channel(bot_state)
        if not channel_id:
            return None
        now = time.time()
        present = []
        for turn in reversed(list(bot_state.channel_memory.get(channel_id, []) or [])):
            try:
                ts = float(turn.get("timestamp") or 0)
            except (TypeError, ValueError):
                continue
            if now - ts > self.PRIVATE_THOUGHT_PRESENT_S:
                break
            if turn.get("role") == "user" and ": " in (turn.get("content") or ""):
                name = turn["content"].split(": ", 1)[0].strip()
                if name and name not in present and not name.startswith("Kaia"):
                    present.append(name)
        if not present:
            return None

        history = self._load_diversity_log()
        def _raised_today(person: str) -> bool:
            key = f"private:{person.casefold()}:"
            return any(h.get("content_id", "").startswith(key)
                       and now - float(h.get("timestamp", 0)) < self.PRIVATE_THOUGHT_PER_PERSON_S
                       for h in history)

        for when, kind, text in self._recent_private_thoughts(now):
            for person in present:
                if _raised_today(person):
                    continue
                if not re.search(r"\b" + re.escape(person.replace("_", " ")) + r"(?:'s)?\b", text, re.I):
                    continue
                cid = f"private:{person.casefold()}:{hashlib.sha1(text.encode()).hexdigest()[:10]}"
                if self.was_content_broadcast(cid):
                    continue
                hours = max(1, int((now - when) // 3600))
                context = (f"{hours} hour{'s' if hours != 1 else ''} ago, in a {kind}, "
                           f"you thought this about {person}: \"{excerpt(text, 400)}\"")
                return (context, "private_thought", cid, person)
        return None

    def _recent_private_thoughts(self, now: float) -> List[Tuple[float, str, str]]:
        """(when, "passing thought" | "dream", text), newest first."""
        out = []
        try:
            path = telemetry_path("memory/monologue_log.jsonl")
            with open(path, encoding="utf-8") as f:
                for line in f.readlines()[-200:]:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    when = float(e.get("epoch") or 0)
                    if now - when <= self.PRIVATE_THOUGHT_RECENT_S and e.get("thought"):
                        out.append((when, "passing thought", e["thought"]))
        except OSError:
            pass
        dreams = Path("knowledge_base") / "kaia_dreams"
        cutoff = now - self.PRIVATE_THOUGHT_RECENT_S
        for f in dreams.glob("*/dream_*.md"):
            try:
                mtime = f.stat().st_mtime
                if mtime < cutoff:
                    continue
                body = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if "## Kaia's Reflection" in body:
                refl = " ".join(body.split("## Kaia's Reflection", 1)[1].split())
                if refl:
                    out.append((mtime, "dream", refl))
        return sorted(out, key=lambda t: -t[0])

    @staticmethod
    def _desire_multiplier(source_type: str) -> float:
        """How much Kaia currently wants what this source offers (0.5x-1.8x)."""
        try:
            from utils.core.kaia_desires import desire_engine
            return desire_engine.source_multiplier(source_type)
        except Exception as _lost:
            swallowed(_lost)
            return 1.0

    def _gather_candidate_sources(
        self, bot_state,
    ) -> List[Tuple[str, int, str, str, Optional[str]]]:
        """Collect all viable proactive sources with their weights.

        Returns list of (source_type, weight, context_string, content_id, target_user) tuples.
        """
        candidates = []
        history = self._load_diversity_log()

        # Each source function returns (context, category) or None
        source_fns = [
            ("conversation_followup", lambda: self._get_conversation_followup(bot_state)),
            ("personal_memory", lambda: self._get_personal_memory(bot_state)),
            ("belief_musing", self._get_belief_musing),
            ("mood_reflection", self._get_mood_reflection),
            ("knowledge", lambda: self._get_knowledge_source(bot_state)),
            ("dream_echo", lambda: self._get_dream_echo(bot_state)),
            ("private_thought", lambda: self._get_private_thought(bot_state)),
            ("anchor_callback", lambda: self._get_anchor_callback(bot_state)),
            ("own_experience", self._get_own_experience),
            ("overheard", self._get_overheard_digest),
        ]

        for source_type, fn in source_fns:
            try:
                result = fn()
                if result:
                    content_id = ""
                    target_user = None
                    # Unpack based on length dynamically
                    if len(result) == 4:
                        context, category, content_id, target_user = result
                    elif len(result) == 3:
                        context, category, content_id = result
                    else:
                        context, category = result
                    if awaiting(bot_state, target_user, history):
                        continue
                    weight = SOURCE_WEIGHTS.get(source_type, 10)
                    # Scale by how badly the need this source serves is unmet.
                    # A multiplier reshapes the configured weights rather than
                    # replacing them, so the diversity rules still apply.
                    weight = int(round(weight * self._desire_multiplier(source_type)))
                    candidates.append((source_type, max(1, weight), context, content_id, target_user))
            except Exception as _lost:
                swallowed(_lost)
                continue

        return candidates

    def _select_diverse_source(
        self, candidates: List[Tuple[str, int, str, str, Optional[str]]]
    ) -> Optional[Tuple[str, str, str, Optional[str]]]:
        """Pick a source using weighted random, filtered by diversity history.

        Returns (source_type, context_string, content_id, target_user) or None.
        """
        if not candidates:
            return None

        # Source diversity is about her openers only. The same log also holds
        # monologue and observation posts, for cross-source duplicate checks;
        # counted here, they pushed the openers out of the 10-entry window.
        history = [h for h in self._load_diversity_log() if not _is_broadcast_only(h)]

        # Filter candidates by diversity constraints
        allowed = [
            (stype, weight, ctx, cid, tuser) for stype, weight, ctx, cid, tuser in candidates
            if self._is_source_allowed(stype, history)
        ]

        # If diversity filter blocks everything, relax to just
        # "no same source twice in a row"
        if not allowed:
            last_source = history[-1].get('source', '') if history else ''
            allowed = [
                (stype, weight, ctx, cid, tuser)
                for stype, weight, ctx, cid, tuser in candidates
                if stype != last_source
            ]

        # If still nothing, allow anything
        if not allowed:
            allowed = candidates

        own_lately = sum(h.get('source') in OWN_SOURCES for h in history[-MAX_DIVERSITY_HISTORY:])
        if own_lately >= MAX_OWN_IN_WINDOW:
            allowed = [c for c in allowed if c[0] not in OWN_SOURCES] or allowed

        # Weighted random selection
        total_weight = sum(w for _, w, _, _, _ in allowed)
        if total_weight <= 0:
            return None

        pick = secrets.randbelow(total_weight)
        cumulative = 0
        for stype, weight, ctx, cid, tuser in allowed:
            cumulative += weight
            if pick < cumulative:
                return (stype, ctx, cid, tuser)

        # Fallback (shouldn't reach here)
        stype, _, ctx, cid, tuser = allowed[-1]
        return (stype, ctx, cid, tuser)

    # ── Main Trigger Evaluation ─────────────────────────────────────

    async def evaluate_triggers(
        self,
        bot_state,
        dream_engine=None,
    ) -> Optional[ProactiveTrigger]:
        """Evaluate all trigger conditions and return the best one, or None.

        Called by background_tasks every ~30 minutes.
        """
        # Why this returned None. The five exits below are distinct reasons, and
        # a shared "no active triggers" line reports all of them as "every source
        # was quiet" — including the exits that never consulted a source at
        # all.
        self.last_skip_reason = None

        if self._is_rate_limited(bot_state):
            # Say which limit. "rate limited" alone made a working cap look like
            # a fault and gave no way to tell the daily cap from the gap.
            detail = getattr(self, "last_limit_detail", "")
            self.last_skip_reason = f"held by the unprompted limits ({detail})" if detail else "held by the unprompted limits"
            return None

        # Desire gate. The rate limiter says whether she *may* speak; this says
        # whether she wants to. Without it the engine initiated purely because
        # a timer elapsed.
        try:
            from utils.core.kaia_desires import desire_engine
            if not desire_engine.wants_to_initiate():
                self.last_skip_reason = (
                    f"desire gate closed (pressure {desire_engine.pressure():.2f}"
                    f" < {desire_engine.initiate_threshold()})"
                )
                return None
        except Exception as e:
            swallowed(e)

        channel_id = self._find_active_channel(bot_state)
        if not channel_id:
            self.last_skip_reason = "no recently active channel"
            return None

        # ── Priority 1: User Absence (always wins if applicable) ────
        absence_trigger = self._check_absence(bot_state)
        if absence_trigger:
            absence_trigger.channel_id = channel_id
            return absence_trigger

        # ── Weighted Source Selection ───────────────────────────────
        candidates = await asyncio.to_thread(self._gather_candidate_sources, bot_state)   # reads a month of logs

        if not candidates:
            self.last_skip_reason = "no source had anything to offer"
            return None

        selection = self._select_diverse_source(candidates)
        if not selection:
            self.last_skip_reason = "candidates were all blocked by the diversity rules"
            return None

        source_type, context, content_id, target_user = selection
        if source_type == "conversation_followup":
            # To the room it was said in, which need not be the one that is busiest now.
            channel_id = getattr(self, "_said_in", {}).get(content_id, channel_id)

        return ProactiveTrigger(
            trigger_type=source_type,
            channel_id=channel_id,
            from_talk=await asyncio.to_thread(self._from_talk, source_type, content_id),
            context=context,
            source_category=source_type,
            content_id=content_id,
            target_user=target_user,
        )

    # ── Message Generation ──────────────────────────────────────────

    def _gather_cognitive_injections(
        self,
        trigger: ProactiveTrigger,
        bot_state,
    ) -> str:
        """Gather a lightweight subset of cognitive injections for the
        proactive system prompt.

        Mirrors the most impactful features from message_processor's
        injections without overwhelming the short-form output.
        Each injection is wrapped in try/except to ensure non-critical
        features never prevent message generation.
        """
        injections: List[str] = []

        # 1. Emotional Arc — persistent mood vector
        try:
            from utils.core.kaia_mood import emotional_arc
            arc_line = emotional_arc.get_prompt_injection()
            if arc_line:
                injections.append(arc_line)
        except Exception as _lost:
            swallowed(_lost)

        # 2. What people said in the channel lately, for an opener to one of them.
        # A book, a dream or a view of hers starts from itself: with the room's
        # talk beside it she tied the two together, credited people with things
        # nobody said, and took what was said here to her public feeds. Only
        # their lines: shown her own, an opener retold one of them.
        try:
            if bot_state and trigger.channel_id and trigger.target_user:
                channel_mem = bot_state.channel_memory.get(trigger.channel_id)
                if channel_mem:
                    from utils.core.answered_line import with_answered_lines
                    lines = []
                    since = time.time() - LATELY_S
                    theirs = [m for m in channel_mem if m.get('role') == 'user' and (m.get('timestamp') or 0) >= since]
                    for msg in with_answered_lines(theirs[-6:]):
                        # "Author: <enriched>": their words, not the quote or page.
                        author, _, said = msg.get('content', '').partition(': ')
                        said = excerpt(user_authored_text(said), 500)
                        if said.strip():
                            lines.append(f"  {author}: {said}")
                    if lines:
                        injections.append(
                            "[what people said in this channel lately:\n"
                            + "\n".join(lines)
                            + "\n]"
                        )
        except Exception as _lost:
            swallowed(_lost)

        # 3. Relationship Stage — familiarity with target user
        try:
            if bot_state and trigger.target_user:
                # Find the user_id for the target user, by whole name
                for user_id, rel in bot_state.relationships.items():
                    if _same_person(rel.get('display_name', ''), trigger.target_user):
                        stage_line = bot_state.get_stage_injection(
                            int(user_id), trigger.target_user
                        )
                        if stage_line:
                            injections.append(stage_line)
                        break
        except Exception as _lost:
            swallowed(_lost)

        # 4. Beliefs — topically relevant persistent opinions
        try:
            from utils.core import belief_recall, beliefs_store
            if trigger.context:
                hits = belief_recall.relevant(trigger.context, beliefs_store.load(), limit=2)
                if hits:
                    matched = [f"{b['topic']}: {b['position'][:100]}" for b, _, _ in hits]
                    injections.append(f"[your current stances: {'; '.join(matched)}]")
        except Exception as _lost:
            swallowed(_lost)

        # Her journal is not here: an entry is a source of its own, told once
        # (`_get_dream_echo`). Beside every opener, its sentences came back in
        # posts about something else.
        return "\n\n".join(injections)

    async def generate_opener(
        self,
        trigger: ProactiveTrigger,
        ollama_client,
        chat_model: str,
        persona: str,
        bot_state=None,
    ) -> Optional[str]:
        """Generate a natural conversation opener from a trigger.

        Uses a system/user message split with selective cognitive
        injections mirroring the main chat pipeline's most impactful
        features (channel memory, relationship, beliefs, identity
        stream, emotional arc).

        Returns the message text, or None on failure.
        """
        time_flavor = time_of_day(datetime.now())

        # Determine if the target user is the active conversational partner in target channel
        is_active_user = False
        active_user_name = None
        if bot_state and trigger.channel_id:
            channel_mem = bot_state.channel_memory.get(trigger.channel_id)
            if channel_mem:
                for msg in reversed(list(channel_mem)):
                    if msg.get('role') == 'user':
                        content = msg.get('content', '')
                        if ':' in content:
                            active_user_name = content.split(':', 1)[0].strip()
                            break
        
        if active_user_name and trigger.target_user:
            is_active_user = _same_person(trigger.target_user, active_user_name)

        # Source-specific voice guidance
        voice_hints = {
            "conversation_followup": (
                f"Something from a recent conversation stuck with you. "
                f"You want to follow up on it — add a new angle, "
                f"ask a question, or share a related thought. "
                f"Don't rehash what was said. Build on it or take "
                f"it somewhere the conversation didn't go. "
                + (f"{trigger.target_user} is the one reading: put it to them as 'you', and say what they said. "
                   if trigger.target_user and is_active_user else
                   f"Name {trigger.target_user} and say what they said, then your own thought. "
                   if trigger.target_user else "")
            ),
            "absence": (
                f"You haven't seen {trigger.target_user} in a while. "
                f"Generate a casual, low-key check-in. Not clingy — "
                f"just noticing they've been gone. "
            ),
            "personal_memory": (
                f"You're recalling something from a past conversation with {trigger.target_user}, "
                f"who is the person you are currently talking to. "
                f"Bring it up with them directly, as 'you'. "
                if is_active_user else
                f"You're recalling something that {trigger.target_user} said in a past conversation. "
                f"Since you are speaking in a general channel where {trigger.target_user} is not the main "
                f"active participant, do NOT address the channel as 'you' or attribute the comment to them. "
                f"Instead, refer to {trigger.target_user} by name. "
            ) if trigger.target_user else (
                "You're recalling something from a past conversation. "
                "Bring it up the way a person would. "
            ),
            "belief_musing": (
                "You've been reflecting on a topic and want to share "
                "where your thinking landed. Not announcing a thesis — "
                "just thinking out loud. "
            ),
            "mood_reflection": (
                "You're sharing what's on your mind right now based on "
                "how you're feeling. Keep it genuine and spontaneous. "
            ),
            "knowledge": (
                "You read something and want to share one angle of it. "
                "Don't summarize — pick the part that stuck with you. "
                "Connect it to something human and relatable. "
            ),
            "dream_echo": (
                "Something from a recent reflection resurfaced. Share it "
                "like a half-formed realization. "
            ),
            "private_thought": (
                f"Something you thought privately about {trigger.target_user} has stayed with you, "
                f"and they're here. Bring it up with them directly, the way a person admits they've "
                f"been thinking about someone — in your own words, not quoted back, and without "
                f"mentioning logs, records or a monologue. A sentence or two."
            ),
            "anchor_callback": (
                f"A memory just surfaced about {trigger.target_user} (who you are talking to now). "
                f"Bring it up casually, addressing them as 'you'. "
                if is_active_user else
                f"A memory just surfaced about {trigger.target_user}. "
                f"Since they are not the active participant, refer to them by name. "
            ) if trigger.target_user else (
                "A thought of your own from a while back came round again. It is yours: "
                "nobody said it to you, and it is not a quotation. Bring it up casually. "
            ),
            "own_experience": (
                "Something you did is still on your mind. Mention it the way a person mentions "
                "their own day, in a sentence or two, and add nothing that didn't happen: CONTEXT is all there was. "
            ),
        }

        instruction = voice_hints.get(
            trigger.trigger_type, "Share a thought naturally."
        )

        # ── Cognitive Injections (selective subset of main pipeline) ─
        cognitive_context = self._gather_cognitive_injections(
            trigger, bot_state
        )

        # ── System Prompt (persona + injections) ────────────────────
        system_prompt = persona
        if cognitive_context:
            system_prompt += f"\n\n{cognitive_context}"

        # ── User Prompt (situation + trigger + voice) ───────────────
        from utils.core import pronouns
        user_prompt = (
            f"SITUATION: You are starting an unprompted conversation. "
            f"Nobody asked you to speak — you just have something on "
            f"your mind.\n\n"
            f"TIME: {time_flavor}\n\n"
            f"CONTEXT: {trigger.context}\n\n"
            f"VOICE: {instruction}\n\n"
            f"Rules:\n"
            f"- 1-2 sentences max, lowercase, casual\n"
            f"- No roleplay asterisks, no headers, no markdown\n"
            f"- Start with the thing itself. Leave out that it crossed your mind, how it feels "
            f"to think of it, and that you were thinking at all\n"
            f"- CONTEXT is what prompted you, not your message: none of its sentences again. What somebody said "
            f"is theirs; give the gist in a few words and say what you make of it\n"
            f"- Don't start with 'hey everyone' — be specific or direct\n"
            f"- You have broad interests — don't default to tech jargon "
            f"unless the topic is explicitly technical\n"
            f"- Be yourself: blunt, dry, grounded\n"
            f"- Say only what the context says about anyone real: nothing they did, said or tried that isn't there\n"
            f"- Nobody reading can see CONTEXT. Say what you are talking about in the message itself: "
            f"no 'it', 'that' or 'those' for something only you can see\n"
            f"- A thought that came from you is yours: credit nobody CONTEXT does not name\n"
            f"- {pronouns.line()}\n"
            f"- You MUST write in the first person ('i', 'my', 'me'). "
            f"Never refer to yourself or Kaia in the third person "
            f"('she', 'her').\n"
            f"Your message:"
        )

        try:
            from utils.infrastructure.gpu.gpu_manager import (
                gpu_memory_manager, GPUTaskPriority, chat_options, voice_sampling,
            )

            async def _run_proactive():
                return await ollama_client.chat(
                    model=chat_model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    options=chat_options(temperature=0.75, num_predict=150, **voice_sampling()),
                    keep_alive=-1,
                )

            async def _draft():
                response = await gpu_memory_manager.run_with_gpu_guard(
                    model_name=chat_model,
                    priority=GPUTaskPriority.CHAT,
                    coro=lambda: asyncio.wait_for(_run_proactive(), timeout=45.0),
                    task_id=f"proactive_{uuid.uuid4().hex[:8]}",
                )

                raw = response["message"]["content"].strip()

                # Basic cleanup
                raw = raw.strip('"\'')
                if raw.startswith("Kaia:") or raw.startswith("kaia:"):
                    raw = raw[5:].strip()

                # Full post-generation safety pipeline
                # 1. Contamination filter (hallucination/fabrication guard)
                try:
                    from utils.core.response_filter import (
                        BotSpeakFilter, EmergencyContaminationFilter,
                    )
                    filtered = EmergencyContaminationFilter.filter_response(raw)
                    if filtered is None:
                        log_warning(
                            "Proactive opener failed contamination filter. "
                            "Discarding."
                        )
                        return None
                    raw = filtered
                except Exception as _lost:
                    swallowed(_lost)

                # 2. BotSpeak hardening (persona consistency)
                try:
                    from utils.core.response_filter import BotSpeakFilter
                    raw = BotSpeakFilter.harden(raw)
                except Exception as _lost:
                    swallowed(_lost)

                # 3. Style collapsers (ellipsis/em-dash drift)
                try:
                    from utils.core.safety_pipeline import (
                        PostGenerationSafetyPipeline,
                    )
                    raw = PostGenerationSafetyPipeline.apply_style_collapsers(raw)
                except Exception as _lost:
                    swallowed(_lost)

                raw = pronouns.settle(raw, {n for n in (trigger.target_user, active_user_name) if n}
                                      | set(pronouns.people_here()))
                if trigger.trigger_type in ("absence", "private_thought") or (is_active_user and _SAYS_YOU.search(raw)):
                    raw = addressed_to(raw, trigger.target_user)
                return raw

            # An opening the channel has already seen twice in her last five
            # posts is drafted once more, as the quip is: one stock opening
            # ("it's funny, i was just thinking about...") otherwise heads half
            # her openers, and members notice.
            from utils.social.social_response_generator import repeats_opening, worn_frame
            from utils.core import unprompted
            recent = (unprompted.recent_posts(bot_state)
                      or [e.get("summary", "") for e in self._load_diversity_log()
                          if e.get("channel_id") == trigger.channel_id][-5:])
            raw = ""
            for attempt in (1, 2):
                raw = await _draft()
                if not raw:
                    return None
                worn = repeats_opening(raw, recent) or worn_frame(raw, recent)
                if not worn:
                    break
                if attempt == 2:
                    log_info(f"Proactive opener skipped: the retry still {worn}.")
                    return None
                log_info(f"Proactive opener {worn}; drafting it again.")

            if raw and len(raw) > 10:
                log_info(
                    f"Proactive opener generated "
                    f"({trigger.source_category or trigger.trigger_type}): "
                    f"{raw[:80]}"
                )
                return raw

        except asyncio.TimeoutError:
            log_debug("Proactive generation timed out (non-fatal)")
        except Exception as e:
            log_warning(f"Proactive generation failed: {e}")

        return None

    # ── Post-Send Recording ─────────────────────────────────────────

    def record_broadcast_sent(
        self, message: str, channel_id: int, source: str,
        now: Optional[float] = None, content_id: str = "", proactive: bool = False,
        to: Optional[str] = None, started_from: str = "",
    ) -> None:
        """Record a successfully delivered automated broadcast for cross-source dedupe.

        Only proactive openers count toward source diversity; anything else is
        marked broadcast_only so source selection leaves it out.
        """
        try:
            entry = {
                "timestamp": time.time() if now is None else float(now),
                "source": source or "automated_broadcast",
                "channel_id": channel_id,
                "summary": message or "",
            }
            if not proactive:
                entry["broadcast_only"] = True
            if content_id:
                entry["content_id"] = content_id
            if to:
                entry["to"] = to
            if started_from:
                entry["started_from"] = started_from
            history = self._load_diversity_log()
            history.append(entry)
            self._save_diversity_log(history)
        except Exception as e:
            swallowed(e)

    def record_sent(
        self, bot_state, trigger: ProactiveTrigger, message: str = ""
    ) -> None:
        """Record a delivered proactive message, its cooldowns and its dedupe signature."""
        now = time.time()
        trigger_type = getattr(trigger, "trigger_type", "")
        content_id = getattr(trigger, "content_id", "") or ""
        target_user = getattr(trigger, "target_user", None)

        # For absence triggers, record per-user to avoid spamming. Older trigger
        # objects may omit optional fields; missing values are treated as empty.
        if trigger_type == "absence" and bot_state is not None:
            relationships = getattr(bot_state, "relationships", {}) or {}
            rel = None
            if content_id.startswith("absence:") and hasattr(relationships, "get"):
                rel = relationships.get(content_id[len("absence:"):])
            if rel is None and target_user and hasattr(relationships, "values"):
                rel = next((r for r in relationships.values()
                            if r.get("display_name", "") == target_user), None)
            if isinstance(rel, dict):
                rel["last_proactive_checkin"] = now

        if bot_state is not None and callable(getattr(bot_state, "save", None)):
            try:
                bot_state.save()
            except Exception as e:
                # The Discord post has already succeeded; a bookkeeping
                # persistence error must not interrupt the remaining send path.
                swallowed(e)

        source = getattr(trigger, "source_category", None) or trigger_type or "proactive"
        self.record_broadcast_sent(
            message,
            getattr(trigger, "channel_id", None),
            source,
            now=now,
            content_id=content_id,
            proactive=True,
            to=target_user,
            # The facts of it, without how to say it: an answer to the post is about these.
            started_from=excerpt((getattr(trigger, "context", "") or "").split("\n", 1)[0], 600),
        )
