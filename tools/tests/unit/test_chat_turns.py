"""One reader for the chat logs (utils/core/chat_turns.py), and those who read by it."""
import json
import os
from datetime import datetime

import pytest

from utils.core import chat_turns, curiosity_scanner, self_claims
from utils.core import kaia_proactive as kp
from utils.core.background_tasks import CoreTaskManager

LOG = """---
summary: "a day"
keywords: []
---

[2026-12-24 03:56:13] Cara: a thing about links.

and a second thought, after a blank line
[2026-12-24 03:56:13] Kaia: both noted.

in two paragraphs.

[2026-12-24 03:57:00] Cara: talking to dana now

[2026-12-24 03:57:00] Cara: with a

list
"""


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp()


def test_a_turn_runs_to_the_next_stamp():
    turns = chat_turns.parse(LOG)
    assert [(t.who, t.direct) for t in turns] == [("Cara", True), ("Kaia", True), ("Cara", False), ("Cara", False)]
    assert turns[0].text.endswith("after a blank line") and turns[1].line == "both noted. in two paragraphs."
    assert chat_turns.parse("prose\n\n(2026-12-24 03:57:00) Cara: a pasted stamp") == []


def test_a_message_she_answered_was_not_overheard():
    """Its first paragraph was taken for talk she had only listened to, and came out
    in a digest as something said to somebody else."""
    assert CoreTaskManager._parse_passive_turns(LOG) == [
        ("2026-12-24 03:57:00", "Cara: talking to dana now"), ("2026-12-24 03:57:00", "Cara: with a list")]


def test_the_second_in_progress_waits_for_the_next_digest(tmp_path):
    (tmp_path / "Cara_7").mkdir()
    (tmp_path / "Cara_7" / "interactions_20261224.md").write_text(LOG, encoding="utf-8")
    overheard = lambda second: CoreTaskManager._overheard(tmp_path, now=datetime(2026, 12, 24, 3, 57, second))
    assert overheard(0) == [] and len(overheard(1)) == 2


def test_talk_is_dated_by_what_it_says_and_not_by_its_file(tmp_path):
    """Maintenance rewrites old months. By the file's date, June was this week."""
    now = at("2026-12-26 15:00:00")
    for name, line in (("202606_archive", "[2026-06-02 10:00:00] Cara: in june"),
                       ("202611_archive", "[2026-11-29 10:00:00] Cara: in november"),
                       ("20261226", "[2026-12-26 14:00:00] Cara: today\n[2026-12-26 16:00:00] Cara: later today")):
        (tmp_path / f"interactions_{name}.md").write_text(line + "\n", encoding="utf-8")
    assert [t.text for t in chat_turns.recent(tmp_path, now - 30 * 86400, now)] == ["in november", "today"]
    assert chat_turns.last_day("interactions_202606_archive.md") == at("2026-07-01 00:00:00")
    assert chat_turns.last_day("interactions_20261231.md") == at("2027-01-01 00:00:00")
    assert chat_turns.last_day("user_profile.md") is None


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "knowledge_base" / "user_logs"
    (root / "Cara_177").mkdir(parents=True)
    now = at("2026-12-26 15:00:00")
    monkeypatch.setattr(kp.time, "time", lambda: now)
    monkeypatch.setattr(kp, "is_around", lambda *a, **k: True)
    return root / "Cara_177"


def test_a_memory_of_someone_is_from_the_last_month(server):
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    engine._broadcast_ids = lambda: set()
    old = server / "interactions_202606_archive.md"
    old.write_text("[2026-06-02 10:00:00] Cara: something long enough to be remembered, said in june\n", encoding="utf-8")
    assert engine._get_personal_memory() is None, "a file touched today is still about june"
    (server / "interactions_20261224.md").write_text(
        "[2026-12-24 15:00:00] Cara: the first line of it, and\n\nthe rest of what was said\n", encoding="utf-8")
    context, source, _cid, who = engine._get_personal_memory()
    assert source == "personal_memory" and who == "Cara"
    assert "the first line of it, and the rest of what was said" in context and "2 days ago" in context


def test_her_own_turns_are_read_whole(server, monkeypatch):
    monkeypatch.setattr(self_claims, "LOGS", server.parent)
    (server / "interactions_20261226.md").write_text(
        "[2026-12-26 14:00:00] Cara: so?\n[2026-12-26 14:00:00] Kaia: i change my mind slowly.\n\n"
        "then all at once.\n", encoding="utf-8")
    assert self_claims.her_turns(1, now=datetime(2026, 12, 26, 15)) == ["i change my mind slowly. then all at once."]
