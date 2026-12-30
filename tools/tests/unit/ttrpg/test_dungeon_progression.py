"""Exercise dungeon controls against the same saved floors used by commands."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from utils.ttrpg import (
    calendar, character_manager as characters, dungeon, outing,
    rpg_combat_handler as combat, rpg_views as views, spine_dungeon as spine,
)
from utils.ttrpg.monster_registry import get as get_monster


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(calendar, "get_special_day", lambda: None)
    monkeypatch.setattr(combat, "_log_world_event", AsyncMock())
    monkeypatch.setattr(combat, "_broadcast_world_event", AsyncMock())
    monkeypatch.setattr(outing, "close", AsyncMock())


def press():
    return SimpleNamespace(
        channel=SimpleNamespace(id=77, send=AsyncMock()), user=SimpleNamespace(id=42),
        response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: True),
        followup=SimpleNamespace(send=AsyncMock()),
    )


async def player(location="aeridor_ruins", **extra):
    sheet = await characters.create("42", "P", "Ash", "Human", "Warrior",
                                    dict.fromkeys(("str", "dex", "con", "int", "wis", "cha"), 10))
    sheet.update(location=location, **extra)
    await characters.save(sheet)
    return await characters.load("42")


def test_every_spine_guardian_can_be_reached_from_the_entrance():
    for floor in range(1, spine.MAX_FLOOR + 1):
        state = spine.generate_spine_floor(floor, 15)
        seen = set()
        stack = [state["stairs_up_key"]]
        while stack:
            key = stack.pop()
            if key in seen:
                continue
            seen.add(key)
            x, y = spine._xy(key)
            for direction in state["connections"][key]:
                dx, dy = spine.DIRECTIONS[direction]
                stack.append(spine._key(x + dx, y + dy))
        if floor < spine.MAX_FLOOR:
            assert state["stairs_down_key"] in seen, floor
            assert state["rooms"][state["stairs_down_key"]]["type"] == "stairs_down"
        else:
            assert state["boss_key"] in seen
            assert not state["stairs_down_key"]


@pytest.mark.parametrize("floor", [61, 76, 77])
def test_regenerating_the_heart_template_keeps_the_guardian_route(floor):
    from tools.development import build_spine_layouts as builder
    meta, flavor = builder.get_dynamic_lore(floor, builder.F5M, "")
    # Room assignments are shuffled before the layout is built.
    meta["N"], meta["P"] = meta["P"], meta["N"]
    layout = builder.build(builder.place(builder.F5R, builder.F5C), meta, "Heart", flavor)
    key = layout["boss_key"] if floor == 77 else layout["stairs_down_key"]
    assert layout["rooms"][key]["room_name"] == "Final Guardpost"
    assert bool(layout["stairs_down_key"]) == (floor < 77)


@pytest.mark.asyncio
async def test_legacy_guardpost_uses_the_saved_coordinates_after_a_layout_shuffle():
    state = spine.generate_spine_floor(61, 15)
    old = state.pop("stairs_down_key")
    other = next(k for k, r in state["rooms"].items() if r["type"] == "shrine")
    rooms = state["rooms"]
    rooms[old].update(type="antechamber")
    rooms[old], rooms[other] = rooms[other], rooms[old]
    await spine.save_spine_dungeon("42", state)
    loaded = await spine.load_spine_dungeon("42")
    assert loaded["stairs_down_key"] == other
    assert loaded["rooms"][other]["type"] == "stairs_down"
    assert loaded["rooms"][old] == rooms[old]


@pytest.mark.asyncio
@pytest.mark.parametrize("floor", [61, 76, 77])
async def test_old_guardpost_has_a_scaled_fight_then_a_way_on(floor):
    sheet = await player()
    state = spine.generate_spine_floor(floor, 15)
    key = next(k for k, room in state["rooms"].items() if room.get("room_name") == "Final Guardpost"
               and room["type"] != "empty")
    # A player who already visited the guardpost before stairs were present.
    state["rooms"][key].update(type="antechamber", cleared=True)
    state.update(stairs_down_key=None, boss_key=None, player_pos=list(spine._xy(key)))
    await spine.save_spine_dungeon("42", state)
    state = await spine.load_spine_dungeon("42")
    view = views.DungeonView(None, "42", "Ash", False, state)
    action = next((b for b in view.children if b.row == 4), None)
    assert action, floor
    await action.callback(press())
    state = await spine.load_spine_dungeon("42")
    fight = state["active_combat"]
    assert fight["monster"]["guardian_floor"] == floor
    assert fight["monster_key"] == spine.STAIR_GUARDIANS[floor]
    assert fight["room_key"] == key

    # Settle the real encounter, then replay the old control.
    await win(sheet, state)
    assert (await characters.load("42"))["spine_defeated_guards"] == [floor]
    await action.callback(press())
    after = await spine.load_spine_dungeon("42")
    assert after["floor_num"] == min(floor + 1, spine.MAX_FLOOR)
    assert not after.get("active_combat")


async def win(sheet, state):
    fight = state["active_combat"]
    encounter = dict(fight, combat_id="won", sheet=sheet, state=state, location=sheet["location"])
    result = dict(res={"player_alive": True}, world_state={}, pet_bonuses={}, exchange_text="Victory")
    await combat._finish_dungeon_victory(None, press(), "42", "Ash", False, encounter, result)


@pytest.mark.asyncio
async def test_a_regular_crystal_dragon_grants_neither_stair_nor_quest_credit():
    sheet = await player(level=15, active_quests=["resonance_lock"])
    state = spine.generate_spine_floor(33, 15)
    room = next(k for k, r in state["rooms"].items() if r.get("monster_key") == "crystal_dragon")
    state["active_combat"] = dict(monster=get_monster("crystal_dragon"), monster_key="crystal_dragon",
                                  room_key=room, is_boss=False)
    await win(sheet, state)
    saved = await characters.load("42")
    assert 33 not in saved.get("spine_defeated_guards", [])
    assert "kill_crystal_dragon" not in saved.get("quest_progress", {}).get("resonance_lock", [])


@pytest.mark.asyncio
async def test_previously_defeated_guardian_counts_when_accepting_the_quest():
    from utils.ttrpg.quest_registry import get_quest
    from utils.ttrpg.rpg_social_handler import _accept_quest_for_player
    await player("stone_hearth", level=15, spine_defeated_guards=[33])
    accepted, _ = await _accept_quest_for_player("42", get_quest("resonance_lock"))
    assert accepted
    saved = await characters.load("42")
    assert saved["quest_progress"]["resonance_lock"] == ["kill_crystal_dragon"]


@pytest.mark.asyncio
async def test_an_old_move_or_leave_cannot_change_a_new_run_in_the_same_room():
    await player("trade_road")
    state = dict(active=True, location="trade_road", player_pos=[0, 0], visited=["0,0"],
                 rooms={"0,0": {}, "1,0": {"type": "empty", "cleared": True}},
                 connections={"0,0": ["E"], "1,0": ["W"]}, run_id="new")
    old_view = views.DungeonView(None, "42", "Ash", False, dict(state, run_id="old"))
    await dungeon.save_dungeon("42", state)
    for label in ("➡️", "Leave"):
        await next(btn for btn in old_view.children if label in btn.label).callback(press())
        assert await dungeon.load_dungeon("42") == state


@pytest.mark.asyncio
async def test_full_bag_does_not_lose_one_time_guardian_lore():
    sheet = await player(inventory=[f"item-{n}" for n in range(100)])
    state = spine.generate_spine_floor(10, 15)
    monster = spine.scale_stair_guardian(get_monster("vampire_lord"), 10)
    state["active_combat"] = dict(monster=monster, monster_key="vampire_lord",
                                  room_key=state["stairs_down_key"], is_boss=True)
    await win(sheet, state)
    saved = await characters.load("42")
    assert [m["item"] for m in saved["mailbox"]] == ["shift_log_page"]
    assert saved["spine_boss_loots"] == ["shift_log_page"]


@pytest.mark.asyncio
async def test_completion_bonus_crosses_stat_milestone_in_the_victory_save():
    sheet = await player("trade_road", level=3, xp=820)
    state = dict(rooms={"0,0": {}}, difficulty=1,
                 active_combat=dict(monster={"xp": 5, "gil": 10}, monster_key="wight",
                                    room_key="0,0", is_boss=True))
    await win(sheet, state)
    saved = await characters.load("42")
    assert saved["xp"] >= 900 and saved["level"] == 4
    assert saved["_stat_choice_levels_pending"] == [4]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["blocked", "fighting", "away"])
async def test_movement_rechecks_the_current_room_and_location(case):
    await player("oakhaven" if case == "away" else "trade_road")
    state = dict(active=True, location="trade_road", player_pos=[0, 0], visited=["0,0"],
                 rooms={"0,0": {}, "1,0": {"type": "empty", "cleared": True}},
                 connections={"0,0": [] if case == "blocked" else ["E"], "1,0": []})
    if case == "fighting":
        state["active_combat"] = {"room_key": "0,0", "monster_key": "wight"}
    await dungeon.save_dungeon("42", state)
    inter = press()
    await views._dungeon_move(None, inter, "42", "Ash", False, "E")
    assert await dungeon.load_dungeon("42") == state
    assert inter.followup.send.await_args.kwargs["ephemeral"]


@pytest.mark.asyncio
async def test_remote_dungeon_cannot_be_resumed_attacked_or_fled():
    await player("oakhaven", hunts_today=1)
    state = dict(active=True, location="trade_road", player_pos=[0, 0], rooms={"0,0": {}},
                 connections={"0,0": []}, active_combat=dict(
                     room_key="0,0", monster_key="wight", monster={"name": "Wight"}))
    await dungeon.save_dungeon("42", state)
    inter = press()
    await combat._handle_dungeon(None, inter, None, "", "42", "Ash", False)
    assert "trade_road" in inter.channel.send.await_args.kwargs["embed"].description
    assert not (await combat._load_dungeon_combat_context("42"))["active"]
    await views._dungeon_combat_flee(None, inter, "42", "Ash", False)
    assert await dungeon.load_dungeon("42") == state
    assert (await characters.load("42"))["hunts_today"] == 1


@pytest.mark.asyncio
async def test_lift_reentry_preserves_looted_rooms_and_returns_to_the_entrance():
    await player(inventory=["torch"], spine_defeated_guards=[4])
    floor = spine.generate_spine_floor(5, 10)
    room = next(key for key, r in floor["rooms"].items() if r["type"] == "treasure")
    floor["rooms"][room]["cleared"] = True
    floor.update(active=False, player_pos=list(spine._xy(room)))
    await spine.save_spine_dungeon("42", deepcopy(floor))
    inter = press()
    inter.data = {"values": ["5"]}
    await views.SpineLiftView(None, "42", "Ash", False, 5).children[0].callback(inter)
    saved = await spine.load_spine_dungeon("42")
    assert saved["rooms"][room]["cleared"]
    assert saved["player_pos"] == list(spine._xy(saved["stairs_up_key"]))
    assert (await characters.load("42"))["hunts_today"] == 2


@pytest.mark.asyncio
async def test_old_fight_buttons_do_not_spend_stamina_or_attack_a_new_fight():
    await player("trade_road", hunts_today=1)
    fight = dict(combat_id="old", room_key="0,0", monster_key="wolf", monster={"name": "Wolf"})
    state = dict(active=True, location="trade_road", player_pos=[0, 0], rooms={"0,0": {}},
                 connections={"0,0": []}, active_combat=fight)
    await dungeon.save_dungeon("42", state)
    view = await views._get_active_view(None, press(), "42", "Ash", False)
    fight["combat_id"] = "new"
    await dungeon.save_dungeon("42", state)
    for action in ("Flee", "Attack"):
        await next(b for b in view.children if action in b.label).callback(press())
        assert await dungeon.load_dungeon("42") == state
        assert (await characters.load("42"))["hunts_today"] == 1


@pytest.mark.asyncio
async def test_status_reports_the_spine_and_ignores_a_distant_regular_run():
    from utils.ttrpg import rpg_core_handler as core
    await player()
    await dungeon.save_dungeon("42", {"active": True, "location": "trade_road",
                                      "active_combat": {"room_key": "0,0"}})
    await spine.save_spine_dungeon("42", spine.generate_spine_floor(12, 10))
    inter = press()
    await core._handle_status(None, inter, None, "", "42", "Ash", False)
    desc = inter.channel.send.await_args.kwargs["embed"].description
    assert "Floor 12" in desc and "dungeon combat" not in desc


def test_simulator_has_to_win_the_guardian_to_advance(monkeypatch):
    from tools.simulation import progression_sim as sim
    state = spine.generate_spine_floor(33, 15)
    fights = []

    def fight(sheet, monster, *args, **kwargs):
        fights.append(monster)
        return not monster.get("guardian_floor")

    monkeypatch.setattr(sim, "fight", fight)
    sheet = sim.new_sheet("Warrior")
    sheet["level"] = 15
    assert not sim.run_rooms(sheet, state, {}, sim.Ledger())
    assert fights[-1]["guardian_floor"] == 33
    assert fights[-1]["guardian_ward_pct"] == 10


def test_simulated_levels_apply_each_pending_stat_choice_once():
    from tools.simulation import progression_sim as sim
    sheet = sim.new_sheet("Warrior")
    before = sheet["stats"]["str"]
    sheet["xp"] = 16000
    sim.level_up(sheet, {"day": 1, "level_day": {}})
    assert sheet["stats"]["str"] == before + 2
