from decimal import Decimal

from utils.ttrpg.equipment_registry import (
    WEAPONS, ARMOR, CONSUMABLES, HEADGEAR, BOOTS, ACCESSORIES,
    HEMLOCK_STOCK_WEAPONS, HEMLOCK_STOCK_ARMOR,
    HEMLOCK_STOCK_HEADGEAR, HEMLOCK_STOCK_BOOTS, HEMLOCK_STOCK_ACCESSORIES,
    ALIASES,
)

_REVERSE_ALIASES = {v: k for k, v in ALIASES.items()}

#: The most of one item a single purchase may take. Stacks are unbounded by
#: design, but an absurd quantity overflowed the price arithmetic and a rich
#: character could add a hundred thousand entries to their sheet.
MAX_PURCHASE_QUANTITY = 99

# Items deliberately retained by the bulk-sale path because they are used for
# quests, dungeon access, progression, or crafting progression. Keep the same
# policy in individual sales so a single-item menu cannot bypass it.
PROTECTED_SELL_KEYS = frozenset({
    "symbol_of_the_silent_ones", "mognet_letter", "lightstone",
    "adventurers_pack", "torch", "elaras_token",
    "emerald", "topaz", "pearl", "fire_opal", "opal", "star_ruby",
})

def get_shop_inventory(location: str = "hemlocks_store") -> tuple[dict, dict, dict, dict, dict, dict]:
    """Returns available weapons, armor, headgear, boots, accessories, and consumables for a location."""
    from utils.ttrpg.calendar import get_season, SEASONAL_SHOP
    from utils.ttrpg.equipment_registry import (
        HEMLOCK_STOCK_CONSUMABLES, get_caravan_stock
    )

    if location == "caravan":
        gear_keys, consumable_keys = get_caravan_stock()
        weapons     = {k: WEAPONS[k]     for k in gear_keys if k in WEAPONS}
        armor       = {k: ARMOR[k]       for k in gear_keys if k in ARMOR}
        headgear    = {k: HEADGEAR[k]    for k in gear_keys if k in HEADGEAR}
        boots       = {k: BOOTS[k]       for k in gear_keys if k in BOOTS}
        accessories = {k: ACCESSORIES[k] for k in gear_keys if k in ACCESSORIES}
        consumables = {k: CONSUMABLES[k] for k in consumable_keys if k in CONSUMABLES and not CONSUMABLES[k].get("deprecated")}
        return weapons, armor, headgear, boots, accessories, consumables

    # Default: Hemlock's Store
    season = get_season()
    seasonal = SEASONAL_SHOP.get(season, {})

    weapons_keys     = HEMLOCK_STOCK_WEAPONS.copy()
    armor_keys       = HEMLOCK_STOCK_ARMOR.copy()
    headgear_keys    = HEMLOCK_STOCK_HEADGEAR.copy()
    boots_keys       = HEMLOCK_STOCK_BOOTS.copy()
    accessory_keys   = HEMLOCK_STOCK_ACCESSORIES.copy()
    consumables_keys = HEMLOCK_STOCK_CONSUMABLES.copy()

    from utils.ttrpg.calendar import get_special_day
    special = get_special_day()
    if special and "shop_special" in special:
        ex = special["shop_special"].get("extra_stock", [])
        itemk = special["shop_special"].get("item")
        for k in ex + ([itemk] if itemk else []):
            if k in WEAPONS and k not in weapons_keys: weapons_keys.append(k)
            elif k in ARMOR and k not in armor_keys: armor_keys.append(k)
            elif k in HEADGEAR and k not in headgear_keys: headgear_keys.append(k)
            elif k in BOOTS and k not in boots_keys: boots_keys.append(k)
            elif k in ACCESSORIES and k not in accessory_keys: accessory_keys.append(k)
            elif k in CONSUMABLES and k not in consumables_keys: consumables_keys.append(k)

    from utils.ttrpg.world_state import load_world_state
    wstate = load_world_state()
    special_sale = wstate.get("special_item_sale")
    if special_sale and isinstance(special_sale, dict):
        itemk = special_sale.get("item")
        if itemk:
            from utils.infrastructure.logging.kaia_logger import log_info
            log_info(f"[shop] special_item_sale active: injecting '{itemk}' into shop inventory")
            if itemk in WEAPONS and itemk not in weapons_keys: weapons_keys.append(itemk)
            elif itemk in ARMOR and itemk not in armor_keys: armor_keys.append(itemk)
            elif itemk in HEADGEAR and itemk not in headgear_keys: headgear_keys.append(itemk)
            elif itemk in BOOTS and itemk not in boots_keys: boots_keys.append(itemk)
            elif itemk in ACCESSORIES and itemk not in accessory_keys: accessory_keys.append(itemk)
            elif itemk in CONSUMABLES and itemk not in consumables_keys: consumables_keys.append(itemk)


    weapons_keys.extend(seasonal.get("weapons", []))
    armor_keys.extend(seasonal.get("armor", []))
    headgear_keys.extend(seasonal.get("headgear", []))
    boots_keys.extend(seasonal.get("boots", []))
    accessory_keys.extend(seasonal.get("accessories", []))
    consumables_keys.extend(seasonal.get("consumables", []))

    weapons     = {k: WEAPONS[k]     for k in weapons_keys     if k in WEAPONS}
    armor       = {k: ARMOR[k]       for k in armor_keys       if k in ARMOR}
    headgear    = {k: HEADGEAR[k]    for k in headgear_keys    if k in HEADGEAR}
    boots       = {k: BOOTS[k]       for k in boots_keys       if k in BOOTS}
    accessories = {k: ACCESSORIES[k] for k in accessory_keys   if k in ACCESSORIES}
    consumables = {k: CONSUMABLES[k] for k in consumables_keys if k in CONSUMABLES and not CONSUMABLES[k].get("deprecated")}

    # Overlay special discounts non-destructively
    if special and "shop_special" in special:
        itemk = special["shop_special"].get("item")
        if itemk:
            for d in (weapons, armor, headgear, boots, accessories, consumables):
                if itemk in d:
                    d[itemk] = d[itemk].copy()
                    d[itemk]["value"] = special["shop_special"].get("price", d[itemk]["value"])

    # Overlay special item sale from world state
    if special_sale and isinstance(special_sale, dict):
        itemk = special_sale.get("item")
        price = special_sale.get("price")
        if itemk:
            for d in (weapons, armor, headgear, boots, accessories, consumables):
                if itemk in d:
                    d[itemk] = d[itemk].copy()
                    d[itemk]["value"] = price

    return weapons, armor, headgear, boots, accessories, consumables

def find_item(item_key: str) -> dict | None:
    """Finds an item across all registries. Supports underscored keys,
    space-separated names, and ALIASES."""
    from utils.ttrpg.equipment_registry import ALIASES

    item_key = item_key.strip().lower()
    # Normalize: "rusty dagger" → "rusty_dagger"
    normalized = item_key.replace(" ", "_")
    item_key = ALIASES.get(item_key, ALIASES.get(normalized, normalized))

    ALL = [
        ("weapon",    WEAPONS),
        ("armor",     ARMOR),
        ("head",      HEADGEAR),
        ("boots",     BOOTS),
        ("accessory", ACCESSORIES),
        ("consumable", CONSUMABLES),
    ]

    # Direct key match
    for cat, reg in ALL:
        if item_key in reg:
            return {"category": cat, "key": item_key, **reg[item_key]}

    # ── NEW: reverse alias lookup (handles old inventory keys) ──
    alt_key = _REVERSE_ALIASES.get(item_key)
    if alt_key:
        for cat, reg in ALL:
            if alt_key in reg:
                return {"category": cat, "key": alt_key, **reg[alt_key]}

    # Fallback: match by item name (e.g. "Rusty Dagger")
    for cat, reg in ALL:
        for k, v in reg.items():
            if v.get("name", "").lower() == item_key.replace("_", " "):
                return {"category": cat, "key": k, **v}

    return None


def _market():
    from utils.ttrpg.world_state import load_world_state
    from utils.ttrpg.calendar import get_special_day
    return load_world_state(), get_special_day()


def shop_quote(sheet: dict):
    """Price a whole menu from one market snapshot, including bulk rounding."""
    from functools import partial
    return partial(
        get_buy_price, loc=sheet.get("location", "hemlocks_store"),
        reputation=sheet.get("reputation", 0),
        cha_mod=(sheet.get("stats", {}).get("cha", 10) - 10) // 2,
        market=_market(),
    )


def get_buy_price(item: dict, loc: str = "hemlocks_store", reputation: int = 0,
                  cha_mod: int = 0, quantity: int = 1, *, market=None) -> int:
    """Charge the current price at checkout. Menus can supply a shared snapshot."""
    wstate, special = market if market is not None else _market()
    real_key = item["key"]

    percent = 100
    if reputation >= 100: percent = 80      # 20% discount
    elif reputation >= 50:  percent = 90    # 10% discount
    elif reputation < -20:  percent = 110   # 10% markup
    # CHA discount: each +1 CHA mod = 2% discount (max 10%)
    percent -= min(10, max(0, cha_mod * 2))

    base_value = item["value"]
    if loc == "hemlocks_store":
        offered = _offer(real_key, wstate, special)
        base_value = base_value if offered is None else offered
    return _whole_gil(base_value * quantity, percent, wstate)


def _whole_gil(amount: int, percent: int, wstate: dict) -> int:
    """`percent` of `amount` at today's market, rounded down once. In decimals:
    0.8, 0.02 and 1.15 have no exact binary form, and a total that should come
    out whole was charged one gil short."""
    market = Decimal(str(wstate.get("shop_price_mult", 1.0)))
    return int(Decimal(amount) * percent * market / 100)


def _offer(key: str, wstate: dict, special) -> int | None:
    """What Hemlock's special offer asks for this item today, or None."""
    sale = wstate.get("special_item_sale")
    if isinstance(sale, dict) and sale.get("item") == key and "price" in sale:
        return sale["price"]
    today = (special or {}).get("shop_special") or {}
    return today.get("price") if today.get("item") == key else None


def _in_stock(loc: str, key: str) -> bool:
    """Whether the merchant at `loc` sells `key` today."""
    return key in set().union(*(set(d) for d in get_shop_inventory(loc)))


def process_purchase(sheet: dict, item_key: str, quantity: int = 1, reputation: int = 0, cha_mod: int = 0,
                     merchant: str | None = None) -> tuple[bool, str, dict]:
    """Processes a purchase. Returns (Success, Message, Updated Sheet).

    The merchant is where the sheet stands unless one is named: the noon caravan's
    shop sells to players in town, so it names itself."""
    loc = merchant or sheet.get("location", "hemlocks_store")
    
    if loc == "hemlocks_store" and reputation < -50:
        return False, "Hemlock glares at you. 'I don't trade with outlaws. Get out.'", sheet
    
    if not isinstance(quantity, int) or quantity < 1:
        return False, "Buy how many?", sheet
    if quantity > MAX_PURCHASE_QUANTITY:
        return False, f"{MAX_PURCHASE_QUANTITY} at a time, at most.", sheet

    item = find_item(item_key)
    if not item:
        return False, f"Item `{item_key}` not found.", sheet
    if item.get("deprecated"):
        return False, f"{item['name']} has been retired and can no longer be purchased.", sheet

    # Only what this merchant actually sells. find_item searches every
    # registry, so without this any item — drop-only endgame gear included —
    # could be bought by name from Hemlock.
    real_key = item["key"]
    if not _in_stock(loc, real_key):
        who = "The merchant" if loc == "caravan" else "Hemlock"
        return False, f"{who} doesn't sell {item['name']}.", sheet

    # Caravan specific logic: 1 gear item limit
    is_caravan_gear = loc == "caravan" and item["category"] in ("weapon", "armor", "head", "boots", "accessory")
    if is_caravan_gear and (quantity != 1 or sheet.get("flags", {}).get("caravan_gear_bought")):
        return False, "*The merchant shakes his head.*\n\n\"One piece of gear, friend. I need stock for the next town.\"", sheet

    val = get_buy_price(item, loc, reputation=reputation, cha_mod=cha_mod, quantity=quantity)
    gil = sheet.get("gil", 0)
    
    if gil < val:
        return False, f"Not enough gil. {quantity}x {item['name']} costs {val}g. You have {gil}g.", sheet
        
    from utils.ttrpg.inventory_capacity import grant_items, unique_item_type_count
    if not grant_items(sheet, [real_key] * quantity):
        from utils.ttrpg.character_manager import INVENTORY_LIMIT
        current_unique = unique_item_type_count(sheet.get("inventory", []))
        return False, (
            f"Your inventory has too many unique item types. Cannot purchase "
            f"{quantity}x {item['name']}. Cap: {INVENTORY_LIMIT} unique types "
            f"(currently holding {current_unique})."
        ), sheet

    sheet["gil"] -= val
    # Spent only by a purchase that happened: set before the gil and
    # inventory checks, a refused sale used up the caravan's one gear buy.
    if is_caravan_gear:
        sheet.setdefault("flags", {})["caravan_gear_bought"] = True


    if quantity == 1:
        msg = f"Purchased **{item['name']}** for {val}g. Remaining gil: {sheet['gil']}g."
    else:
        msg = f"Purchased **{quantity}x {item['name']}** for {val}g. Remaining gil: {sheet['gil']}g."
        
    return True, msg, sheet

def get_sell_price(item_value: int, reputation: int = 0, cha_mod: int = 0, *,
                   key: str = "", market=None) -> int:
    """What a merchant pays for an item, by reputation and CHA. With its `key`,
    never more than it can be bought for today."""
    # A fifth of value. Selling drops was three quarters of all income (see
    # loot_tables.KILL_GEAR_CHANCE); reputation adds a little, never doubles it.
    percent = 20
    if reputation >= 100: percent = 30
    elif reputation >= 50:  percent = 25
    elif reputation < -20:  percent = 12
    percent += min(10, max(0, cha_mod * 2))

    wstate, special = market if market is not None else _market()
    price = _whole_gil(item_value, percent, wstate)
    if key and _offer(key, wstate, special) is not None:
        price = min(price, get_buy_price({"key": key, "value": item_value}, reputation=reputation,
                                         cha_mod=cha_mod, market=(wstate, special)))
    return max(1, price)


def sale_refusal(location: str, reputation: int) -> str:
    if reputation >= -50:
        return ""
    if location == "caravan":
        return "The merchant shakes his head. 'I don't deal with your kind.'"
    return "Hemlock spits on the floor. 'I'm not buying your stolen goods.'"


def process_sell(sheet: dict, item_key: str, reputation: int = 0, cha_mod: int = 0) -> tuple[bool, str, dict]:
    """Processes a sale. Priced by `get_sell_price`: 20% of value plus reputation and CHA."""
    refusal = sale_refusal(sheet.get("location", "hemlocks_store"), reputation)
    if refusal:
        return False, refusal, sheet
    
    item = find_item(item_key)
    if not item:
        return False, f"Unknown item `{item_key}`.", sheet
    
    # Resolve aliases to their canonical key before applying sale policy.
    real_key = item["key"]
    if real_key in PROTECTED_SELL_KEYS:
        return False, f"**{item['name']}** is a protected progression item and cannot be sold.", sheet

    found_key = None
    inventory = sheet.get("inventory", [])
    
    if real_key in inventory:
        found_key = real_key
    else:
        # Check if an older key (alias) is in the inventory instead
        # e.g. user has "spear" in inventory, but find_item resolved to "iron_spear"
        from utils.ttrpg.equipment_registry import ALIASES
        for alias, target in ALIASES.items():
            if target == real_key and alias in inventory:
                found_key = alias
                break
                
    if not found_key:
        return False, f"You don't have `{item_key}` in your inventory.", sheet
        
    # Reputation modifier
    val = get_sell_price(item["value"], reputation, cha_mod, key=real_key)
    sheet["inventory"].remove(found_key)
    sheet["gil"] = sheet.get("gil", 0) + val
    
    return True, f"Sold **{item['name']}** for {val}g. Total gil: {sheet['gil']}g.", sheet
