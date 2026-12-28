"""The daily Aethelgard posts: what dawn announces, and a caravan ambush that can happen."""
import asyncio
import random
import time
from types import SimpleNamespace

import pytest

from utils.core import background_tasks as bt
from utils.ttrpg import world_state


class Channel:
    name, id = "aethelgard", 7

    def __init__(self):
        self.said = []

    async def send(self, content=None, *, embed=None, view=None, **_):
        self.said.append(content or f"{embed.title or ''}\n{embed.description or ''}")

    @property
    def text(self):
        return "\n".join(self.said)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "memory" / "ttrpg" / "characters").mkdir(parents=True)
    monkeypatch.setattr(world_state, "_path", lambda: str(tmp_path / "memory" / "ttrpg" / "world_state.json"))
    monkeypatch.setattr(world_state, "_cache", {})
    monkeypatch.setattr(world_state, "_cache_date", 0.0)

    async def no_wait(*_):
        return None
    monkeypatch.setattr(bt.asyncio, "sleep", no_wait)
    return world_state


def _dawn(channel):
    manager = bt.CoreTaskManager.__new__(bt.CoreTaskManager)
    manager.ctx = SimpleNamespace(
        bot=SimpleNamespace(get_all_channels=lambda: [channel]),
        bot_state=SimpleNamespace(last_dawn_date="", save=lambda: None),
        config=SimpleNamespace(get=lambda key, default=None: default))
    return manager._make_aethelgard_dawn_task().coro


def _at(monkeypatch, hour, minute=0):
    import datetime as real

    class Clock(real.datetime):
        @classmethod
        def now(cls, tz=None):
            return super().now(tz).replace(hour=hour, minute=minute)
    monkeypatch.setattr(real, "datetime", Clock)


@pytest.mark.parametrize("last,waits", [("", False), ("2026-01-01", False), ("today", True)])
def test_a_missed_dawn_comes_as_soon_as_she_is_up(monkeypatch, last, waits):
    """Off over midnight and started at half past nine, she left yesterday's
    weather and events standing until the next midnight."""
    import datetime as real
    _at(monkeypatch, 9, 30)
    slept = []

    async def sleep(seconds):
        slept.append(seconds)
    monkeypatch.setattr(bt.asyncio, "sleep", sleep)

    async def ready():
        return None
    manager = bt.CoreTaskManager.__new__(bt.CoreTaskManager)
    manager.ctx = SimpleNamespace(
        bot=SimpleNamespace(wait_until_ready=ready),
        bot_state=SimpleNamespace(last_dawn_date=real.date.today().isoformat() if last == "today" else last))
    asyncio.run(manager._make_aethelgard_dawn_task()._before_loop())
    assert bool(slept) is waits


def _seed(state):
    asyncio.run(world_state.update_world_state(lambda s: s.update(state)))


@pytest.mark.parametrize("hour,told", [(0, True), (15, False)])
def test_dawn_names_the_days_event_when_hunts_were_restored_too(world, monkeypatch, hour, told):
    from utils.ttrpg import calendar, outing
    _at(monkeypatch, hour)

    async def nothing(*_a, **_k):
        return 0

    async def six(_today):
        return 6, 0
    monkeypatch.setattr(outing, "flush_daily", nothing)
    monkeypatch.setattr(bt, "_process_dawn_character_resets", six)
    monkeypatch.setattr(random, "random", lambda: 0.0)
    monkeypatch.setattr(random, "choice", lambda events: next(e for e in events if e[0] == "economic_boom"))
    monkeypatch.setattr(calendar, "get_weather", lambda: {
        "key": "clear", "name": "Clear", "desc": "Blue.", "emoji": "☀️", "effect": None})
    _seed({"gil_mult": 1.2, "gil_mult_expiry": time.time() + 3600, "caravan_active": True})
    channel = Channel()
    asyncio.run(_dawn(channel)())

    assert ("caravan has arrived" in channel.text and "6 refreshed" in channel.text) is told
    state = world.load_world_state()
    assert state["gil_mult"] == 1.5 and state["caravan_active"] is False
    # Yesterday's raid bonus runs out at noon; today's must outlive it.
    later = time.time() + 2 * 3600
    monkeypatch.setattr(time, "time", lambda: later)
    assert world.load_world_state()["gil_mult"] == 1.5


def test_a_dawn_that_could_not_be_told_is_told_again_and_not_rolled_again(world, monkeypatch):
    """The post failed after the world had turned: the next start rolled the weather and the event
    once more and took off what the day had brought since."""
    from utils.ttrpg import calendar, outing
    _at(monkeypatch, 0, 5)

    async def nothing(*_a, **_k):
        return 0

    async def none_left(_today):
        return 0, 0
    monkeypatch.setattr(outing, "flush_daily", nothing)
    monkeypatch.setattr(bt, "_process_dawn_character_resets", none_left)
    rolled = iter([0.0, 1.0])
    monkeypatch.setattr(random, "random", lambda: next(rolled))
    monkeypatch.setattr(random, "choice", lambda events: next(e for e in events if e[0] == "economic_boom"))
    skies = iter(["Clear", "Storm"])
    monkeypatch.setattr(calendar, "get_weather", lambda: {
        "key": "x", "name": next(skies), "desc": "Blue.", "emoji": "☀️", "effect": None})
    channel = Channel()
    real = channel.send

    async def refused(*_a, **_k):
        raise RuntimeError("503")
    channel.send = refused
    asyncio.run(_dawn(channel)())
    assert world.load_world_state()["gil_mult"] == 1.5

    def raid(state):
        state["atk_mod"] = 2
    asyncio.run(world.update_world_state(raid))
    channel.send = real
    asyncio.run(_dawn(channel)())
    state = world.load_world_state()
    assert state["gil_mult"] == 1.5 and state["atk_mod"] == 2 and state["weather_name"] == "Clear"
    assert "Clear" in channel.text and "caravan has arrived" in channel.text


@pytest.fixture
def ambush(world, monkeypatch):
    from utils.ttrpg import broadcast, character_manager, combat_engine

    async def quiet(*_a, **_k):
        return None

    async def commit(uid, **_k):
        return {"character_name": "Mira", "leveled": False, "new_level": 1, "blackout": None,
                "hp": 10, "deaths": 0}
    for name in ("log_world_event", "broadcast_world_event"):
        monkeypatch.setattr(broadcast, name, quiet)
    monkeypatch.setattr(bt, "_narrate_raid_summary", quiet)
    monkeypatch.setattr(bt, "_commit_background_combat_result", commit)

    def run(defenders, wins=True):
        async def who():
            return defenders

        def fight(_sheet, monster, **_k):
            if wins:
                monster["hp"]["current"] = 0
            return {}
        monkeypatch.setattr(character_manager, "get_active_town_defenders", who)
        monkeypatch.setattr(combat_engine, "_resolve_combat", fight)
        channel = Channel()
        asyncio.run(bt.run_caravan_ambush(SimpleNamespace(), channel))
        return channel
    return run


def _party(size=8, level=5):
    return [{"user_id": str(n), "character_name": f"P{n}", "class": "Warrior", "level": level,
             "hp": {"current": 40, "max": 40}, "conditions": []} for n in range(size)]


@pytest.mark.parametrize("size, level", [(1, 5), (1, 12), (2, 9), (3, 12), (8, 5)])
def test_a_caravan_saved_on_the_road_arrives_and_opens(world, ambush, size, level):
    """A party of any size can save it: each fights one monster, and half must fall."""
    channel = ambush(_party(size, level))
    assert "CARAVAN DISTRESS SIGNAL" in channel.text
    assert "A Caravan Arrives" in channel.said[-1]
    assert world.load_world_state()["caravan_active"] is True


@pytest.mark.parametrize("defenders", [[], _party()])
def test_a_caravan_nobody_saved_never_comes(world, ambush, defenders):
    channel = ambush(defenders, wins=False)
    assert "A Caravan Arrives" not in channel.text
    assert world.load_world_state()["caravan_active"] is False


def test_a_digest_that_found_nothing_is_neither_kept_nor_asked_for_again(tmp_path, monkeypatch):
    from datetime import datetime
    from utils.infrastructure.gpu import gpu_manager
    monkeypatch.chdir(tmp_path)
    logs = tmp_path / "knowledge_base" / "user_logs" / "ann_1"
    logs.mkdir(parents=True)
    now = datetime.now()
    day = f"{now:%Y%m%d}"
    (logs / f"interactions_{day}.md").write_text(
        "\n\n".join(f"[{now:%Y-%m-%d} 00:{m:02d}:00] ann: line {m}" for m in range(30)), encoding="utf-8")
    asked = []

    async def guard(*, coro, **_):
        asked.append(1)
        return {"message": {"content": "NOTHING"}}
    monkeypatch.setattr(gpu_manager.gpu_memory_manager, "run_with_gpu_guard", guard)
    manager = bt.CoreTaskManager.__new__(bt.CoreTaskManager)
    manager.ctx = SimpleNamespace(ollama_client=object(), bot_state=SimpleNamespace())
    tick = manager._make_observation_digest_task().coro
    asyncio.run(tick())
    asyncio.run(tick())
    assert len(asked) == 1
    # Nor kept: "NOTHING…", once finished cleanly, was stored and posted as what she had noticed.
    assert not (tmp_path / "memory" / "observation_digest.json").exists()


@pytest.mark.parametrize("defenders", range(1, 15))
def test_no_raid_brings_more_than_its_defenders_can_beat(defenders):
    assert 2 <= bt.raid_attackers(defenders) <= min(8, 2 * defenders)
