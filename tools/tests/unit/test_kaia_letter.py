"""Her Sunday letter: the week from what she really did, and nothing she didn't."""
import asyncio
import json
import types
from datetime import datetime

import pytest

from utils.core import kaia_day, kaia_letter


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


NOW = at("2026-12-06 11:30")          # a Sunday


@pytest.fixture
def week(monkeypatch):
    import utils.core.kaia_feelings as feelings
    monkeypatch.setattr(feelings, "felt", lambda kind, detail: None)
    rows = [
        {"type": "creation", "kind": "music", "title": "a records set", "ts": NOW - 86400,
         "detail": {"minutes": 52.4, "records": ["Air — La Femme", "French 79 — Hometown"]}},
        {"type": "creation", "kind": "music", "title": "a set", "ts": NOW - 3 * 86400,
         "detail": {"minutes": 70, "genre": "ambient"}},
        {"type": "belief_revised", "topic": "remote work", "position": "x", "ts": NOW - 2 * 86400},
        {"type": "belief_revised", "topic": "too old", "position": "x", "ts": NOW - 9 * 86400},
    ]
    with open(kaia_day._path(), "a", encoding="utf-8") as f:
        f.write("".join(json.dumps(r) + "\n" for r in rows))
    kaia_day._cache.clear()
    kaia_day.record("book", "read on in Neuromancer by William Gibson, about 40% through", now=NOW - 7 * 3600)
    kaia_day.record("radio", "recorded E11 on 14410 kHz", now=NOW - 4 * 86400)
    kaia_day.record("vote", "had a piece voted up", detail={"up": True}, now=NOW - 5 * 86400)
    kaia_day.record("vote", "had a piece voted up", detail={"up": True}, now=NOW - 5 * 86400 + 60)
    kaia_day.record("vote", "had a piece voted down", detail={"up": False}, now=NOW - 5 * 86400 + 120)
    kaia_day.record("return", "saw someone come back after 9 days away", people=("Lune",), now=NOW - 3600)
    kaia_day.record("radio", "recorded S06 on 5320 kHz", now=NOW - 8 * 86400)        # last week


def test_the_week_is_told_from_her_record(week):
    assert kaia_letter.facts(NOW) == [
        "you played 2 sets, 2 hours 2 minutes of music in all; the latest: you played 2 records for 52 minutes, "
        "starting with La Femme by Air",
        "you read on in Neuromancer by William Gibson, about 40% through, reading a little each night",
        "you kept 1 radio recording; one: you recorded E11 on 14410 kHz",
        "your pieces were voted 2 up and 1 down",
        "you changed your mind about remote work",
    ]


def test_what_she_looked_up_is_in_her_week(week):
    kaia_day.record("curiosity", 'went looking into "what were the early days of web hosting like?" and read '
                                 "Early Web Hosting", now=NOW - 6 * 3600)
    got = kaia_letter.facts(NOW)
    assert got[2] == 'you went looking into "what were the early days of web hosting like?" and read Early Web Hosting'


def test_a_try_at_the_mixer_is_minutes_not_a_set(week):
    """Fifteen of one week's 26 records starts ran a minute or two: mixer tests, told as sets."""
    with open(kaia_day._path(), "a", encoding="utf-8") as f:
        for i, minutes in enumerate((1.2, 1.6, 4.9)):
            f.write(json.dumps({"type": "creation", "kind": "music", "title": "a records set",
                                "ts": NOW - 3600 - i * 60, "detail": {"minutes": minutes, "records": ["x"]}}) + "\n")
    kaia_day._cache.clear()
    assert kaia_letter.facts(NOW)[0] == (
        "you played 2 sets, 2 hours 10 minutes of music in all; the latest: you played 2 records for 52 minutes, "
        "starting with La Femme by Air")


def test_only_tries_at_the_mixer_are_minutes_played(monkeypatch):
    import utils.core.kaia_feelings as feelings
    monkeypatch.setattr(feelings, "felt", lambda kind, detail: None)
    with open(kaia_day._path(), "a", encoding="utf-8") as f:
        for i, minutes in enumerate((1.2, 1.6, 4.0)):
            f.write(json.dumps({"type": "creation", "kind": "music", "title": "a records set",
                                "ts": NOW - 3600 - i * 60, "detail": {"minutes": minutes, "records": ["x"]}}) + "\n")
    kaia_day._cache.clear()
    assert kaia_letter.facts(NOW)[0] == "you played music for 7 minutes in all"


def _ctx():
    return types.SimpleNamespace(bot_state=None)


def test_a_draft_with_a_number_no_fact_holds_is_thrown_away(week, monkeypatch):
    from utils.infrastructure.system import external_mention
    drafts = iter(["i played 3 sets this week.", "two sets, about two hours of music, and 40% of neuromancer."])
    asked = []

    async def fake(ctx, content, author, author_id, platform, no_persist=False, **kw):
        asked.append((platform, content))
        return next(drafts)

    monkeypatch.setattr(external_mention, "process_external_mention", fake)
    text = asyncio.run(kaia_letter.write(_ctx(), kaia_letter.facts(NOW)))
    assert text == "two sets, about two hours of music, and 40% of neuromancer."
    assert asked[0][0] == "letter" and asked[0][1].startswith(kaia_letter.FRAME)
    assert "Lune" not in asked[0][1] and "come back" not in asked[0][1]


def test_every_draft_inventing_means_no_letter(week, monkeypatch):
    from utils.infrastructure.system import external_mention

    async def fake(*a, **kw):
        return "i played 9 sets."

    monkeypatch.setattr(external_mention, "process_external_mention", fake)
    assert asyncio.run(kaia_letter.write(_ctx(), kaia_letter.facts(NOW))) == ""


def test_a_quiet_week_writes_nothing(monkeypatch):
    from utils.infrastructure.system import external_mention

    async def never(*a, **kw):
        raise AssertionError("no model call for a quiet week")

    monkeypatch.setattr(external_mention, "process_external_mention", never)
    kaia_day.record("art", 'made a piece called "echo"', now=NOW - 3600)
    assert asyncio.run(kaia_letter.post(_ctx(), object(), now=NOW)) is None


@pytest.mark.parametrize("gate, reason, said", [
    ((False, "outside the posting hours"), "", "held: outside the posting hours"),
    ((True, ""), "no channel", "written but not posted: no channel"),
])
def test_a_letter_that_does_not_go_out_is_in_the_log(week, monkeypatch, gate, reason, said):
    """Two Sundays' letters were lost, and only a debug line knew."""
    from utils.core import unprompted
    lines = []

    async def written(*a):
        return "a letter"

    async def speak(*a, **k):
        return types.SimpleNamespace(posted=False, queued=False, reason=reason)

    monkeypatch.setattr(unprompted, "gate", lambda *a, **k: gate)
    monkeypatch.setattr(unprompted, "speak", speak)
    monkeypatch.setattr(kaia_letter, "write", written)
    for level in ("log_info", "log_warning"):
        monkeypatch.setattr(kaia_letter, level, lines.append)
    assert asyncio.run(kaia_letter.post(_ctx(), object(), now=NOW)) is None
    assert any(said in line for line in lines), lines


@pytest.mark.parametrize("when, last, due", [
    ("2026-12-06 11:30", 0, True),
    ("2026-12-06 10:59", 0, False),
    ("2026-12-06 14:01", 0, False),
    ("2026-12-05 11:30", 0, False),                       # a Saturday
    ("2026-12-06 11:30", "2026-12-06 11:05", False),      # already posted this week
    ("2026-12-06 11:30", "2026-11-29 11:05", True),       # last week's
])
def test_it_is_tried_once_on_sunday_in_its_hours(monkeypatch, when, last, due):
    from utils.radio import fetch
    monkeypatch.setattr(fetch, "read_cache", lambda name: {"last_posted": at(last)} if last else {})
    assert kaia_letter.due(datetime.strptime(when, "%Y-%m-%d %H:%M")) is due


def test_the_letter_is_an_unprompted_source_with_its_own_label():
    from utils.core import unprompted
    from utils.core.message_processor import UNADDRESSED_PLATFORMS
    assert "letter" in unprompted.SOURCES and unprompted.KIND_LABELS["letter"] == ["letter"]
    assert unprompted.DEFAULT_LABELS["letter"] and "letter" in UNADDRESSED_PLATFORMS


@pytest.mark.parametrize("when, last, starts", [
    ("2026-12-06 10:00", 0, "2026-12-06 11:00"),                      # later today
    ("2026-12-06 12:00", 0, "2026-12-06 11:00"),                      # its hours, not yet written
    ("2026-12-06 12:00", "2026-12-06 11:05", "2026-12-13 11:00"),     # written
    ("2026-12-06 14:30", 0, "2026-12-13 11:00"),                      # its hours are over
    ("2026-12-05 20:00", "2026-11-29 11:05", "2026-12-06 11:00"),     # tomorrow
])
def test_the_next_letter_is_this_weeks_until_written_or_past(monkeypatch, when, last, starts):
    from utils.radio import fetch
    monkeypatch.setattr(fetch, "read_cache", lambda name: {"last_posted": at(last)} if last else {})
    got = kaia_letter.next_due(datetime.strptime(when, "%Y-%m-%d %H:%M"))
    assert got == datetime.strptime(starts, "%Y-%m-%d %H:%M")
