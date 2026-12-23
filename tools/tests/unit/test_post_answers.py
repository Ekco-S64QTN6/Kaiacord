"""Which of her own posts people answer: recorded when someone replies to one."""
import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from utils.core import post_answers


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    file = tmp_path / "post_answers.jsonl"
    monkeypatch.setattr(post_answers, "path", lambda: str(file))
    post_answers._reset_for_tests()
    yield file
    post_answers._reset_for_tests()


class Channel:
    id = 42

    def __init__(self):
        self.sent = []

    async def send(self, content=None, embed=None):
        self.sent.append(content)
        return SimpleNamespace(id=1000 + len(self.sent))


def _rows(file):
    return [json.loads(line) for line in file.read_text().splitlines()]


def test_a_post_she_makes_is_recorded_with_its_messages_and_kind(ledger):
    from utils.core import unprompted
    channel = Channel()
    kept = []
    ctx = SimpleNamespace(bot_state=SimpleNamespace(
        unprompted_recent=[], save=lambda: None,
        append_channel_turns=lambda cid, turns, maxlen=None: kept.extend(turns) or True))
    spoken = asyncio.run(unprompted.speak(ctx, channel, "quip", posts=["one", "two"], manual=True,
                                          brief="reading a book called Neuromancer", cross_post=False))
    assert spoken.posted
    [row] = _rows(ledger)
    assert row["type"] == "post" and row["source"] == "quip" and row["about"] == "book"
    assert row["ids"] == [str(1000 + i) for i in range(1, len(channel.sent) + 1)]
    assert row["channel"] == "42"
    assert [t["content"] for t in kept] == ["one\n\ntwo"] and kept[0]["unprompted"]


def test_a_reply_to_any_of_its_messages_answers_it_once(ledger):
    t = time.time()
    post_answers.posted([11, 12], 42, "proactive", "belief_musing", now=t)
    assert post_answers.answered(12, now=t + 300)
    assert post_answers.answered(11, now=t + 900)
    assert not post_answers.answered(99, now=t + 900)              # not one of hers
    answers = [r for r in _rows(ledger) if r["type"] == "answer"]
    assert [(a["post"], a["delay_s"], a["first"]) for a in answers] == [("11", 300, True), ("11", 900, False)]
    [g] = post_answers.summary(now=t + 1000, file=str(ledger))
    assert g == {"source": "proactive", "about": "belief_musing", "posts": 1, "answered": 1,
                 "replies": 2, "median_s": 300}


def test_a_reply_a_week_later_is_not_an_answer(ledger):
    t = time.time() - 10 * 86400
    post_answers.posted([11], 42, "quip", now=t)
    assert not post_answers.answered(11, now=t + (post_answers.ANSWER_DAYS + 1) * 86400)


def test_her_posts_stay_answerable_across_a_restart(ledger):
    t = time.time()
    post_answers.posted([11], 42, "monologue", now=t)
    post_answers._reset_for_tests()                              # a new process
    assert post_answers.answered(11, now=t + 60)
    post_answers._reset_for_tests()
    post_answers.answered(11, now=t + 120)
    assert [r["first"] for r in _rows(ledger) if r["type"] == "answer"] == [True, False]


def test_unanswered_posts_count_and_kinds_stay_apart(ledger):
    t = time.time()
    post_answers.posted([1], 42, "quip", "dream", now=t)
    post_answers.posted([2], 42, "quip", "dream", now=t)
    post_answers.posted([3], 42, "observation", now=t)
    post_answers.answered(2, now=t + 30)
    got = {(g["source"], g["about"]): (g["posts"], g["answered"]) for g in post_answers.summary(now=t + 60, file=str(ledger))}
    assert got == {("quip", "dream"): (2, 1), ("observation", ""): (1, 0)}


@pytest.mark.parametrize("trigger, brief, about", [
    ("belief_musing", "", "belief_musing"),
    ("", "reading a book called Snow Crash", "book"),
    ("", "recalling a weird fever dream", "dream"),
    ("", "something I said before", "her own words"),
    ("", "thinking about technology", "technology"),
    ("", "", ""),
])
def test_what_a_post_was_about_is_a_word_or_two(trigger, brief, about):
    assert post_answers.about_of(trigger, brief) == about


def _processor():
    from utils.core.message_processor import MessageProcessor
    mp = MessageProcessor.__new__(MessageProcessor)
    mp.bot_state = SimpleNamespace(mark_posted=lambda uid: None)
    return mp


def _msg(guild, reply_to, channel=None):
    return SimpleNamespace(platform="discord", guild=guild, author=SimpleNamespace(id=5, bot=False),
                           channel=channel or SimpleNamespace(id=42),
                           reference=SimpleNamespace(message_id=reply_to) if reply_to else None)


def test_a_reply_in_a_server_channel_is_seen_and_a_dm_is_not(ledger):
    t = time.time()
    post_answers.posted([11], 42, "quip", now=t)
    _processor()._note_posted(_msg(guild=None, reply_to=11))               # a DM
    assert not [r for r in _rows(ledger) if r["type"] == "answer"]
    _processor()._note_posted(_msg(guild=object(), reply_to=None))         # not a reply
    _processor()._note_posted(_msg(guild=object(), reply_to=11))
    assert [r["post"] for r in _rows(ledger) if r["type"] == "answer"] == ["11"]


def test_a_reply_in_a_private_thread_is_not_read(ledger, monkeypatch):
    import utils.core.message_processor as mp_module
    t = time.time()
    post_answers.posted([11], 42, "quip", now=t)
    monkeypatch.setattr(mp_module, "_in_private_thread", lambda msg: True)
    _processor()._note_posted(_msg(guild=object(), reply_to=11))
    assert not [r for r in _rows(ledger) if r["type"] == "answer"]


def test_the_ops_card_reads_the_posts_and_answers(ledger, tmp_path, monkeypatch):
    from utils.admin import sources
    t = time.time()
    post_answers.posted([11, 12], 42, "quip", "dream", now=t)
    post_answers.answered(12, now=t + 120)
    monkeypatch.setattr(sources, "MEM", tmp_path)
    got = sources.answers()
    assert got["posts"] == [[t, "quip", "dream", "11"]]
    assert got["answers"] == [[t + 120, "11", 120, True]]
    assert got["source"] == ["memory/post_answers.jsonl"]
