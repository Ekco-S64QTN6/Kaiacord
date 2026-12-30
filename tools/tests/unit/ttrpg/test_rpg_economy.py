"""Check balances and items across stale menus, retries and repeated commands."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from utils.ttrpg import (
    character_manager as characters, rpg_core_handler as core, rpg_shop_handler as merchant,
    rpg_views as views, shop,
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    from utils.ttrpg import housing_transactions, world_state
    monkeypatch.chdir(tmp_path)
    # Contended asyncio locks bind to the test's loop. Each test has its own.
    for store in (housing_transactions, world_state):
        monkeypatch.setattr(store, "_transaction_lock", asyncio.Lock())


def click(uid=42):
    return SimpleNamespace(
        user=SimpleNamespace(id=uid), channel=SimpleNamespace(id=7, send=AsyncMock()),
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


async def player(uid="42", **extra):
    sheet = await characters.create(uid, "P", "Ash", "Human", "Warrior",
                                    dict.fromkeys(("str", "dex", "con", "int", "wis", "cha"), 10))
    sheet.update(extra)
    await characters.save(sheet)
    return await characters.load(uid)


@pytest.mark.asyncio
async def test_claim_between_delivery_and_sender_recovery_pays_only_once(monkeypatch):
    parcel = {"dispatch_id": "sent", "to_user_id": "99", "item": "torch", "gil": 25}
    await player(pending_mail_dispatches=[parcel])
    await player("99", inventory=[], gil=0)

    async def fail_sender_save(sheet):
        if sheet["user_id"] == "42":
            raise OSError("sender write interrupted")
        await characters.save(sheet)

    monkeypatch.setattr(views, "save", fail_sender_save)
    with pytest.raises(OSError):
        await views.recover_pending_mail_dispatches("42")
    menu = views.MailMenuView(None, None, "99", "P", False, await characters.load("99"))
    await menu.check_mail.callback(click(99))
    monkeypatch.setattr(views, "save", characters.save)
    await asyncio.gather(*(views.recover_pending_mail_dispatches("42") for _ in range(2)))
    await menu.check_mail.callback(click(99))
    recipient = await characters.load("99")
    assert (recipient["gil"], recipient["inventory"]) == (25, ["torch"])
    assert (await characters.load("42"))["pending_mail_dispatches"] == []


@pytest.mark.asyncio
async def test_mail_claim_cannot_restore_a_missing_sheet(monkeypatch):
    sheet = await player(mailbox=[{"gil": 25}])
    menu = views.MailMenuView(None, None, "42", "Ash", False, sheet)
    monkeypatch.setattr(views, "load", AsyncMock(return_value=None))
    monkeypatch.setattr(views, "save", AsyncMock())
    await menu.check_mail.callback(click())
    views.save.assert_not_awaited()


def test_caravan_gear_limit_applies_to_quantity_as_well_as_transactions():
    stock = shop.get_shop_inventory("caravan")
    gear = next(k for category in stock[:-1] for k in category)
    sheet = {"location": "caravan", "gil": 1000000, "inventory": []}
    before = deepcopy(sheet)
    success, _, _ = shop.process_purchase(sheet, gear, quantity=2)
    assert not success and sheet == before


@pytest.mark.asyncio
async def test_shop_listing_and_quantity_buttons_match_discounted_checkout(monkeypatch):
    from utils.ttrpg import calendar, world_state
    monkeypatch.setattr(calendar, "get_special_day", lambda: None)
    monkeypatch.setattr(world_state, "load_world_state", lambda: {"shop_price_mult": 0.75})
    sheet = await player(location="hemlocks_store", reputation=50, gil=5000)
    inter = click()
    await merchant._handle_shop(None, inter, None, "", "42", "Ash", False)
    menu = inter.channel.send.await_args.kwargs
    select = next(c for c in menu["view"].children if "Buy consumables" in (getattr(c, "placeholder", "") or ""))
    inter.data = {"values": ["torch"]}
    await select.callback(inter)
    buttons = inter.response.send_message.await_args.kwargs["view"].children
    for qty, button in zip((1, 5, 10, 20), buttons):
        success, _, paid = shop.process_purchase(deepcopy(sheet), "torch", qty, reputation=50)
        assert success
        charge = sheet["gil"] - paid["gil"]
        assert f"({charge}g)" in button.label
        if qty == 1:
            listing = next(line for field in menu["embed"].fields for line in field.value.splitlines()
                           if "**Torch**" in line)
            assert listing.endswith(f"{charge}g")
            option = next(opt for opt in select.options if opt.value == "torch")
            assert f"({charge}g)" in option.label


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["different_item", "new_price", "left_store"])
async def test_buyback_honors_the_selected_item_and_price_only_at_a_merchant(change):
    entry = {"key": "rusty_dagger", "name": "Rusty Dagger", "repurchase_price": 5}
    sheet = await player(location="hemlocks_store", buyback=[entry])
    view = await views._make_shop_view(None, None, "42", "Ash", False, [], sheet)
    button = next(b for b in view.children if "Buyback" in (getattr(b, "label", "") or ""))
    inter = click()
    await button.callback(inter)
    select = inter.response.send_message.await_args.kwargs["view"].children[0]
    if change == "different_item":
        sheet["buyback"] = [dict(entry, key="shortbow", name="Shortbow")]
    elif change == "new_price":
        sheet["buyback"][0]["repurchase_price"] += 10
    else:
        sheet["location"] = "oakhaven"
    await characters.save(sheet)
    inter.data = {"values": [select.options[0].value]}
    await select.callback(inter)
    after = await characters.load("42")
    for field in ("gil", "inventory", "buyback"):
        assert after[field] == sheet[field]


@pytest.mark.asyncio
async def test_bulk_sale_respects_the_same_reputation_refusal_as_single_sale():
    sheet = await player(location="hemlocks_store", reputation=-51, inventory=["shortbow"])
    await merchant._handle_sell_all_gear(None, click(), None, "", "42", "Ash", False)
    saved = await characters.load("42")
    assert saved["inventory"] == ["shortbow"] and saved["gil"] == sheet["gil"]


@pytest.mark.asyncio
async def test_equipping_the_same_health_gear_repeatedly_cannot_heal():
    await player(inventory=["worldroot_signet"], hp={"current": 3, "max": 25})
    for _ in range(2):
        await core._handle_equip(None, click(), None, "worldroot_signet", "42", "Ash", False)
        assert (await characters.load("42"))["hp"]["max"] == 30
        await core._handle_unequip(None, click(), None, "accessory", "42", "Ash", False)
    assert (await characters.load("42"))["hp"] == {"current": 3, "max": 25}


@pytest.mark.asyncio
@pytest.mark.parametrize("item", ["potion_standard", "hunters_draught"])
async def test_item_is_not_consumed_when_already_at_the_cap(item):
    await player(inventory=[item], conditions=["hunt_bonus"] * 3)
    await core._handle_use(None, click(), None, item, "42", "Ash", False)
    assert (await characters.load("42"))["inventory"] == [item]


@pytest.mark.asyncio
async def test_opposite_mail_transfers_do_not_deadlock_or_lose_either_delivery():
    for source, target in (("42", "99"), ("99", "42")):
        await player(source, pending_mail_dispatches=[
            {"dispatch_id": source, "to_user_id": target, "gil": int(source)}])
    async with asyncio.timeout(5):
        await asyncio.gather(*(views.recover_pending_mail_dispatches(uid) for uid in ("42", "99")))
    for uid, expected in (("42", 99), ("99", 42)):
        saved = await characters.load(uid)
        assert saved["pending_mail_dispatches"] == []
        assert [p["gil"] for p in saved["mailbox"]] == [expected]


@pytest.mark.asyncio
async def test_a_large_mail_claim_fits_discord_and_keeps_the_last_button():
    sheet = await player(mailbox=[{"gil": 1, "from_name": "Friend"} for _ in range(200)])
    menu = views.MailMenuView(None, None, "42", "Ash", False, sheet)
    inter = click()
    await menu.check_mail.callback(inter)
    replies = inter.followup.send.await_args_list
    assert all(len(r.kwargs["embed"].description) <= 4096 for r in replies)
    assert replies[-1].kwargs.get("view") is not None
    assert (await characters.load("42"))["gil"] == sheet["gil"] + 200
