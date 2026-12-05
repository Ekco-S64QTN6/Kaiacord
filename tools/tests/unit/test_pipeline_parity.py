"""Every platform uses the Discord pipeline, unmodified.

Every defect an outside platform has had traced to something that made its path
different: a guidance block telling it to "say one thing", a "write at least
3-4 complete sentences" instruction, an addressee anchor Discord got and the
other path was excluded from, a fallback Discord would not accept, a larger
sanitiser cap. The operator's requirement is one Kaia everywhere; these tests
are how that is kept true.
"""
from pathlib import Path
from unittest.mock import MagicMock

import pytest

PROC = Path("utils/core/message_processor.py")


def _ctx(platform):
    from utils.core.message_context import MessageContext

    author = MagicMock()
    author.display_name = "Ekco"
    author.name = "Ekco"
    author.id = 177011971818782721
    channel = MagicMock()
    channel.id = 1
    msg = MagicMock()
    msg.platform = platform
    msg.author = author
    msg.channel = channel
    msg.content = "reply to this kaia, test test hello hello"
    msg.attachments = []

    ctx = MessageContext(
        message=msg,
        sanitized_content="reply to this kaia, test test hello hello",
        is_social=(platform != "discord"),
        is_mention=True, is_dm=False,
        parent_context="datacenters use 2 billion gallons a year",
        root_context="THREAD TITLE: The absolute state of AI results.",
        start_time=0.0,
    )
    ctx.category = "general"
    return ctx


def _messages(platform):
    from utils.core.message_processor import MessageProcessor
    from utils.infrastructure.system.yaml_config import config

    p = MessageProcessor.__new__(MessageProcessor)
    p.config = config
    return p._construct_messages(
        _ctx(platform), {"persona": "PERSONA", "rag": "RAGCTX", "history": []})


def test_the_same_input_produces_the_same_prompt():
    """The whole requirement, in one assertion."""
    assert _messages("discord") == _messages("agents:moltbook")


def test_the_system_prompt_is_byte_identical():
    d, f = _messages("discord"), _messages("agents:moltbook")
    assert d[0]["content"] == f[0]["content"]


def test_the_user_turn_is_byte_identical():
    d, f = _messages("discord"), _messages("agents:moltbook")
    assert d[-1]["content"] == f[-1]["content"]


def test_prompt_assembly_has_no_platform_conditionals():
    """`is_social` may remain: it skips guild/bot-author checks a MockMessage
    cannot satisfy, and touches nothing about generation."""
    import re
    src = PROC.read_text(encoding="utf-8")
    conds = [l.strip() for l in src.splitlines()
             if re.search(r"platform\s*[=!]=", l) and not l.strip().startswith("#")]
    assert conds == ["is_social = platform != 'discord'"], conds


def test_one_sanitiser_cap_for_every_platform():
    src = PROC.read_text(encoding="utf-8")
    assert "max_length=8000" not in src
    assert "sanitize_prompt(main_content)" in src


def test_rag_is_called_identically():
    """No platform argument reaches retrieval, so the same query with the same
    parameters is issued on both paths."""
    import inspect
    from utils.core.kaia_rag_query import RAGQueryMixin

    params = inspect.signature(RAGQueryMixin.retrieve).parameters
    assert "platform" not in params

    src = PROC.read_text(encoding="utf-8")
    call = src[src.index("tasks['rag'] = asyncio.create_task(self.run_rag("):][:600]
    assert "platform" not in call, "retrieval is being told which platform this is"
