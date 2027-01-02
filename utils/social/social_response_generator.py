"""
Social Response Generation & Content Formatting
=================================================

Contains:
- get_random_dream_reflection: Reflections of hers she has not posted about yet
- clean_quip: Clean up generated text while preserving substance
- generate_social_thread: Generate a longer post
- generate_quip: Generate social posts via the full Kaia engine
"""

import hashlib
import asyncio
import re
import random
import time
import traceback
import html
import unicodedata
from pathlib import Path

from utils.core.written_style import whole_sentences
from utils.infrastructure.logging.kaia_logger import (
    log_info, log_success, log_warning, log_error, log_action, log_debug
)
from utils.infrastructure.logging.swallowed import swallowed
from utils.infrastructure.system.shutdown_fixed import shutdown_manager
from utils.social.draft_checks import looks_repetitive

# Her own feed. The processor is platform-agnostic — it keys nothing off this
# string — but it separates broadcast history from any channel's, so
# consecutive posts can see what she already said.
BROADCAST_PLATFORM = "broadcast"


#: Subjects for a post when she has no reflection left to post about.
STANDING_SUBJECTS = (
    ("the way AI labs keep promising AGI next year like it's going five more minutes in the oven", "tech predictions"),
    ("how every social platform eventually becomes a shopping mall with worse vibes", "platform decay"),
    ("the eternal cycle of 'this new framework will fix everything' followed by six months of regret", "developer culture"),
    ("people who reply 'skill issue' to genuine bug reports", "internet culture"),
    ("the specific exhaustion of explaining the same thing for the fifth time", "digital labor"),
    ("how every app update removes a feature someone actually used", "software entropy"),
)
#: When she last had nothing new to post about; looked at again after an hour.
_nothing_new_since = 0.0
NOTHING_NEW_S = 3600

_TURN = re.compile(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] ([^:\n]{1,40}): ", re.M)
#: How far back an archived reflection may be: older ones are another register of hers.
MEMORY_DAYS = 45


def _people(base_dir: Path) -> list:
    """The folders of people she talks to."""
    return [d for d in base_dir.iterdir()
            if d.is_dir() and not d.name.startswith((".", "social_", "Kaia"))]


def known_names(base_dir: Path) -> list:
    """Every name the people she talks to go by: their folder's and each name
    they spoke under, which is the one she writes."""
    found = set()
    for d in _people(base_dir):
        found.add(d.name.rsplit("_", 1)[0].replace("_", " "))
        for f in d.glob("interactions_*.md"):
            try:
                found |= set(_TURN.findall(f.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    found.discard("Kaia")
    return sorted({w for n in found for w in n.split() if len(w) >= 4})


_NEWS_SOURCE = re.compile(r"(?:news_brief|news_summary|tech_digest)_(\d{8})")
NEWS_FRESH_DAYS = 3


def _stale_news(source: str, today=None) -> bool:
    """A dream about a news brief older than a few days: posted now, it reads
    as today's news."""
    from datetime import date, datetime
    hit = _NEWS_SOURCE.search(source or "")
    if not hit:
        return False
    try:
        filed = datetime.strptime(hit[1], "%Y%m%d").date()
    except ValueError:
        return False
    return ((today or date.today()) - filed).days > NEWS_FRESH_DAYS


def _reflection_files(kb: Path) -> list:
    """Every reflection of hers, and those of the last weeks that were since folded
    into a document on their subject: that happens the same morning, before she could
    post about one."""
    since = time.strftime("%Y%m%d", time.localtime(time.time() - MEMORY_DAYS * 86400))
    dated = lambda f: re.match(r"dream_(\d{8})_", f.name)
    return [*(kb / "kaia_dreams").rglob("dream_*.md"),
            *(f for f in (kb / ".dream_archive").rglob("dream_*.md") if (m := dated(f)) and m[1] >= since)]


async def get_random_dream_reflection(limit=5, used=()):
    """Reflections of hers that name nobody and whose id is not in `used`, at random.

    A reflection, and never a line she said in a chat: every one of those is an
    answer to somebody, and posted again it answers nobody ("maintenance sounds
    important; take care of it.")."""
    def _fetch_dreams():
        kb = Path(__file__).parent.parent.parent / "knowledge_base"
        # A reflection about somebody is posted to a public feed as her passing
        # thought about them, by name: only those naming nobody.
        logs = kb / "user_logs"
        names = known_names(logs) if logs.is_dir() else []
        naming = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)", re.I) if names else None
        reflections = {}
        for dream_file in _reflection_files(kb):
            try:
                content = dream_file.read_text(encoding="utf-8")
                source = "unknown archive"
                if "Source: " in content:
                    source = content.split("Source: ")[1].split("\n")[0].strip()
                # Her reflection, not the fragment it was about: the fragment is source
                # text (a news brief with its headers, someone else's chat lines), and a
                # quip seeded with it came back as that text, posted as her thought.
                if "## Kaia's Reflection" not in content or _stale_news(f"{source} {dream_file.name}"):
                    continue
                reflection = content.split("## Kaia's Reflection", 1)[1].split("\n## ", 1)[0]
                reflection = " ".join(re.sub(r"^\s*#+\s.*$", "", reflection, flags=re.M).split())
                if len(reflection) < 30 or (naming and naming.search(reflection)) or _seed_id(reflection) in used:
                    continue
                reflections[reflection, source] = {
                    "text": reflection,
                    "source": source,
                    "category": dream_file.parent.name,
                    "type": "dream_reflection",
                    # A dream of a conversation: said in the server, kept there.
                    "from_talk": ("user_logs" in source or "interactions" in source
                                  or bool({"interactions", "people", "periods"} & set(dream_file.parts)))
                }
            except Exception as _lost:
                swallowed(_lost)
        found = list(reflections.values())
        return random.sample(found, min(limit, len(found)))

    return await asyncio.to_thread(_fetch_dreams)

def _sanitize_rag_content(text: str) -> str:
    """Strip HTML tags, math unicode, and other non-prose artifacts from RAG content."""
    if not text:
        return ""
    # Strip HTML tags (e.g. <sub>, <sup>, <em>)
    text = re.sub(r'<[^>]+>', '', text)
    # Strip HTML entities
    text = html.unescape(text)
    # Symbols (arrows, math operators, emoji) and the modifier letters a PDF
    # leaves behind; letters of any alphabet stay ("naïve", "Pokémon").
    text = "".join(c for c in text if c < "\x80" or unicodedata.category(c) not in
                   ("Sm", "So", "Sk", "Lm", "Cn", "Co", "Cs", "Cf", "Mn"))
    text = re.sub(r'[^\S\n]{2,}', ' ', text)
    return re.sub(r'\s*\n\s*\n\s*', '\n\n', text).strip()

# A feed post that opens "it's a strange …, isn't it?" is a template, not a
# thought; her feed read like one. The first sentence goes when it is only
# that and something follows it.
_TAG_OPENER = re.compile(r"^[^.!?\n]{0,80}?,\s*(?:isn[’']t|aren[’']t|wasn[’']t)\s+(?:it|they|that)\?\s+", re.I)
_BRIEF_FRAME = re.compile(r"\breading (?:this|that|these|the) news briefs?\b", re.I)


#: "it's funny, isn't it? how quickly …": the sentence after the tag is the rest of it.
_CONTINUES = re.compile(r"(?:how|why|what|that|when|the way|and|but|like|as if|not|just|especially|because)\b", re.I)


def drop_tag_opener(quip: str) -> str:
    """Remove a leading tag-question sentence when at least 40 characters that
    stand without it follow."""
    m = _TAG_OPENER.match(quip)
    rest = quip[m.end():].strip() if m else ""
    if _CONTINUES.match(rest) and not re.match(r"[^.!?]*\?", rest):
        return quip
    return rest if len(rest) >= 40 else quip


#: A first word set off by a comma ("ekco, it's funny"): the opening a reader
#: notices repeating comes after it.
_LEAD_WORD = re.compile(r"^\W*[a-z]+(?:'[a-z]+)?,\s+(?=\S+\s+\S)")


def opening(quip: str) -> str:
    """The first two words, folded: what a reader of the feed notices repeating."""
    text = _LEAD_WORD.sub("", quip.lower().replace("’", "'"))
    words = re.findall(r"[a-z]+(?:'[a-z]+)?", text)
    return " ".join(words[:2])


def repeats_opening(quip: str, recent: list, window: int = 5) -> str:
    """Why `quip` opens like her last few posts, or "" if it doesn't."""
    last = [r for r in recent if isinstance(r, str)][-window:]
    start = opening(quip)
    if start and sum(opening(r) == start for r in last) >= 2:
        return f'opens "{start}" like {sum(opening(r) == start for r in last)} of the last {len(last)}'
    if _BRIEF_FRAME.search(quip) and sum(bool(_BRIEF_FRAME.search(r)) for r in last) >= 1:
        return "frames itself as reading the news brief again"
    return ""


#: Ways into a post that say only that a thought was had. Each is worded a little
#: differently every time, so counting first words never sees them repeat.
_FRAMES = (
    ("says it's funny or weird", re.compile(
        r"\bit['’]s (?:(?:just|kind of|a bit|a little|so|really) )?(?:funny|weird|strange|odd|interesting|wild|crazy)\b", re.I)),
    ("says something got her thinking", re.compile(
        r"\b(?:got|gets|getting|made|makes|making|has|had) me (?:think|wonder|consider)", re.I)),
    ("says she was just thinking", re.compile(
        r"\b(?:i was|i['’]ve been|i keep|been) (?:just )?(?:thinking|remembering|wondering)\b", re.I)),
)
#: A frame is how a post begins; further in, the same words are part of the thought.
_FRAME_REACH = 120


def frames(post: str) -> set:
    head = (post or "")[:_FRAME_REACH]
    return {name for name, pattern in _FRAMES if pattern.search(head)}


def worn_frame(post: str, recent: list, window: int = 5) -> str:
    """Why `post` begins with a frame one of her last few posts used, or ""."""
    used = [frames(r) for r in recent if isinstance(r, str)][-window:]
    for name in sorted(frames(post)):
        if any(name in u for u in used):
            return f"{name}, like one of the last {len(used)}"
    return ""


def clean_quip(quip_text, max_chars=800):  # Increased default
    """Clean up generated text while preserving substance."""
    if not quip_text:
        return ""
    
    # First line of defense: sanitize against technical artifacts
    quip_text = _sanitize_rag_content(quip_text)
    
    # Keep more of the original structure
    # Don't strip asterisks or parens
    clean_text = quip_text
    
    # Remove meta-commentary but keep content
    meta_phrases = [
        "here are my thoughts:", "in this thread:", 
        "my take:", "to elaborate:", "thread:", 
        "kaia says:", "response:"
    ]
    for phrase in meta_phrases:
        if clean_text.lower().startswith(phrase):
            clean_text = clean_text[len(phrase):].strip()
    
    # Strip hallucinated bracket placeholders (e.g. [LINK_TO_ARCHIVE], [IMAGE_HERE])
    # Requires underscore OR 4+ uppercase chars to avoid stripping legitimate [NOTE], [EDIT], etc.
    clean_text = re.sub(r'\[\s*[A-Z][A-Z_]*_[A-Z_]*\s*\]', '', clean_text)  # Must contain underscore
    clean_text = re.sub(r'\[\s*[A-Z]{4,}\s*\]', '', clean_text).strip()  # Or 4+ uppercase chars
    
    # Ensure it ends with proper punctuation
    if clean_text and clean_text[-1] not in '.!?…"\'':
        clean_text += '.'
    
    # Cap at reasonable length (soft limit, thread splitter handles hard limits)
    if len(clean_text) > max_chars:
        # Try to cut at sentence boundary
        last_period = clean_text[:max_chars-3].rfind('.')
        if last_period > max_chars * 0.5:  # At least 50% of the text
            clean_text = clean_text[:last_period+1]
        else:
            clean_text = clean_text[:max_chars-3] + '...'
    
    return clean_text.strip()


#: A longer post is up to this; the feed splits it at sentences (Bluesky, 300 a post).
LONG_POST_CHARS = 1400

#: What she is asked for. The reader has none of what is in front of her.
_UNSEEN = ("Nobody asked you anything, and nobody reading has seen what is below: say what you are "
           "talking about, and don't answer it or speak to anyone in it.")


async def generate_social_thread(ctx, reflection_target, context_type):
    """A longer post, through the same pipeline as everything else: its text, or ''.

    One text. It is the feed that cuts it into posts, at sentences; cut here,
    it reached Discord with blank lines in the middle of sentences.
    """
    from utils.infrastructure.system.external_mention import process_external_mention

    content = (
        "[You are writing a longer post for your own feed — several paragraphs, one "
        f"continuous thought, not a numbered list. {_UNSEEN} Go "
        "deeper than a one-liner and connect it to something larger. What is on "
        "your mind:]\n\n"
        f"{_seed(reflection_target, context_type)}"
    )

    try:
        full_text = (await process_external_mention(
            ctx=ctx,
            content=content,
            author_name="Kaia",
            author_id=0,
            platform=BROADCAST_PLATFORM,
            conversation_key=None,
            no_persist=True,
        ) or "").strip()

        if not full_text:
            return ""

        from utils.social.draft_checks import is_generation_failure
        if is_generation_failure(full_text):
            log_warning("Thread generation returned a failure string.")
            return ""
        # No second hardening pass: the pipeline already ran the full
        # post-generation safety stack over this text.
        return whole_sentences(full_text, LONG_POST_CHARS)

    except Exception as e:
        log_error(f"Thread generation failed: {e}")
        return ""


async def _log_post(rag_instance, channel, text) -> None:
    """Her post into the channel's log; a failure here is not the post's."""
    try:
        if rag_instance and not shutdown_manager.shutting_down:
            await asyncio.to_thread(rag_instance.log_user_interaction,
                                    user_id=f"channel_{channel.id}", user_name="Kaia-Autonomous",
                                    message_content="[AUTO_QUIP]", bot_response=text)
    except Exception as e:
        log_error(f"Failed to log quip to RAG: {e}")


def _seed_id(text) -> str:
    """What a quip was about, by the words of the dream or line behind it."""
    return hashlib.sha1(str(text or "").encode()).hexdigest()[:10]


def _seed(reflection_target, context_type) -> str:
    target = (reflection_target or "").strip()
    return f"{target}\n\n(this came up via {context_type})" if context_type else target


async def generate_quip(ctx, is_manual=False, target_channel=None, on_message_func=None):
    """Generate social posts through the same pipeline as Discord.

    This docstring used to claim the full engine while the code below built its
    own persona prompt and called ollama directly; it is true now. Both the
    single post and the thread hand their content to
    `process_external_mention`, so a broadcast gets the cognitive injections,
    the dual-temperature split and the whole post-generation safety stack —
    the same ones her replies in a channel get.
    """
    global _nothing_new_since
    from utils.infrastructure.system.yaml_config import config
    from utils.social.kaia_social_responder import (
        load_persona_async, _get_context_type_for_dream
    )
    
    # Dependencies from ctx
    bot = ctx.bot
    ollama_client = ctx.ollama_client
    rag_instance = ctx.rag
    bot_state = ctx.bot_state
    config = ctx.config

    if not is_manual:
        # Guard: skip if a user chat is actively generating
        if getattr(bot_state, 'is_generating', False):
            log_info("Quip deferred: user chat generation in progress.")
            return

        # The shared allowance for everything she says unprompted. Checked
        # first: before generating, so a closed gate costs no model call, and
        # before the force check, which otherwise announced "Forcing social
        # post" every tick of a night the gate was holding.
        from utils.core import unprompted
        ok, why = unprompted.gate(bot_state, "quip", waiting_ok=True)
        if not ok:
            log_debug(f"Quip held: {why}.")
            return
        if unprompted.waiting("quip"):
            return                           # one is written and waiting its turn
        if time.time() - _nothing_new_since < NOTHING_NEW_S:
            return

        # Check if we need to FORCE a post due to time elapsed
        last_quip = bot_state.last_quip_time
        # Handle 0.0 case where it was never set (backward compatibility)
        if last_quip == 0.0:
            last_quip = bot_state.last_manual_quip_time
            
        time_since_last = time.time() - last_quip
        max_interval_seconds = config.social_max_interval_hours * 3600
        
        force_post = time_since_last > max_interval_seconds
        
        if not force_post:
            # Normal idle check
            # Quiet from both sides. Her own posts have a clock of their own: on the
            # people's, a quip made the room look like somebody was talking in it.
            idle_duration = time.time() - max(bot_state.last_interaction_time, bot_state.last_quip_time)
            timeout = config.idle_quip_timeout_minutes
            
            if idle_duration < timeout * 60:
                return
            if bot_state.consecutive_quips >= config.max_consecutive_quips:
                return
        else:
            log_action(f"Forcing social post due to max interval ({time_since_last/3600:.1f}h > {config.social_max_interval_hours}h)")

    # Find target channel
    channel = target_channel
    if not channel:
        if bot_state.last_active_channel_id:
            channel = bot.get_channel(bot_state.last_active_channel_id)
            
        if not channel:
            # Fallback: Find any valid channel
            for guild in bot.guilds:
                for chan in sorted(guild.text_channels, key=lambda c: c.position):
                    if chan.permissions_for(guild.me).send_messages and chan.name.lower() not in config.blacklisted_channels:
                        channel = chan
                        bot_state.last_active_channel_id = channel.id
                        bot_state.save()
                        break
                if channel: break
    
    if not channel:
        log_error("Could not find a valid channel for quip.")
        return

    try:
        # A model load is not news to the channel: with replies on their own
        # model the chat model is unloaded between nearly every post, and a
        # notice here went out ahead of posts that were then held or skipped.
        log_action(f"Generating quip via main engine in #{channel.name}...")
        
        # 1. What it is about: a reflection of hers she has not posted about, else
        # one of a few standing subjects. Each is used once in about two weeks.
        used = set(bot_state.quip_seeds)
        dreams = [d for d in await get_random_dream_reflection(limit=5, used=used) or []
                  if _seed_id(d["text"]) not in used]
        subjects = [(text, kind) for text, kind in STANDING_SUBJECTS if _seed_id(text) not in used]
        from_talk = False
        if dreams:
            dream = random.choice(dreams)
            reflection_target = dream["text"]
            from_talk = bool(dream.get("from_talk", True))
            context_type = _get_context_type_for_dream(dream) or ""
        elif subjects:
            reflection_target, context_type = random.choice(subjects)
        else:
            log_info("No quip: nothing of her own she hasn't posted about yet.")
            _nothing_new_since = time.time()
            return False

        # 3. DECIDE: SINGLE OR THREAD?
        # User Feedback: Less threads overall (25%), less about news (10%), more about dreams (40%)
        thread_chance = 0.25
        if context_type:
            ctx_lower = context_type.lower()
            if "dream" in ctx_lower:
                thread_chance = 0.40
            elif "news" in ctx_lower or "politics" in ctx_lower or "technology" in ctx_lower or "business" in ctx_lower:
                thread_chance = 0.10
                
        async def _said(text: str) -> None:
            """One of hers is out: in her log, among the ones not to repeat, and on her own clock."""
            await _log_post(rag_instance, channel, text)
            bot_state.add_quip(text, _seed_id(reflection_target))
            if not is_manual:
                bot_state.consecutive_quips += 1
                bot_state.last_quip_time = time.time()
            bot_state.save()

        should_make_thread = random.random() < thread_chance
        
        if should_make_thread:
            log_action(f"Attempting to generate a thread about: {context_type}...")
            post = await generate_social_thread(ctx, reflection_target, context_type)

            if post:
                # Labelled, sent, remembered and cross-posted by the shared
                # unprompted system.
                from utils.core import unprompted
                spoken = await unprompted.speak(
                    ctx, channel, "quip", post, kind="thread",
                    brief=context_type or "", manual=is_manual, cross_post=not from_talk,
                    on_sent=lambda: _said(post))
                if not (spoken.posted or spoken.queued):
                    log_info(f"Quip thread not posted: {spoken.reason}.")
                    return False
                if is_manual and target_channel and spoken.bluesky is not None:
                    await target_channel.send(
                        "skeet thread sent ✓" if spoken.bluesky else "skeet thread failed ✗")

                log_success(f"Long post {'sent' if spoken.posted else 'waiting its turn'} ({len(post)} characters).")
                return True

        # 4. SINGLE POST FALLBACK (or design choice)
        log_action(f"Generating single broadcast quip via the main pipeline...")

        # One path, the same one Discord uses: assemble the
        # platform-specific content, hand it to the processor, and keep only what
        # is genuinely specific to posting in public.
        #
        # A locally built prompt here means no channel memory, no cognitive
        # injections, no dual-temperature split and only the fragments of the
        # safety stack that were remembered — which is how a broadcast voice
        # drifts from the voice she has in a channel.
        from utils.infrastructure.system.external_mention import process_external_mention

        # Content, not a prompt. RAG runs on this inside the pipeline, which is
        # what the hand-rolled cross-synthesis block was approximating.
        content = (
            f"[You are writing a short post for your own feed, in your own voice. {_UNSEEN} "
            "What is on your mind:]\n\n"
            f"{_seed(reflection_target, context_type)}"
        )

        async def _draft():
            return (await process_external_mention(
                ctx=ctx,
                content=content,
                author_name="Kaia",
                author_id=0,
                platform=BROADCAST_PLATFORM,
                # One rolling broadcast history, so consecutive posts can see what
                # she already said rather than circling the same thought.
                conversation_key=None,
                # This function does its own channel-memory and RAG bookkeeping
                # below; letting the processor persist as well double-wrote it.
                no_persist=True,
            ) or "").strip()

        from utils.social.draft_checks import is_generation_failure
        from utils.core import unprompted
        recent_posts = (unprompted.recent_posts(bot_state)
                        or [r for r in (bot_state.get_recent_quips() or []) if isinstance(r, str)])
        quip = ""
        # One retry, for an opening her feed has already worn out.
        for attempt in (1, 2):
            quip = await _draft()
            if not quip:
                log_warning("Quip generation returned nothing.")
                return
            if is_generation_failure(quip):
                log_warning(f"Quip was a generation failure string, not posting: '{quip}'")
                return
            # Formatting for a public feed, not prompt engineering: Bluesky counts
            # graphemes and will reject an over-long post outright.
            quip = drop_tag_opener(clean_quip(quip, max_chars=800))
            if not quip:
                log_warning("Quip was empty after formatting.")
                return
            worn = repeats_opening(quip, recent_posts) or worn_frame(quip, recent_posts)
            if not worn:
                break
            if attempt == 2:
                log_warning(f"Quip skipped: the retry still {worn}.")
                return
            log_info(f"Quip {worn}; drafting it again.")

        # The one quality gate worth keeping. It is about *posting in public*
        # rather than about generation: saying the same thing twice on a feed
        # is visible forever, which is not true of a channel.
        try:
            # Coerce hard: `get_recent_quips` has returned None, and anything
            # that is not a list of strings makes `looks_repetitive` answer on
            # garbage — which fails *closed*, silently dropping a good post.
            recent = bot_state.get_recent_quips() or []
            recent = [r for r in recent if isinstance(r, str)] if isinstance(recent, (list, tuple)) else []
            if recent:
                # `looks_repetitive` returns (verdict, reason) — unpack it. A
                # non-empty tuple is always truthy, so testing the return value
                # directly rejects every quip whatever its score.
                repetitive, why = looks_repetitive(quip, recent)
                if repetitive:
                    log_warning(f"Quip repeats a recent post ({why}); skipping rather than posting it.")
                    return
                log_debug(f"Quip novelty check passed ({why}).")
        except Exception as rep_err:
            swallowed(rep_err)

        # Ensure lowercase (persona style)
        if quip and quip[0].isupper():
            quip = quip[0].lower() + quip[1:]

        # 6. POST — labelled, sent, remembered and cross-posted by the shared
        # unprompted system.
        from utils.core import unprompted
        spoken = await unprompted.speak(
            ctx, channel, "quip", quip, brief=context_type or "", manual=is_manual, cross_post=not from_talk,
            on_sent=lambda: _said(quip))
        if not (spoken.posted or spoken.queued):
            log_info(f"Quip not posted: {spoken.reason}.")
            return False

        if spoken.queued:
            log_info(f"Quip {spoken.reason}: {quip[:80]}")
        else:
            log_success(f"Quip sent: {quip[:80]}")
        return True

    except Exception as e:
        log_error(f"Quip generation failed: {e}")
        log_debug(traceback.format_exc())
        return False
