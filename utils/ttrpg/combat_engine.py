import re
import secrets

from utils.ttrpg.equipment_registry import WEAPONS, ARMOR as ARMOR_DATA, HEADGEAR, BOOTS, ACCESSORIES
from utils.ttrpg.class_advancement import ADVANCED_CLASSES, apply_advanced_class_to_combat, resolve_class_proc
from utils.ttrpg.calendar import get_weather
from utils.ttrpg.rpg_ui import colored_bar

# Blessings that last one fight. Each is read every round and removed when
# the fight ends (the monster falls or the player does), which is what their
# descriptions promise: "until next combat".
ONE_FIGHT_BUFFS = {
    # condition:        (ATK, DMG, DEF)
    "battle_focus":     (1, 0, 0),
    "forest_sight":     (1, 0, 0),
    "shadow_step":      (2, 0, 0),
    "sharp_mind":       (1, 0, 0),
    "veiled_blessing":  (1, 0, 0),
    "veiled_watched":   (1, 0, 0),
    "resonance_link":   (0, 2, 0),
    "divine_clarity":   (0, 2, 0),
    # The Veiled elder's blessings for the advanced classes.
    "holy_aura":        (2, 0, 1),
    "dark_embrace":     (2, 0, 0),   # + lifesteal, below
    "death_sight":      (0, 0, 0),   # +3 DMG against the undead, below
    "arcane_surge":     (0, 3, 0),
    "predator_eye":     (2, 0, 0),   # + crit range, below
    "roots_aura":       (0, 0, 3),
    "void_step":        (3, 0, 0),   # + crit on 17, below
    "golden_tongue":    (0, 0, 0),   # + gil on the kill, paid by the handler
    "divine_word":      (0, 3, 0),   # + 5 HP when the fight ends, below
    "world_speak":      (0, 0, 2),
    # Forest-event blessings.
    "wisp_ward":        (0, 0, 1),
    "tree_memory":      (0, 0, 0),   # -2 damage from natural creatures, below
    "mirror_resolve":   (0, 2, 0),
}
BUFF_LABELS = {
    "battle_focus": "⚔️ Battle Focus", "forest_sight": "🏹 Forest Sight",
    "shadow_step": "🌘 Shadow Step", "sharp_mind": "🧠 Sharp Mind",
    "veiled_blessing": "✨ Veiled Blessing", "veiled_watched": "👁️ The Veiled Gaze",
    "resonance_link": "💎 Resonance Link", "divine_clarity": "🕊️ Divine Clarity",
    "holy_aura": "✨ Holy Aura", "dark_embrace": "🩸 Dark Embrace", "death_sight": "💀 Death Sight",
    "arcane_surge": "🔮 Arcane Surge", "predator_eye": "🎯 Predator's Eye", "roots_aura": "🌳 Roots Aura",
    "void_step": "🌑 Void Step", "golden_tongue": "🪙 Golden Tongue", "divine_word": "📜 Divine Word",
    "world_speak": "🌍 World Speak",
    "wisp_ward": "🕯️ Wisp Ward", "tree_memory": "🌳 Tree Memory", "mirror_resolve": "🪞 Mirror Resolve",
}

# Lasts until the daily reset, not one fight: the Strange Statue's +1 ATK, in the ruins only.
ATTUNEMENT_LOCATIONS = {"aeridor_ruins"}

_CONSTRUCT = re.compile(
    r"\b(golem|construct|clockwork|automat\w*|sentinel|machin\w*|gear|brass|iron\s+\w+|"
    r"crystal\s+guardian|warframe)\b", re.I)


def is_natural(monster: dict) -> bool:
    """A creature of the forest: not undead, not a construct."""
    return bool(monster.get("player")) or (
        not _is_undead(monster) and not _CONSTRUCT.search(str(monster.get("name", ""))))

HEAVY_ARMOR_WORDS = ("mail", "plate", "cuirass")


def is_heavy_armor(key) -> bool:
    return bool(key) and any(w in str(key) for w in HEAVY_ARMOR_WORDS)


TIER_DAMAGE = {
    "trivial": (1, 4),
    "easy":    (1, 6),
    "medium":  (2, 6),
    "hard":    (2, 6),
    "boss":    (3, 6),
    "deadly":  (3, 6),
}


_FIRE_ADJACENT = re.compile(
    r"\b(salamander|fire|flame|ember|magma|cinder|ash|furnace|lava|inferno|pyre|blaze|bomb|scorch|burning|molten|smoulder|smolder|ifrit)",
    re.I)


def _is_undead(monster: dict) -> bool:
    from utils.ttrpg.class_advancement import is_undead
    return is_undead(monster)


def _compute_player_defense(sheet: dict, def_mod_global: int = 0, pet_bonuses: dict = None) -> int:
    """
    Compute a player's effective defense using the full pipeline:
    gear soft-cap, advanced class bonuses, weather, pets, conditions, and global cap.
    Shared between _resolve_combat and duel setup.
    """
    pet_bonuses = pet_bonuses or {}

    def _eq_key(val):
        if not val:
            return None
        return val.get("key") if isinstance(val, dict) else val

    eq = sheet.get("equipment", {})
    armor     = ARMOR_DATA.get(_eq_key(eq.get("armor")))     or None
    head      = HEADGEAR.get(_eq_key(eq.get("head")))        or None
    boots_eq  = BOOTS.get(_eq_key(eq.get("boots")))          or None
    accessory = ACCESSORIES.get(_eq_key(eq.get("accessory"))) or None

    armor_def  = armor["defense_bonus"]     if armor     else 0
    head_def   = head["defense_bonus"]      if head      else 0
    boots_def  = boots_eq["defense_bonus"]  if boots_eq  else 0
    acc_def    = accessory["defense_bonus"] if accessory else 0
    # Hemlock's rework (utils/ttrpg/enhancement.py) adds to the raw gear
    # defence, so the soft-cap and the global cap below still bound it.
    from utils.ttrpg.enhancement import defence_bonus as _enh_def
    if armor:     armor_def += _enh_def(sheet, _eq_key(eq.get("armor")))
    if head:      head_def  += _enh_def(sheet, _eq_key(eq.get("head")))
    if boots_eq:  boots_def += _enh_def(sheet, _eq_key(eq.get("boots")))
    if accessory: acc_def   += _enh_def(sheet, _eq_key(eq.get("accessory")))

    dex_val = sheet.get("stats", {}).get("dex", 10)
    if armor:
        dex_val += armor.get("stat_bonus", {}).get("dex", 0)
    dex_mod = (dex_val - 10) // 2

    # Advanced class flat DEF bonus
    adv_flat_def = 0
    adv_class = sheet.get("advanced_class", "")
    if adv_class:
        for base_opts in ADVANCED_CLASSES.values():
            if adv_class in base_opts:
                b = base_opts[adv_class].get("bonuses", {})
                adv_flat_def = b.get("def_bonus", 0)
                break

    # Gear soft-cap
    raw_gear_def = armor_def + head_def + boots_def + acc_def
    effective_gear_def = min(10, raw_gear_def) + max(0, raw_gear_def - 10) // 2

    pet_def_bonus = pet_bonuses.get("def_bonus", 0)

    # Weather modifier
    weather = get_weather()
    weather_effect = weather.get("effect") if weather else None
    # Heat weighs on mail and plate only.
    weather_def_mod = 0
    if (weather_effect and weather_effect.get("type") == "armor_penalty"
            and is_heavy_armor(_eq_key(eq.get("armor")))):
        weather_def_mod = weather_effect.get("value", 0)

    raw_total_def = 10 + dex_mod + effective_gear_def + adv_flat_def + def_mod_global + pet_def_bonus + weather_def_mod

    # Conditions
    conditions = set(sheet.get("conditions", []))
    if "fortified" in conditions:
        raw_total_def += 2
    raw_total_def += sum(ONE_FIGHT_BUFFS[c][2] for c in conditions if c in ONE_FIGHT_BUFFS)

    # Global DEF cap
    player_level = sheet.get("level", 1)
    global_def_cap = int(player_level * 1.5) + 12

    return min(raw_total_def, global_def_cap)


def _resolve_combat(sheet: dict, monster: dict, atk_mod_global: int = 0, def_mod_global: int = 0, is_duel: bool = False, pet_bonuses: dict = None) -> dict:
    """
    Resolve one round of combat between a player and a monster (or another player).
    Returns a dict with the results.
    """
    pet_bonuses = pet_bonuses or {}
    class_name = sheet.get("class", "Warrior")
    CLASS_ATTACK_STAT = {
        "Warrior": "str",
        "Ranger":  "dex",
        "Mage":    "int",
        "Rogue":   "dex",
        "Cleric":  "wis",
    }
    adv_class = sheet.get("advanced_class", "")
    if adv_class == "Wizard":
        atk_stat = "int"
    elif adv_class == "High Priest":
        atk_stat = "wis"
    else:
        atk_stat = CLASS_ATTACK_STAT.get(class_name, "str")
    atk_val = sheet.get("stats", {}).get(atk_stat, 10)
    atk_mod = (atk_val - 10) // 2

    def _eq_key(val):
        """Extract the item key whether the slot stores a string or a dict."""
        if not val:
            return None
        return val.get("key") if isinstance(val, dict) else val

    eq = sheet.get("equipment", {})
    weapon    = WEAPONS.get(_eq_key(eq.get("weapon")))       or None
    armor     = ARMOR_DATA.get(_eq_key(eq.get("armor")))     or None

    weapon_atk     = weapon["attack_bonus"]    if weapon    else 0
    weapon_dmg_die = weapon["damage_die"]      if weapon    else 4
    weapon_dmg_bonus = weapon.get("damage_bonus", 0) if weapon else 0
    if weapon:
        from utils.ttrpg.enhancement import weapon_bonus as _enh_wpn
        _e_atk, _e_dmg = _enh_wpn(sheet, _eq_key(eq.get("weapon")))
        weapon_atk += _e_atk
        weapon_dmg_bonus += _e_dmg
    accessory = ACCESSORIES.get(_eq_key(eq.get("accessory"))) or None
    acc_atk        = accessory.get("attack_bonus", 0) if accessory else 0

    # Apply armor stat bonuses to combat stats
    if armor:
        armor_stats = armor.get("stat_bonus", {})
        # INT/WIS/STR bonus to effective atk_val if relevant stat
        if atk_stat in armor_stats:
            atk_val += armor_stats[atk_stat]
            atk_mod = (atk_val - 10) // 2
    else:
        pass

    # --- Advanced Class Flat Bonuses ---
    adv_flat_atk = 0
    adv_class = sheet.get("advanced_class", "")
    if adv_class:
        for base_opts in ADVANCED_CLASSES.values():
            if adv_class in base_opts:
                b = base_opts[adv_class].get("bonuses", {})
                adv_flat_atk = b.get("atk_bonus", 0) + b.get("spell_atk_bonus", 0)
                break
    
    # --- Status Effects ---
    conditions = set(sheet.get("conditions", []))
    status_logs = []
    
    if "poisoned" in conditions:
        poison_dmg = 2
        # Nobody dies in a duel, of poison either: it ends at 1 HP.
        sheet["hp"]["current"] = max(1 if is_duel else 0, sheet["hp"]["current"] - poison_dmg)
        status_logs.append(f"🟢 *Poison saps {poison_dmg} HP.*")
        
    if sheet["hp"]["current"] <= (1 if is_duel else 0):
        sheet["conditions"] = [c for c in sheet.get("conditions", []) if c not in ONE_FIGHT_BUFFS]
        return {
            "sheet": sheet,
            "monster": monster,
            "player_hit": False, "player_crit": False, "player_fumble": False, "player_damage": 0,
            "monster_alive": True, "monster_hit": False, "monster_damage": 0,
            "player_alive": is_duel,
            "exchanges": status_logs,
            "monster_defeated": False,
        }
        
    if "weakened" in conditions:
        atk_mod = atk_mod // 2
        status_logs.append(f"🦴 *Weakened state halves attack modifier.*")
        
    bless_bonus = 2 if "blessed" in conditions else 0
    if bless_bonus:
        status_logs.append(f"✨ *Blessed guides your aim (+2).*")

    # Streak bonus (+1 to hit if streak > 1)
    streak = sheet.get("hunt_streak", 0)
    streak_bonus = 1 if streak > 1 else 0
    if streak_bonus:
        status_logs.append(f"🔥 *Combat streak adds +{streak_bonus} to hit.*")

    luck_bonus = 1 if "lucky" in conditions else 0
    if luck_bonus:
        status_logs.append(f"🍀 *Luck guides your strike (+1).*")
        if "lucky" in sheet.get("conditions", []):
            sheet["conditions"].remove("lucky")

    # Pet bonus calculation
    pet_combat_bonus = pet_bonuses.get("combat_bonus", 0)

    # Potion buff: Firebrew (+2 ATK until next combat)
    embered_bonus = 2 if "embered" in conditions else 0
    if embered_bonus:
        status_logs.append(f"🔥 *Firebrew burns through your veins (+2 ATK).*")

    # One-fight blessings: read every round, removed when the fight ends.
    active_buffs = [c for c in sheet.get("conditions", []) if c in ONE_FIGHT_BUFFS]
    oracle_atk_bonus = sum(ONE_FIGHT_BUFFS[c][0] for c in active_buffs)
    oracle_dmg_bonus = sum(ONE_FIGHT_BUFFS[c][1] for c in active_buffs)
    if "death_sight" in active_buffs and _is_undead(monster):
        oracle_dmg_bonus += 3
    if active_buffs:
        status_logs.append("*" + ", ".join(BUFF_LABELS.get(c, c) for c in active_buffs) + " — still with you.*")
    if "aeridorian_attunement" in conditions and sheet.get("location") in ATTUNEMENT_LOCATIONS:
        oracle_atk_bonus += 1
        status_logs.append("💠 *Aeridorian Attunement: the ruins answer your strikes (+1 ATK).*")

    attack_mod = (
        atk_mod + weapon_atk + acc_atk + adv_flat_atk + bless_bonus + streak_bonus +
        luck_bonus + atk_mod_global + pet_combat_bonus + embered_bonus + oracle_atk_bonus
    )
    
    # Cap player attack modifier relative to level to prevent near-guaranteed hits at high tiers
    global_atk_cap = int(sheet.get("level", 1) * 1.15) + 4
    attack_mod = min(attack_mod, global_atk_cap)
    
    # --- Initialize Result Variables ---
    player_hit = False
    player_crit = False
    player_fumble = False
    player_damage = 0
    hit_breakdown = "—"
    player_dmg_breakdown = "—"
    is_stunned = False

    # Stun check
    if "stunned" in conditions:
        if secrets.randbelow(2) == 0:
            is_stunned = True
            status_logs.append(f"⚡ *Stunned! You lose your attack this round.*")
    
    if not is_stunned:
        raw_hit = secrets.randbelow(20) + 1
        total_hit = raw_hit + attack_mod
        mod_str = f"{'+' if attack_mod >= 0 else ''}{attack_mod}"
        hit_breakdown = f"d20({raw_hit}){mod_str}=**{total_hit}** vs DEF {monster['defense']}"
    
        crit_threshold = 20
        if class_name == "Rogue": crit_threshold = 19
        adv = sheet.get("advanced_class", "")
        if adv:
            for base_opts in ADVANCED_CLASSES.values():
                if adv in base_opts:
                    stored = base_opts[adv].get("bonuses", {}).get("crit_threshold")
                    if stored:
                        crit_threshold = stored
                    break
        if "predator_eye" in active_buffs:
            crit_threshold -= 1
        if "void_step" in active_buffs:
            crit_threshold = min(crit_threshold, 17)
        player_crit = raw_hit >= crit_threshold
        player_hit = total_hit >= monster["defense"] or player_crit
        player_fumble = raw_hit == 1
    
        if player_hit and not player_fumble:
            dice_count = 2 if player_crit else 1
            dmg_rolls = [secrets.randbelow(weapon_dmg_die) + 1 for _ in range(dice_count)]

            # Warrior mastery: +1 damage per 3 levels (Lv.1-3: 0, Lv.4-6: +1, Lv.7-9: +2, Lv.10: +3)
            warrior_dmg_bonus = (sheet.get("level", 1) - 1) // 3 if class_name == "Warrior" else 0
            adv_bonus_flat = 0
            if adv_class == "Wizard": adv_bonus_flat = 3
            if adv_class == "Shadowblade" and player_crit: adv_bonus_flat = 4

            total_dmg_bonus = atk_mod + warrior_dmg_bonus + adv_bonus_flat + weapon_dmg_bonus + oracle_dmg_bonus
            player_damage = max(1, sum(dmg_rolls) + total_dmg_bonus)

            # Resolve both kinds of on-hit proc before advanced-class passives.
            # Shadowknight lifesteal must see the complete hit, not just the
            # base weapon roll that existed before these bonus damage sources.
            proc_result = resolve_class_proc(sheet, weapon_dmg_die, player_crit, monster)
            proc_damage = int(proc_result.get("proc_damage", 0) or 0)
            if proc_damage:
                player_damage += proc_damage

            weapon_proc_damage = 0
            weapon_proc_heal = 0
            weapon_proc_logs = []
            weapon_proc = weapon.get("proc") if weapon else None
            if weapon_proc:
                wp_chance = 0.50 if player_crit else 0.10
                if secrets.randbelow(100) < int(wp_chance * 100):
                    wp_die = weapon_proc["die"]
                    weapon_proc_damage = secrets.randbelow(wp_die) + 1
                    wp_element = weapon_proc.get("element", "")
                    player_damage += weapon_proc_damage
                    weapon_proc_logs.append(
                        f"{weapon_proc.get('emoji', '⚡')} **{weapon_proc['name']}!** "
                        f"+{weapon_proc_damage} {wp_element} damage (1d{wp_die})"
                    )
                    if wp_element == "drain":
                        weapon_proc_heal = weapon_proc_damage
                        weapon_proc_logs.append(
                            f"🩸 *Life drained: +{weapon_proc_heal} HP*"
                        )

            # Advanced damage bonuses are applied once to the accumulated hit.
            # For Shadowknight, that same value drives lifesteal.
            adv_mods = apply_advanced_class_to_combat(
                sheet, player_damage, True, player_crit, 0, monster, False
            )
            pd_bonus = adv_mods["player_damage_bonus"]
            if pd_bonus:
                player_damage += pd_bonus

            # Stair guardians gain a floor-band Resonance Ward. It is carried
            # on the encounter instance (never the shared monster registry),
            # so ordinary monsters and other uses of the bestiary are unchanged.
            guardian_ward_pct = max(
                0, min(25, int(monster.get("guardian_ward_pct", 0) or 0))
            )
            if guardian_ward_pct:
                damage_before_ward = player_damage
                player_damage = max(
                    1, (player_damage * (100 - guardian_ward_pct)) // 100
                )
                ward_absorbed = damage_before_ward - player_damage
                if ward_absorbed > 0:
                    status_logs.append(
                        f"💎 *{monster.get('name', 'The guardian')}'s Resonance Ward "
                        f"absorbs {ward_absorbed} damage ({guardian_ward_pct}% ward).*"
                    )

            die_str = f"{'2' if player_crit else '1'}d{weapon_dmg_die}"
            bonus_str = f"{'+' if total_dmg_bonus >= 0 else ''}{total_dmg_bonus}" if total_dmg_bonus != 0 else ""
            if pd_bonus:
                bonus_str += f"+{pd_bonus}(Class)"
            if proc_damage:
                bonus_str += f"+{proc_damage}(Proc)"
            if weapon_proc_damage:
                bonus_str += f"+{weapon_proc_damage}(Weapon proc)"
            player_dmg_breakdown = (
                f"{die_str}[{','.join(str(r) for r in dmg_rolls)}]"
                f"{bonus_str}=**{player_damage}**"
            )
            monster["hp"]["current"] = max(0, monster["hp"]["current"] - player_damage)

            if "dark_embrace" in active_buffs:
                drained = max(1, player_damage // 4)
                sheet["hp"]["current"] = min(sheet["hp"]["max"], sheet["hp"]["current"] + drained)
                status_logs.append(f"🩸 *Dark Embrace drinks deep: +{drained} HP*")

            # All healing now follows the full damage calculation.
            if proc_result.get("proc_heal", 0) > 0:
                sheet["hp"]["current"] = min(
                    sheet["hp"]["max"], sheet["hp"]["current"] + proc_result["proc_heal"]
                )
            heal = adv_mods["heal_amount"]
            if heal:
                sheet["hp"]["current"] = min(sheet["hp"]["max"], sheet["hp"]["current"] + heal)
            if weapon_proc_heal:
                sheet["hp"]["current"] = min(
                    sheet["hp"]["max"], sheet["hp"]["current"] + weapon_proc_heal
                )
            if adv_mods["extra_log"]:
                status_logs.extend(adv_mods["extra_log"])
            if proc_result.get("proc_triggered") and proc_result.get("proc_log"):
                status_logs.extend(proc_result["proc_log"])
            status_logs.extend(weapon_proc_logs)

            # Non-lethal duel check applied after all procs
            if is_duel and monster["hp"]["current"] == 0:
                monster["hp"]["current"] = 1
                status_logs.append(f"⚔️ **{sheet['character_name']}** pulls back the final blow, sparing their opponent.")


    # Kill-only advanced-class effects are evaluated after all on-hit and
    # weapon procs, and only after the duel non-lethal guard has had its say.
    # Passing zero damage / no hit prevents re-applying per-hit smite or
    # lifesteal effects that were already resolved above.
    if player_damage > 0 and monster["hp"]["current"] <= 0:
        kill_mods = apply_advanced_class_to_combat(
            sheet, 0, False, False, 0, monster, True,
            location=sheet.get("location", ""),
        )
        kill_heal = kill_mods["heal_amount"]
        if kill_heal:
            sheet["hp"]["current"] = min(
                sheet["hp"]["max"], sheet["hp"]["current"] + kill_heal
            )
        if kill_mods["extra_log"]:
            status_logs.extend(kill_mods["extra_log"])

    monster_alive = monster["hp"]["current"] > 0

    monster_hit = False
    monster_damage = 0
    monster_dmg_breakdown = "—"
    monster_raw_hit = 0
    monster_total_hit = 0

    if monster_alive:
        player_defense = _compute_player_defense(sheet, def_mod_global, pet_bonuses)
        
        # Potion buff: Ironbark Tonic (+2 DEF until next combat)
        fortified_bonus = 2 if "fortified" in conditions else 0
        if fortified_bonus:
            status_logs.append(f"🛡️ *Ironbark hardens your skin (+2 DEF).*")

        # Monster to-hit uses the monster's own ATK stat directly.
        # This value is already scaled for dungeons (difficulty * 0.15) and
        # overworld distance (dist_mult) before entering combat resolution.
        _tier = monster.get("tier", "medium")
        monster_attack_mod = monster.get("attack", 0)
        # A dry wind makes fire-adjacent monsters more aggressive (+ATK).
        from utils.ttrpg.calendar import weather_mod
        _wind = weather_mod("fire_atk")
        if _wind and not monster.get("player") and _FIRE_ADJACENT.search(str(monster.get("name", ""))):
            monster_attack_mod += int(_wind.get("value", 0))

        monster_raw_hit = secrets.randbelow(20) + 1
        monster_total_hit = monster_raw_hit + monster_attack_mod
        monster_hit = monster_total_hit >= player_defense or monster_raw_hit == 20
        
        # In duels, if the opponent was brought to 1 HP this round, they shouldn't counter-attack immediately.
        if is_duel and monster["hp"]["current"] <= 1:
            monster_hit = False
            status_logs.append(f"⚔️ **{monster['name']}** is winded and cannot counter.")

        if monster_hit:
            num_dice, die_size = TIER_DAMAGE.get(_tier, (1, 6))
            monster_crit = (monster_raw_hit == 20)
            if monster_crit:
                # Crit: max possible damage on all dice
                dmg_rolls = [die_size] * num_dice
            else:
                dmg_rolls = [secrets.randbelow(die_size) + 1 for _ in range(num_dice)]
            monster_damage = max(1, sum(dmg_rolls) + (monster_attack_mod // 2))
            

            adv_mods = apply_advanced_class_to_combat(
                sheet, 0, False, False, monster_damage, monster, False
            )
            md_reduction = adv_mods["monster_damage_reduction"]
            if "tree_memory" in active_buffs and is_natural(monster):
                md_reduction += 2
            if md_reduction:
                monster_damage = max(0, monster_damage - md_reduction)
            if adv_mods["extra_log"]:
                status_logs.extend(adv_mods["extra_log"])
                
            # Non-lethal duel check
            if is_duel:
                if sheet["hp"]["current"] - monster_damage < 1:
                    monster_damage = max(0, sheet["hp"]["current"] - 1)
            
            crit_tag = " 💥CRIT" if monster_crit else ""
            monster_dmg_breakdown = f"{num_dice}d{die_size}({sum(dmg_rolls)})+{monster_attack_mod // 2}=**{monster_damage}**{crit_tag}"
            sheet["hp"]["current"] = max(0, sheet["hp"]["current"] - monster_damage)

    player_alive = sheet["hp"]["current"] > 0
    
    # Pet post-combat heal (Sylvan Sprite)
    pet_heal = pet_bonuses.get("combat_heal", 0)
    if pet_heal > 0 and sheet["hp"]["current"] > 0 and monster["hp"]["current"] <= 0:
        hp_before = sheet["hp"]["current"]
        sheet["hp"]["current"] = min(sheet["hp"]["max"], sheet["hp"]["current"] + pet_heal)
        if sheet["hp"]["current"] > hp_before:
            status_logs.append(f"✨ **Pet Bonus:** Your sprite mends your wounds (+{pet_heal} HP).")

    # The fight is over for this monster: spend the one-fight blessings.
    spent_buffs = []
    over = 1 if is_duel else 0              # a duel ends at 1 HP
    if active_buffs and (monster["hp"]["current"] <= over or sheet["hp"]["current"] <= over):
        spent_buffs = active_buffs
        sheet["conditions"] = [c for c in sheet.get("conditions", []) if c not in ONE_FIGHT_BUFFS]
        if "divine_word" in spent_buffs and sheet["hp"]["current"] > over:
            sheet["hp"]["current"] = min(sheet["hp"]["max"], sheet["hp"]["current"] + 5)
            status_logs.append("📜 *Divine Word mends you: +5 HP*")

    # formatting exchanges
    exchanges = list(status_logs)
    
    if not is_stunned:
        player_attack_result = (
            "CRITICAL HIT" if player_crit else
            "FUMBLE" if player_fumble else
            "HIT" if player_hit else
            "MISS"
        )
        exchanges.extend([
            f"🗡️ Your attack: {hit_breakdown}",
            f"   → **{player_attack_result}**" + (f" — {player_dmg_breakdown}" if player_hit and not player_fumble else ""),
        ])

    if monster_alive:

        hp = monster["hp"]
        bar = colored_bar(hp["current"], hp["max"], 10)
        exchanges.append(f"   {monster['name']} HP: {hp['current']}/{hp['max']}\n```ansi\n{bar}\n```")
        
        if is_duel and hp["current"] == 1:
            exchanges.append(f"⚔️ **{sheet['character_name']}** stops their blade at **{monster['name']}**'s throat. Yield!")

        monster_crit_hit = (monster_raw_hit == 20)
        counter_result = "CRITICAL HIT" if monster_crit_hit else ("HIT" if monster_hit else "MISS")
        exchanges.append(f"🔴 Counter-attack: d20({monster_raw_hit})+{monster_attack_mod}=**{monster_total_hit}** → **{counter_result}** (your DEF: {player_defense})")
        if monster_hit:
            exchanges.append(f"   → {monster_dmg_breakdown}")
            exchanges.append(f"   Your HP: {sheet['hp']['current'] + monster_damage} → **{sheet['hp']['current']}/{sheet['hp']['max']}**")
        else:
            # "(untouched)" read as "at full health" — it was shown next to
            # 77/141 in a bug report. It only ever meant the counter-attack
            # missed this round.
            exchanges.append(f"   Your HP: **{sheet['hp']['current']}/{sheet['hp']['max']}** (no damage taken)")
    else:
        exchanges.append(f"   {monster['name']} HP: **0** 💀")
        if is_duel:
            exchanges.append(f"⚔️ **{sheet['character_name']}** stops their blade at **{monster['name']}**'s throat. Yield!")

    # ── Consume temporary combat buffs ────────────────────────────────────
    # Potions (embered & fortified) are now meant to last the full combat encounter
    # Therefore, they won't be cleared here during mid-round resolutions.

    return {
        "sheet": sheet,
        "monster": monster,
        "player_hit": player_hit,
        "player_crit": player_crit,
        "player_fumble": player_fumble,
        "player_damage": player_damage,
        "monster_alive": monster_alive,
        "monster_hit": monster_hit,
        "monster_damage": monster_damage,
        "player_alive": player_alive,
        "exchanges": exchanges,
        "monster_defeated": not monster_alive,
        "spent_buffs": spent_buffs,
    }
