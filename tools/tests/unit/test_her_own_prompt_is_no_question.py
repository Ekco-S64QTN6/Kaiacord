"""A prompt for a post of hers goes through the pipeline as a message, and is none."""
import asyncio
from types import SimpleNamespace

import pytest

from utils.core import message_processor as mp
from utils.core.intent_classifier import IntentParser
from utils.core.message_context import MessageContext

ASKED = "what did everyone talk about yesterday?"


def _classified(platform):
    ctx = MessageContext(message=SimpleNamespace(platform=platform, attachments=[], embeds=[]), sanitized_content=ASKED)
    processor = mp.MessageProcessor.__new__(mp.MessageProcessor)
    processor.intent_parser = IntentParser()
    asyncio.run(processor._perform_classification(ctx))
    return ctx.intent


@pytest.mark.parametrize("platform", sorted(mp.UNADDRESSED_PLATFORMS))
def test_her_own_prompt_is_not_read_as_a_question(platform):
    """A quip seeded with a dream of the other day was sent to look for a recap, and found nothing."""
    assert _classified(platform) is None


def test_somebody_asking_the_same_still_gets_a_recap():
    assert _classified("discord").suggested_strategy == "RECAP_QUERY"
    assert _classified("twitch").suggested_strategy == "RECAP_QUERY"
