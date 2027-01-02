"""
Kaia Social Media Responder
============================

Unified module for monitoring and responding to mentions on Bluesky and X.

Polls both platforms for mentions and generates AI responses using Kaia's persona.
"""

import os
import asyncio
import json
import re
import random
import time
import traceback
import zlib
from pathlib import Path
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
from utils.infrastructure.logging.kaia_logger import log_info, log_success, log_warning, log_error, log_action, log_debug
from utils.core.response_filter import BotSpeakFilter
from contextlib import asynccontextmanager
from utils.infrastructure.system.shutdown_fixed import shutdown_manager
from utils.infrastructure.system.yaml_config import config
from utils.social.social_tracker import social_tracker

# =============================================================================
# CONSTANTS
# =============================================================================
BLUESKY_CHAR_LIMIT = 300
X_CHAR_LIMIT = 280
MAX_THREAD_REPLIES = 5
MAX_NOTIFICATIONS_FETCH = 50
MAX_THREAD_POSTS = 5
MAX_REPLIED_IDS = 5000

# Persona cache
_persona_cache = None
_persona_last_load = 0


# ── Platform polling ─────────────────────────────────────────────────────
from utils.social.social_bluesky_polling import (              # noqa: F401
    _reconstruct_bluesky_history,
    _get_bluesky_mentions,
    _already_answered,
    _reply_to_bluesky,
    _bluesky_breaker,
)
from utils.social.social_twitter_polling import (              # noqa: F401
    _reconstruct_x_history,
    _get_x_mentions,
    _reply_to_x,
    _x_breaker,
)


def cached_persona() -> str:
    """The last successful read, or the startup fallback, without waiting on disk."""
    return _persona_cache or "You are Kaia, a blunt and grounded resident of this server."


def load_persona() -> str:
    """Load the bot's persona from kaia_persona.md with caching"""
    global _persona_cache, _persona_last_load
    # FIX: Correct path traversal - from utils/social/ up to project root
    # Path: utils/social/kaia_social_responder.py -> utils/social -> utils -> project_root
    project_root = Path(__file__).parent.parent.parent
    persona_file = project_root / 'knowledge_base' / 'kaia_persona.md'
    
    try:
        if not persona_file.exists():
            log_error(f"Persona file NOT FOUND at: {persona_file}")
            
        mtime = persona_file.stat().st_mtime
        if _persona_cache and mtime <= _persona_last_load:
            return _persona_cache
            
        with open(persona_file, 'r', encoding='utf-8') as f:
            content = f.read().strip()
            
            # Bug 3 Fix: Strip hard rules from runtime prompt; keep identity/backstory
            who_she_is_marker = None
            for marker in ["## WHO SHE IS", "## Who She Is"]:
                if marker in content:
                    who_she_is_marker = marker
                    break
            if who_she_is_marker:
                content = "## Who She Is\n" + content.split(who_she_is_marker, 1)[1].strip()
                
            if not content:
                log_warning("Empty persona file. Keeping the last usable persona.")
                return cached_persona()
            _persona_cache = content
            _persona_last_load = mtime
            log_debug(f"Persona loaded successfully from {persona_file} ({len(content)} chars)")
            return _persona_cache
    except Exception as e:
        log_error(f"load_persona() FAILED to read file: {persona_file} — Error: {e}")
        if _persona_cache:
            log_info("Returning persona from memory cache as fallback.")
        return cached_persona()


async def load_persona_async() -> str:
    """Load the bot's persona from kaia_persona.md with caching (Async)"""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, load_persona)

_silenced_replied_ids: set = set()  # Track which IDs have already been logged as skipped this session
_first_poll_done = False

#: How long a mention waits before each try at answering it, and no try after the last.
REPLY_WAITS_S = (0, 5 * 60, 20 * 60)
_reply_tries: Dict[str, tuple] = {}      # mention id -> (tries so far, time of the last)


def _due(mention_id: str) -> bool:
    """Whether a mention may be tried now. A reply that cannot be written or sent
    is not tried at every poll for as long as the mention is in sight."""
    now = time.time()
    for stale in [k for k, (_, last) in _reply_tries.items() if now - last > 86400]:
        del _reply_tries[stale]
    tries, last = _reply_tries.get(mention_id, (0, 0.0))
    return tries < len(REPLY_WAITS_S) and now - last >= REPLY_WAITS_S[tries]


def _trying(mention_id: str, who: str) -> None:
    tries = _reply_tries.get(mention_id, (0, 0.0))[0] + 1
    _reply_tries[mention_id] = (tries, time.time())
    if tries == len(REPLY_WAITS_S):
        log_warning(f"Last try at answering @{who}: {tries - 1} came to nothing.")


def _give_up(mention_id: str) -> None:
    _reply_tries[mention_id] = (len(REPLY_WAITS_S), time.time())




def _get_root_uri(mention: Dict[str, Any]) -> str:
    """Extract root thread URI from a mention dict."""
    root = mention.get('root_uri')
    return root.uri if root and hasattr(root, 'uri') else mention['uri']


def _get_context_type_for_dream(dream: Dict[str, Any]) -> str:
    """What a reflection was about, by the name it goes by: a post that only says
    "that passage" is about nothing to whoever reads it."""
    from utils.core.kaia_day import source_title
    source = str(dream.get('source') or dream.get('metadata', {}).get('source', ''))
    stem = source.replace('\\', '/').rsplit('/', 1)[-1].lower()
    title = source_title(source)[0] if source else ""
    if re.match(r"book\b", stem) or stem.endswith(('.epub', '.pdf')):
        return f"reading a book called {title}"
    if stem.startswith('dream'):
        return "recalling a weird fever dream"
    if title == "old conversations" or title.startswith("a conversation on"):
        return title
    if title and source != "unknown archive":
        return f"reading {title}"
    return f"thinking about {dream.get('category', 'something')}"


async def _save_replied_ids_async():
    """Trigger a state snapshot in the social_tracker (Async)."""
    if shutdown_manager.shutting_down:
        return
    try:
        await social_tracker.save_snapshot()
    except (RuntimeError, asyncio.CancelledError):
        # Silent failure on shutdown/cancellation is expected
        pass
    except Exception as e:
        log_warning(f"Async save of replied IDs failed: {e}")


async def _generate_response(mention_text: str, author_name: str, platform: str, on_message_func, parent_text: Optional[str] = None, root_text: Optional[str] = None) -> Optional[str]:
    """Generate a response using the main Kaiacord engine.
    
    This pipes the mention through the full RAG, memory, and persona pipeline 
    by leveraging the shared inference engine in Kaiacord.py.
    """
    try:
        # Define social-specific variables
        char_limit = 300 if platform == "bluesky" else 280
        author_id = f"social_{platform}_{author_name}"
        
        # ADD DEBUG LOGGING
        log_info(f"Social mention from @{author_name} ({platform}): {mention_text[:50]}...")
        
        response = await mock_external_mention(
            on_message_func=on_message_func,
            content=mention_text,
            author_name=author_name,
            author_id=author_id,
            platform=platform,
            parent_text=parent_text,
            root_text=root_text
        )
        
        draft = response
        if not response:
            log_warning(f"Main engine returned empty response for social mention from @{author_name}.")
            return None
            
        # LOG SUCCESSFUL RETRIEVAL
        log_info(f"Main engine response: {response[:100]}...")
        
        if response:
            response = BotSpeakFilter.harden(response)

        # A stranger is not told about the people she talks to elsewhere.
        if response:
            from utils.core import unprompted
            heard = " ".join(t for t in (author_name, mention_text, parent_text, root_text) if t)
            try:
                settled = await asyncio.to_thread(unprompted.without_server_names, response, heard)
            except Exception as e:
                log_warning(f"Reply to @{author_name} held: the check for server names failed ({type(e).__name__}).")
                return None
            if settled != response:
                log_info(f"[social] someone from the server left out of the reply to @{author_name}.")
                response = settled

        # Enforce char limit strictly for social (Try cutting at sentence end first)
        if response and len(response) > char_limit:
            # Try to cut at the last sentence end (., !, ?) within the limit
            sentences = re.split(r'(?<=[.!?])\s+', response)
            short_resp = ""
            for s in sentences:
                candidate = (short_resp + " " + s).strip()
                if len(candidate) <= char_limit:
                    short_resp = candidate
                else: break
            
            if short_resp:
                response = short_resp
            else:
                # Absolute fallback: hard truncation
                response = response[:char_limit-3].strip() + "..."
            
        return draft.reworded(response) if hasattr(draft, "reworded") else response
        
    except Exception as e:
        log_error(f"Failed to generate social response via main engine: {e}")
        traceback.print_exc()
        return None






async def check_and_reply_mentions(on_message_func):
    """
    Main polling function - check both platforms and reply to mentions.
    
    Call this from a periodic task loop.
    """
    if shutdown_manager.shutting_down:
        return 0

    # Reconcile events written by other tracker instances/processes before
    # applying duplicate-reply and per-thread limits for this polling pass.
    await social_tracker.refresh_from_disk()

    global _first_poll_done
    
    # log_debug("Social media poll started...")
    
    # Load replied IDs if not loaded (Offload to thread)
    # social_tracker loads automatically on init, but we keep this for consistency if needed
    pass
    
    # SAFETY: High-integrity session safety.
    # 1. Reconstruct thread counts from real platform state (prevents loops even if storage wiped)
    # 2. Skip first poll replies (populates history only)
    if not _first_poll_done:
        log_debug("Social media poll started...")
        log_info("Initializing social safety scan (Session Start)...")
        
        # FIX: CONCURRENT RECONSTRUCTION (Strictly honoring enabled flags)
        # Reconstruct thread counts and replied IDs from bot's own recent activity
        # We run these in parallel to prevent stacking serial blocking/IO time.
        tasks = []
        
        if config.bluesky_enabled:
            tasks.append(_reconstruct_bluesky_history(_silenced_replied_ids))
        else:
            log_debug("Bluesky disabled - skipping history reconstruction.")
            
        if config.x_enabled:
            tasks.append(_reconstruct_x_history(_silenced_replied_ids))
        else:
            log_debug("X/Twitter disabled - skipping history reconstruction.")
            
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        
        await _save_replied_ids_async()
        _first_poll_done = True
        log_success("Social safety initialization complete. Thread caps and history restored.")
        # Proceed immediately to process any missed mentions
    
    # FIX: Removed duplicate _first_poll_done = True and total_replies = 0 assignments
    total_replies = 0
    
    # helper for generating response that uses the passed on_message_func
    from utils.infrastructure.system.messaging import was_sent

    async def generate_response_with_callback(text, author, platform, parent_text=None, root_text=None):
        return await _generate_response(text, author, platform, on_message_func, parent_text=parent_text, root_text=root_text)
    
    # Check Bluesky
    if config.bluesky_enabled and config.bluesky_reply_to_mentions:
        mentions = await _get_bluesky_mentions(_silenced_replied_ids, _save_replied_ids_async)
        if mentions:
            log_info(f"Bluesky poll: Found {len(mentions)} unhandled mentions. Processing up to 10.")
        
        for mention in [m for m in mentions if _due(m['id'])][:10]:  # Limit to 10 per poll to clear backlog faster
            if shutdown_manager.shutting_down:
                break
                
            author = mention['author']
            text = mention['text']
            parent_text = mention.get('parent_text')
            root_text = mention.get('root_text')
            
            # ANTI-BOT LOOP PROTECTION (Standardized to 5 replies per user)
            admin_handles = config.get('social.admin_handles', [])
            is_admin = author in admin_handles
            
            # Standardized thread limit check (applies to everyone)
            root_uri = _get_root_uri(mention)
            user_reply_count = social_tracker.get_thread_count(root_uri, author)
            
            # Use MAX_THREAD_REPLIES (5) for everyone
            if not is_admin and user_reply_count >= MAX_THREAD_REPLIES:
                log_warning(f"Thread limit ({MAX_THREAD_REPLIES}) reached for @{author} in thread {root_uri[:30]}. Skipping.")
                _silenced_replied_ids.add(mention['id'])
                continue

            log_info(f"Bluesky mention from @{author}: {text[:50]}...")

            if mention['id'] in _reply_tries:           # a send that failed may have arrived
                arrived = await _already_answered(mention)
                if arrived is None:
                    continue
                if arrived:
                    log_info(f"The reply to @{author} had arrived after all.")
                    await social_tracker.mark_replied(mention['id'], "bluesky", root_uri, author)
                    _silenced_replied_ids.add(mention['id'])
                    await _save_replied_ids_async()
                    continue
            _trying(mention['id'], author)

            response = await generate_response_with_callback(text, author, "bluesky", parent_text=parent_text, root_text=root_text)
            if response:
                success = await _reply_to_bluesky(mention, response)
                if success:
                    was_sent(response)
                    root_uri = _get_root_uri(mention)
                    await social_tracker.mark_replied(mention['id'], "bluesky", root_uri, author)
                    _silenced_replied_ids.add(mention['id'])
                        
                    log_success(f"Replied to @{author} on Bluesky (User thread count: {social_tracker.get_thread_count(root_uri, author)}): {response[:50]}...")
                    await _save_replied_ids_async()  # Async persistence
                    total_replies += 1
    
    # Check X
    if config.x_enabled and config.x_reply_to_mentions:
        mentions = await _get_x_mentions(_silenced_replied_ids)
        if mentions:
            log_info(f"X poll: Found {len(mentions)} unhandled mentions. Processing up to 3.")
        
        for mention in [m for m in mentions if _due(m['id'])][:3]:  # Limit to 3 per poll
            if shutdown_manager.shutting_down:
                break
                
            author = mention['author']
            text = mention['text']
            root_id = mention['root_id']
            mention_id = mention['id'] # Ensure mention_id is available here
            
            # ANTI-BOT LOOP PROTECTION (Standardized to 5 replies per user)
            admin_handles = config.get('social.admin_handles', [])
            is_admin = author in admin_handles
            
            user_reply_count = social_tracker.get_thread_count(root_id, author)
            
            if not is_admin and user_reply_count >= MAX_THREAD_REPLIES:
                log_warning(f"Thread limit ({MAX_THREAD_REPLIES}) reached for @{author} in X thread {root_id}. Skipping.")
                _silenced_replied_ids.add(mention['id'])
                continue

            log_info(f"X mention from @{author}: {text[:50]}...")
            _trying(mention_id, author)
            
            # Fetch context for X (Parent/Root)
            parent_text = None
            root_text = None
            try:
                from utils.social.kaia_twitter import get_x_client
                client = await get_x_client()
                if client:
                    if mention['parent_id']:
                        parent_tweet = await client.get_tweet_by_id(mention['parent_id'])
                        if parent_tweet: parent_text = parent_tweet.text
                    
                    if root_id and root_id != mention['parent_id'] and root_id != mention['tweet_id']:
                        root_tweet = await client.get_tweet_by_id(root_id)
                        if root_tweet: root_text = root_tweet.text
            except Exception as e:
                log_warning(f"Failed to fetch X thread context: {e}")
            
            response = await generate_response_with_callback(text, author, "x", parent_text=parent_text, root_text=root_text)
            if response:
                success = await _reply_to_x(mention, response)
                if success:
                    was_sent(response)
                    await social_tracker.mark_replied(mention_id, "x", root_id, author)
                    _silenced_replied_ids.add(mention_id)
                        
                    log_success(f"Replied to @{author} on X (User thread count: {social_tracker.get_thread_count(root_id, author)}): {response[:50]}...")
                    await _save_replied_ids_async()  # Async persistence
                    total_replies += 1
                elif success is None:                    # it may be up, and X cannot be asked
                    _give_up(mention_id)
    
    if len(_silenced_replied_ids) > 5000:                # it only keeps a line from being logged twice
        _silenced_replied_ids.clear()
    if total_replies > 0:
        log_info(f"Social media polling complete: {total_replies} replies sent")
    
    return total_replies


def mention_channel_id(platform: str, author_id: Any) -> int:
    """The channel a platform user's mentions are remembered under. crc32, not
    hash(): hash() is salted per process, so each restart opened a new channel
    and the saved history was never read again."""
    return zlib.crc32(f"{platform}_{author_id}".encode())


async def mock_external_mention(on_message_func, content: str, author_name: str, author_id: Any, platform: str, parent_text: Optional[str] = None, root_text: Optional[str] = None):
    import uuid
    from utils.infrastructure.system.messaging import Drafted, MockMessage, MockUser, MockChannel

    log_info(f"Mocking {platform} message from {author_name}...")

    # If root/parent text is provided, wrap content with context tags
    # This ensures the engine sees the thread context immediately
    context_prefix = ""
    if root_text and root_text != parent_text:
        context_prefix += f"[ORIGINAL_POST]\n{root_text}\n\n"
    
    if parent_text:
        context_prefix += f"[REPLYING_TO]\n{parent_text}\n\n"
        
    if context_prefix:
        content = f"{context_prefix}[USER_MESSAGE]\n{content}"

    # Use unified Mock infrastructure
    mock_author = MockUser(id=author_id, name=author_name, display_name=author_name)
    channel_id = mention_channel_id(platform, author_id)
    mock_channel = MockChannel(id=channel_id, name=f"{platform}_mentions")
    
    msg = MockMessage(content=content, author=mock_author, channel=mock_channel, platform=platform, awaits_delivery=True)
    
    # Process the message
    await on_message_func(msg)
    
    if msg.channel.sent_messages:
        full_response = "\n".join(msg.channel.sent_messages)
        return Drafted.of(full_response.replace("```\n", "").replace("```", "").strip(), msg)
    return None



# ── Response generation ──────────────────────────────────────────────────
from utils.social.social_response_generator import (           # noqa: F401
    get_random_dream_reflection,
    clean_quip,
    generate_social_thread,
    generate_quip,
)


