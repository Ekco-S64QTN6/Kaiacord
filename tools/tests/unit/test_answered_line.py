"""A message can answer something she said hours ago, with other posts of hers since.

Someone replied to her post about one thing after she had posted about another.
She answered the newer post, and the turn, kept as "i'll need to check back up
on that", then read as being about it: the next reply ran the two together.
"""
import asyncio
import types
from collections import deque

import pytest

from utils.core import answered_line as A

LINE = "robin, you showed me a clock built out of bicycle parts, a while back. it seemed ambitious."
LATER = "wren had this line about brave little toasters once, it's stuck with me."
QUOTE = f"Kaia (replying to robin): 🧵 **Train of thought:** {LINE}"
TYPED = "yeah, i'll need to check back up on that and see what that person is working on now"


def _post(text, at=0.0):
    return {"role": "assistant", "content": text, "timestamp": at, "unprompted": True}


def _history():
    return [{"role": "user", "content": "Robin: morning", "timestamp": 1.0},
            {"role": "assistant", "content": "morning. the tank is loud today.", "timestamp": 2.0},
            _post(LINE, 3.0), _post(LATER, 4.0)]


def test_her_line_is_read_out_of_the_quote():
    assert A.quoted(QUOTE) == LINE
    assert A.quoted("Kaia: it depends: tea or coffee") == "it depends: tea or coffee"
    assert A.quoted("") == "" == A.quoted(None)


def test_later_posts_nobody_answered_are_left_out():
    kept = [t["content"] for t in A.up_to_the_line(_history(), LINE)]
    assert kept[-1] == LINE and LATER not in kept and len(kept) == 3


def test_an_unanswered_post_before_the_line_is_left_out_too():
    history = [_post("the spire is exhausting.", 0.5), *_history()[2:]]
    assert [t["content"] for t in A.up_to_the_line(history, LINE)] == [LINE]


def test_a_later_post_somebody_answered_stays():
    history = _history() + [{"role": "user", "content": "Wren: ha, i did", "timestamp": 5.0},
                            {"role": "assistant", "content": "you did.", "timestamp": 6.0}]
    kept = [t["content"] for t in A.up_to_the_line(history, LINE)]
    assert LATER in kept and LINE in kept and len(kept) == len(history)


def test_an_answer_to_her_last_line_changes_nothing():
    history = _history()
    assert not A.is_older(history, LATER) and A.up_to_the_line(history, LATER) is history
    assert A.mark(history, LATER) == {}


def test_a_line_too_old_for_the_history_still_counts_as_older():
    assert A.is_older(_history(), "the kettle is a menace")
    assert LATER not in [t["content"] for t in A.up_to_the_line(_history(), "the kettle is a menace")]


def test_a_part_of_a_long_reply_is_found():
    history = [{"role": "assistant", "content": f"{LINE}\n\nand another thing entirely, much later on."}]
    assert A.place(history, LINE) == 0


def test_a_kept_turn_is_shown_with_the_line_it_answered():
    turn = {"role": "user", "content": f"Robin: {TYPED}", **A.mark(_history(), LINE)}
    shown = A.with_answered_lines([turn, {"role": "assistant", "content": "do."}])
    assert shown[0]["content"].startswith("Robin: [answering your earlier line") and LINE in shown[0]["content"]
    assert shown[0]["content"].endswith(TYPED)
    assert turn["content"] == f"Robin: {TYPED}"         # what is kept is what was typed


# ── In the prompt ─────────────────────────────────────────────────────

def test_the_reminder_says_the_line_is_hers(build_messages):
    turn = build_messages(TYPED, author="Robin", parent_context=QUOTE, replies_to_her=True,
                          history=_history())
    last = turn[-1]["content"]
    assert LINE in last and "line of yours" in last
    assert "not the current speaker" not in last.lower()
    assert not any(LATER in m["content"] for m in turn), "the newer post is still in front of her"


def test_somebody_elses_quoted_message_keeps_its_reminder(build_messages):
    last = build_messages(TYPED, author="Robin", parent_context="Wren: the harbour froze in 1709",
                          history=_history())[-1]["content"]
    assert "NOT the current speaker" in last and "line of yours" not in last


# ── What is looked up, and what is kept ───────────────────────────────

def _processor(history):
    from utils.core.message_processor import MessageProcessor
    from utils.infrastructure.system.yaml_config import config
    p = MessageProcessor.__new__(MessageProcessor)
    p.config = config
    p.bot_state = types.SimpleNamespace(channel_memory={1: deque(history)},
                                        channel_memory_snapshot=lambda cid: list(history))
    return p


DOCUMENT_ON_IT = "kaia, have you read the transcript about it yet? worth it"


@pytest.mark.parametrize("typed, line, wanted", [
    (TYPED, LINE, "bicycle parts"), (TYPED, LATER, ""),
    # "It" is in her line, even in the last thing she said.
    (DOCUMENT_ON_IT, LATER, "brave little toasters"),
    ("did you read the transcript about lighthouses yet?", LATER, "")])
def test_retrieval_looks_up_the_line_that_holds_the_subject(typed, line, wanted):
    from utils.core.message_context import MessageContext

    class Rag:
        async def retrieve(self, query, *a, **k):
            return []

    async def traits(user_id):
        return {}

    who = types.SimpleNamespace(display_name="Robin", name="Robin", id=7, bot=False)
    msg = types.SimpleNamespace(author=who, content=typed, attachments=[], embeds=[], stickers=[], reference=None,
                                channel=types.SimpleNamespace(id=1, name="den"), guild=None, platform="discord")
    ctx = MessageContext(message=msg, sanitized_content=typed, is_social=False, is_mention=True, is_dm=False,
                         parent_context=f"Kaia: {line}", start_time=0.0)
    ctx.replies_to_her, ctx.category, ctx.intent = True, "GENERAL", None
    p = _processor(_history())
    p.rag, p.bot, p.personalization_engine = Rag(), None, types.SimpleNamespace(get_user_traits=traits)

    async def go():
        tasks, _, _, query = await p._setup_retrieval_tasks(ctx)
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        return query
    query = asyncio.run(go())
    assert query.startswith(typed.removeprefix("kaia, ").rstrip("?"))
    assert wanted in query and (wanted or line[:20] not in query)


@pytest.mark.parametrize("typed, asked", [
    ("neuromancer?", "neuromancer?"), ("kaia, memory consolidation?", "memory consolidation?"),
    ("neuromancer", "neuromancer"), ("look https://a.example/x?y=1", None), ("is it?? ", "is it?")])
def test_retrieval_is_told_that_it_was_asked(typed, asked):
    """The mark was stripped with the other punctuation, and a book asked for by its
    title was looked for in profiles and chat logs only."""
    from utils.core.message_context import MessageContext
    got = []

    class Rag:
        async def retrieve(self, query, *a, **k):
            got.append(query)
            return []

    async def traits(user_id):
        return {}
    who = types.SimpleNamespace(display_name="Robin", name="Robin", id=7, bot=False)
    msg = types.SimpleNamespace(author=who, content=typed, attachments=[], embeds=[], stickers=[], reference=None,
                                channel=types.SimpleNamespace(id=1, name="den"), guild=None, platform="discord")
    ctx = MessageContext(message=msg, sanitized_content=typed, is_social=False, is_mention=True, is_dm=False, start_time=0.0)
    ctx.category, ctx.intent = "GENERAL", None
    p = _processor(_history())
    p.rag, p.bot, p.personalization_engine = Rag(), None, types.SimpleNamespace(get_user_traits=traits)

    async def go():
        tasks, *_ = await p._setup_retrieval_tasks(ctx)
        await asyncio.gather(*tasks.values(), return_exceptions=True)
    asyncio.run(go())
    assert got and (got[0] == asked if asked else not got[0].endswith("?"))


# ── A picture with nothing said but "look" ────────────────────────────

@pytest.mark.parametrize("own, noted", [
    ("thoughts kaia?", True), ("", True), ("kaia what do you think of this", True),
    ("left and right monitor, the widgets cover the dark parts", False), ("he turned nine today", False)])
def test_a_picture_with_only_a_nudge_is_named_the_subject(own, noted):
    from utils.core.grounding_notes import shown_picture_note
    note = shown_picture_note(own, "Robin")
    assert bool(note) is noted
    assert not note or ("Robin" in note and "subject" in note)


@pytest.mark.parametrize("own, kept", [("thoughts kaia?", 2), ("he turned nine", 4), ("left and right monitor, both of them", 6)])
def test_how_much_is_said_above_a_picture(build_messages, own, kept):
    history = [t for i in range(3) for t in ({"role": "user", "content": f"Wren: remark {i}"},
                                             {"role": "assistant", "content": f"answer number {i}."})]
    picture = types.SimpleNamespace(filename="a.png", url="https://cdn.discordapp.com/a.png", content_type="image/png", size=9)
    messages = build_messages(own, author="Robin", history=history, attachments=[picture])
    assert len(messages) - 2 == kept        # without the system prompt and the message itself


# ── What is kept with the turn ────────────────────────────────────────

def test_the_turn_and_the_open_loop_keep_what_they_were_about(log_turn):
    kept, loops = [], []
    log_turn(False, text=TYPED, parent_context=QUOTE, history=_history(), kept=kept, loops=loops)
    turn = kept[0]
    assert turn["content"].endswith(TYPED) and "bicycle" not in turn["content"]
    assert "bicycle parts" in turn[A.ANSWERS]
    assert loops and "check back up on that" in loops[0] and "bicycle parts" in loops[0]


def test_a_plain_turn_is_kept_without_a_line(log_turn):
    kept = []
    log_turn(False, text=TYPED, history=_history(), kept=kept)
    assert kept and A.ANSWERS not in kept[0]
