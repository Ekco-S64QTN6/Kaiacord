"""Someone who posts in the server is not away because they have not spoken to her."""
import asyncio
import time
from types import SimpleNamespace

import pytest

from utils.core.kaia_proactive import ProactiveEngine, addressed_to
from utils.infrastructure.system.bot_state import BotState

DAY = 86400


@pytest.fixture
def state(tmp_path):
    s = BotState(state_file=str(tmp_path / "bot_state_absence.json"))
    s.relationships = {"7": {"display_name": "Tenno Henka", "last_seen": time.time() - 8 * DAY,
                             "interaction_count": 49}}
    yield s
    s.close()


def _absence(state, monkeypatch):
    engine = ProactiveEngine.__new__(ProactiveEngine)
    monkeypatch.setattr(engine, "_find_active_channel", lambda _s: 1, raising=False)
    return engine._check_absence(state)


def test_a_person_who_is_gone_is_checked_in_on(state, monkeypatch):
    assert _absence(state, monkeypatch).target_user == "Tenno Henka"
    assert "away for 8 days" in state.get_time_delta_hint("7", "Tenno Henka")


def test_a_person_who_posts_without_speaking_to_her_is_not_away(state, monkeypatch):
    state.mark_posted(7)
    assert _absence(state, monkeypatch) is None
    hint = state.get_time_delta_hint("7", "Tenno Henka")
    assert "away" not in hint and "last talked with Tenno Henka about 8 days ago" in hint
    assert time.time() - state.last_seen_by_name()["Tenno Henka"] < 60


def test_a_stranger_is_not_recorded_by_posting(state):
    state.mark_posted(99)
    assert set(state.relationships) == {"7"}


@pytest.mark.parametrize("kind,marked", [("channel", True), ("dm", False), ("bot", False), ("bluesky", False)])
def test_only_a_server_post_by_a_person_counts(state, monkeypatch, kind, marked):
    import utils.core.message_processor as mp
    proc = mp.MessageProcessor.__new__(mp.MessageProcessor)
    proc.bot_state = state
    seen_during = []

    async def internal(_msg):
        seen_during.append(state.relationships["7"].get("last_posted"))
    proc._process_internal = internal
    msg = SimpleNamespace(guild=None if kind == "dm" else SimpleNamespace(id=1),
                          channel=SimpleNamespace(id=5), platform="bluesky" if kind == "bluesky" else "discord",
                          author=SimpleNamespace(id=7, bot=kind == "bot"))
    asyncio.run(proc.process(msg))
    assert seen_during == [None]
    assert ("last_posted" in state.relationships["7"]) is marked


@pytest.mark.parametrize("message,out", [
    ("tenno hasn't been around, huh?", "tenno hasn't been around, huh?"),
    ("been quiet without you around.", "tenno henka, been quiet without you around."),
])
def test_a_check_in_names_its_person_once(message, out):
    assert addressed_to(message, "Tenno Henka") == out


def test_one_check_in_per_absence_however_long_they_stay_away(state, monkeypatch):
    rel = state.relationships["7"]
    rel["last_seen"] = time.time() - 62 * DAY                        # gone two months
    rel["last_proactive_checkin"] = time.time() - 30 * DAY           # checked in on once, a month ago
    assert _absence(state, monkeypatch) is None
    rel["last_seen"] = time.time() - 5 * DAY                         # they came back, and left again
    assert _absence(state, monkeypatch).target_user == "Tenno Henka"
