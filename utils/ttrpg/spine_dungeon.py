"""
The Ironvein Deep — Static Mega Dungeon beneath the Spine of the World.

Completely separate from the procedural dungeon system in dungeon.py.
77 floors with persistent state and daily monster respawn.
"""
import copy
import json
import os
import asyncio
import datetime
import threading
from typing import Optional

from utils.core.atomic_write import write_atomic
from utils.ttrpg.record_scan import safe_record_id
from utils.core.rag_executor import run_in_default_executor_and_drain as write_through

# One read-modify-write of a player's floors container at a time: two saves
# that each read the container and wrote it back could drop a floor.
_file_lock = threading.Lock()

# Reuse room type constants from dungeon.py
R_START       = "start"
R_EMPTY       = "empty"
R_GUARD       = "guard"
R_MONSTER     = "monster"
R_TREASURE    = "treasure"
R_SHRINE      = "shrine"
R_TRAP        = "trap"
R_BOSS        = "boss"
R_ANTECHAMBER = "antechamber"
R_STAIRS_UP   = "stairs_up"
R_STAIRS_DOWN = "stairs_down"

ROOM_EMOJIS = {
    R_START:       "⬜", R_EMPTY:       "⬜", R_GUARD:       "🟧",
    R_MONSTER:     "🟥", R_TREASURE:    "🟨", R_SHRINE:      "🟪",
    R_TRAP:        "🟫", R_BOSS:        "🟥", R_ANTECHAMBER: "⬜",
    R_STAIRS_UP:   "🟩", R_STAIRS_DOWN: "🟦",
    "player":      "🔴", "unknown":     "🟫",
}

DIRECTIONS   = {"N": (0, -1), "S": (0, 1), "W": (-1, 0), "E": (1, 0)}
DIR_OPPOSITE = {"N": "S", "S": "N", "E": "W", "W": "E"}
SPINE_DIR    = os.path.join("memory", "ttrpg", "dungeons")
GRID_SIZE    = 15

def _key(x, y): return f"{x},{y}"
def _xy(k):     return tuple(int(v) for v in k.split(","))


# ── Floor builder ─────────────────────────────────────────────────────────────



# Load static mega-dungeon layouts
_LAYOUT_FILE = os.path.join(os.path.dirname(__file__), "spine_layouts.json")
with open(_LAYOUT_FILE, "r") as f:
    FLOORS_STR = json.load(f)
    
FLOORS = {int(k): v for k, v in FLOORS_STR.items()}
MAX_FLOOR = 77


def deepest_reached(sheet: dict) -> int:
    """The deepest floor the player has stood on. A floor's stair guardian
    guards the way down, so beating floor N's opens floor N + 1: a player on
    floor 20 has beaten 1–19. The Resonance Lift stops at every fifth floor
    reached; counting guardians alone held each stop back a floor."""
    beaten = sheet.get("spine_defeated_guards") or [0]
    return min(MAX_FLOOR, max(beaten) + 1)

STAIR_GUARDIANS = {
    1: "foreman_kregg",
    2: "cactuar",
    3: "crypt_stalker",
    4: "lich",
    5: "bone_weaver_spider",
    6: "cave_troll",
    7: "necrophobe",
    8: "forge_fire_elemental",
    9: "behemoth",
    10: "vampire_lord",
    11: "shadow_lich",
    12: "azulmagia",
    13: "antlion",
    14: "dark_rider",
    15: "elara_turned",
    16: "ossuary_golem",
    17: "mind_flayer_outcast",
    18: "dragon",
    19: "tonberry_king",
    20: "slag_horror",
    21: "white_dragon",
    22: "atomos",
    23: "frost_dragon",
    24: "black_dragon",
    25: "green_dragon",
    26: "gilgamesh",
    27: "red_dragon",
    28: "void_stalker",
    29: "blue_dragon",
    30: "shadow_dragon",
    31: "hydra",
    32: "storm_dragon",
    33: "crystal_dragon",
    34: "exdeath_tree",
    35: "great_behemoth",
    36: "iron_golem",
    37: "demogorgon_echo",
    38: "orcus_aspect",
    39: "the_hooded_figure",
    40: "the_first_miner",
    41: "iron_sentinel",
    42: "brass_dragon",
    43: "the_unburied",
    44: "copper_dragon",
    45: "void_dragon",
    46: "silver_dragon",
    47: "aeridor_wyrm",
    48: "bronze_dragon",
    49: "apocalypse",
    50: "king_behemoth",
    51: "death_knight_dd",
    52: "beholder_king",
    53: "abyssal_crawler",
    54: "gold_dragon",
    55: "adamantoise",
    56: "shivan_dragon",
    57: "ancient_red_dragon",
    58: "elder_treant",
    59: "chaos_ff1",
    60: "zeromus_ff4",
    61: "kefka_ascended",
    62: "elder_brain",
    63: "resonance_wraith",
    64: "ancient_white_dragon",
    65: "vorath_chain_devil",
    66: "ancient_black_dragon",
    67: "resonance_warden",
    68: "ancient_green_dragon",
    69: "ancient_blue_dragon",
    70: "shinryu",
    71: "nicol_bolas_echo",
    72: "lord_soth",
    73: "exdeath_ff5",
    74: "aeridorian_guardian",
    75: "malachar_the_undying",
    76: "the_unburied_king",
    77: "the_mountain_heart"
}

def scale_stair_guardian(monster: dict, floor_num: int) -> dict:
    """Return a floor-scaled guardian instance without changing the bestiary.

    Spine room mobs use difficulty-5 scaling (1.6x base stats), then the
    documented floor HP/ATK caps. A stair guardian is a progression gate, so
    it sits above that ordinary encounter curve:

    * HP is at least 1.2x the ordinary Spine floor HP cap.
    * ATK is at least two points above the ordinary L15 floor cap and its
      difficulty-scaled base attack.
    * DEF rises from 20 to 29, above ordinary difficulty-scaled room monsters.
    * Every 15-floor milestone adds 5% Resonance Ward, to 25% on floors 75-77.

    The level-15 ATK ceiling mirrors the max-level ordinary Spine cap. The
    registry object is copied because multiple encounters share those records.
    """
    import copy
    from utils.ttrpg.progression import XP_THRESHOLDS

    if not isinstance(monster, dict):
        raise TypeError("stair guardian must be a monster dictionary")
    if isinstance(floor_num, bool):
        raise ValueError("stair guardian floor must be an integer from 1 to 77")
    try:
        floor = int(floor_num)
    except (TypeError, ValueError):
        raise ValueError("stair guardian floor must be an integer from 1 to 77") from None
    if floor < 1 or floor > MAX_FLOOR:
        raise ValueError(f"stair guardian floor must be between 1 and {MAX_FLOOR}")

    scaled = copy.deepcopy(monster)
    raw_hp = scaled.get("hp", 1)
    base_hp = int(raw_hp.get("max", raw_hp.get("current", 1))) if isinstance(raw_hp, dict) else int(raw_hp)
    base_attack = int(scaled.get("attack", 0))
    base_defense = int(scaled.get("defense", 0))

    floor_hp_cap = 80 + floor * 3
    difficulty_hp = min(int(base_hp * 1.6), floor_hp_cap)
    guardian_hp_floor = (floor_hp_cap * 6 + 4) // 5  # ceil(1.2x)
    scaled["hp"] = max(base_hp, difficulty_hp + 1, guardian_hp_floor)

    max_level = max(XP_THRESHOLDS)
    level_attack_cap = int(max_level * 1.5 + 2)
    floor_attack_cap = min(12 + floor // 5, level_attack_cap)
    difficulty_attack = min(int(base_attack * 1.6), floor_attack_cap)
    scaled["attack"] = max(base_attack, difficulty_attack + 2, floor_attack_cap + 2)

    # A floor-only target keeps DEF monotonic even when the bestiary
    # entries have different base values. It starts above the ordinary
    # difficulty-scaled range and reaches 29 on the final stair.
    scaled["defense"] = max(base_defense, 20 + floor // 8)

    band = 1 + sum(floor >= milestone for milestone in (15, 30, 45, 60, 75))
    ward_pct = min(25, (band - 1) * 5)
    scaled["guardian_floor"] = floor
    scaled["guardian_band"] = band
    scaled["guardian_mechanic"] = "resonance_ward" if ward_pct else "none"
    scaled["guardian_ward_pct"] = ward_pct
    return scaled


def stair_guardian(floor: int) -> dict:
    """The playable encounter used by both the stairs and the simulator."""
    from utils.ttrpg.monster_registry import get as get_monster
    key = STAIR_GUARDIANS[floor]
    monster = scale_stair_guardian(get_monster(key), floor)
    monster["key"] = key
    monster["hp"] = {"current": monster["hp"], "max": monster["hp"]}
    return monster


# Loot tier scales with depth
def _loot_tier(floor_num):
    if floor_num <= 25: return 3
    if floor_num <= 50: return 4
    return 5

FLOOR_LOOT_TIER = {f: _loot_tier(f) for f in range(1, MAX_FLOOR + 1)}


# ── State generation ──────────────────────────────────────────────────────────

def generate_spine_floor(floor_num: int, player_level: int) -> dict:
    """Generate a playable dungeon state dict for a specific floor."""
    layout = FLOORS.get(floor_num)
    if not layout:
        return None

    # Deep copy rooms so we don't mutate the template
    import copy
    rooms = copy.deepcopy(layout["rooms"])
    connections = copy.deepcopy(layout["connections"])

    stairs_up = layout["stairs_up_key"]
    sx, sy = _xy(stairs_up)

    return {
        "player_pos":    [sx, sy],
        "connections":   connections,
        "rooms":         rooms,
        "visited":       [stairs_up],
        "grid_size":     layout["grid_size"],
        "stairs_up_key": stairs_up,
        "stairs_down_key": layout.get("stairs_down_key"),
        "active":        True,
        "xp_gained":     0,
        "gil_gained":    0,
        "loot_gained":   [],
        "player_level":  player_level,
        "difficulty":    5,  # Spine is endgame L15 — always max difficulty
        "location":      "aeridor_ruins",
        "theme_key":     "spine_deep",
        "theme_name":    layout["floor_name"],
        "theme_emoji":   "⛏️",
        "theme_flavor":  layout["floor_flavor"],
        "layout_name":   "spine_static",
        "boss_key":      layout["boss_key"],
        "floor_num":     floor_num,
        "is_spine":      True,
        "type":          "spine",
    }


# ── Daily respawn ─────────────────────────────────────────────────────────────

def respawn_monsters(state: dict) -> dict:
    """Reset monster/guard/boss rooms. Treasure/shrine stay cleared."""
    floor_num = state.get("floor_num", 1)
    layout = FLOORS.get(floor_num)
    if not layout:
        return state

    for k, room in state["rooms"].items():
        template = layout["rooms"].get(k)
        if not template:
            continue
        if template["type"] in (R_MONSTER, R_GUARD, R_BOSS):
            room["cleared"] = False
            room["monster_key"] = template.get("monster_key")
            room["boss_name"] = template.get("boss_name")
    # Clear active combat on respawn
    state.pop("active_combat", None)
    state.pop("dungeon_combat_log", None)
    return state


# ── Map renderer ──────────────────────────────────────────────────────────────

def render_spine_map(state: dict) -> str:
    """Render the spine dungeon floor as a viewport-cropped emoji grid.

    Matches the regular dungeon renderer style:
    🔴 = player, type emoji = visited room, ░░ = unvisited, wall = empty space.
    Uses an 11×11 viewport centered on the player.
    """
    size = state["grid_size"]
    visited = set(state["visited"])
    rooms = state["rooms"]
    px, py = state["player_pos"]

    VIEW = 11
    half = VIEW // 2
    vx0 = max(0, min(px - half, size - VIEW))
    vy0 = max(0, min(py - half, size - VIEW))
    vx1 = min(size, vx0 + VIEW)
    vy1 = min(size, vy0 + VIEW)

    lines = []

    for y in range(vy0, vy1):
        row = ""
        for x in range(vx0, vx1):
            k = _key(x, y)
            if [x, y] == state["player_pos"]:
                row += "🔴"
            elif k in visited:
                rt = rooms.get(k, {}).get("type", R_EMPTY)
                row += ROOM_EMOJIS.get(rt, "⬛")
            elif k in rooms:
                row += "🟫"
            else:
                row += "⬛"   # wall
        lines.append(row)

    floor_num = state.get("floor_num", 1)
    lines.insert(0, f"⛏️ **Floor {floor_num}** — {state.get('theme_name', 'The Ironvein Deep')}")

    return "\n".join(lines)


# ── Persistence (separate from procedural dungeons) ───────────────────────────

async def save_spine_dungeon(user_id: str, state: dict):
    state = copy.deepcopy(state)              # on the caller's thread: the state is live

    def _save_unlocked():
        os.makedirs(SPINE_DIR, exist_ok=True)
        path = os.path.join(SPINE_DIR, f"{safe_record_id(user_id)}_spine.json")

        container = {}
        if os.path.exists(path):
            with open(path) as f:
                container = json.load(f)
                
        if "floors" not in container:
            legacy_floor = str(container.get("floor_num", 1))
            container = {"floors": {legacy_floor: container} if container else {}, "current_floor": legacy_floor}
            
        floor_num = str(state["floor_num"])
        # Switching floors is one atomic replacement of the player's file.
        previous = container["floors"].get(str(container.get("current_floor")))
        if previous:
            previous["active"] = False
        container["floors"][floor_num] = state
        
        container["active"] = state.get("active", False)
        container["current_floor"] = state["floor_num"]
        container["last_respawn_date"] = state.get("last_respawn_date", datetime.date.today().isoformat())
        
        write_atomic(path, json.dumps(container, indent=2))

    def _save():
        with _file_lock:
            _save_unlocked()
    await write_through(_save)


async def load_spine_dungeon(user_id: str, target_floor: int = None) -> Optional[dict]:
    def _load_unlocked():
        path = os.path.join(SPINE_DIR, f"{safe_record_id(user_id)}_spine.json")
        if not os.path.exists(path):
            return None
        with open(path) as f:
            container = json.load(f)
            
        if "floors" not in container:
            fnum = str(container.get("floor_num", 1))
            container = {
                "active": container.get("active", False),
                "current_floor": container.get("floor_num", 1),
                "last_respawn_date": container.get("last_respawn_date"),
                "floors": {fnum: container}
            }
            
        today = datetime.date.today().isoformat()
        if container.get("last_respawn_date") != today:
            for fn, floor_state in container["floors"].items():
                container["floors"][fn] = respawn_monsters(floor_state)
            container["last_respawn_date"] = today
            write_atomic(path, json.dumps(container, indent=2))

        if target_floor is not None:
            active_fnum = str(target_floor)
        else:
            if container.get("active"):
                active_fnum = str(container.get("current_floor", 1))
            else:
                return None
                
        state = container["floors"].get(active_fnum)
        
        if not state:
            return None
            
        state["active"] = container["active"] and active_fnum == str(container.get("current_floor", 1))
        state["last_respawn_date"] = container["last_respawn_date"]
        
        layout = FLOORS.get(int(active_fnum))
        if layout:
            if "stairs_up_key" not in state:
                state["stairs_up_key"] = layout.get("stairs_up_key")
            # Early Heart layouts saved the Final Guardpost as an ordinary
            # antechamber. Restore its exit without resetting any visited rooms.
            for field in ("stairs_down_key", "boss_key"):
                key = layout.get(field)
                if not key or state.get(field):
                    continue
                template = layout["rooms"][key]
                rooms = state.get("rooms", {})
                if template.get("room_name") == "Final Guardpost":
                    # Room locations shuffle whenever layouts are regenerated.
                    key = next((k for k, r in rooms.items() if r.get("room_name") == "Final Guardpost"
                                and r.get("type") in ("antechamber", "stairs_down")), None)
                if key in rooms:
                    state[field] = key
                    rooms[key].update(type=template["type"], description=template["description"])
        

        return state

    def _load():
        with _file_lock:
            return _load_unlocked()
    return await asyncio.to_thread(_load)


async def enter_spine_floor(uid: str, floor: int, level: int) -> dict:
    """Enter at the lift without regenerating spent shrines or treasure."""
    state = await load_spine_dungeon(uid, target_floor=floor)
    if not state:
        return generate_spine_floor(floor, level)
    state["active"] = True
    state["player_level"] = level
    if not state.get("active_combat"):
        state["player_pos"] = list(_xy(state["stairs_up_key"]))
    return state

