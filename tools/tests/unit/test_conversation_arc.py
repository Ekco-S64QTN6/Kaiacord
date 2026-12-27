"""Minute forty used to read like minute one. The arc says where a
conversation is — and never guesses that it is winding down."""
import pytest

from utils.core import conversation_arc as arc

NOW = 1_000_000.0


def _turns(*ages_s):
    return [{"role": "user", "content": "x", "timestamp": NOW - a} for a in ages_s]


@pytest.mark.parametrize("text,bye", [
    ("good night kaia!", True), ("gn", True), ("Very funny. Until later Kaia.", True),
    ("later we can talk more", False), ("night shift was rough", False),
    ("YouTube thinks I need stories when I'm going to bed", False), ("ok", False),
])
def test_only_an_explicit_goodbye_closes(text, bye):
    assert arc.is_signoff(text) is bye


def test_a_quiet_channel_is_a_fresh_start():
    assert "fresh start" in arc.note_for(_turns(5 * 3600), "hey kaia", NOW)


def test_a_long_run_of_messages_is_well_along():
    turns = _turns(*range(50 * 60, 0, -3 * 60))          # every 3 min for 50 min
    note = arc.note_for(turns, "what do you think", NOW)
    assert "going for 50 minutes" in note


def test_short_replies_and_pauses_never_read_as_winding_down():
    turns = _turns(20 * 60, 10 * 60, 5 * 60)
    assert arc.note_for(turns, "ok", NOW) == ""
    assert arc.note_for(turns, "hm", NOW) == ""


def test_a_run_breaks_at_a_long_pause():
    turns = _turns(3 * 3600, *range(30 * 60, 0, -2 * 60))  # old, then 30 min of chat
    assert arc.note_for(turns, "and then?", NOW) == ""


def test_her_own_posts_are_not_somebody_speaking():
    """Thirty-two posts of hers through a quiet night, and she was mid-conversation with
    whoever came back in the morning."""
    now = 1_800_000_000.0
    talk = [{"role": "user", "content": "Ada: night", "timestamp": now - 36000},
            {"role": "assistant", "content": "night.", "timestamp": now - 35990}]
    posts = [{"role": "assistant", "content": f"post {i}", "unprompted": True, "timestamp": now - 30000 + i * 900} for i in range(32)]
    summary = {"role": "system", "content": "summary of older talk", "timestamp": now - 60}
    assert "fresh start" in arc.note_for(talk + posts + [summary], "status kaia", now)
    answered = posts + [{"role": "user", "content": "Ada: ha", "timestamp": now - 100}]
    assert "fresh start" not in arc.note_for(talk + answered, "status kaia", now)


def test_the_prompt_keeps_the_talk_and_only_her_latest_posts():
    from utils.core.answered_line import fewer_posts
    talk = [{"role": "user", "content": "Ada: hi"}, {"role": "assistant", "content": "hey."}]
    post = lambda i: {"role": "assistant", "content": f"post {i}", "unprompted": True}
    history = talk + [post(1), {"role": "user", "content": "Ada: ha"}, post(2), post(3), post(4)]
    assert [t["content"] for t in fewer_posts(history)] == ["Ada: hi", "hey.", "post 1", "Ada: ha", "post 3", "post 4"]


def test_a_turn_replayed_later_is_where_it_was_then():
    """Rebuilt weeks after, every logged turn was "a fresh start" after thousands of hours."""
    import datetime
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from utils.core.message_processor import sent_at
    then = datetime.datetime.fromtimestamp(NOW, datetime.timezone.utc)
    msg = SimpleNamespace(created_at=then)
    assert arc.note_for(_turns(114), "and then?", sent_at(msg)) == ""
    assert "nobody has spoken here for 5 hours" in arc.note_for(_turns(5 * 3600), "hey", sent_at(msg))
    assert sent_at(SimpleNamespace()) is None and sent_at(MagicMock()) is None      # a post: the clock's own time
