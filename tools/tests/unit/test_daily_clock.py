"""The daily tasks keep to the wall clock, and the digest reads across midnight."""
import os
import time
from datetime import datetime

import pytest

from utils.core import background_tasks as bt


@pytest.fixture
def chicago(monkeypatch):
    monkeypatch.setenv("TZ", "America/Chicago")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("now, hours", [
    ("2026-12-22 00:00:01", 24),
    ("2026-03-08 00:00:01", 23),          # the clocks go forward
    ("2026-11-01 00:00:01", 25),          # and back
])
def test_the_next_midnight_is_counted_through_the_clock_change(chicago, now, hours):
    """A fixed 24-hour loop told the day's outings at 11 pm or 1 am for half the year."""
    got = bt.seconds_until(0, now=datetime.fromisoformat(now))
    assert got == pytest.approx(hours * 3600 - 1)


def test_the_hour_itself_is_tomorrows(chicago):
    noon = datetime(2026, 12, 22, 12, 0)
    assert bt.seconds_until(12, now=noon) == 86400
    assert bt.seconds_until(12, now=noon.replace(hour=11, minute=59)) == 60


def test_talk_from_just_before_midnight_is_still_overheard(tmp_path):
    """Only today's file was read, so an evening's last conversations were dropped
    when the digest came round after midnight."""
    def log(day, user, *lines):
        folder = tmp_path / user
        folder.mkdir(exist_ok=True)
        (folder / f"interactions_{day}.md").write_text("\n\n".join(lines) + "\n")

    log("20261221", "Cara_7", "[2026-12-21 23:50:00] Cara: the radio is back on")
    log("20261222", "Dana_8", "[2026-12-22 00:05:00] Dana: which band")
    log("20261222", "Cara_7", "[2026-12-22 00:01:00] Cara: twenty metres")
    log("20261220", "Cara_7", "[2026-12-20 10:00:00] Cara: long gone")
    turns = bt.CoreTaskManager._overheard(tmp_path, now=datetime(2026, 12, 22, 0, 30))
    assert [t[0][11:16] for t in turns] == ["23:50", "00:01", "00:05"]
