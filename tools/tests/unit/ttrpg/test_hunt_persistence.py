"""A hunt spends stamina once and owns just its own spawns in one channel."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from utils.ttrpg import (
    calendar, character_manager as characters, rpg_combat_handler as combat,
    session_manager as sessions,
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(calendar, "get_weather", lambda: {})
    monkeypatch.setattr(calendar, "get_special_day", lambda: None)
    monkeypatch.setattr(combat, "_attempt_free_forest_event", AsyncMock(return_value=False))
    monkeypatch.setattr(combat, "random_encounter", lambda *_: "wolf")


def channel(number):
    return SimpleNamespace(channel=SimpleNamespace(id=number, send=AsyncMock()))


async def hunter():
    sheet = await characters.create("42", "P", "Ash", "Human", "Warrior",
                                    dict.fromkeys(("str", "dex", "con", "int", "wis", "cha"), 10))
    sheet.update(location="trade_road", hunt_streak=4)
    await characters.save(sheet)


@pytest.mark.asyncio
@pytest.mark.parametrize("landed", [False, True])
async def test_retry_after_session_failure_keeps_other_players_and_charges_once(monkeypatch, landed):
    await hunter()
    save = sessions.save_session

    async def interrupted(state):
        if landed:
            await save(state)
        raise OSError("interrupted session save")

    with monkeypatch.context() as m:
        m.setattr(combat, "save_session", interrupted)
        m.setattr(sessions, "save_session", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            await combat._handle_hunt(None, channel(10), None, "", "42", "P", False)

    # A different player starts a fight before the original hunter returns.
    state = await sessions.load_session("10") or {"channel_id": "10", "monsters": []}
    other = {"id": "other", "aggro_uid": "18", "key": "wolf"}
    state["monsters"].append(other)
    await save(state)
    await combat._handle_hunt(None, channel(10), None, "", "42", "P", False)
    saved = await characters.load("42")
    assert saved["hunts_today"] == 1
    assert not saved.get("pending_combat_outcomes")
    monsters = (await sessions.load_session("10"))["monsters"]
    assert len(monsters) == 2 and other in monsters
    assert sum(m["aggro_uid"] == "42" for m in monsters) == 1


@pytest.mark.asyncio
async def test_failed_spawn_does_not_spend_a_hunt(monkeypatch):
    await hunter()
    monkeypatch.setattr(combat, "random_encounter", lambda *_: "missing_monster")
    await combat._handle_hunt(None, channel(10), None, "", "42", "P", False)
    assert (await characters.load("42"))["hunts_today"] == 0
    assert not await sessions.load_session("10")


@pytest.mark.asyncio
async def test_scout_quest_requires_a_hunt_to_actually_start(monkeypatch):
    await hunter()
    sheet = await characters.load("42")
    sheet.update(location="whisperwood_deep", active_quests=["whisperwood_scout"])
    await characters.save(sheet)
    with monkeypatch.context() as m:
        m.setattr(combat, "random_encounter", lambda *_: "missing_monster")
        await combat._handle_hunt(None, channel(10), None, "", "42", "P", False)
    saved = await characters.load("42")
    assert not saved.get("quest_progress", {}).get("whisperwood_scout")
    await combat._handle_hunt(None, channel(10), None, "", "42", "P", False)
    saved = await characters.load("42")
    assert saved["quest_progress"]["whisperwood_scout"] == ["hunt_whisperwood_deep"]
    assert saved["hunts_today"] == 1


@pytest.mark.asyncio
async def test_recovery_waits_for_the_channel_whose_session_will_change():
    await hunter()
    await combat._handle_hunt(None, channel(10), None, "", "42", "P", False)
    state = await sessions.load_session("10")
    sheet = await characters.load("42")
    sheet["pending_combat_outcomes"] = {"escape": {
        "outcome_id": "escape", "kind": "overworld_escape", "owner_id": "42",
        "channel_id": "10", "monster_id": state["monsters"][0]["id"],
    }}
    await characters.save(sheet)
    await combat._handle_flee(None, channel(20), AsyncMock(), "", "42", "P", False)
    assert await sessions.load_session("10") == state
    await combat._handle_flee(None, channel(10), AsyncMock(), "", "42", "P", False)
    assert not (await sessions.load_session("10"))["monsters"]
    assert not (await characters.load("42")).get("pending_combat_outcomes")


@pytest.mark.asyncio
async def test_flee_resets_the_hunt_streak():
    await hunter()
    await combat._handle_hunt(None, channel(10), None, "", "42", "P", False)
    await combat._handle_flee(None, channel(10), None, "", "42", "P", False)
    assert (await characters.load("42"))["hunt_streak"] == 0
