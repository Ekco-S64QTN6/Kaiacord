"""What a fight, a price, a roll or a parcel costs is what the player is told it costs."""
import asyncio
import threading
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from utils.ttrpg import (
    calendar, character_manager as characters, dungeon, rpg_combat_handler as combat,
    rpg_core_handler as core, rpg_views as views, session_manager as sessions, shop, world_state,
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    from utils.ttrpg import housing_transactions
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(calendar, "get_weather", lambda *a: {})
    monkeypatch.setattr(calendar, "get_special_day", lambda *a: None)
    for store in (housing_transactions, world_state):
        monkeypatch.setattr(store, "_transaction_lock", asyncio.Lock())


def click(uid=42):
    return SimpleNamespace(
        user=SimpleNamespace(id=uid), channel=SimpleNamespace(id=7, send=AsyncMock()), id=1,
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), is_done=lambda: True),
        followup=SimpleNamespace(send=AsyncMock()))


def room(number=7):
    return SimpleNamespace(channel=SimpleNamespace(id=number, send=AsyncMock()), mentions=[])


async def player(uid="42", **extra):
    sheet = await characters.create(uid, "P", "Ash", "Human", "Warrior",
                                    dict.fromkeys(("str", "dex", "con", "int", "wis", "cha"), 10))
    sheet.update(extra)
    await characters.save(sheet)
    return await characters.load(uid)


def said(channel_send) -> str:
    return " ".join(str(c.kwargs["embed"].description) for c in channel_send.await_args_list if c.kwargs.get("embed"))


# ── A fight is left by finishing it or fleeing it ────────────────────

@pytest.mark.asyncio
async def test_the_road_is_closed_during_a_dungeon_fight():
    await player(location="whisperwood_edge")
    await dungeon.save_dungeon("42", {"active": True, "location": "whisperwood_edge",
                                      "active_combat": {"monster": {"name": "Wolf"}}})
    msg = room()
    await core._handle_go(None, msg, None, "oakhaven", "42", "P", False)
    assert (await characters.load("42"))["location"] == "whisperwood_edge" and "Wolf" in said(msg.channel.send)
    await dungeon.save_dungeon("42", {"active": True, "location": "whisperwood_edge"})
    await core._handle_go(None, room(), None, "oakhaven", "42", "P", False)
    assert (await characters.load("42"))["location"] == "oakhaven"


@pytest.mark.asyncio
@pytest.mark.parametrize("whose, moved", [("42", False), ("99", True)])
async def test_the_road_is_closed_by_a_fight_of_ones_own_in_the_open(whose, moved):
    await player(location="trade_road")
    await sessions.save_session({"channel_id": "7", "combat_active": True, "monsters": [
        {"id": "m", "name": "Wolf", "aggro_uid": whose, "origin_location": "trade_road"}]})
    await core._handle_go(None, room(), None, "oakhaven", "42", "P", False)
    assert ((await characters.load("42"))["location"] == "oakhaven") is moved


@pytest.mark.asyncio
async def test_fleeing_a_guard_leads_back_to_the_room_before(monkeypatch):
    monkeypatch.setattr(views, "DungeonView", lambda *a, **k: None)
    monkeypatch.setattr(views, "DungeonCombatView", lambda *a, **k: None)
    await player(location="whisperwood_edge")
    rooms = {"0,0": {"type": "start", "cleared": True},
             "1,0": {"type": "guard", "monster_key": "wolf"},
             "2,0": {"type": "treasure"}}
    doors = {"0,0": ["E"], "1,0": ["W", "E"], "2,0": ["W"]}
    await dungeon.save_dungeon("42", {
        "active": True, "location": "whisperwood_edge", "rooms": rooms, "connections": doors, "player_pos": [0, 0],
        "visited": ["0,0"], "player_level": 1, "difficulty": 1})
    await views._dungeon_move(None, click(), "42", "P", False, "E")
    state = await dungeon.load_dungeon("42")
    assert state["player_pos"] == [1, 0] and state["active_combat"]
    await views._dungeon_combat_flee(None, click(), "42", "P", False)
    state = await dungeon.load_dungeon("42")
    assert state["player_pos"] == [0, 0] and not state.get("active_combat")
    assert not state["rooms"]["1,0"].get("cleared")


@pytest.mark.asyncio
async def test_one_raid_on_a_blockade_at_a_time_whatever_the_channel(monkeypatch):
    monkeypatch.setattr(views, "RPGCombatView", lambda *a, **k: None)
    await player(location="trade_road")
    state = {**world_state.DEFAULT_STATE, "blockade_active": True, "shop_price_mult_expiry": 5.0}
    monkeypatch.setattr(world_state, "load_world_state", lambda: dict(state))
    for number in (1, 2, 3):
        await combat._handle_raid_blockade(None, room(number), None, "", "42", "P", False)
    raids = [len((await sessions.load_session(str(n)) or {}).get("monsters", [])) for n in (1, 2, 3)]
    assert raids == [1, 0, 0]
    await sessions.save_session({"channel_id": "1", "monsters": []})           # over, one way or another
    await combat._handle_raid_blockade(None, room(2), None, "", "42", "P", False)
    assert len((await sessions.load_session("2"))["monsters"]) == 1


# ── Prices ───────────────────────────────────────────────────────────

SHEETS = [(rep, cha) for rep in (-30, 0, 50, 100) for cha in (-1, 0, 1, 3, 5, 9)]


@pytest.mark.parametrize("mult", [1.0, 0.8, 1.15, 1.25])
def test_a_price_is_the_exact_amount_rounded_down_once(mult):
    market = ({"shop_price_mult": mult}, None)
    for rep, cha in SHEETS:
        rate = {-30: 110, 0: 100, 50: 90, 100: 80}[rep] - min(10, max(0, 2 * cha))
        for value, n in ((22, 10), (15, 99), (7, 3), (260, 1)):
            exact = Fraction(value * n * rate, 100) * Fraction(str(mult))
            assert shop.get_buy_price({"key": "x", "value": value}, reputation=rep, cha_mod=cha,
                                      quantity=n, market=market) == exact.numerator // exact.denominator


def _offers():
    for day in calendar.SPECIAL_DAYS.values():
        if (day.get("shop_special") or {}).get("item"):
            yield {}, day
    yield {"special_item_sale": {"item": "lucky_charm", "price": 20}}, None
    yield {"special_item_sale": {"item": "lucky_charm", "price": 5}, "shop_price_mult": 0.8}, None


def test_nothing_on_offer_can_be_bought_and_sold_back_at_a_profit(monkeypatch):
    for wstate, special in _offers():
        monkeypatch.setattr(shop, "_market", lambda w=wstate, s=special: (w, s))
        key = ((wstate.get("special_item_sale") or {}).get("item") or special["shop_special"]["item"])
        item = shop.find_item(key)
        for rep, cha in SHEETS:
            for n in (1, 10, 99):
                paid = shop.get_buy_price(item, reputation=rep, cha_mod=cha, quantity=n)
                sheet = {"location": "hemlocks_store", "gil": 0, "inventory": [key] * n}
                for _ in range(n):
                    assert shop.process_sell(sheet, key, rep, cha)[0]
                assert sheet["gil"] <= max(paid, n), (key, rep, cha, n)      # a merchant pays 1 gil at least


def test_the_inventory_shows_what_the_shop_pays(monkeypatch):
    from utils.ttrpg import rpg_inventory_handler as inventory
    sheet = {"location": "hemlocks_store", "gil": 0, "inventory": ["iron_sword"], "equipment": {}, "class": "Warrior",
             "reputation": 50, "stats": {"cha": 16}, "level": 3, "hp": {"current": 5, "max": 9}, "character_name": "Ash"}
    monkeypatch.setattr(shop, "_market", lambda: ({"shop_price_mult": 0.8}, None))
    msg = room()
    handler = core._handle_inventory
    monkeypatch.setattr(core, "load", AsyncMock(return_value=sheet))
    asyncio.run(handler(None, msg, None, "", "42", "P", False))
    embed = msg.channel.send.await_args.kwargs["embed"]
    shown = str(embed.description) + " ".join(f.value for f in embed.fields)
    shop.process_sell(sheet, "iron_sword", 50, 3)
    assert f"(sell: {sheet['gil']}g)" in shown and inventory


# ── The dice table ───────────────────────────────────────────────────

FOOLS = {"buff": "fools_luck", "buff_value": 2}


@pytest.mark.parametrize("special, gil, net, rolls, moved", [
    (None, 100, 0, (6, 1), 10), (None, 100, 0, (1, 6), -10), (None, 100, 0, (3, 3), -10),
    (FOOLS, 100, 0, (6, 1), 20), (FOOLS, 100, 0, (1, 6), -20), (FOOLS, 100, 0, (3, 3), -20),
    (FOOLS, 12, 0, (1, 6), 0),            # cannot cover what it would lose: not seated
    (FOOLS, 100, 90, (6, 1), 10),         # paid up to the day's limit
])
def test_the_purse_the_card_and_the_day_move_by_one_amount(monkeypatch, special, gil, net, rolls, moved):
    from datetime import date
    sheet = {"location": "stone_hearth", "gil": gil, "gamble_day": date.today().isoformat(), "gamble_net": net}
    dice = iter(rolls)
    monkeypatch.setattr(calendar, "get_special_day", lambda *a: special)
    monkeypatch.setattr(core, "load", AsyncMock(return_value=sheet))
    monkeypatch.setattr(core, "save", AsyncMock())
    monkeypatch.setattr(core.secrets, "randbelow", lambda _n: next(dice) - 1)
    msg = room()
    asyncio.run(core._handle_gamble(None, msg, None, "", "42", "P", False))
    assert (sheet["gil"] - gil, sheet["gamble_net"] - net) == (moved, moved)
    assert f"{moved:+} gil" in said(msg.channel.send) or not moved


@pytest.mark.parametrize("path, moved", [("Trickster", 10), ("", -10)])
def test_a_trickster_keeps_the_better_of_two_dice(monkeypatch, path, moved):
    sheet = {"location": "stone_hearth", "gil": 100, "advanced_class": path}
    # A losing die first. The Trickster's second wins; without one, the 6 is the house's.
    dice = iter([1, 6, 3])
    monkeypatch.setattr(core, "load", AsyncMock(return_value=sheet))
    monkeypatch.setattr(core, "save", AsyncMock())
    monkeypatch.setattr(core.secrets, "randbelow", lambda _n: next(dice) - 1)
    asyncio.run(core._handle_gamble(None, room(), None, "", "42", "P", False))
    assert sheet["gil"] - 100 == moved


# ── Parcels, the town fund, the shrine ───────────────────────────────

@pytest.mark.asyncio
async def test_a_parcel_is_what_it_was_when_it_was_sent():
    await player(gil=100, inventory=["torch"])
    other = await player("99", gil=0)
    view = views.MailSendView(None, None, "42", "Ash", False, await characters.load("42"), [other])
    view.selected_recipient_id, view.gil_to_send = "99", 10
    pressed = click()

    async def late(*_a, **_k):                     # a gil form opened before is answered now
        form = views.GilModal(view)
        form.gil_input = SimpleNamespace(value="30")
        await form.on_submit(click())
    pressed.response.defer = late
    await view.dispatch_callback(pressed)
    assert (await characters.load("42"))["gil"] == 90
    assert [p["gil"] for p in (await characters.load("99"))["mailbox"]] == [10]


def test_the_town_fund_does_not_depend_on_how_it_is_paid():
    from utils.ttrpg import town_projects as town
    def give(*amounts):
        fund, sheet = {}, {"gil": 9_000_000, "user_id": "42", "character_name": "Ash"}
        for amount in amounts:
            assert town.donate(sheet, fund, amount, now=1000.0)[0]
        return fund
    whole, halves = give(550_000), give(275_000, 275_000)
    assert whole == halves and whole["town_fund"] == 50_000
    assert whole["fortified_until"] == 1000.0 + 2 * town.FORTIFIED_S


def test_two_donors_of_one_name_are_two_donors():
    from utils.ttrpg import town_projects as town
    fund = {"town_donors": {"Ash": 5}}             # an older record, by name
    for uid, amount in (("1", 10), ("2", 20), ("1", 1)):
        town.donate({"gil": 100, "user_id": uid, "character_name": "Ash"}, fund, amount)
    assert sorted(d["gave"] for d in fund["town_donors"].values()) == [16, 20]
    assert "Ash 20g, Ash 16g" in town.status(fund)


@pytest.mark.parametrize("special, paid, earned", [(None, 20, 20), ({"buff": "solstice_blessing"}, 20, 60)])
@pytest.mark.asyncio
async def test_the_shrine_gives_the_xp_it_says_and_no_more(monkeypatch, special, paid, earned):
    monkeypatch.setattr(calendar, "get_special_day", lambda *a: special)
    before = await player(location="shrine", gil=500, level=5, xp=0)
    msg = room()
    await core._handle_offer(None, msg, None, "", "42", "P", False)
    card = msg.channel.send.await_args.kwargs
    assert f"up to {earned} max XP" in card["embed"].description
    most = next(b for b in card["view"].children if str(b.label).startswith("Max"))
    assert f"= {earned} XP" in most.label
    inter = click()
    for _ in range(3):
        await most.callback(inter)
    after = await characters.load("42")
    assert (before["gil"] - after["gil"], after["xp"] - before["xp"]) == (paid, earned)


# ── A save that was cancelled does not come back later ───────────────

@pytest.mark.asyncio
async def test_a_cancelled_save_cannot_land_on_top_of_the_next_one(monkeypatch):
    sheet = await player(gil=0)
    write, first, go_on = characters._write_sync, threading.Event(), threading.Event()

    def slow(user_id, text):
        if not first.is_set():
            first.set()
            go_on.wait(5)
        write(user_id, text)
    monkeypatch.setattr(characters, "_write_sync", slow)
    early = asyncio.create_task(characters.save({**sheet, "gil": 10}))
    await asyncio.to_thread(first.wait, 5)
    early.cancel()
    late = asyncio.create_task(characters.save({**sheet, "gil": 20}))
    await asyncio.sleep(0.1)
    go_on.set()
    with pytest.raises(asyncio.CancelledError):
        await early
    await late
    await asyncio.sleep(0.05)
    assert (await characters.load("42"))["gil"] == 20


@pytest.mark.asyncio
async def test_a_journal_is_not_written_on_the_event_loop(monkeypatch):
    from utils.core import atomic_write
    from utils.ttrpg import housing_transactions
    sheet, write, where = await player(), atomic_write.write_atomic, set()

    def watched(path, *a, **k):
        where.add(threading.current_thread() is threading.main_thread())
        return write(path, *a, **k)
    monkeypatch.setattr(atomic_write, "write_atomic", watched)
    monkeypatch.setattr(dungeon, "write_atomic", watched, raising=False)
    await housing_transactions.commit_character_resource(
        sheet, {"active": True}, resource_kind="dungeon", action="test")
    await world_state.mutate_world_state(lambda s, w: (True, w.update(town_fund=1)), sheet)
    assert where == {False}


# ── Told when it is so ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_talking_pays_once_a_day_for_each_and_says_when_it_levels(monkeypatch):
    from utils.ttrpg import housing, rpg_social_handler as social
    await player(location="oakhaven", level=1, xp=0)
    monkeypatch.setattr(housing, "load_housing_async", AsyncMock(return_value={"furniture": ["bookshelf"]}))
    monkeypatch.setattr("utils.ttrpg.furniture.get_home_bonuses", lambda _h: {"talk_xp": 5})
    monkeypatch.setattr(social, "tell", AsyncMock(return_value="hm."))
    monkeypatch.setattr(social, "load_persona_async", AsyncMock(return_value=""))
    msg = room()
    msg.channel.typing = lambda: MagicMock(__aenter__=AsyncMock(), __aexit__=AsyncMock(return_value=False))
    msg.author = SimpleNamespace(id=42, display_name="P")
    for _ in range(3):
        await social._handle_talk(None, msg, None, "elara hello", "42", "P", False)
    assert (await characters.load("42"))["xp"] == 5


def test_a_second_record_of_a_day_waits_for_the_first(tmp_path):
    import json
    from pathlib import Path
    from utils.ttrpg import outing
    def day(fight):
        return {"uid": "42", "day": "2026-12-30", "zones": [], "fights": [{"monster": fight}], "events": [], "notes": {}}
    for folder in (outing.DAILY_DIR, outing.UNTOLD_DIR):
        Path(folder).mkdir(parents=True, exist_ok=True)
    src, target = Path(outing.DAILY_DIR) / "2026-12-30_42.json", Path(outing.UNTOLD_DIR) / "daily_2026-12-30_42.json"
    target.write_text(json.dumps(day("wolf")))
    src.write_text(json.dumps(day("bear")))
    outing._finalize_daily_sync("2026-12-30")
    assert src.exists() and "wolf" in target.read_text()
    target.unlink()
    outing._finalize_daily_sync("2026-12-30")
    assert not src.exists() and "bear" in target.read_text()
