"""Everything Kaia says without being asked goes out through here.

Sources produce unprompted posts — the proactive opener, the idle quip, the
observation digest, the inner monologue, the overnight log, the Sunday letter
and a glance through the webcam. Each still decides *what* to
say and *when to try*: the desire gate, the idle timer, twenty-five new
messages, a thought every fifteen minutes. Everything after that is shared and
lives here, under one `unprompted:` block in config:

* **whether** — one switch, a switch per source, one shared daily limit, a
  gap per source, a short spacing between any two posts with a queue for
  what it holds, one time-of-day window (`gate`, `speak`)
* **how it is labelled** — see below (`pick_label`)
* **sending** — Discord, channel memory, and a cross-post to Bluesky for the
  sources listed under `unprompted.bluesky` (`speak`)

A manual `!quip` is not unprompted: it skips the gate and does not count
against the limit, but is labelled and cross-posted the same way.

## Labels

Every post goes out under one label from a single catalogue
(`unprompted.labels` in config). Which one is chosen from what the post is:

* **where it came from** — a belief she revised, a book she read, something
  someone said — passed in as `source` and `brief`
* **what it says** — "i used to think…", a string of questions, sheer length
* **a little chance**. A post with a clear cue wears a label that fits it
  most of the time (`MATCH_CHANCE`). Otherwise it rotates among its source's
  home label and the ambient ones (`AMBIENT`) — leaning to home, away from the
  last label used in that channel. The descriptive labels (Unspooling, Down
  the rabbit hole, Long thought, Train of thought) are only worn when earned

Each kind of post may only use the labels that honestly describe it: an
observation is a summary of a conversation she watched, and calling it
"down the rabbit hole" would misdescribe it, so it keeps its one label. An
absence check-in is addressed to a person and goes out with none.

`unprompted.rotate: false` turns the chance off: every kind then uses its home
label, the first in its list below.
"""
from __future__ import annotations

import asyncio
import inspect
import random
import re
import time
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, List, Optional
from utils.infrastructure.logging.swallowed import swallowed

DISCORD_LIMIT = 2000


# The catalogue's defaults. Config overrides the wording; "" retires a label.
DEFAULT_LABELS = {
    "observation": "💭 Observation",
    "inner_monologue": "🧠 Inner monologue",
    "apropos": "☕ Apropos of nothing",
    "passing_thought": "💬 Passing thought",
    "train_of_thought": "🧵 Train of thought",
    "thinking_out_loud": "🦋 Thinking out loud",
    "rabbit_hole": "🌀 Down the rabbit hole",
    "unspooling": "🪡 Unspooling",
    "long_thought": "📜 Long thought",
    "overnight_log": "🌙 Overnight log",
    "letter": "✉️ Sunday letter",
    "afterthought": "🕰️ Afterthought",
    "correction": "📌 Correction",
    "glance": "📷 Glance",
}

# Which labels each kind of post may wear. The first is its home label.
KIND_LABELS = {
    "observation": ["observation"],
    "monologue": ["inner_monologue", "thinking_out_loud", "unspooling",
                  "rabbit_hole", "long_thought"],
    "proactive": ["apropos", "thinking_out_loud", "train_of_thought",
                  "unspooling", "rabbit_hole", "passing_thought", "long_thought"],
    "quip": ["passing_thought", "apropos", "thinking_out_loud", "unspooling",
             "rabbit_hole"],
    "thread": ["train_of_thought", "long_thought", "rabbit_hole", "unspooling",
               "thinking_out_loud"],
    "overnight": ["overnight_log"],
    "letter": ["letter"],                     # kaia_letter.py: her week, on Sundays
    # A follow-up to her own reply in the conversation: labelled, but not
    # gated, counted or cross-posted (background_tasks' afterthought task).
    "afterthought": ["afterthought"],
    "correction": ["correction"],             # self_correction.py: something she had wrong
    "glance": ["glance"],                     # kaia_webcam.py: what the webcam shows
}

# The label a kind wore before this module existed, for anyone who set it.
LEGACY_PREFIX_KEYS = {
    "observation": "observation.broadcast_prefix",
    "monologue": "monologue.broadcast_prefix",
    "proactive": "proactive.broadcast_prefix",
    "quip": "quip.broadcast_prefix",
    "thread": "quip.thread_prefix",
}

# Labels that suit any musing. The rest describe something specific — a
# revision, a deep dive, a long exploration, a thought built on someone else's
# — and are only worn when the post earns them; otherwise "Unspooling" on a
# post that questions nothing would stop meaning anything.
AMBIENT = {"apropos", "passing_thought", "thinking_out_loud", "inner_monologue",
           "observation"}

HOME_WEIGHT = 3.0
OTHER_WEIGHT = 1.0
REPEAT_PENALTY = 0.15
MATCH_CHANCE = 0.8

# ── What a post says ────────────────────────────────────────────────────────
_REVISION = re.compile(
    r"\b(?:i used to (?:think|believe)|i was wrong|i might be wrong|"
    r"maybe i(?:'m| am| was) wrong|changed my mind|reconsider\w*|second[- ]guess\w*|"
    r"not so sure anymore|i take (?:that|it) back|rethink\w*|i assumed|"
    r"my (?:earlier|old|previous|first) (?:take|view|stance|read))\b", re.IGNORECASE)
_READING = re.compile(
    r"\b(?:i (?:was|been|have been|'ve been) reading|i read|"
    r"rabbit hole|the history of|fun fact|did you know|according to|it's documented)\b",
    re.IGNORECASE)
_WONDERING = re.compile(
    r"\b(?:i wonder|what if|does anyone|anyone else|how come|why (?:do|does|is|are))\b",
    re.IGNORECASE)
_BUILDING = re.compile(
    r"\b(?:which makes me think|that got me thinking|makes me wonder|reminds me|"
    r"connects? (?:back )?to|been thinking about what|following on)\b", re.IGNORECASE)

# ── Where it came from ──────────────────────────────────────────────────────
# Proactive trigger types and quip context types, mapped to the label they lean to.
_SOURCE_LEANS = {
    "conversation_followup": "train_of_thought",
    "personal_memory": "train_of_thought",
    "anchor_callback": "train_of_thought",
    "belief_musing": "thinking_out_loud",
    "knowledge": "rabbit_hole",
    "mood_reflection": "apropos",
    "own_experience": "passing_thought",
    "overheard": "passing_thought",
}

_last_label: dict[str, str] = {}      # per channel scope, in memory only


def _config():
    try:
        from utils.infrastructure.system.yaml_config import config
        return config
    except Exception as _lost:
        swallowed(_lost)
        return None


def label_text(key: str) -> str:
    """A label's wording, unrendered ('📷 Glance'), for a post that is a box
    with its own title."""
    return _label_text(key)


def _label_text(key: str) -> str:
    cfg = _config()
    value = cfg.get(f"unprompted.labels.{key}", DEFAULT_LABELS[key]) if cfg else DEFAULT_LABELS[key]
    if value is None:
        return ""
    return value.strip() if isinstance(value, str) else DEFAULT_LABELS[key]


def render(label_text: str) -> str:
    """'🧵 Train of thought' -> '🧵 **Train of thought:**'."""
    label_text = label_text.strip()
    if not label_text:
        return ""
    head, _, rest = label_text.partition(" ")
    if rest and not head[0].isalnum():
        return f"{head} **{rest.strip().rstrip(':')}:**"
    return f"**{label_text.rstrip(':')}:**"


def _leans(kind: str, text: str, source: str, brief: str, posts: int) -> dict[str, float]:
    """Bonus weight per label, from where the post came from and what it says."""
    bonus: dict[str, float] = {}

    def add(key: str, amount: float) -> None:
        bonus[key] = bonus.get(key, 0.0) + amount

    src = (source or "").lower()
    about = (brief or "").lower()
    if src in _SOURCE_LEANS:
        add(_SOURCE_LEANS[src], 4.0)
    # The brief says what she was given to think about. A belief she changed
    # is a revision whatever words the model chose.
    if "changed your mind" in about or "shifting in how you see" in about:
        add("unspooling", 6.0)
    if "reading a book" in about or "you recently read" in about or "read something" in about:
        add("rabbit_hole", 4.0)
    if "something someone said" in about or "someone said" in about:
        add("train_of_thought", 3.0)
    if "something i said before" in about:
        add("unspooling", 3.0)
    if "fever dream" in about:
        add("thinking_out_loud", 2.0)

    if _REVISION.search(text):
        add("unspooling", 6.0)
    if _READING.search(text):
        add("rabbit_hole", 4.0)
    if _WONDERING.search(text) or text.count("?") >= 2:
        add("thinking_out_loud", 4.0)
    if _BUILDING.search(text):
        add("train_of_thought", 4.0)
    if len(text) >= 600 or posts >= 3:
        add("long_thought", 5.0)
    if src in FROM_THE_SERVER:                  # something said to her is nothing she looked up
        bonus.pop("rabbit_hole", None)
    return bonus


def pick_label(kind: str, text: str = "", *, source: str = "", brief: str = "",
               posts: int = 1, scope: str = "", rng: Optional[random.Random] = None) -> str:
    """The rendered label for one post — '' when it should go out bare."""
    if kind == "proactive" and (source or "").lower() == "absence":
        return ""                               # addressed to a person, not a musing

    cfg = _config()
    legacy_key = LEGACY_PREFIX_KEYS.get(kind)
    if cfg and legacy_key:
        legacy = cfg.get(legacy_key, None)
        if isinstance(legacy, str):             # set by hand: honour it, fixed
            return legacy.strip()

    keys = [k for k in KIND_LABELS.get(kind, []) if _label_text(k)]
    if not keys:
        return ""
    rotate = cfg.get("unprompted.rotate", True) if cfg else True
    if not rotate:
        return render(_label_text(keys[0]))

    rng = rng or random
    bonus = _leans(kind, text or "", source, brief, posts)
    last = _last_label.get(scope or kind)
    fitting = [k for k in keys if bonus.get(k, 0.0) > 0]

    if fitting and rng.random() < MATCH_CHANCE:
        pool = fitting
        weights = [bonus[k] for k in fitting]
    else:
        # No cue, or the surprise: the home label and the ambient ones.
        pool = [k for i, k in enumerate(keys) if i == 0 or k in AMBIENT]
        weights = [HOME_WEIGHT if k == keys[0] else OTHER_WEIGHT for k in pool]
    if len(pool) > 1:
        weights = [w * REPEAT_PENALTY if k == last else w for k, w in zip(pool, weights)]
    chosen = rng.choices(pool, weights=weights, k=1)[0]
    _last_label[scope or kind] = chosen
    return render(_label_text(chosen))


def compose(label: str, text: str = "", posts: Optional[Iterable[str]] = None,
            limit: int = DISCORD_LIMIT) -> List[str]:
    """The label and the post(s) as Discord messages.

    A single post goes out as `<label> <text>`. A thread goes out as one
    message, the posts a blank line apart, split between posts only when
    Discord's limit forces it — never inside one.
    """
    parts = [p.strip() for p in (posts if posts is not None else [text]) if p and p.strip()]
    messages: List[str] = []
    current = label
    for part in parts:
        while part:
            sep = (" " if current == label else "\n\n") if current else ""
            room = limit - len(current) - len(sep)
            if room >= len(part):
                current += sep + part
                part = ""
            elif current and current != label:
                messages.append(current)
                current = ""
            else:                               # one post longer than a message
                cut = part.rfind(" ", 0, max(room, 1)) if room > 0 else -1
                cut = cut if cut > 0 else max(room, 1)
                current += sep + part[:cut]
                messages.append(current)
                current, part = "", part[cut:].lstrip()
    if current and current != label:
        messages.append(current)
    return messages


# ── Whether ─────────────────────────────────────────────────────────────────
SOURCES = ("proactive", "quip", "observation", "monologue", "overnight", "letter", "glance", "correction")

DEFAULTS = {
    "enabled": True,
    "max_per_day": 8,
    "min_interval_minutes": 90,
    "shared_gap_minutes": 10,
    "respect_quiet_hours": False,
    "quiet_hour_start": 9,
    "quiet_hour_end": 22,
}


def setting(key: str):
    cfg = _config()
    default = DEFAULTS.get(key)
    return cfg.get(f"unprompted.{key}", default) if cfg else default


def source_enabled(source: str) -> bool:
    cfg = _config()
    if not setting("enabled"):
        return False
    return bool(cfg.get(f"unprompted.sources.{source}", True)) if cfg else True


def cross_posts(source: str) -> bool:
    """Posting to a public feed needs an explicit `true`, not any truthy value:
    a mocked config answers every key with something truthy, and a test once
    reached the real posting function that way."""
    cfg = _config()
    if not cfg or cfg.get("bluesky.enabled", False) is not True:
        return False
    return cfg.get(f"unprompted.bluesky.{source}", False) is True


def cross_posts_x(source: str) -> bool:
    cfg = _config()
    if not cfg or cfg.get("x_twitter.enabled", False) is not True:
        return False
    return cfg.get(f"unprompted.x.{source}", False) is True


#: Openers that start from something a person said in the server.
FROM_THE_SERVER = frozenset({"conversation_followup", "personal_memory", "overheard", "private_thought", "absence"})


def names_in(text: str, bot_state=None) -> list:
    """The people from the server this text names. Reads the log folders and the
    name list: off the event loop."""
    from pathlib import Path
    from utils.core import pronouns
    from utils.social.social_response_generator import known_names
    logs = Path(__file__).resolve().parents[2] / "knowledge_base" / "user_logs"
    names = set(known_names(logs)) if logs.is_dir() else set()
    for uid, rel in dict(getattr(bot_state, "relationships", None) or {}).items():
        if not str(uid).startswith("social_") and isinstance(rel, dict):
            names |= {w for w in str(rel.get("display_name") or "").split() if len(w) >= 4}
    names |= {w for n in pronouns.known() for w in n.split() if len(w) >= 4}
    return [n for n in sorted(names, key=lambda n: (-len(n), n)) if n.lower() != "kaia" and _has_name(text, n)]


def _has_name(text: str, name: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text or "", re.IGNORECASE))


def without_server_names(reply: str, said_to_her: str, bot_state=None) -> str:
    """A reply to a stranger without the people they never mentioned. The
    sentence goes; a reply that was nothing else says "a friend" instead."""
    names = [n for n in names_in(reply, bot_state) if not _has_name(said_to_her, n)]
    if not names:
        return reply
    kept = " ".join(s for s in re.split(r"(?<=[.!?…])\s+", reply) if not any(_has_name(s, n) for n in names)).strip()
    if len(kept.split()) >= 4:
        return kept
    for name in names:
        reply = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "a friend", reply, flags=re.IGNORECASE)
    return reply


def keep_in_server(body: str, trigger: str = "", bot_state=None) -> str:
    """Why a post stays off her public feeds, or "". What people say in the
    server is said to the server: a post that names one of them, or that starts
    from something they said, is not for strangers. If the check itself fails,
    the post stays home."""
    if (trigger or "").lower() in FROM_THE_SERVER:
        return "it starts from something said in the server"
    try:
        return "it names someone from the server" if names_in(body, bot_state) else ""
    except Exception as e:
        return f"the check for names failed ({type(e).__name__})"


def within_hours(now: Optional[datetime] = None) -> bool:
    """Inside the posting window — or is the window switched off?"""
    if not setting("respect_quiet_hours"):
        return True
    try:
        start, end = int(setting("quiet_hour_start")), int(setting("quiet_hour_end"))
    except (TypeError, ValueError):
        start, end = DEFAULTS["quiet_hour_start"], DEFAULTS["quiet_hour_end"]
    hour = (now or datetime.now()).hour
    if start == end:
        return True
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end                # wraps midnight


def source_setting(source: str, key: str):
    """`unprompted.per_source.<source>.<key>`, falling back to the shared `<key>`."""
    cfg = _config()
    own = cfg.get(f"unprompted.per_source.{source}.{key}", None) if cfg else None
    return setting(key) if own is None else own


def _mine(bot_state, source: str, today: str) -> dict:
    """This source's own record: when it last posted and how often today."""
    rec = dict((getattr(bot_state, "unprompted_sources", None) or {}).get(source) or {})
    if rec.get("date") != today:
        rec["count"] = 0
    return rec


def gate(bot_state, source: str, now: Optional[float] = None, *, waiting_ok: bool = False) -> tuple:
    """(allowed, reason). Read-only: `record` is what spends the allowance.

    Each source keeps its own gap (`min_interval_minutes`) since its own last
    post, so a quip does not use up the monologue's turn; any two posts are
    still `shared_gap_minutes` apart. The daily limit is shared, and a source
    may also have its own (`per_source.<source>.max_per_day`), so one that
    tries every fifteen minutes cannot take the whole day.

    Only the spacing between any two posts is a wait rather than a no: a post
    held by it, or by another source already waiting, joins the queue and goes
    out in turn (`speak`). `waiting_ok=True` is for a caller deciding whether
    to generate at all — a post that would only have to wait is worth writing.

    The reason names the limit that closed it and how much is left, because
    "rate limited" alone reads like a fault when it is the cap working.
    """
    if not source_enabled(source):
        return False, f"{source} is switched off (unprompted.sources.{source})"
    if not within_hours(datetime.fromtimestamp(now) if now is not None else None):
        return False, "outside the posting hours"
    now = now if now is not None else time.time()
    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    count = getattr(bot_state, "unprompted_count", 0) \
        if getattr(bot_state, "unprompted_date", "") == today else 0
    cap = int(setting("max_per_day") or 0)
    if cap > 0 and count >= cap:
        return False, f"daily limit {count}/{cap}"
    room = None if source in SCHEDULED else pace_room(cap, now)
    if room is not None and count >= room:
        return False, f"ahead of the day's pace: {count} of {cap} posted, {room} by now"
    mine = _mine(bot_state, source, today)
    cfg = _config()
    own_cap = int(cfg.get(f"unprompted.per_source.{source}.max_per_day", 0) or 0) if cfg else 0
    if own_cap > 0 and mine.get("count", 0) >= own_cap:
        return False, f"{source}'s daily limit {mine['count']}/{own_cap}"
    gap = float(source_setting(source, "min_interval_minutes") or 0) * 60.0
    since = now - float(mine.get("last") or 0.0)
    if since < gap:
        return False, f"{int((gap - since) / 60)} min left of {source}'s {int(gap / 60)} min gap"
    ahead = [q["source"] for q in _queue if q["source"] != source]
    if ahead and not waiting_ok and not _serving(source):
        return False, f"queued behind {ahead[0]}"
    wait = shared_wait(bot_state, now)
    if wait > 0 and not waiting_ok:
        shared = int(float(setting("shared_gap_minutes") or 0))
        return False, f"{int(wait / 60)} min left of the {shared} min gap between any two posts"
    return True, ""


#: How many posts the day may run ahead of an even share of its limit.
PACE_SLACK = 3
#: Posts the day's pace does not hold; the daily limit still counts them. A letter
#: once a week and a log once a night have an hour of their own: held past it they
#: are not late, they are lost. A correction is looked for every few hours, and by
#: then the sources that try every few minutes have taken whatever room there was.
SCHEDULED = frozenset({"overnight", "letter", "correction"})


def _window(day: datetime) -> tuple:
    """(start, end) of today's posting window as timestamps: the posting hours
    when they are kept and do not wrap midnight, otherwise the whole day."""
    midnight = day.replace(hour=0, minute=0, second=0, microsecond=0)
    start, end = 0, 24
    if setting("respect_quiet_hours"):
        try:
            a, b = int(setting("quiet_hour_start")), int(setting("quiet_hour_end"))
        except (TypeError, ValueError):
            a, b = DEFAULTS["quiet_hour_start"], DEFAULTS["quiet_hour_end"]
        if a < b:
            start, end = a, b
    return (midnight.timestamp() + start * 3600.0, midnight.timestamp() + end * 3600.0)


def pace_room(cap: int, now: Optional[float] = None) -> Optional[int]:
    """How many of today's `cap` posts may be out by `now`: an even share of
    the posting window so far, plus `PACE_SLACK`. None when there is no limit.

    Without it the sources spend the whole allowance by mid-afternoon (every
    post of a day was out by 15:12) and she is silent all evening."""
    if cap <= 0:
        return None
    now = now if now is not None else time.time()
    start, end = _window(datetime.fromtimestamp(now))
    share = min(1.0, max(0.0, (now - start) / (end - start)))
    return min(cap, int(cap * share) + PACE_SLACK)


def shared_wait(bot_state, now: Optional[float] = None) -> float:
    """Seconds until the gap between any two posts is over."""
    now = now if now is not None else time.time()
    shared = float(setting("shared_gap_minutes") or 0) * 60.0
    return max(0.0, shared - (now - float(getattr(bot_state, "unprompted_last_sent", 0.0) or 0.0)))


def _changing(bot_state):
    """The counters belong together: a snapshot taken between two of them, by a
    save on another thread, would bring back a day that never was."""
    return bot_state.changing() if hasattr(bot_state, "changing") else nullcontext()


def record(bot_state, now: Optional[float] = None, source: str = "") -> None:
    now = now if now is not None else time.time()
    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    with _changing(bot_state):
        if getattr(bot_state, "unprompted_date", "") != today:
            bot_state.unprompted_date = today
            bot_state.unprompted_count = 0
        bot_state.unprompted_count = getattr(bot_state, "unprompted_count", 0) + 1
        bot_state.unprompted_last_sent = now
        if source:
            mine = _mine(bot_state, source, today)
            sources = dict(getattr(bot_state, "unprompted_sources", None) or {})
            sources[source] = {"date": today, "count": mine.get("count", 0) + 1, "last": now}
            bot_state.unprompted_sources = sources
    try:
        bot_state.save()
    except Exception as _lost:
        swallowed(_lost)


#: How many of her recent posts, from every source, an opening is compared against.
RECENT_POSTS = 8


def said(bot_state, body: str) -> None:
    """Keep a post she sent among her recent ones, whichever source wrote it."""
    if bot_state is None or not (body or "").strip():
        return
    with _changing(bot_state):
        posts = recent_posts(bot_state)
        posts.append(body.strip()[:200])
        bot_state.unprompted_recent = posts[-RECENT_POSTS:]


def recent_posts(bot_state) -> list:
    """Her last few unprompted posts, oldest first, from every source: the
    channel and her feed show quips and openers in one stream, so a check on a
    worn opening reads this, not one source's own history."""
    return [p for p in (getattr(bot_state, "unprompted_recent", None) or []) if isinstance(p, str)]


# ── The queue ───────────────────────────────────────────────────────────────
#: Posts held only by the spacing between posts, oldest first. One per source:
#: a newer post from a waiting source replaces its text but keeps its place.
#: In memory — a restart drops what was waiting, which is the cost of a
#: thought that would be stale by then anyway.
_queue: list = []
_delivery_lock = asyncio.Lock()
QUEUE_TTL_S = 60 * 60
_serving_now: set = set()
_drainer = None


def _serving(source: str) -> bool:
    return source in _serving_now or bool(_queue and _queue[0]["source"] == source)


def waiting(source: str) -> bool:
    """Whether a post from `source` is in the queue or being sent: written, and not yet said."""
    return source in _serving_now or any(q["source"] == source for q in _queue)


def _waitable(reason: str) -> bool:
    return reason.startswith("queued behind") or "between any two posts" in reason


def _enqueue(item: dict) -> int:
    """Add or refresh a waiting post; returns its place (1 = next)."""
    for i, q in enumerate(_queue):
        if q["source"] == item["source"]:
            _queue[i] = dict(item, queued_at=q["queued_at"])
            return i + 1
    if item["source"] in _serving_now:            # lost its turn while being sent: still next
        _queue.insert(0, dict(item, queued_at=time.time()))
        return 1
    _queue.append(dict(item, queued_at=time.time()))
    return len(_queue)


async def _drain() -> None:
    """Send waiting posts in turn, each once the gap between posts is over."""
    from utils.infrastructure.logging.kaia_logger import log_debug
    while _queue:
        head = _queue[0]
        if time.time() - head["queued_at"] > QUEUE_TTL_S:
            _queue.pop(0)
            log_debug(f"[unprompted] {head['source']} dropped from the queue: waited over an hour")
            continue
        wait = shared_wait(getattr(head["ctx"], "bot_state", None))
        if wait > 0:
            await asyncio.sleep(wait + 1)
            continue
        _queue.pop(0)
        _serving_now.add(head["source"])
        try:
            await speak(head["ctx"], head["channel"], head["source"], **head["kwargs"])
        except Exception as e:
            # One post that cannot be sent must not end the drainer: raised out
            # of here, every post behind it waited for a new one to restart it.
            from utils.infrastructure.logging.kaia_logger import log_warning
            log_warning(f"[unprompted] queued {head['source']} post not sent: {type(e).__name__}: {e}")
        finally:
            _serving_now.discard(head["source"])


def _start_drainer() -> None:
    global _drainer
    if _drainer is not None and not _drainer.done():
        return
    try:
        _drainer = asyncio.get_running_loop().create_task(_drain())
    except RuntimeError:
        return
    try:
        from utils.infrastructure.monitoring.async_task_registry import task_registry
        task_registry.register("unprompted_queue", _drainer)
    except Exception as _lost:
        swallowed(_lost)


# ── Sending ─────────────────────────────────────────────────────────────────
@dataclass
class Spoken:
    posted: bool
    label: str = ""
    reason: str = ""
    bluesky: Optional[bool] = None        # None = not attempted
    queued: bool = False                  # waiting its turn; `_drain` sends it


async def speak(ctx, channel, source: str, text: str = "", *,
                posts: Optional[List[str]] = None, kind: Optional[str] = None,
                trigger: str = "", brief: str = "", manual: bool = False,
                cross_post: bool = True, embed=None, send_guard=None,
                image: Optional[tuple] = None, on_sent=None) -> Spoken:
    """Gate, label, send, remember and cross-post one unprompted post.

    With `embed`, the box is what goes to Discord (it carries its own title,
    so no label line); `text` is still what is logged and cross-posted.
    `image` is (filename, bytes) sent with the box; the file is made at
    sending time, because a Discord file can be sent only once.
    `on_sent` is called once the post is in the channel, at once or when its turn
    in the queue comes: whatever a source keeps about having posted goes there. A
    queued post can still be dropped, or lost to a restart."""
    from utils.infrastructure.logging.kaia_logger import log_debug, log_success, log_warning

    bot_state = getattr(ctx, "bot_state", None)
    posts = [p.strip() for p in posts if p and p.strip()] if posts else None
    body = "\n\n".join(posts) if posts else (text or "").strip()
    if not body or channel is None:
        return Spoken(False, reason="nothing to post")

    # A second source can arrive while Discord is acknowledging the first.
    # Check, send and spend together. Slow cross-posts run outside the lock.
    async with _delivery_lock:
        if not manual:
            ok, why = gate(bot_state, source)
            if not ok and _waitable(why):
                place = _enqueue({"source": source, "ctx": ctx, "channel": channel, "kwargs": dict(
                    text=text, posts=posts, kind=kind, trigger=trigger, brief=brief,
                    cross_post=cross_post, embed=embed, send_guard=send_guard, image=image, on_sent=on_sent)})
                _start_drainer()
                log_debug(f"[unprompted] {source} queued ({why}); place {place}")
                return Spoken(False, reason=f"queued, place {place}", queued=True)
            if not ok:
                log_debug(f"[unprompted] {source} held: {why}")
                return Spoken(False, reason=why)

        label = pick_label(kind or source, body, source=trigger, brief=brief,
                           posts=len(posts) if posts else 1,
                           scope=str(getattr(channel, "id", "") or source))
        sent: list = []
        arrived: Optional[list] = None              # the parts that went out, of a post that broke off

        async def _send_to_channel():
            nonlocal arrived
            if embed is not None and image is not None:
                import io
                import discord
                sent.append(await channel.send(embed=embed, file=discord.File(
                    io.BytesIO(image[1]), filename=image[0])))
            elif embed is not None:
                sent.append(await channel.send(embed=embed))
            else:
                parts = compose(label, text, posts)
                for message in parts:
                    try:
                        sent.append(await channel.send(message))
                    except Exception as e:
                        if not sent:
                            raise
                        # What is in the channel was said: recorded as sent, and not said again.
                        arrived = [parts[0].removeprefix(label).strip(), *parts[1:len(sent)]]
                        log_warning(f"[unprompted] {source} broke off after {len(sent)} part(s): {type(e).__name__}: {e}")
                        return

        # A send guard is retained in the queue and runs only when Discord delivery
        # is attempted. Its context manager records the broadcast only after sends
        # complete successfully.
        if send_guard is None:
            await _send_to_channel()
        else:
            async with send_guard(body) as allowed:
                if not allowed:
                    log_debug(f"[unprompted] {source} suppressed as a recent duplicate")
                    return Spoken(False, reason="recent duplicate opener")
                await _send_to_channel()

        if arrived is not None:
            body, posts = "\n\n".join(arrived), None
        said(bot_state, body)
        if not manual and bot_state is not None:
            record(bot_state, source=source)

    if on_sent is not None:
        try:
            result = on_sent()
            if inspect.isawaitable(result):
                await result
        except Exception as e:
            log_warning(f"[unprompted] {source} went out, and what it keeps of that was not saved: {type(e).__name__}: {e}")

    # Whether anyone answers it is recorded when they reply (post_answers).
    try:
        from utils.core import post_answers
        await asyncio.to_thread(post_answers.posted, [getattr(m, "id", None) for m in sent],
                                getattr(channel, "id", ""), source, post_answers.about_of(trigger, brief))
    except Exception as e:
        swallowed(e)

    # Memory keeps what she said, not the label: the label is framing for the
    # reader. Not the overnight log: a bulletin of readings held as one of her
    # turns gets copied into later replies as a way of talking.
    if source != "overnight":
        try:
            # `unprompted`: it answered nobody, so a reply to it is addressed
            # to her, not to whoever spoke before it. Through the state's own
            # path: it holds the lock the snapshot writer reads under, and
            # stamps the channel's activity.
            from utils.infrastructure.system.yaml_config import config
            bot_state.append_channel_turns(channel.id, [
                {"role": "assistant", "content": body, "timestamp": time.time(), "unprompted": True}],
                maxlen=config.max_memory_messages)
        except Exception as e:
            swallowed(e)

    bluesky, kept = None, ""
    if arrived is not None and cross_post:          # nor half a post, nor an end nobody here has read
        cross_post, kept = False, "it broke off here"
    if cross_post and (cross_posts(source) or cross_posts_x(source)):
        kept = await asyncio.to_thread(keep_in_server, body, trigger, bot_state)
        cross_post = not kept
    if cross_post and cross_posts(source):
        try:
            if posts and len(posts) > 1:
                from utils.social.kaia_bluesky import post_thread_to_bluesky
                bluesky, _ = await post_thread_to_bluesky(posts)
            else:
                from utils.social.kaia_bluesky import post_to_bluesky
                bluesky, _ = await post_to_bluesky(body)
        except Exception as e:
            bluesky = False
            log_warning(f"[unprompted] Bluesky cross-post failed: {e}")

    if cross_post and cross_posts_x(source):
        try:
            from utils.social.kaia_twitter import post_quip_to_x
            first = posts[0] if posts else body
            hook = first + (" (thread on bsky)" if posts and len(posts) > 1 and bluesky else "")
            await post_quip_to_x(hook if len(hook) <= 280 else hook[:277] + "...")
        except Exception as e:
            log_warning(f"[unprompted] X cross-post failed: {e}")

    if source == "quip":
        try:
            from utils.core.kaia_desires import desire_engine
            desire_engine.satisfy("creative", 0.25)    # a quip is a small thing made
        except Exception as e:
            swallowed(e)
    where = f" (kept off her public feeds: {kept})" if kept else "" if bluesky is None \
        else (" + Bluesky" if bluesky else " (Bluesky failed)")
    log_success(f"[unprompted] {source} posted as {label or '(no label)'}{where}: {body[:70]}")
    return Spoken(True, label=label, bluesky=bluesky)
