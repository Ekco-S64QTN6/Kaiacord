import asyncio
from typing import List, Optional
from utils.infrastructure.logging.kaia_logger import log_warning, log_error


def _split_text_into_safe_chunks(text: str, limit: int) -> List[str]:
    """
    Split text into chunks guaranteed to be <= limit characters each.
    Splits by newlines where possible, then words, then hard char slices.
    """
    if not text:
        return []
    
    if len(text) <= limit:
        return [text]

    chunks: List[str] = []
    lines = text.split('\n')
    current_chunk = ""

    for line in lines:
        # If single line itself exceeds limit, split it by words or characters
        if len(line) > limit:
            if current_chunk.strip():
                chunks.append(current_chunk.strip("\n"))
                current_chunk = ""
            
            # Sub-split long line
            words = line.split(' ')
            sub_chunk = ""
            for word in words:
                if len(word) > limit:
                    if sub_chunk.strip():
                        chunks.append(sub_chunk.strip())
                        sub_chunk = ""
                    for i in range(0, len(word), limit):
                        slice_str = word[i:i+limit]
                        if slice_str:
                            chunks.append(slice_str)
                elif len(sub_chunk) + len(word) + 1 > limit:
                    if sub_chunk.strip():
                        chunks.append(sub_chunk.strip())
                    sub_chunk = word + ' '
                else:
                    sub_chunk += word + ' '
            if sub_chunk.strip():
                chunks.append(sub_chunk.strip())
            continue

        if len(current_chunk) + len(line) + 1 > limit:
            if current_chunk.strip():
                chunks.append(current_chunk.strip("\n"))
            current_chunk = line + '\n'
        else:
            current_chunk += line + '\n'

    if current_chunk.strip():
        chunks.append(current_chunk.strip("\n"))

    return [c for c in chunks if c.strip()]


_FENCE_LINE = __import__("re").compile(r"^\s*```([\w+#.-]*)")


def _close_split_fences(chunks: List[str]) -> List[str]:
    """Close a code fence a split left open, and reopen it in the next part.

    Split mid-block, the first message ends inside an unclosed fence and the
    second renders the rest of the code as prose.
    """
    out, open_lang = [], None
    for chunk in chunks:
        reopened = open_lang
        for line in chunk.split("\n"):
            m = _FENCE_LINE.match(line)
            if m:
                open_lang = None if open_lang is not None else m.group(1)
        if reopened is not None:
            chunk = f"```{reopened}\n{chunk}"
        if open_lang is not None:
            chunk += "\n```"
        out.append(chunk)
    return out


async def send_kaia_response(channel, text, use_code_block=False, delivered: Optional[list] = None) -> bool:
    """Split a long message and send it, optionally in Kaia's code-block style.

    True when at least one part reached Discord. A failed send is logged and
    not raised, so a caller that records what she said checks this first:
    otherwise a refused message went into her history as said. The parts after
    one that failed are not sent, a reply with a hole in it being worse than one
    cut short, and `delivered` collects those that arrived: on a long reply that
    broke off, they are what she said."""
    if not text or not str(text).strip():
        log_warning("send_kaia_response called with empty text. Skipping.")
        return False
        
    text_clean = str(text).strip()
    
    # Discord limit is 2000. 
    # Use 1980 for code blocks to leave room for ```\n and \n```
    # Use 1990 for plain text for a small safety margin.
    limit = 1980 if use_code_block else 1990

    # Room for closing and reopening a code fence at a split.
    chunks = _close_split_fences(_split_text_into_safe_chunks(text_clean, limit - 24))
    if not chunks:
        return False
    sent = 0

    for n, chunk in enumerate(chunks):
        if not chunk:
            continue
        if n:
            await asyncio.sleep(0.5)  # between parts only, against rate limiting
        try:
            if use_code_block:
                payload = f"```\n{chunk}\n```"
                if len(payload) > 2000:
                    payload = f"```\n{chunk[:1980]}\n```"
                await channel.send(payload)
            else:
                await channel.send(chunk[:1990])
            sent += 1
            if delivered is not None:
                delivered.append(chunk)
        except Exception as e:
            log_error(f"Failed to send Discord message payload (part {n + 1} of {len(chunks)}, len={len(chunk)}): {e}")
            break
    return sent > 0

#: Discord's ids are timestamps shifted 22 bits, so every real one is above this.
#: A conversation elsewhere is filed under a crc32, which never is.
_LARGEST_CRC32 = 2 ** 32


def is_discord_channel_id(channel_id) -> bool:
    """Whether channel memory filed under this id was said on Discord."""
    try:
        return int(channel_id) >= _LARGEST_CRC32
    except (TypeError, ValueError):
        return False


# ─────────────────────────────────────────────
# MOCKING INFRASTRUCTURE
# Centralized mocks for external platforms
# ─────────────────────────────────────────────

class MockUser:
    def __init__(self, id: int, name: str, display_name: str, bot: bool = False):
        self.id = id
        self.name = name
        self.display_name = display_name
        self.bot = bot

class MockChannel:
    def __init__(self, id: int, name: str = "mock-channel"):
        self.id = id
        self.name = name
        self.sent_messages = []

    async def send(self, content: str = None, **kwargs):
        if content:
            self.sent_messages.append(content)
        return type('MockResponse', (), {'id': 12345})()

    @property
    def typing(self):
        from contextlib import asynccontextmanager
        @asynccontextmanager
        async def _typing():
            yield
        return _typing

class Drafted(str):
    """A reply for somewhere that is not Discord, drafted and not yet sent. Its sender
    calls `was_sent` once the platform has taken it: only then did she say it."""
    record = None

    @classmethod
    def of(cls, text: str, message) -> "Drafted":
        draft = cls(text)
        draft.record = getattr(message, "record_sent", None)
        return draft

    def reworded(self, text: str) -> "Drafted":
        draft = type(self)(text)
        draft.record = self.record
        return draft


def was_sent(draft, text: Optional[str] = None) -> None:
    """`draft` reached the people it was for, as `text` when it was trimmed on the way."""
    record = getattr(draft, "record", None)
    if callable(record):
        record(str(text if text is not None else draft))


class MockMessage:
    def __init__(self, content: str, author: MockUser, channel: MockChannel,
                 platform: str = "discord", no_persist: bool = False,
                 attachments=None, camera_frames=None, awaits_delivery: bool = False):
        # awaits_delivery: the reply still has to be sent by whoever built this.
        # The pipeline leaves `record_sent` here instead of writing it down.
        self.awaits_delivery = awaits_delivery
        self.record_sent = None
        # no_persist: run the pipeline for its output only. Used when drafting
        # a post of her own or a board reply, where nobody is in conversation
        # with her, so writing interaction logs, relationships and open loops
        # against the "author" is wrong.
        self.no_persist = no_persist
        self.content = content
        self.author = author
        self.channel = channel
        self.platform = platform
        self.attachments = list(attachments or [])
        # Pictures she took herself (kaia_webcam), as JPEG bytes: shown to the
        # model inline, never fetched.
        self.camera_frames = list(camera_frames or [])
        self.embeds = []
        self.id = 123456789
        self.guild = None
        self.reference = None
        self.mentions = []

    async def reply(self, content: str = None, **kwargs):
        return await self.channel.send(content, **kwargs)
