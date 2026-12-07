"""A reply quoting a post is about the post, not about its own one-word body.

Ekco replied to a message with the single word "Kaia" during an active
conversation. `fast_parse` scores that SOCIAL_GREETING at confidence 1.0, the
classifier returned early, `_retrieve_and_generate` took the adaptive-skip
branch, and she answered "hey ekco. what's up?" to a quoted paragraph she never
read — while 28 turns of history and 272 characters of unwrapped parent context
sat in the context object unused.

`fast_parse` only ever sees `ctx.sanitized_content`, which is the text after
[USER_MESSAGE]. The quote is structurally invisible to it, so the decision has
to be made by the caller, which can see `ctx.parent_context`.
"""
import inspect
import re

import pytest


def test_a_bare_name_is_a_high_confidence_greeting():
    """The premise. If this stops being true the gate below is pointless."""
    from utils.core.intent_classifier import IntentParser

    intent = IntentParser().fast_parse("kaia")
    assert intent is not None
    assert intent.suggested_strategy == "SOCIAL_GREETING"
    assert intent.confidence >= 0.9


@pytest.mark.parametrize("func_name", ["_perform_classification", "_retrieve_and_generate"])
def test_both_fast_paths_decline_when_a_quoted_post_is_present(func_name):
    """Both shortcuts must consult parent_context.

    Two separate gates, and fixing one would leave the other: the classifier's
    early return skips analysis, and the adaptive skip replaces the system
    prompt with the bare persona and empties the retrieved nodes.
    """
    from utils.core.message_processor import MessageProcessor

    func = getattr(MessageProcessor, func_name, None)
    assert func is not None, f"{func_name} no longer exists — re-point this test"
    src = inspect.getsource(func)

    assert "SOCIAL_GREETING" in src, f"{func_name} no longer gates on the strategy"
    assert re.search(r'not\s+getattr\(\s*ctx,\s*["\']parent_context["\']', src), (
        f"{func_name} takes its fast path without checking for a quoted post")


def test_the_context_object_carries_the_quote_under_that_name():
    """The gate reads `parent_context`; the builder has to populate it."""
    from utils.core.message_processor import MessageProcessor

    src = inspect.getsource(MessageProcessor)
    assert "parent_context=parent_text" in src, \
        "the field the gate reads is not the field the builder fills"


# --- A turn that only points at a message ---------------------------------
#
# Starkind replied to their own paragraph with "Kaia" and she answered
# "what's on your mind?". The gates above kept retrieval running, but intent
# stayed SOCIAL_GREETING, retrieval searched for "kaia", and the prompt told
# her the user "just called your name ... greet them and ask what's up".

QUOTE = ("Starkind: bare in mind these machines / entities (im biased) do not "
         "need to store memories directly in the weights")
LINK = "https://discord.com/channels/1/2/3"
LINKED = f"Kaia {LINK}\n\n[LINKED_MESSAGE_CONTEXT]\nMessage from Lune in #general:\nthe moon is a battery"


@pytest.mark.parametrize("typed", ["Kaia", "@Kaia", "kaia?", "kaia thoughts?",
                                   "hey kaia, look at this", "^", "what do you think kaia"])
def test_a_reply_that_only_points_makes_the_quote_the_subject(typed):
    from utils.core.sanitizer import pointed_at
    assert pointed_at(typed, QUOTE) == QUOTE


@pytest.mark.parametrize("typed", ["kaia do you agree with the part about weights",
                                   "kaia how was your day",
                                   "kaia https://example.com/article"])
def test_a_reply_with_words_of_its_own_is_not_pointing(typed):
    from utils.core.sanitizer import pointed_at
    assert pointed_at(typed, QUOTE) is None


def test_nothing_quoted_means_nothing_pointed_at():
    from utils.core.sanitizer import pointed_at
    assert pointed_at("kaia", None) is None
    assert pointed_at(f"kaia {LINK}", None) is None     # link did not resolve


def test_a_linked_message_is_the_subject():
    from utils.core.sanitizer import pointed_at
    assert pointed_at(LINKED, None) == "Message from Lune in #general:\nthe moon is a battery"
    got = pointed_at(LINKED + "\n\n[LINKED_WEB_CONTENT]\npage", None)
    assert got.endswith("battery")


def _ctx(content, parent):
    from types import SimpleNamespace
    from utils.core.message_context import MessageContext
    from utils.core.sanitizer import pointed_at
    msg = SimpleNamespace(content=content, attachments=[],
                          author=SimpleNamespace(id=5, display_name="Starkind", name="starkind"),
                          channel=SimpleNamespace(id=9))
    ctx = MessageContext(message=msg, sanitized_content=content, parent_context=parent)
    ctx.pointed_at = pointed_at(content, parent)
    return ctx


def test_pointing_turn_is_classified_by_what_it_points_at():
    import asyncio
    from utils.core.intent_classifier import IntentParser
    from utils.core.message_processor import MessageProcessor

    mp = MessageProcessor.__new__(MessageProcessor)
    mp.intent_parser = IntentParser()
    ctx = _ctx("Kaia", QUOTE)
    asyncio.run(mp._perform_classification(ctx))
    assert ctx.intent is None or ctx.intent.suggested_strategy != "SOCIAL_GREETING"


def test_pointing_turn_is_not_told_to_greet():
    """The final user turn names the quote as the subject, not a hello."""
    from utils.core.message_processor import MessageProcessor

    src = inspect.getsource(MessageProcessor)
    assert "[POINTED_AT_MESSAGE]" in src
    # The bare-name hint must sit behind the pointing branch.
    i_point = src.index("if ctx.pointed_at:\n                # The message it points at")
    i_greet = src.index("User just called your name")
    assert i_point < i_greet


def test_a_quote_that_is_only_an_author_label_is_not_a_subject():
    """A reply to a forward quoted "Ekco:" and nothing after it; that is no
    message to point at, and treating it as the subject sent her to retrieval."""
    from utils.core.sanitizer import pointed_at
    assert pointed_at("kaia", "Ekco:") is None
    assert pointed_at("kaia", "Ekco: ") is None
    assert pointed_at("kaia", "Ekco: something quoted") == "Ekco: something quoted"


# --- A reply to her own line is conversation, not a message handed to her -----
#
# "Kaia" -> "hey ekco." -> "Hey" (as a Discord reply) read as Ekco pointing her
# at "hey ekco." for her take on it: 366 words on explainable ai, with a
# knowledge-base search for the greeting. All 11 turns that took this path on
# 28 Nov - 1 Dec were replies to her.

HERS = "Kaia (replying to Ekco): hey ekco."


@pytest.mark.parametrize("typed", ["Hey", "Hi", "hey kaia", "Kaia", "lol", "what", "please do", "?", "", "this"])
def test_a_reply_to_her_never_points_at_her_own_words(typed):
    from utils.core.sanitizer import pointed_at
    assert pointed_at(typed, HERS, parent_is_hers=True) is None


def test_a_linked_message_is_still_the_subject_in_a_reply_to_her():
    from utils.core.sanitizer import pointed_at
    assert pointed_at(LINKED, HERS, parent_is_hers=True).endswith("battery")


def _greeting_turn(replies_to_her):
    """Which way a "Hey" under a quoted line goes: "generate" or "retrieve"."""
    import asyncio
    from unittest.mock import AsyncMock
    from utils.core.intent_classifier import IntentParser
    from utils.core.message_processor import MessageProcessor

    class Retrieved(Exception):
        pass

    mp = MessageProcessor.__new__(MessageProcessor)
    mp.intent_parser = IntentParser()
    mp._generate_response_stage = AsyncMock()
    mp._setup_retrieval_tasks = AsyncMock(side_effect=Retrieved)
    ctx = _ctx("what", HERS)
    ctx.sanitized_content, ctx.pointed_at, ctx.replies_to_her = "Hey", None, replies_to_her

    async def go():
        await mp._perform_classification(ctx)
        assert ctx.intent.suggested_strategy == "SOCIAL_GREETING"
        try:
            await mp._retrieve_and_generate(ctx)
        except Retrieved:
            return "retrieve"
        return "generate"
    return asyncio.run(go())


def test_a_greeting_under_her_line_searches_nothing():
    assert _greeting_turn(True) == "generate"
    assert _greeting_turn(False) == "retrieve"          # someone else's post needs its retrieval


def test_a_greeting_back_is_told_so_and_not_asked_for_a_take(build_messages):
    last = build_messages("Hey", parent_context=HERS, replies_to_her=True)[-1]["content"]
    assert "saying hi back" in last
    assert "POINTED_AT_MESSAGE" not in last and "wants your" not in last


def test_a_question_mark_under_her_line_asks_what_she_meant(build_messages):
    last = build_messages("?", parent_context=HERS, replies_to_her=True)[-1]["content"]
    assert "didn't follow the line of yours" in last
    assert "non-content" not in last
    assert "didn't follow" not in build_messages("?")[-1]["content"]


def test_an_emoji_is_a_reaction_with_its_name_not_an_empty_message(build_messages):
    """Starkind answered a line of hers with 😁 and was told the symbols were
    "a bit pointless": the note called it empty formatting. 🙁 was "a sideways smiley"."""
    last = build_messages("😁", author="Starkind", parent_context=HERS, replies_to_her=True)[-1]["content"]
    assert "Starkind answered your line quoted above with an emoji (grinning face with smiling eyes)" in last
    assert "non-content" not in last
    last = build_messages("🙁", author="Starkind")[-1]["content"]
    assert "answered the conversation with an emoji (slightly frowning face)" in last
    assert "non-content" in build_messages("...")[-1]["content"]


def _enricher(target):
    from types import SimpleNamespace
    from utils.core.context_enricher import ContextEnricher
    e = ContextEnricher(SimpleNamespace(user=SimpleNamespace(id=7)))

    async def fetch_message(_id):
        return target
    msg = SimpleNamespace(
        content="Hey", embeds=[], attachments=[], guild=None, mentions=[], author=SimpleNamespace(id=1),
        reference=SimpleNamespace(message_id=55, resolved=None),
        channel=SimpleNamespace(id=9, fetch_message=fetch_message))
    return e, msg


@pytest.mark.parametrize("author_id, content, hers", [
    (7, "hey ekco.", True),
    (1, "a post by someone", False),
    (7, "", False),                 # a card of hers: content she posted, which a reply can hand her
])
def test_whose_line_is_quoted_is_read_from_its_author(author_id, content, hers):
    import asyncio
    from types import SimpleNamespace
    target = SimpleNamespace(content=content, embeds=[], attachments=[], mentions=[], guild=None,
                             author=SimpleNamespace(id=author_id, display_name="Kaia"))
    e, msg = _enricher(target)
    assert e.replies_to_her(msg) is False       # nothing resolved yet
    asyncio.run(e.resolve_replies(msg))
    assert e.replies_to_her(msg) is hers


def test_a_turn_without_a_reply_is_not_one():
    from types import SimpleNamespace
    e, _ = _enricher(None)
    assert e.replies_to_her(SimpleNamespace(reference=None)) is False
