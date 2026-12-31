"""
Curiosity Scanner
=================
Scans a user's recent interaction logs for unresolved mentions.
Returns a short follow-up prompt string if something worth asking about is found.

Usage:
    from utils.core.curiosity_scanner import get_curiosity_prompt
    prompt = get_curiosity_prompt(user_id, user_name, knowledge_base_dir)
    if prompt:
        # inject prompt into system context
"""

import os
import re
import time
from typing import Optional
from utils.core import chat_turns
from utils.core.rag_utils import LINKED_ACCOUNTS, log_owner
from utils.core.sanitizer import excerpt
from utils.infrastructure.logging.kaia_logger import log_info

# Something the speaker said *they* would do. The subject has to be them:
# "blizzard is going to try", "keep working on that zen" and "was hoping to"
# matched when any subject would do, and were half of all hits.
_I = r"(?:i|we)"
_I_AM = r"(?:i'?m|i am|we'?re|we are)"
_UNRESOLVED_PATTERNS = [
    re.compile(rf"\b{_I}'?ll\s+(?:let you know|update you|check|test|try|look into|fix|get back)\b", re.IGNORECASE),
    # "going to fix it tonight" at the start of a sentence: the "i" dropped.
    re.compile(rf"(?:\b{_I_AM}\s+|(?:^|[.!?]\s+))(?:going to|gonna)\s+(?:try|check|fix|test|look into|work on|start|finish|build|run)\b", re.IGNORECASE),
    re.compile(rf"\b{_I}\s+will\s+(?:try|check|look|test|fix|update|work on)\b", re.IGNORECASE),
    re.compile(rf"\b{_I_AM}\s+(?:working on|planning to|hoping to)\b", re.IGNORECASE),
    re.compile(rf"\b{_I}\s+(?:plan|hope)\s+to\b", re.IGNORECASE),
    re.compile(r"\bget back to you\b", re.IGNORECASE),
    re.compile(r"\bnext time\s+(?:i|i'll|we|we'll|let's)\b", re.IGNORECASE),
]

# Patterns that suggest resolution — the thing was completed or closed
_RESOLVED_PATTERNS = [
    re.compile(r"\b(?:it worked|fixed it|done|finished|completed|solved|resolved)\b", re.IGNORECASE),
    re.compile(r"\bended up\b", re.IGNORECASE),
    re.compile(r"\bturned out\b", re.IGNORECASE),
]

_COOLDOWN_SECONDS = 48 * 3600  # 48 hours minimum between curiosity prompts per user


def get_curiosity_prompt(user_id: str, user_name: str, knowledge_base_dir: str,
                          last_sent_timestamps: dict) -> Optional[str]:
    """
    Scan user's recent interaction logs for unresolved mentions.
    
    Args:
        user_id: Discord user ID string.
        user_name: Display name for log path matching.
        knowledge_base_dir: Root of the knowledge_base directory.
        last_sent_timestamps: Dict of {user_id: timestamp} from bot_state.curiosity_last_sent.
    
    Returns:
        A prompt injection string like "[follow-up note: user mentioned X — ask if natural]",
        or None if nothing found or cooldown hasn't passed.
    """
    # Cooldown check
    last_sent = last_sent_timestamps.get(str(user_id), 0.0)
    if time.time() - last_sent < _COOLDOWN_SECONDS:
        return None

    # Find user's log folder
    user_log_dir = _find_user_log_dir(user_id, user_name, knowledge_base_dir)
    if not user_log_dir:
        return None

    # Adaptive lookback: frequent users get 3 days, infrequent get 14
    now = time.time()
    turns = chat_turns.recent(user_log_dir, now - 31 * 86400, now)
    last_said = max((t.ts for t in turns if not t.hers), default=0.0)
    days_since_last = (now - last_said) / 86400 if last_said else 999
    
    if days_since_last > 30:
        return None  # Too stale for curiosity
    elif days_since_last > 7:
        lookback_days = 14
    else:
        lookback_days = 3

    # Look for unresolved mentions
    unresolved = _find_unresolved_mentions([t for t in turns if t.ts >= now - lookback_days * 86400])
    if not unresolved:
        return None

    # Build the injection prompt (keep it short and soft)
    mention = unresolved[0]  # Take the first unresolved mention
    prompt = (
        f"[follow-up note: {user_name} mentioned '{excerpt(mention, 120)}' recently "
        f"— if the conversation allows naturally, ask how it went. "
        f"Don't force it. One sentence only.]"
    )
    log_info(f"🔍 Curiosity Scanner: injected unresolved mention '{mention[:60]}...' for {user_name}")
    return prompt


def _find_user_log_dir(user_id: str, user_name: str, knowledge_base_dir: str) -> Optional[str]:
    """The user's log folder under knowledge_base/user_logs/: `<Name>_<id>`, or the
    account's own name for one on another platform.

    By id: another account with the same name is somebody else's history. By name
    only for someone with no real id to look for.
    """
    user_logs_root = os.path.join(knowledge_base_dir, 'user_logs')
    if not os.path.isdir(user_logs_root):
        return None

    folders = [f for f in os.listdir(user_logs_root)
               if not f.startswith(('.', '_'))
               and os.path.isdir(os.path.join(user_logs_root, f))]
    uid = str(user_id)
    for folder in folders:
        if log_owner(folder)[0] == LINKED_ACCOUNTS.get(uid, uid):
            return os.path.join(user_logs_root, folder)
    if uid.startswith("social_") or re.fullmatch(r"\d{15,20}", uid):
        return None
    # The whole name, not its first word: `Tenno_Henka_<id>` is not "Tenno"'s, and
    # a prefix match put one person's plan in front of another.
    if user_name:
        want = user_name.lower()
        for folder in folders:
            stem = re.sub(r"_\d+$", "", folder)
            if stem.lower() == want:
                return os.path.join(user_logs_root, folder)
    return None


def _find_unresolved_mentions(turns: list) -> list:
    """What the person said they would do, with no word soon after of it being done:
    `turns` as `chat_turns` reads them, in order. The latest first."""
    candidates = []
    for i, turn in enumerate(turns):
        if turn.hers:
            continue
        after = "\n".join(t.text for t in turns[i:i + 6])
        if any(p.search(after) for p in _RESOLVED_PATTERNS):
            continue
        for line in turn.text.split("\n"):
            line = line.strip()
            if len(line) >= 15 and any(p.search(line) for p in _UNRESOLVED_PATTERNS):
                candidates.append(line)
    # Most recent first: the prompt takes the first one.
    return candidates[::-1][:3]
