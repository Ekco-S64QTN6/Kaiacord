"""
encounter_tables.py — Uses the full monster_registry bestiary.
Replaces the deprecated stub tables with proper registry import.
"""
import secrets
from utils.ttrpg.calendar import get_seasonal_encounter_table, get_special_day
from utils.ttrpg.monster_registry import ENCOUNTER_TABLES, MONSTERS

# Base probabilities published in docs/ttrpg/aethelgard_system.md.
# Temporary world-state and weather bonuses are added by roll_for_event().
EVENT_CHANCE = {
    "whisperwood_edge": 20,
    "trade_road":       18,
    "whisperwood_deep": 15,
    "aeridor_ruins":    10,
}

# Quest-boosted encounter tables — keyed by synthetic location strings
QUEST_ENCOUNTER_OVERRIDES = {
    "trade_road_maren": [
        ("bandit",       55),   # heavily boosted for Sister Maren's quest
        ("goblin",       15),
        ("goblin_guard", 10),
        ("wolf",          8),
        ("snow_bandit",   7),
        ("kobold",        5),
    ],
    "whisperwood_deep_hunt": [
        ("owlbear",      35),   # heavily boosted for deep hunt
        ("frost_wolf",   35),   # heavily boosted for deep hunt
        ("dire_wolf",    15),
        ("troll",        10),
        ("ghost",         5),
    ],
    "aeridor_ruins_remnant": [
        ("iron_golem",      60),   # heavily boosted for remnant quest
        ("stone_golem",     20),
        ("clockwork_guard", 15),
        ("basilisk",         5),
    ],
    "aeridor_ruins_tithe": [
        ("tithe_collector", 70),   # heavily boosted for tithe collector quest
        ("tunnel_crawler",  10),
        ("cave_troll",      10),
        ("stone_construct", 10),
    ],
    "whisperwood_deep_shadow": [
        ("shadow_lich",  50),   # heavily boosted for shadow incursion
        ("lich",         25),
        ("wraith",       15),
        ("ghost",        10),
    ],
}

#: The tiers a hunt can meet from each level, (lowest, highest). One bound
#: moves at a time, and never on a level where a zone opens (the deep woods
#: at 4, the ruins at 7): before, both bounds jumped at 4 and at 7 together
#: with the new zone, and both levels were walls.
TIER_WINDOWS = (
    (1,  ("trivial", "easy")),
    (5,  ("trivial", "medium")),
    (6,  ("easy",    "medium")),
    (8,  ("easy",    "hard")),
    (10, ("medium",  "hard")),
    (11, ("medium",  "deadly")),
    (13, ("hard",    "deadly")),
    (14, ("hard",    "boss")),
)


#: Who walks on an undead day (a Hollow Sun, a Ghost Caravan, the calendar's
#: undead days), one at each tier from easy to hard so every level meets some.
UNDEAD_BONUS = [("skeleton", 15), ("ghost", 15), ("spectre", 10), ("wight", 10)]

#: The fewest different monsters a hunt's window may hold (random_encounter).
MIN_KINDS = 4


def tier_window(player_level: int) -> tuple[str, str]:
    window = TIER_WINDOWS[0][1]
    for from_level, tiers in TIER_WINDOWS:
        if player_level >= from_level:
            window = tiers
    return window


def overworld_hp_cap(player_level: int) -> int:
    """The most HP an overworld monster has against a player of this level.

    Tiers above easy share one HP range (75-100 base), so without a cap a
    level-4 player met 92-HP mediums: ten rounds at their damage. The cap
    keeps a fight to four to six rounds of an at-level player's damage, the
    same idea as the dungeon's per-difficulty caps."""
    return 14 + 7 * max(1, int(player_level))


def scale_overworld_monster(monster: dict, player_level: int, dist_mult: float = 1.0) -> dict:
    """An overworld instance of `monster`: zone distance on HP, ATK and DEF,
    then the level caps. Returns a copy with `hp` as {current, max}."""
    import math
    m = dict(monster)
    hp = int(m["hp"] * dist_mult)
    hp = max(1, min(hp, overworld_hp_cap(player_level)))
    m["hp"] = {"current": hp, "max": hp}
    # ATK and DEF scale with diminishing returns so a far zone cannot make a
    # monster impossible to dodge; HP stays linear up to its cap.
    atk_mult = min(1.35, 1.0 + math.log(dist_mult) / math.log(2)) if dist_mult > 1.0 else dist_mult
    m["attack"] = int(m.get("attack", 0) * atk_mult)
    m["defense"] = max(1, int(m.get("defense", 0) * atk_mult))
    # Overworld ATK stays under the player's DEF cap (level*1.5+12) less ten,
    # about a 50-55% hit rate at the cap; boss-tier entries in the tables
    # would otherwise hit on nearly every roll.
    m["attack"] = min(m["attack"], int(player_level * 1.5 + 2))
    return m


def random_encounter(location: str, player_level: int = 1) -> str:
    # Quest override tables take full precedence
    if location in QUEST_ENCOUNTER_OVERRIDES:
        table = QUEST_ENCOUNTER_OVERRIDES[location]
        total = sum(w for _, w in table)
        r = secrets.randbelow(total)
        cum = 0
        for monster_key, weight in table:
            cum += weight
            if r < cum:
                return monster_key
        return table[-1][0]

    TIER_ORDER = ["trivial", "easy", "medium", "hard", "deadly", "boss"]

    min_tier, max_tier = tier_window(player_level)

    base_table = ENCOUNTER_TABLES.get(location, ENCOUNTER_TABLES["whisperwood_edge"])
    if isinstance(base_table, dict):
        # Flatten dictionary for overworld hunts
        flat_table = []
        for zone_list in base_table.values():
            flat_table.extend(zone_list)
        base_table = flat_table
        
    table = get_seasonal_encounter_table(location, base_table)
    
    special = get_special_day()
    special_mod = special.get("encounter_mod", {}) if special else {}

    # Check for temporary world_state warning flag (e.g. run_night_terror_warning)
    import time
    from utils.ttrpg.world_state import load_world_state
    wstate = load_world_state()
    wstate_mod = wstate.get("encounter_mod", {})
    wstate_expiry = wstate.get("encounter_mod_expiry", 0)
    if wstate_mod and time.time() < wstate_expiry and location in wstate_mod.get("locations", [location]):
        special_mod = {**special_mod, **wstate_mod}

    min_idx = TIER_ORDER.index(min_tier)
    max_idx = TIER_ORDER.index(max_tier)

    tier_shift = special_mod.get("tier_shift", 0)

    # Weather: a storm pushes the Trade Road up a tier; snow brings more of
    # the season's creatures.
    from utils.ttrpg.calendar import SEASONAL_MONSTERS, get_season, weather_mod
    storm = weather_mod("tier_shift")
    if storm and location in storm.get("locations", [location]):
        tier_shift += int(storm.get("value", 0))
    snow = weather_mod("seasonal_weight_pct")
    if snow:
        extra = [(k, max(1, round(w * snow.get("value", 0) / 100)))
                 for k, w in SEASONAL_MONSTERS.get(get_season(), {}).get(location, [])]
        table = list(table) + extra
    
    # Time-of-day encounter modification (night: 18:00 - 06:00)
    from datetime import datetime
    current_hour = datetime.now().hour
    is_night = current_hour >= 18 or current_hour < 6
    
    if is_night:
        table = list(table) + [("zombie", 10), ("ghost", 10), ("skeleton", 10)]
        if secrets.randbelow(100) < 25:
            tier_shift += 1

    if tier_shift:
        min_idx = min(len(TIER_ORDER) - 1, max(0, min_idx + tier_shift))
        max_idx = min(len(TIER_ORDER) - 1, max(0, max_idx + tier_shift))

    if special_mod.get("undead_bonus"):
        table = table + UNDEAD_BONUS

    def in_window(lo):
        return [
            (k, w) for k, w in table
            if lo <= TIER_ORDER.index(MONSTERS.get(k, {}).get("tier", "trivial")) <= max_idx
        ]

    filtered = in_window(min_idx)
    # A zone with only one or two monsters at the top of the window would
    # be nothing but those; the window opens downward until there is a mix.
    while filtered and len({k for k, _ in filtered}) < MIN_KINDS and min_idx > 0:
        min_idx -= 1
        filtered = in_window(min_idx)
    if filtered:
        table = filtered

    total = sum(w for _, w in table)
    r = secrets.randbelow(total)
    cum = 0
    for monster_key, weight in table:
        cum += weight
        if r < cum:
            return monster_key
    return table[-1][0]


def roll_for_event(location: str) -> bool:
    chance = EVENT_CHANCE.get(location, 15)
    from utils.ttrpg.world_state import load_world_state
    wstate = load_world_state()
    chance += int(wstate.get("forest_event_bonus", 0.0) * 100)
    from utils.ttrpg.calendar import weather_mod
    rain = weather_mod("forest_event_pct")
    if rain:
        chance += int(rain.get("value", 0))
    return secrets.randbelow(100) < chance


EVENTS = {
    "whisperwood_edge": [
        ("sylvan_sprites",    18), ("moogle_sighting",   10),
        ("injured_silvani",   10), ("old_man_riddle",     8),
        ("chocobo_tracks",     8), ("aeridor_fragment",   6),
        ("gilded_mushroom",    6), ("veiled_elder",       6),
        ("timid_tonberry",     5), ("mognet_delivery",    4),
        ("crystal_resonance",  3), ("whisper_in_bark",    5),
        ("abandoned_camp",     5), ("dream_walker",       4),
        ("twin_wisps",         4), ("lost_merchant",      4),
        ("ancient_coin",       4),
        ("blue_flame_echo",    4), ("strangers_coin",     6),
        ("moved_boundary",     5), ("early_bloom",        6),
        ("sap_slicked_roots",  8),
        ("cartographers_cairn", 3), ("songstone",         2),
        ("wandering_stall",    1), ("seven_crows",        1),
        ("the_other_hemlock",  1), ("fallen_star",        2),
    ],
    "whisperwood_deep": [
        ("injured_silvani",   15), ("old_man_riddle",    10),
        ("veiled_elder",      10), ("aeridor_fragment",  10),
        ("crystal_resonance",  8), ("timid_tonberry",     8),
        ("moogle_sighting",    6), ("chocobo_tracks",     6),
        ("mognet_delivery",    6), ("sylvan_sprites",     4),
        ("whisper_in_bark",    8), ("strange_statue",     5),
        ("echo_of_aeridor",    8), ("dream_walker",       5),
        ("twin_wisps",         5), ("cactuar_sighting",   2),
        ("blue_flame_echo",    4), ("watching_silvani",   5),
        ("early_bloom",        4), ("unclaimed_lantern",  5),
        ("uninvited_guest",    3),
        ("songstone",          4), ("fallen_courier",     3),
        ("lantern_shrine",     3), ("mirror_pool",        2),
        ("fallen_star",        2), ("quiet_hunter",       3),
    ],
    "aeridor_ruins": [
        ("aeridor_fragment",  20), ("crystal_resonance", 18),
        ("veiled_elder",      14), ("old_man_riddle",    12),
        ("timid_tonberry",    10), ("mognet_delivery",    8),
        ("echo_of_aeridor",   10), ("strange_statue",     8),
        ("blue_flame_echo",    6), ("unclaimed_lantern",  5),
        ("silent_chorus",      6), ("uninvited_guest",    4),
        ("fallen_courier",     4), ("lantern_shrine",     3),
        ("fallen_star",        2),
    ],
    "trade_road": [
        ("gilded_mushroom",   16), ("old_man_riddle",    14),
        ("injured_silvani",   14), ("moogle_sighting",   12),
        ("chocobo_tracks",    12), ("mognet_delivery",   10),
        ("lost_merchant",     12), ("abandoned_camp",    10),
        ("strangers_coin",     7), ("wagon_tracks",      6),
        ("sap_slicked_roots",  8),
        ("cartographers_cairn", 5), ("wandering_stall",   2),
        ("seven_crows",        1), ("the_other_hemlock",  1),
        ("fallen_star",        2),
    ],
}


def random_event(location: str) -> str:
    import time
    from utils.ttrpg.world_state import load_world_state
    wstate = load_world_state()
    target_loc = wstate.get("missing_person_loc")
    expiry = wstate.get("missing_person_expiry", 0)
    if target_loc == location and time.time() < expiry:
        if secrets.randbelow(10) < 4:
            return "missing_persons_found"

    from utils.ttrpg import forest_events_rare as rare
    legendary = rare.roll_legendary(location, wstate)
    if legendary:
        return legendary
    # Night-only events, and the noon events that boost the rare ones.
    table = rare.adjust_table(EVENTS.get(location, EVENTS["whisperwood_edge"]), wstate)
    total = sum(w for _, w in table)
    r = secrets.randbelow(total)
    cum = 0
    for event_key, weight in table:
        cum += weight
        if r < cum:
            return event_key
    return table[0][0]
