"""Kill rewards scale with the kill; every blessing does what it says, for a whole fight."""
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from utils.ttrpg import combat_engine as ce
from utils.ttrpg.progression import golden_tongue_bonus, harvest_bonus, streak_bonus

FOREST = Path(__file__).resolve().parents[4] / "utils" / "ttrpg" / "forest_events.py"


def test_every_veiled_blessing_is_read_by_combat():
    """Ten of the fifteen were granted to advanced classes and read nowhere."""
    block = FOREST.read_text(encoding="utf-8").split("class_buffs = {", 1)[1].split("}", 1)[0]
    granted = re.findall(r'\("([a-z_]+)",', block)
    assert len(granted) == 15
    assert set(granted) <= set(ce.ONE_FIGHT_BUFFS)


@pytest.mark.parametrize("gil", [4, 65, 300, 5000])
def test_bonuses_are_a_share_of_the_kill_and_never_less_than_they_were(gil):
    assert harvest_bonus(gil, 0.25) >= 1 and harvest_bonus(gil, 0.25) >= round(gil * 0.25)
    assert streak_bonus(gil, 5) >= 10
    assert golden_tongue_bonus(gil) >= 2
    if gil >= 300:
        assert harvest_bonus(gil, 0.25) >= 75, "the +1 gil autumn bonus, at the level people play"


def _sheet(conditions=(), armor=None, hp=50):
    return {"character_name": "T", "class": "Warrior", "level": 10, "stats": {"str": 16, "dex": 10},
            "hp": {"current": hp, "max": hp}, "conditions": list(conditions),
            "equipment": {"weapon": None, "armor": armor}}


def _monster(hp):
    return {"name": "Skeleton Knight", "defense": 1, "attack": 0, "tier": "trivial",
            "hp": {"current": hp, "max": hp}}


def test_a_blessing_lasts_the_fight_and_is_spent_when_it_ends():
    sheet = _sheet(["battle_focus", "golden_tongue"])
    with patch.object(ce.secrets, "randbelow", return_value=9):     # every die rolls mid: a hit, no crit
        res = ce._resolve_combat(sheet, _monster(10_000))
        assert "battle_focus" in res["sheet"]["conditions"], "spent after one round"
        res = ce._resolve_combat(res["sheet"], _monster(1))
    assert res["monster_defeated"]
    assert not {"battle_focus", "golden_tongue"} & set(res["sheet"]["conditions"])
    assert "golden_tongue" in res["spent_buffs"]


def test_heat_costs_heavy_armor_two_def_once():
    hot = {"effect": {"type": "armor_penalty", "value": -2}}
    with patch.object(ce, "get_weather", return_value=hot):
        plate = ce._compute_player_defense(_sheet(armor="full_plate"))
        leather = ce._compute_player_defense(_sheet(armor="leather_armor"))
    with patch.object(ce, "get_weather", return_value={}):
        plate_cool = ce._compute_player_defense(_sheet(armor="full_plate"))
        leather_cool = ce._compute_player_defense(_sheet(armor="leather_armor"))
    assert plate_cool - plate == 2
    assert leather == leather_cool


def test_the_dawn_task_does_not_also_take_the_heat_off_def():
    src = (Path(__file__).resolve().parents[4] / "utils" / "core" / "background_tasks.py").read_text(encoding="utf-8")
    assert 'state["def_mod"] = state.get("def_mod", 0) + effect_value' not in src


def test_tainted_water_fish_are_not_caught_in_clean_water():
    """voidfin carp, blackwater eel and sludge catfish belong to the blackwater
    event; they were in the ordinary tables and landed on ~2% of casts."""
    from utils.ttrpg.fishing import TAINTED_ONLY, get_available_fish, _CAT_FALLBACK
    from utils.ttrpg import fishing_engine as fe
    for bait in ("earthworm", "crystal_bait"):
        for season in ("spring", "summer", "autumn", "winter"):
            for tod in ("dawn", "morning", "midday", "afternoon", "evening", "night"):
                pools = get_available_fish(season, tod, bait)
                assert not {k for p in pools.values() for k, _ in p} & TAINTED_ONLY
    assert not {k for p in _CAT_FALLBACK.values() for k, _ in p} & TAINTED_ONLY


def test_a_second_cast_while_the_line_is_out_is_refused():
    """Both casts passed the bait check before the bite wait: one bait, two casts."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    import utils.commands.fishing_handler as fh

    runs = []

    async def slow_cast(*a, **k):
        runs.append(1)
        await asyncio.sleep(0.05)

    async def both():
        inter = MagicMock()
        inter.followup.send = AsyncMock()
        with patch.object(fh, "_cast", slow_cast):
            await asyncio.gather(fh._handle_cast(None, inter, "u1", "U", False),
                                 fh._handle_cast(None, inter, "u1", "U", False))
            await fh._handle_cast(None, inter, "u1", "U", False)       # after it lands: allowed
        return inter

    inter = asyncio.run(both())
    assert len(runs) == 2
    assert inter.followup.send.await_count == 1


def test_the_line_stays_out_until_the_bite_is_resolved():
    """The bait is spent at the reel, so a cast during the reel window would
    pass the bait check on the same bait: two fish for one."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    import utils.commands.fishing_handler as fh

    async def run():
        view = fh.BiteView(None, "u2", "U", False, "minnow", 1.0, 1, 30, "earthworm")
        inter = MagicMock()
        inter.followup.send = AsyncMock()
        with patch.object(fh, "_cast", AsyncMock(return_value=view)) as cast:
            await fh._handle_cast(None, inter, "u2", "U", False)          # bite posted
            await fh._handle_cast(None, inter, "u2", "U", False)          # refused
            assert cast.await_count == 1 and "u2" in fh._LINES_OUT
            await view.on_timeout()                                       # it got away
            assert "u2" not in fh._LINES_OUT
            await fh._handle_cast(None, inter, "u2", "U", False)
            assert cast.await_count == 2
        fh._LINES_OUT.discard("u2")

    asyncio.run(run())


def test_a_click_discord_refuses_still_frees_the_line():
    """The acknowledgement came before the clean-up: when it failed, every later
    cast heard that the line was already in the water, until a restart."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    import utils.commands.fishing_handler as fh

    async def run():
        view = fh.BiteView(None, "u3", "U", False, "minnow", 1.0, 1, 30, "earthworm", "birch")
        fh._LINES_OUT.add("u3")
        click = MagicMock()
        click.user.id = "u3"
        click.response.defer = AsyncMock(side_effect=RuntimeError("unknown interaction"))
        reel = next(c for c in view.children if "Reel" in (c.label or ""))
        with pytest.raises(RuntimeError):
            await reel.callback(click)
        assert "u3" not in fh._LINES_OUT
    asyncio.run(run())


def test_nothing_bites_for_someone_who_left_the_pond(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    import utils.commands.fishing_handler as fh
    monkeypatch.setattr(fh, "load", AsyncMock(return_value={"location": "oakhaven", "fishing_stats": {}}))
    save = AsyncMock()
    monkeypatch.setattr(fh, "save", save)
    monkeypatch.setattr(fh, "_status_view", lambda *a: None)
    said = MagicMock()
    said.followup.send = AsyncMock()
    for tainted in (True, False):
        assert asyncio.run(fh._resolve_bite(None, said, "u4", "U", False, "birch", "earthworm", "Earthworm", tainted)) is None
    assert "no longer at the pond" in said.followup.send.await_args.kwargs["embed"].description
    save.assert_not_awaited()


@pytest.mark.parametrize(
    "result,should_remain",
    [
        ({"monster_defeated": False, "player_alive": True}, True),
        ({"monster_defeated": True, "player_alive": True}, False),
        ({"monster_defeated": False, "player_alive": False}, False),
    ],
)
def test_shrine_blessing_is_spent_only_when_the_fight_ends(result, should_remain):
    from utils.ttrpg.rpg_combat_handler import _consume_blessing_if_combat_ended

    sheet = {"conditions": ["blessed", "other_condition"]}
    _consume_blessing_if_combat_ended(sheet, result)

    assert ("blessed" in sheet["conditions"]) is should_remain
    assert "other_condition" in sheet["conditions"]


def test_both_overworld_and_dungeon_combat_use_fight_end_blessing_cleanup():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[4] / "utils" / "ttrpg" / "rpg_combat_handler.py").read_text(encoding="utf-8")
    assert source.count("_consume_blessing_if_combat_ended(sheet, res)") == 2
