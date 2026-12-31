from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any
import discord
import time
from utils.core.kaia_intelligence import Intent
from utils.infrastructure.logging.swallowed import swallowed

@dataclass
class MessageContext:
    """Holds the state of a single message being processed through the pipeline."""
    message: discord.Message
    sanitized_content: str
    is_social: bool = False
    is_mention: bool = False
    is_dm: bool = False
    category: str = "GENERAL"
    root_context: Optional[str] = None
    parent_context: Optional[str] = None
    # The quoted or linked message, when the turn is only pointing at it.
    pointed_at: Optional[str] = None
    # The turn is a reply to something she said (not to a card of hers).
    replies_to_her: bool = False
    #: What the opener of hers they are answering was about (kaia_proactive.what_started).
    opened_with: str = ""
    #: The open model her replies are written by ("Gemma 4 12B"), for when somebody asks.
    runs_on: str = ""
    intent: Optional[Intent] = None
    fast_intent_strategy: Optional[str] = None  # Stashed from fast-path, immune to async overwrite
    history: List[Dict[str, str]] = field(default_factory=list)
    
    # Retrieval & Intelligence
    retrieved_context: str = ""
    status_context: str = ""
    retrieval_confidence: float = 0.0   # 0.0–1.0 avg score of retrieved nodes; 0 = nothing found
    retrieval_node_count: int = 0       # How many nodes passed the threshold
    raw_nodes: List[Any] = field(default_factory=list)
    context_nodes: List[Any] = field(default_factory=list)
    system_prompt: str = ""
    #: The persona exactly as loaded: what the prompt opens with and the warm-up caches.
    persona_text: str = ""
    prompt_messages: List[Dict[str, str]] = field(default_factory=list)
    meant_document: Any = None     # what "that podcast transcript" is (meant_document.Meant)
    from_told: bool = False        # the reply is from what someone told her (told_note)
    is_grounded: bool = False      # the reply was drafted from reference documents
    shown_sources: Optional[set] = None    # files of the passages that fitted in the prompt; None when not known
    quoted_message: Any = None             # the Discord message this one replies to
    cased_text: str = ""                   # the accepted draft before it was lowercased
    grounded_sources: List[str] = field(default_factory=list)   # reference files behind the reply   # exactly what Ollama was sent
    user_traits: Dict[str, Any] = field(default_factory=dict)
    classification_task: Optional[Any] = None
    _is_channel_recall: bool = False
    _channel_refs: Optional[List[str]] = None
    
    # Timing & Performance
    start_time: float = field(default_factory=time.time)
    sent_at: float = 0.0           # when the reply reached the person
    # Timings dict is unused in core flow, kept for telemetry if needed but removed logic from processor
    
    # Result
    response_text: Optional[str] = None
    model: str = ""                # the model that wrote it
    
    @property
    def own_words(self) -> str:
        """What the speaker typed, without quoted posts or fetched pages.

        Heuristics that judge the speaker read this; the prompt, retrieval and
        the token budget read `sanitized_content`, which carries the context.
        """
        from utils.core.sanitizer import user_authored_text
        return user_authored_text(self.sanitized_content)

    @property
    def shows_picture(self) -> bool:
        """The message carries a picture of its own: a frame she took through
        the webcam, an image the speaker attached or linked, or the one in the
        message they are replying to.

        Such a turn is about the picture, so "what's going on in the room" or
        "what's happening in this pic" is a question about what it shows, never
        a recall of the chat."""
        msg = self.message
        if msg is None:
            return False
        frames = getattr(msg, "camera_frames", None)
        if isinstance(frames, (list, tuple)) and frames:
            return True
        try:
            from utils.core.image_links import IMAGE_SUFFIXES, vision_sources
            pictures = vision_sources(msg) or (vision_sources(self.quoted_message) if self.quoted_message else [])
            return any(str(getattr(a, "filename", "") or "").lower().endswith(IMAGE_SUFFIXES) for a in pictures)
        except Exception as _lost:
            swallowed(_lost)
            return False

    @property
    def author_id(self) -> str:
        author = getattr(self.message, 'author', None) if self.message else None
        return str(getattr(author, 'id', '0')) if author else "0"
        
    @property
    def author_name(self) -> str:
        author = getattr(self.message, 'author', None) if self.message else None
        if not author:
            return "unknown"
        return getattr(author, 'display_name', getattr(author, 'name', 'unknown')) or "unknown"
        
    @property
    def channel_id(self) -> int:
        channel = getattr(self.message, 'channel', None) if self.message else None
        return getattr(channel, 'id', 0) if channel else 0
