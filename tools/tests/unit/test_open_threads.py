"""An open thread is an idea she has wondered about on more than one day.
Wonderings about people are left out, and a thread is never an answer owed."""
import json

import pytest

from utils.core import open_threads as ot

DAY = 86400
NOW = 1_800_000_000.0


@pytest.fixture
def setup(tmp_path, monkeypatch):
    mono = tmp_path / "mono.jsonl"
    rows = [
        (NOW - 3 * DAY, "i wonder if anyone still remembers what the early internet felt like."),
        (NOW - 1 * DAY, "i wonder whether anyone remembers the early internet at all."),
        (NOW - 2 * DAY, "i wonder if starkind is subtly steering the internet conversation."),
        (NOW - 2 * DAY, "i wonder if starkind is subtly steering the internet conversation again."),
        (NOW - 1 * DAY, "i wonder why the tea went cold."),
    ]
    mono.write_text("\n".join(json.dumps({"epoch": t, "thought": x}) for t, x in rows) + "\n")
    kb = tmp_path / "knowledge_base"
    (kb / "user_logs" / "Starkind_519557167779676160").mkdir(parents=True)
    paths = {"memory/monologue_log.jsonl": str(mono), "memory/belief_arguments.jsonl": str(tmp_path / "none"),
             "memory/bot_state.json": str(tmp_path / "none"),
             "memory/closed_threads.json": str(tmp_path / "closed_threads.json")}
    monkeypatch.setattr(ot, "telemetry_path", lambda p: paths[p])
    monkeypatch.setattr(ot, "KB", kb)
    monkeypatch.setattr(ot, "_cache", (0.0, None))


def test_a_recurring_idea_is_a_thread_and_a_person_is_not(setup):
    ts = ot.threads(NOW)
    assert len(ts) == 1 and "early internet" in ts[0]["text"] and ts[0]["days"] == 2


def test_the_chat_line_is_not_an_obligation(setup):
    ot.threads(NOW)
    note = ot.note_for("does anyone even remember the early internet?")
    assert "STILL OPEN FOR YOU" in note and "not an answer you owe anyone" in note
    assert ot.note_for("what's for dinner") == ""


def test_a_tag_question_is_a_reaction_not_a_wondering():
    assert ot._TAG.search("the data breaches are a constant, aren't they?")
    assert not ot._TAG.search("what would it take to stop them?")


def test_a_thread_she_looked_into_closes_until_she_wonders_again(setup):
    [thread] = ot.threads(NOW)
    ot.close(thread, now=NOW)
    assert ot.threads(NOW) == []
    assert ot.note_for("does anyone even remember the early internet?") == ""


def test_only_something_to_find_out_is_a_wondering():
    for asked in ("i wonder if i could build a miniature neural network.", "i wonder what dial-up sounded like to them.",
                  "How much control do these companies really have?", "And why did the old forums go quiet?",
                  "I wonder if people even remember what it was like."):
        assert ot._a_question(asked), asked
    for other in ("i wonder if i should adjust the lighting.", "i wonder if i'll ever finish that soundtrack.",
                  "i wonder if i need a day just to feel like myself again.", "i wonder if i can see it from the east window.",
                  "The stock market hitting a new high while tech giants tank in Asia?", "Someone trademarking cyberspace?"):
        assert not ot._a_question(other), other


def test_a_wondering_outlives_the_nights_filing(setup):
    import time
    now = time.time()
    name = time.strftime("dream_%Y%m%d_%H%M%S_x.md", time.localtime(now - 3600))
    for folder in ("kaia_dreams", ".dream_archive"):
        page = ot.KB / folder / "books" / name
        page.parent.mkdir(parents=True)
        page.write_text("## Kaia's Reflection\nI wonder what a lighthouse keeper does with all that silence?\n")
        assert any("lighthouse" in q for _when, q in ot._wonderings(now, set())), folder
        page.unlink()
