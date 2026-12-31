import contextlib
import discord
from utils.ttrpg.character_manager import load, save
from utils.ttrpg.class_advancement import (
    apply_advanced_class_to_combat, apply_advanced_class_to_sheet,
    get_advanced_options, get_title, ADVANCED_CLASSES
)
import utils.ttrpg.dice_engine as dice_engine
from utils.ttrpg.shop import find_item
from utils.ttrpg.broadcast import (
    log_world_event as _log_world_event,
    broadcast_world_event as _broadcast_world_event,
    level_up_flavor as _level_up_flavor,
    rare_loot_flavor as _rare_loot_flavor,
    _boss_approach_flavor
)

# One shim for every button path: it carries embeds and views, and
# answers msg.content / msg.mentions for handlers that read them.
from utils.ttrpg.rpg_views import _make_interaction_send, _InteractionMsg, no_character  # noqa: E402


from utils.ttrpg.rpg_views import *
from utils.ttrpg.session_manager import serialize_user_action
from utils.commands.stale_view import StaleSafeView

async def _handle_shop(ctx, msg, send, rest, uid, uname, is_owner):
    from utils.ttrpg.shop import get_shop_inventory, shop_quote
    sheet = await load(uid)
    if not sheet: return await no_character(msg)
    loc = sheet.get("location", "hemlocks_store")
    weapons, armor, headgear, boots, accessories, consumables = get_shop_inventory(loc)

    quote = shop_quote(sheet)

    def _fmt_weapon(k, v):
        return f"**{v['name']}** · +{v['attack_bonus']} ATK d{v['damage_die']} · {quote(dict(v, key=k))}g"
    def _fmt_defense(k, v):
        return f"**{v['name']}** · +{v['defense_bonus']} DEF · {quote(dict(v, key=k))}g"
    def _fmt_accessory(k, v):
        parts = []
        if v.get("defense_bonus"): parts.append(f"+{v['defense_bonus']} DEF")
        if v.get("attack_bonus"):  parts.append(f"+{v['attack_bonus']} ATK")
        return f"**{v['name']}** · {', '.join(parts)} · {quote(dict(v, key=k))}g"
    def _fmt_consumable(k, v):
        hp = v.get("hp_restore", 0)
        if hp:
            stat = f"+{hp} HP"
        elif v.get("on_use"):
            labels = {"cure_poison": "cures poison", "luck_roll_bonus": "+1 next hit", "starter_kit": "open for items"}
            stat = labels.get(v["on_use"], v["on_use"])
        elif v.get("description"):
            stat = v["description"].split(".")[0].strip() # Clean up description
        else:
            stat = "misc"
        return f"**{v['name']}** · {stat} · {quote(dict(v, key=k))}g"

    def _chunk_field(embed, name, arr):
        chunk = ""
        part = 1
        for item in arr:
            if len(chunk) + len(item) + 1 > 1024:
                embed.add_field(name=name if part == 1 else f"{name} (Cont.)", value=chunk, inline=False)
                chunk = item + "\n"
                part += 1
            else:
                chunk += item + "\n"
        if chunk:
            embed.add_field(name=name if part == 1 else f"{name} (Cont.)", value=chunk, inline=False)

    if loc == "caravan":
        shop_name = "🐪 Corvus Road Trading Co."
    else:
        shop_name = "🏪 Hemlock's Store"
    shop_color = LOCATION_COLORS.get(loc, 0x4488cc)
    embed = discord.Embed(title=shop_name, color=shop_color)

    if weapons:     _chunk_field(embed, "🗡️ Weapons", [_fmt_weapon(k, v) for k, v in weapons.items()])
    if armor:       _chunk_field(embed, "🛡️ Armor", [_fmt_defense(k, v) for k, v in armor.items()])
    if headgear:    _chunk_field(embed, "🪖 Headgear", [_fmt_defense(k, v) for k, v in headgear.items()])
    if boots:       _chunk_field(embed, "👢 Boots", [_fmt_defense(k, v) for k, v in boots.items()])
    if accessories: _chunk_field(embed, "💍 Accessories", [_fmt_accessory(k, v) for k, v in accessories.items()])
    if consumables: _chunk_field(embed, "🧪 Consumables", [_fmt_consumable(k, v) for k, v in consumables.items()])

    if sheet:
        embed.set_footer(text=f"💰 Your Gil: {sheet.get('gil', 0)}g  ·  !rpg buy <item>  ·  !rpg sell <item>")

    # Collect all available item keys for the shop view, capping at 75 to fit Discord UI limits.
    # Prioritize Consumables and Weapons so they are never truncated.
    shop_items = list(consumables.keys()) + list(weapons.keys()) + list(armor.keys()) + list(headgear.keys()) + list(accessories.keys()) + list(boots.keys())
    shop_items = shop_items[:75]
    
    view = await _make_shop_view(ctx, msg, uid, uname, is_owner, shop_items, sheet=sheet, quote=quote)
    await msg.channel.send(embed=embed, view=view)


@serialize_user_action
async def _handle_buy(ctx, msg, send, rest, uid, uname, is_owner):
    from utils.ttrpg.shop import process_purchase
    
    sheet = await load(uid)
    if not sheet: return await no_character(msg)
    if sheet.get("location") not in ("hemlocks_store", "caravan"):
        return await msg.channel.send(embed=discord.Embed(description="You must be at a merchant location to buy items.", color=0xcc4444))
        
    if not rest.strip():
        return await msg.channel.send(embed=discord.Embed(description="Buy what? Use `!rpg shop` for items.", color=0x888888))
        
    args = rest.strip().split()
    if len(args) > 1 and args[-1].isdecimal() and int(args[-1]) > 0:
        quantity = int(args[-1])
        item_key = " ".join(args[:-1]).lower()
    else:
        quantity = 1
        item_key = rest.strip().lower()
        
    cha_mod = (sheet.get("stats", {}).get("cha", 10) - 10) // 2
    success, purchase_msg, updated_sheet = process_purchase(sheet, item_key, quantity, sheet.get("reputation", 0), cha_mod=cha_mod)
    
    if success:
        from utils.ttrpg.shop import find_item
        item = find_item(item_key)
        
        # Determine specific response with optional soft warnings
        final_msg = purchase_msg
        can_equip = True
        
        if item and "classes" in item:
            char_class = updated_sheet.get("class", "")
            adv_class = updated_sheet.get("advanced_class", "")
            if char_class not in item["classes"] and adv_class not in item["classes"]:
                final_msg += f"\n*Note: {item['name']} can only be equipped by {'/'.join(item['classes'])}.*"
                can_equip = False
            
        if can_equip and item and item["category"] in ["weapon", "armor", "head", "boots", "accessory"] and quantity == 1:
            slot = item["category"]
            if not updated_sheet["equipment"].get(slot):
                from utils.ttrpg.rpg_inventory_handler import set_equipment
                updated_sheet["inventory"].remove(item["key"])
                set_equipment(updated_sheet, slot, item)
                final_msg += f"\nAuto-equipped **{item['name']}**."
        
        await save(updated_sheet)
        from utils.ttrpg.shop import get_shop_inventory
        loc = updated_sheet.get("location", "hemlocks_store")
        weapons, armor, headgear, boots, accessories, consumables = get_shop_inventory(loc)
        shop_items = list(weapons.keys()) + list(armor.keys()) + list(headgear.keys()) + list(boots.keys()) + list(accessories.keys()) + list(consumables.keys())
        view = await _make_shop_view(ctx, msg, uid, uname, is_owner, shop_items, sheet=sheet)
        await msg.channel.send(embed=discord.Embed(description=final_msg, color=0x44aa44), view=view)
    else:
        await msg.channel.send(embed=discord.Embed(description=purchase_msg, color=0xcc4444))


def _rework_card(sheet: dict, note: str = "") -> discord.Embed:
    from utils.ttrpg import enhancement
    rows = enhancement.summary(sheet)
    lines = [f"`{slot_:<9}` **{name}** +{n}  ·  " + (f"next: {price:,}g" if price else "maxed")
             for slot_, name, n, price in rows] or ["Nothing equipped."]
    head = f"{note}\n\n" if note else ""
    return discord.Embed(
        title="🔨 Hemlock's Rework",
        description=head + "\n".join(lines)
        + f"\n\nEach level adds +1 defence (a weapon: attack, then damage), up to +{enhancement.MAX_LEVEL}."
        + f"\nOn hand: {sheet.get('gil', 0):,}g",
        color=0xaa8844)


class ReworkView(StaleSafeView):
    """One button per equipped item Hemlock can still rework, with its next
    level and price; a press reworks it and shows the menu again."""

    def __init__(self, ctx, uid: str, uname: str, is_owner: bool, sheet: dict):
        super().__init__(timeout=120)
        from utils.ttrpg import enhancement
        self._ctx, self._uid, self._uname, self._is_owner = ctx, uid, uname, is_owner
        gil = sheet.get("gil", 0)
        for slot, name, n, price in enhancement.summary(sheet):
            if price is None:
                continue
            btn = discord.ui.Button(label=f"{name[:40]} → +{n + 1} · {price:,}g", emoji="🔨",
                                    style=discord.ButtonStyle.green, disabled=gil < price,
                                    row=min(4, len(self.children) // 3))
            btn.callback = self._press(slot)
            self.add_item(btn)

    def _press(self, slot: str):
        async def cb(interaction: discord.Interaction):
            if str(interaction.user.id) != self._uid:
                with contextlib.suppress(discord.NotFound):
                    await interaction.response.send_message("these aren't your buttons.", ephemeral=True)
                return
            try:
                await interaction.response.defer()
            except discord.NotFound:
                return
            await _handle_enhance(self._ctx, _InteractionMsg(interaction), _make_interaction_send(interaction),
                                  slot, self._uid, self._uname, self._is_owner)
        return cb


@serialize_user_action
async def _handle_enhance(ctx, msg, send, rest, uid, uname, is_owner):
    """!rpg enhance [slot] — Hemlock reworks equipped gear, +1 to +5."""
    from utils.ttrpg import enhancement
    sheet = await load(uid)
    if not sheet: return await no_character(msg)
    if sheet.get("location") != "hemlocks_store":
        return await msg.channel.send(embed=discord.Embed(
            description="Hemlock does the reworking, at his store. `!rpg go hemlocks_store`", color=0xcc4444))
    slot = rest.strip().lower()
    note = ""
    if slot:
        ok, note = enhancement.enhance(sheet, slot)
        if ok:
            await save(sheet)
        else:
            note = f"❌ {note}"
    await msg.channel.send(embed=_rework_card(sheet, note),
                           view=ReworkView(ctx, uid, uname, is_owner, sheet))


async def _handle_donate(ctx, msg, send, rest, uid, uname, is_owner):
    """!rpg donate [amount] — atomically pool gil into Oakhaven's walls."""
    from utils.ttrpg import town_projects
    sheet = await load(uid)
    if not sheet:
        return await no_character(msg)

    arg = rest.strip().replace(",", "").lower()
    if not arg:
        from utils.ttrpg.world_state import load_world_state
        wstate = load_world_state()
        return await msg.channel.send(embed=discord.Embed(
            title="🧱 Oakhaven's Walls",
            description=town_projects.status(wstate) + "\n\n`!rpg donate <amount>` at the town square.",
            color=0xaa8844,
        ))
    if sheet.get("location") != town_projects.DONATE_AT:
        return await msg.channel.send(embed=discord.Embed(
            description="Donations are taken at the town square. `!rpg go oakhaven`",
            color=0xcc4444,
        ))
    if not arg.isdigit():
        return await msg.channel.send(embed=discord.Embed(
            description="Donate how much? `!rpg donate 5000`",
            color=0xcc4444,
        ))

    def _donate(current_sheet, wstate):
        ok, message = town_projects.donate(current_sheet, wstate, int(arg))
        return ok, {"ok": ok, "message": message}

    from utils.ttrpg.world_state import mutate_world_state
    result = await mutate_world_state(_donate, sheet)
    await msg.channel.send(embed=discord.Embed(
        description=result["message"],
        color=0x44aa44 if result["ok"] else 0xcc4444,
    ))


@serialize_user_action
async def _handle_sell(ctx, msg, send, rest, uid, uname, is_owner):
    from utils.ttrpg.shop import process_sell, find_item as _find_item
    
    sheet = await load(uid)
    if not sheet: return await no_character(msg)
    if sheet.get("location") not in ("hemlocks_store", "caravan"):
        return await msg.channel.send(embed=discord.Embed(description="You must remain at a merchant location to sell items.", color=0xcc4444))
        
    if not rest.strip():
        return await msg.channel.send(embed=discord.Embed(description="Sell what? Use `!rpg inventory` for items.", color=0x888888))
        
    item_key = rest.strip().lower().replace(" ", "_")
    cha_mod = (sheet.get("stats", {}).get("cha", 10) - 10) // 2

    item_snap = _find_item(item_key)
    gil_before = sheet.get("gil", 0)

    success, resp_msg, updated_sheet = process_sell(sheet, item_key, sheet.get("reputation", 0), cha_mod=cha_mod)
    
    if success:
        if item_snap:
            buyback = updated_sheet.setdefault("buyback", [])
            buyback.insert(0, {"key": item_snap["key"], "name": item_snap["name"],
                               "repurchase_price": updated_sheet["gil"] - gil_before})
            updated_sheet["buyback"] = buyback[:25]

        await save(updated_sheet)
        from utils.ttrpg.shop import get_shop_inventory
        loc = updated_sheet.get("location", "hemlocks_store")
        weapons, armor, headgear, boots, accessories, consumables = get_shop_inventory(loc)
        shop_items = list(weapons.keys()) + list(armor.keys()) + list(headgear.keys()) + list(boots.keys()) + list(accessories.keys()) + list(consumables.keys())
        view = await _make_shop_view(ctx, msg, uid, uname, is_owner, shop_items, sheet=sheet)
        await msg.channel.send(embed=discord.Embed(description=resp_msg, color=0x44aa44), view=view)
    else:
        await msg.channel.send(embed=discord.Embed(description=resp_msg, color=0xcc4444))


@serialize_user_action
async def _handle_sell_all_gear(ctx, msg, send, rest, uid, uname, is_owner):
    """Sell all unequipped, non-consumable inventory items at once."""
    from utils.ttrpg.shop import find_item as _find_item, PROTECTED_SELL_KEYS, sale_refusal

    sheet = await load(uid)
    if not sheet: return await no_character(msg)

    if sheet.get("location") not in ("hemlocks_store", "caravan"):
        return await msg.channel.send(embed=discord.Embed(
            description="You need to be at a merchant to sell.\n`!rpg go hemlocks_store` or `!rpg go caravan`",
            color=0xcc4444
        ))

    refusal = sale_refusal(sheet["location"], sheet.get("reputation", 0))
    if refusal:
        return await msg.channel.send(embed=discord.Embed(description=refusal, color=0xcc4444))

    eq = sheet.get("equipment", {})
    equipped_keys = set()
    for slot_val in eq.values():
        if not slot_val: continue
        k = slot_val.get("key") if isinstance(slot_val, dict) else slot_val
        if k: equipped_keys.add(k)

    inventory = sheet.get("inventory", [])
    sold_lines = []
    total_gil = 0
    buyback_entries = []
    kept = []

    cha_mod = (sheet.get("stats", {}).get("cha", 10) - 10) // 2

    for item_key in inventory:
        item = _find_item(item_key)
        if not item:
            kept.append(item_key)
            continue
        if item["category"] == "consumable" and not item.get("gem_tier"):
            kept.append(item_key)
            continue
        if item_key in equipped_keys or item["key"] in PROTECTED_SELL_KEYS:
            kept.append(item_key)
            continue

        from utils.ttrpg.shop import get_sell_price
        sell_price = get_sell_price(item["value"], sheet.get("reputation", 0), cha_mod, key=item["key"])

        total_gil += sell_price
        sold_lines.append(f"• {item['name']} → {sell_price}g")
        buyback_entries.append({"key": item_key, "name": item["name"], "repurchase_price": sell_price})

    merchant_name = "The merchant" if sheet.get("location") == "caravan" else "Hemlock"
    if not sold_lines:
        return await msg.channel.send(embed=discord.Embed(
            description=f"*{merchant_name} peers into your pack.*\n\"Nothing in here worth buying.\"",
            color=0x888888
        ))

    sheet["inventory"] = kept
    sheet["gil"] = sheet.get("gil", 0) + total_gil

    existing_bb = sheet.get("buyback", [])
    sheet["buyback"] = (buyback_entries + existing_bb)[:25]

    await save(sheet)

    summary = "\n".join(sold_lines[:20])
    if len(sold_lines) > 20:
        summary += f"\n*...and {len(sold_lines) - 20} more items*"

    embed = discord.Embed(
        title="💰 Bulk Sale Complete",
        description=(
            f"*{merchant_name} sweeps everything off the counter and into the back.*\n\n"
            f"{summary}\n\n"
            f"**Total: +{total_gil}g** · Running total: {sheet['gil']}g"
        ),
        color=0x44aa44
    )
    embed.set_footer(text="Items can be bought back from the shop dropdown ↩️")
    view = _make_status_view(ctx, msg, uid, uname, is_owner)
    await msg.channel.send(embed=embed, view=view)
