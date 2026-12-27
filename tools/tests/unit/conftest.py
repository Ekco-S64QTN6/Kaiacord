"""Harnesses for driving one turn through the real message pipeline offline."""
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def build_messages():
    """build_messages(text, author="Ekco", parent_context=None, replies_to_her=False, channel="den",
    history=(), attachments=(), root_context=None) -> the messages `_construct_messages` would send to the model for that turn."""
    from utils.core.intent_classifier import IntentParser
    from utils.core.message_context import MessageContext
    from utils.core.message_processor import MessageProcessor
    from utils.infrastructure.system.yaml_config import config

    def build(text, author="Ekco", parent_context=None, replies_to_her=False, channel="den",
              history=(), attachments=(), root_context=None):
        who = MagicMock()
        who.display_name = who.name = author
        who.id = 1
        msg = MagicMock()
        msg.platform, msg.author, msg.content = "discord", who, text
        msg.attachments, msg.embeds, msg.stickers = list(attachments), [], []
        msg.channel.id, msg.channel.name = 1, channel
        ctx = MessageContext(message=msg, sanitized_content=text, is_social=False, is_mention=True,
                             is_dm=False, parent_context=parent_context, root_context=root_context, start_time=0.0)
        ctx.replies_to_her = replies_to_her
        ctx.intent = IntentParser().fast_parse(text)
        p = MessageProcessor.__new__(MessageProcessor)
        p.config = config
        return p._construct_messages(ctx, {"persona": "P", "rag": "", "history": list(history)})

    return build


@pytest.fixture
def log_turn(monkeypatch):
    """log_turn(is_dm, text="this is between us", reply="understood.") runs the real
    background logging step and returns what reached each store:
    {"shared": [...], "private": [...], "events": [...]}. `parent_context` is a line of
    hers it answers; `kept` and `loops`, lists, receive the turns and open loops kept. Her mood, needs and
    belief arguments are live state under memory/ and are patched out."""
    from utils.core import dm_log, kaia_mood, kaia_desires, relationship_manager, conversation_beliefs
    from utils.core.message_context import MessageContext
    from utils.core.message_processor import MessageProcessor
    from utils.infrastructure.system.yaml_config import config

    seen = {"shared": [], "private": [], "events": []}

    class Rag:
        async def log_user_interaction_async(self, *a):
            seen["shared"].append(a)

    class State:
        relationships, pending_afterthoughts = {}, []
        def channel_memory_snapshot(self, cid): return []
        def append_channel_turns(self, *a, **k): pass
        def update_relationship(self, *a, **k): pass
        def set_open_loop(self, uid, said): return False
        def save(self): pass

    class Learner:
        async def learn_from_interaction(self, *a): pass

    monkeypatch.setattr(dm_log, "record", lambda *a: seen["private"].append(a))
    monkeypatch.setattr(kaia_mood.emotional_arc, "update", lambda *a, **k: None)
    monkeypatch.setattr(kaia_desires.desire_engine, "observe_exchange", lambda *a, **k: None)
    monkeypatch.setattr(relationship_manager, "detect_event_type",
                        lambda own, reply: seen["events"].append((own, reply)))
    monkeypatch.setattr(conversation_beliefs, "note_argument", lambda *a, **k: None)

    def run(is_dm, text="this is between us", reply="understood.", parent_context=None,
            history=(), kept=None, loops=None):
        p = MessageProcessor.__new__(MessageProcessor)
        state = State()
        state.channel_memory_snapshot = lambda cid: list(history)
        if kept is not None:
            state.append_channel_turns = lambda cid, turns, **k: kept.extend(turns)
        if loops is not None:
            state.set_open_loop = lambda uid, said: loops.append(said) or True
        p.config, p.rag, p.bot_state, p.personalization_engine = config, Rag(), state, Learner()
        p.stats_tracker = SimpleNamespace(record_response_time=lambda t: None)
        p._bg_semaphore = asyncio.Semaphore(1)
        author = SimpleNamespace(id=1, name="Starkind", display_name="Starkind")
        msg = SimpleNamespace(author=author, attachments=[], embeds=[], stickers=[], content=text,
                              channel=SimpleNamespace(id=7), guild=None if is_dm else object(),
                              platform="discord")
        ctx = MessageContext(message=msg, sanitized_content=text, is_social=True, is_mention=True,
                             is_dm=is_dm, parent_context=parent_context, start_time=0.0)
        ctx.replies_to_her = bool(parent_context)
        ctx.response_text = reply
        asyncio.run(p._background_logging_and_memory(ctx))
        return seen

    return run
