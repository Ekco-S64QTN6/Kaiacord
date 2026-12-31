"""Which monsters count as undead for smites and procs, and who waits in a dungeon."""

def test_a_nickname_does_not_make_a_man_undead():
    from utils.ttrpg.class_advancement import is_undead
    assert not is_undead({"name": 'Felix "Ghost-Hand" Pryce'})
    assert is_undead({"name": "Cairn Wight"}) and is_undead({"name": "The Dracolich"})


def test_no_theme_and_no_difficulty_falls_back_to_a_goblin():
    from utils.ttrpg import dungeon
    for name, theme in dungeon.DUNGEON_THEMES.items():
        for kind in (dungeon.R_BOSS, dungeon.R_GUARD, dungeon.R_MONSTER):
            pools = theme["boss_pools"] if kind == dungeon.R_BOSS else theme["pools"]
            for difficulty in range(1, 6):
                offered = {m for p in pools.values() for m in p}
                for _ in range(12):
                    assert dungeon._pick_monster(kind, difficulty, theme) in offered, (name, kind, difficulty)


def test_the_undead_dungeon_is_full_of_the_undead():
    from utils.ttrpg import dungeon
    from utils.ttrpg.class_advancement import is_undead
    from utils.ttrpg.monster_registry import MONSTERS, get
    theme = dungeon.DUNGEON_THEMES["undead"]
    living = {m for p in (*theme["pools"].values(), *theme["boss_pools"].values()) for m in p
              if not is_undead(MONSTERS[m])}
    # A slime, a fiend, a rider nobody has unhorsed and the shadow of a dragon.
    assert living == {"blood_slime", "bone_devil", "dark_rider", "nicol_bolas_echo"}
    assert all(is_undead(m) for k, m in MONSTERS.items() if "wraith" in k)
    assert is_undead(get("vampire_lord")) and not is_undead(get("vampire_nighthawk"))
