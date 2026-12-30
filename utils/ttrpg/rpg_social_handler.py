from utils.ttrpg.narration import finish_cleanly
import asyncio
import uuid as _uuid
import discord
from utils.ttrpg import turn_buttons

from utils.commands.stale_view import StaleSafeView
import secrets
from utils.infrastructure.logging.kaia_logger import log_error
from utils.infrastructure.system.yaml_config import config
from utils.ttrpg.character_manager import load, save, load_all
from utils.ttrpg.progression import check_level_up, xp_to_next_level
from utils.ttrpg.class_advancement import (
    apply_advanced_class_to_combat, apply_advanced_class_to_sheet,
    get_advanced_options, get_title, ADVANCED_CLASSES
)
from utils.social.kaia_social_responder import load_persona_async
from utils.ttrpg.world import LOCATION_DATA
import utils.ttrpg.dice_engine as dice_engine
from utils.ttrpg.broadcast import (
    log_world_event as _log_world_event,
    broadcast_world_event as _broadcast_world_event,
    level_up_flavor as _level_up_flavor,
    rare_loot_flavor as _rare_loot_flavor,
    _boss_approach_flavor,
    load_world_events,
)

# One shim for every button path: it carries embeds and views, and
# answers msg.content / msg.mentions for handlers that read them.
from utils.ttrpg.rpg_views import _make_interaction_send, _InteractionMsg, no_character  # noqa: E402


from utils.ttrpg.rpg_views import *
from utils.ttrpg.session_manager import serialize_user_action

MAX_ACTIVE_QUESTS = 3


def _credit_past_guardian(sheet: dict, quest: dict) -> None:
    """One-time stair fights cannot be repeated after accepting a quest."""
    floor = quest.get("guardian_floor")
    if floor and floor in sheet.get("spine_defeated_guards", []):
        from utils.ttrpg.spine_dungeon import STAIR_GUARDIANS
        task = f"kill_{STAIR_GUARDIANS[floor]}"
        progress = sheet.setdefault("quest_progress", {}).setdefault(quest["id"], [])
        if task in quest["tasks"] and task not in progress:
            progress.append(task)


def _accept_quest_on_sheet(sheet: dict, quest: dict) -> tuple[bool, str | None]:
    """Validate and stage a quest acceptance against a freshly loaded sheet."""
    quest_id = quest["id"]
    if quest_id in sheet.get("completed_quests", []):
        return False, f"You have already completed **{quest['name']}**."
    active = sheet.setdefault("active_quests", [])
    if quest_id in active:
        return False, f"Already on quest: **{quest['name']}**."
    required_level = quest.get("requirements", {}).get("level", 1)
    if sheet.get("level", 1) < required_level:
        return False, f"You need to be level {required_level} to accept **{quest['name']}**."
    if len(active) >= MAX_ACTIVE_QUESTS:
        return False, f"You already have {MAX_ACTIVE_QUESTS} active quests. Complete or abandon one first."
    active.append(quest_id)
    _credit_past_guardian(sheet, quest)
    return True, None


async def _accept_quest_for_player(uid: str, quest: dict) -> tuple[bool, str | None]:
    """Reload and serialize acceptance against all other actions for this player."""
    from utils.ttrpg.session_manager import get_action_lock

    async with await get_action_lock(f"user:{uid}"):
        sheet = await load(uid)
        if not sheet:
            return False, "No character found."
        accepted, error = _accept_quest_on_sheet(sheet, quest)
        if accepted:
            await save(sheet)
        return accepted, error


async def _handle_bard_song(ctx, msg, send, rest, uid, uname, is_owner):
    """Request a song from the Bard — generates a ballad about recent Oakhaven events."""
    from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager, gpu_memory_manager, GPUTaskPriority

    sheet = await load(uid)
    if sheet and sheet.get("location") != "stone_hearth":
        return await msg.channel.send(embed=discord.Embed(
            description="The Bard isn't here. Head to the Stone Hearth. (`!rpg go stone_hearth`)",
            color=0xcc4444
        ))

    recent_events = (await load_world_events())[-6:]

    from utils.ttrpg.character_manager import load_all_report
    scan = await load_all_report()
    top_adventurers = sorted(scan.records, key=lambda s: s.get("xp", 0), reverse=True)[:4]
    names = [s.get("character_name", "An adventurer") for s in top_adventurers]
    scan_note = (
        f"Character scan warning: {len(scan.failures)} character record(s) were unreadable; "
        "the notable-adventurer sample may be incomplete. Do not imply this is a complete ranking. "
        if scan.failures else ""
    )

    events_str = "\n".join([f"- {e}" for e in recent_events]) if recent_events else "- A quiet season. The forest waits."
    names_str = ", ".join(names) if names else uname

    persona = await load_persona_async()
    prompt = (
        f"You are Caelindra the Bard performing at the Stone Hearth Inn in Oakhaven.\n"
        f"Recent events:\n{events_str}\n\n"
        f"Notable adventurers: {names_str}\n"
        f"{scan_note}\n"
        f"Write a ballad (4-10 lines) about these deeds. "
        f"Voice: dry, specific, sardonic — like a journalist who found melody. "
        f"It MUST name at least one adventurer. Reference a specific event. "
        f"Output only the ballad, no preamble."
    )

    async with msg.channel.typing():
        song_text = "*The Bard strikes a chord... then shrugs. Nothing comes.*"
        try:
            gpu_manager = OllamaGPUManager(config.chat_model)
            opts = gpu_manager.get_gpu_options(for_chat=True)
            opts["num_predict"] = 180
            opts["temperature"] = 0.95

            resp = await gpu_memory_manager.run_with_gpu_guard(
                model_name=config.chat_model,
                priority=GPUTaskPriority.CHAT,
                coro=lambda: asyncio.wait_for(
                    ctx.ollama_client.chat(
                        model=config.chat_model,
                        messages=[
                            {"role": "system", "content": persona + "\n\n" + prompt},
                            {"role": "user", "content": "Perform the song."}
                        ],
                        options=opts,
                        keep_alive=-1
                    ),
                    timeout=45.0
                ),
                task_id=f"bard_song_{_uuid.uuid4().hex[:8]}"
            )
            raw = finish_cleanly(resp["message"]["content"].strip().replace("```", ""))
            if raw:
                song_text = raw
        except Exception as e:
            log_error(f"[bard song] {e}")

    embed = discord.Embed(
        title="🎵 Caelindra Performs",
        description=f"*{song_text}*",
        color=0x9b59b6
    )
    footer = "The Stone Hearth goes quiet for a moment. Then Mira refills something."
    if scan.failures:
        footer += f" · Incomplete adventurer scan: {len(scan.failures)} unreadable record(s)."
    embed.set_footer(text=footer)
    view = _make_status_view(ctx, msg, uid, uname, is_owner)
    await msg.channel.send(embed=embed, view=view)


async def _handle_talk(ctx, msg, send, rest, uid, uname, is_owner):
    from utils.ttrpg.npc_registry import get_npc, NPCS
    from utils.ttrpg.rpg_prompt_builder import build_npc_prompt
    from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager, gpu_memory_manager, GPUTaskPriority
    
    sheet = await load(uid)
    
    # Format a curated, player-friendly list of known NPC names for display
    display_names = []
    seen_ids = set()
    preferred_keys = ["elara", "hemlock", "mira", "hooded", "guard", "maren", "caelindra", "merchant", "barnaby", "pip", "gregor"]
    for pk in preferred_keys:
        if pk in NPCS:
            npc_id = NPCS[pk].get("id")
            if npc_id not in seen_ids:
                display_names.append(pk)
                if npc_id:
                    seen_ids.add(npc_id)
    for k, v in NPCS.items():
        npc_id = v.get("id")
        if npc_id not in seen_ids:
            display_names.append(k)
            if npc_id:
                seen_ids.add(npc_id)
    known_npcs_str = ", ".join(display_names)
    
    rest_clean = rest.strip()
    # Strip common prepositions to allow "!rpg talk to Mira" or "!rpg talk with Hemlock"
    if rest_clean.lower().startswith("to "):
        rest_clean = rest_clean[3:].strip()
    elif rest_clean.lower().startswith("with "):
        rest_clean = rest_clean[5:].strip()
        
    args = rest_clean.split(maxsplit=1)
    if not args or not args[0]:
        return await msg.channel.send(embed=discord.Embed(description=f"Talk to who? Known NPCs: {known_npcs_str}", color=0x888888))
        
    npc_key = args[0].lower()
    npc = get_npc(npc_key)
    if not npc:
        return await msg.channel.send(embed=discord.Embed(description=f"Nobody by that name. Known NPCs: {known_npcs_str}", color=0xcc4444))
        
    # Resolve aliases to canonical key ID
    npc_key = npc.get("id", npc_key)
        
    loc = sheet.get("location", "oakhaven") if sheet else "oakhaven"
    if npc["location"] != "any" and npc["location"] != loc:
        from utils.ttrpg.world import LOCATION_DATA
        target = LOCATION_DATA.get(npc['location'], {}).get('name', npc['location'])
        return await msg.channel.send(embed=discord.Embed(description=f"**{npc['name']}** isn't here. They're usually at **{target}**.", color=0xcc4444))
        
    player_msg = args[1] if len(args) > 1 else "(Approach silently)"
    
    # Dynamic Context Calculation
    from utils.ttrpg.calendar import get_today_summary
    cal_summary = get_today_summary()
    season = cal_summary["season_name"]
    special_day = cal_summary["special_day"]["name"] if cal_summary["special_day"] else ""
    from datetime import datetime
    time_of_day_hour = datetime.now().hour
    
    if 5 <= time_of_day_hour < 12:
        time_of_day = "morning"
    elif 12 <= time_of_day_hour < 17:
        time_of_day = "afternoon"
    elif 17 <= time_of_day_hour < 21:
        time_of_day = "evening"
    else:
        time_of_day = "night"
        
    blacked_out = False
    if sheet:
        if sheet.get("location") == "shrine" and sheet.get("hp", {}).get("current") == 1:
            blacked_out = True
            
    topic = ""
    if npc_key == "bard" or npc.get("role") == "bard":
        # Build candidates: recent events topic + static topics
        events = await load_world_events()
        if events:
            recent = events[-5:]
            recent_events_topic = "Recent Events: " + " | ".join(recent)
        else:
            recent_events_topic = "The world has been quiet lately."

        candidates = [recent_events_topic]
        if "topics" in npc and npc["topics"]:
            candidates.extend(npc["topics"])

        # Prevent immediate repetition
        last_topic = ""
        if sheet:
            last_topic_dict = sheet.setdefault("npc_last_topic", {})
            last_topic = last_topic_dict.get(npc_key, "")

        filtered = [t for t in candidates if t != last_topic]
        if not filtered:
            filtered = candidates

        topic = secrets.choice(filtered)

        if sheet:
            sheet.setdefault("npc_last_topic", {})[npc_key] = topic
            await save(sheet)
    elif "topics" in npc and npc["topics"]:
        pool = npc["topics"]
        
        # Prevent immediate repetition
        last_topic = ""
        if sheet:
            last_topic_dict = sheet.setdefault("npc_last_topic", {})
            last_topic = last_topic_dict.get(npc_key, "")

        filtered = [t for t in pool if t != last_topic]
        if not filtered:
            filtered = pool

        topic = secrets.choice(filtered)

        if sheet:
            sheet.setdefault("npc_last_topic", {})[npc_key] = topic
            await save(sheet)
        
    # Quest Integration
    from utils.ttrpg.quest_registry import get_npc_quests, get_quest
    available_quests = []
    active_quests_info = []
    quest_progress_msgs = []
    
    if sheet:
        # 1. Available Quests
        all_npc_quests = get_npc_quests(npc_key)
        completed = sheet.get("completed_quests", [])
        active_ids = sheet.get("active_quests", [])
        for q in all_npc_quests:
            if q["id"] not in completed and q["id"] not in active_ids:
                if sheet["level"] >= q["requirements"].get("level", 1):
                    available_quests.append(q)
                    
        # 2. Active Quest Progress & Completion
        for active_id in list(active_ids):
            q = get_quest(active_id)
            if q:
                if q["npc"] == npc_key:
                    active_quests_info.append(q)
                    _credit_past_guardian(sheet, q)
                
                # Update progress if this is a talk task
                task_id = f"talk_{npc_key}"
                prog = sheet.setdefault("quest_progress", {}).setdefault(active_id, [])
                if task_id in q["tasks"]:
                    if task_id not in prog:
                        prog.append(task_id)

                # Check for completion (even if talk task was already done)
                if all(t in prog for t in q["tasks"]):
                    # Settle rewards and all resulting level-ups before the one durable save.
                    from utils.ttrpg.quest_completion import apply_quest_completion
                    settlement = apply_quest_completion(sheet, q)
                    if settlement is None:
                        continue
                    await save(sheet)
                    if not settlement["awarded"]:
                        continue

                    xp_reward = settlement["xp_reward"]
                    gil_reward = settlement["gil_reward"]
                    item_delivery = settlement["item_delivery"]
                    leveled = settlement["leveled"]
                    new_level = settlement["new_level"]
                    from utils.ttrpg.progression import xp_to_next_level
                    xp_next = xp_to_next_level(sheet["level"]) or "MAX"
                    completion_lines = [
                        f"**{q['name']}** — complete.",
                        f"+{xp_reward} XP ({sheet['xp']}/{xp_next})  ·  +{gil_reward} Gil",
                    ]
                    if q["rewards"].get("item"):
                        item_name = q["rewards"]["item"].replace("_", " ").title()
                        if item_delivery == "mailbox":
                            completion_lines.append(
                                f"📬 **{item_name}** was sent to Moogle Mail because your inventory is full."
                            )
                        elif item_delivery == "inventory":
                            completion_lines.append(f"🎁 Received: **{item_name}**")
                    if leveled:
                        completion_lines.append(f"🎉 **Level Up! Now Lv.{new_level}!**")

                    await msg.channel.send(embed=discord.Embed(
                        title="✅ Quest Complete",
                        description="\n".join(completion_lines),
                        color=0x2ecc71
                    ))
                    await _log_world_event(
                        f"✅ **{sheet['character_name']}** completed '**{q['name']}**'."
                    )
                    quest_embed = discord.Embed(
                        title=f"✅ Quest Complete — {q['name']}",
                        description=f"*{sheet['character_name']} closed the book on another chapter.*",
                        color=0x2ecc71
                    )
                    quest_embed.set_footer(text=f"+{xp_reward} XP · +{gil_reward} Gil")
                    await _broadcast_world_event(ctx, quest_embed)
                    if q["npc"] == npc_key:
                        quest_progress_msgs.append(f"'{q['name']}': COMPLETED")
                else:
                    # Not complete, show current progress
                    total = len(q["tasks"])
                    if q["npc"] == npc_key:
                        quest_progress_msgs.append(f"'{q['name']}': {len(prog)}/{total} tasks done: {', '.join(prog)}")
                    await save(sheet)

            
        # Generic turn-in check is covered by the talk task tracking above.
        # If an NPC has a specific inventory turn-in (like Maren), we can add it here.

    cha_mod = (sheet.get("stats", {}).get("cha", 10) - 10) // 2 if sheet else 0
    from utils.ttrpg.furniture import get_home_bonuses
    from utils.ttrpg.housing import load_housing_async
    housing = await load_housing_async(uid)
    bonuses = get_home_bonuses(housing) if housing else {}
    if sheet and sheet.get("location") == "housing_district":
        cha_mod += bonuses.get("home_cha", 0)
        
    talk_xp = bonuses.get("talk_xp", 0)
    if sheet and talk_xp:
        sheet["xp"] = sheet.get("xp", 0) + talk_xp
        check_level_up(sheet)  # enforce L15 XP cap
        await save(sheet)

    context = {
        "season": season,
        "special_day": special_day,
        "time_of_day": time_of_day,
        "blacked_out": blacked_out,
        "topic": topic,
        "available_quests": available_quests,
        "active_quests_info": active_quests_info,
        "quest_progress_msgs": quest_progress_msgs,
        "cha_mod": cha_mod,
    }
    
    prompt = build_npc_prompt(sheet, npc, player_msg, context)
    persona = await load_persona_async()
    messages = [
        {"role": "system", "content": f"{persona}\n\n{prompt}"},
        {"role": "user", "content": f"The player says: {player_msg}"}
    ]
    
    gpu_manager = OllamaGPUManager(config.chat_model)
    opts = gpu_manager.get_gpu_options(for_chat=True)
    opts["num_predict"] = 300
    opts["temperature"] = 0.85
    
    async with msg.channel.typing():
        try:
            resp = await gpu_memory_manager.run_with_gpu_guard(
                model_name=config.chat_model,
                priority=GPUTaskPriority.CHAT,
                coro=lambda: asyncio.wait_for(
                    ctx.ollama_client.chat(model=config.chat_model, messages=messages, options=opts, keep_alive=-1),
                    timeout=45.0
                ),
                task_id=f"rpg_talk_{_uuid.uuid4().hex[:8]}"
            )
            dialogue = finish_cleanly(resp["message"]["content"].strip().replace("```", ""))
            if dialogue: 
                embed = discord.Embed(
                    title=f"🗣️ {npc['name']}",
                    description=f"*{dialogue}*",
                    color=0x4488cc
                )
                view = StaleSafeView(timeout=180)

                # Quest accept buttons
                if available_quests:
                    for i, q in enumerate(available_quests[:2]):
                        btn = discord.ui.Button(
                            label=f"❓ Ask about: {q['name'][:24]}",
                            style=discord.ButtonStyle.primary,
                            row=0
                        )
                        async def _accept(interaction: discord.Interaction, quest=q):
                            if str(interaction.user.id) != uid:
                                await interaction.response.send_message("not yours.", ephemeral=True)
                                return
                            await interaction.response.defer()
                            accepted, error = await _accept_quest_for_player(uid, quest)
                            if not accepted:
                                await interaction.followup.send(embed=discord.Embed(
                                    description=error or "Quest acceptance failed.",
                                    color=0xcc4444), ephemeral=True)
                                return
                            await interaction.followup.send(embed=discord.Embed(
                                title="📜 Quest Accepted",
                                description=f"**{quest['name']}**\n\n*{quest['description']}*\n\n"
                                            f"**Reward:** {quest['rewards'].get('xp',0)} XP · "
                                            f"{quest['rewards'].get('gil',0)} Gil",
                                color=0x2ecc71),
                                view=await turn_buttons.buttons_for(ctx, interaction, uid, uname, is_owner))
                        btn.callback = _accept
                        view.add_item(btn)

                # Active quest turn-in hint
                if any("COMPLETED" in msg for msg in quest_progress_msgs):
                    view.add_item(discord.ui.Button(
                        label="Quest Complete ✓", style=discord.ButtonStyle.success,
                        row=0, disabled=True))

                # Sister Maren's seed shop is now on the location HUD.

                view.add_item(_make_status_btn(ctx, uid, uname, is_owner))

                await msg.channel.send(embed=embed, view=view)
        except Exception as e:
            log_error(f"[rpg talk] {e}")


async def _handle_notices(ctx, msg, send, rest, uid, uname, is_owner):
    events = await load_world_events()
            
    if not events:
        desc = "*The board is currently empty. Oakhaven is quiet.*"
    else:
        desc = "\n".join([f"• {e}" for e in reversed(events)])
        
    embed = discord.Embed(
        title="📝 Oakhaven Notice Board",
        description=desc,
        color=0x8b7355
    )
    view = _make_status_view(ctx, msg, uid, uname, is_owner)
    await msg.channel.send(embed=embed, view=view)


async def _handle_quests(ctx, msg, send, rest, uid, uname, is_owner):
    sheet = await load(uid)
    if not sheet: return await no_character(msg)
    
    active = sheet.get("active_quests", [])
    completed = sheet.get("completed_quests", [])
    
    desc = ""
    if active:
        from utils.ttrpg.quest_registry import get_quest
        for a_id in active:
            q = get_quest(a_id)
            if q:
                prog = sheet.get("quest_progress", {}).get(a_id, [])
                done = len(prog)
                total = len(q["tasks"])
                bar = "█" * done + "░" * (total - done)
                desc += f"📜 **{q['name']}**\n> {q['description']}\n> Progress: `{bar}` {done}/{total} tasks\n\n"
            else:
                desc += f"📜 **{a_id}** (invalid ID)\n\n"
    else:
        desc += "📜 **Active Quests:** None\n\n"
            
    if completed:
        desc += "✅ **Completed Quests:**\n"
        desc += "\n".join([f"• {q_id.replace('_', ' ').title()}" for q_id in completed])
    else:
        desc += "❌ **No completed quests.**"
        
    embed = discord.Embed(
        title=f"Quest Log — {sheet['character_name']}",
        description=desc,
        color=0x4a90e2
    )
    view = StaleSafeView(timeout=120)
    if active:
        # Give a drop-down menu if multiple, or a single button if 1
        if len(active) == 1:
            abandon_btn = discord.ui.Button(label="🗑️ Abandon Quest", style=discord.ButtonStyle.danger, row=0)
            async def _abandon_single(interaction: discord.Interaction):
                if str(interaction.user.id) != uid:
                    await interaction.response.send_message("```\nnot your quest log.\n```", ephemeral=True)
                    return
                await interaction.response.defer()
                fake_msg = _InteractionMsg(interaction)
                send_fn = _make_interaction_send(interaction)
                await turn_buttons.run(_handle_abandon, ctx, fake_msg, send_fn, active[0], uid, uname, is_owner)
            abandon_btn.callback = _abandon_single
            view.add_item(abandon_btn)
        else:
            options = [discord.SelectOption(label=f"Abandon: {get_quest(a)['name'][:25] if get_quest(a) else a}", value=a) for a in active]
            select = discord.ui.Select(placeholder="Select a quest to abandon...", options=options, row=0)
            async def _abandon_select(interaction: discord.Interaction):
                if str(interaction.user.id) != uid:
                    await interaction.response.send_message("not yours.", ephemeral=True)
                    return
                await interaction.response.defer()
                fake_msg = _InteractionMsg(interaction)
                send_fn = _make_interaction_send(interaction)
                await turn_buttons.run(_handle_abandon, ctx, fake_msg, send_fn, select.values[0], uid, uname, is_owner)
            select.callback = _abandon_select
            view.add_item(select)
        
    view.add_item(_make_status_btn(ctx, uid, uname, is_owner, row=1))
    await msg.channel.send(embed=embed, view=view)


@serialize_user_action
async def _handle_abandon(ctx, msg, send, rest, uid, uname, is_owner):
    sheet = await load(uid)
    active = sheet.get("active_quests", []) if sheet else []
    if not sheet or not active:
        return await msg.channel.send(embed=discord.Embed(description="No active quest to abandon.", color=0x888888))
    
    quest_id = rest.strip().lower()
    if not quest_id and len(active) == 1:
        quest_id = active[0]
    elif not quest_id:
        return await msg.channel.send(embed=discord.Embed(description="Specify which quest to abandon.", color=0x888888))
        
    if quest_id not in active:
        return await msg.channel.send(embed=discord.Embed(description="You don't have that quest active.", color=0x888888))
        
    sheet["active_quests"].remove(quest_id)
    sheet["quest_progress"] = {k: v for k, v in sheet.get("quest_progress", {}).items() if k != quest_id}
    await save(sheet)
    await msg.channel.send(embed=discord.Embed(
        description=f"Quest **{quest_id.replace('_', ' ').title()}** abandoned. No rewards. The notice board doesn't care.",
        color=0x888888
    ))


async def _handle_quest_detail(ctx, msg, send, rest, uid, uname, is_owner):
    # !rpg quest <quest_id> or just !rpg quest for current
    sheet = await load(uid)
    if not sheet: return await no_character(msg)
    
    quest_id = rest.strip().lower()
    if not quest_id:
        return await send(msg.channel, "Specify a quest ID or use `!rpg quest` to see your log.")
        
    from utils.ttrpg.quest_registry import get_quest
    q = get_quest(quest_id)
    if not q:
        return await send(msg.channel, f"Quest `{quest_id}` not found.")
        
    embed = discord.Embed(
        title=f"📜 {q['name']}",
        description=q['description'],
        color=0x4a90e2
    )
    embed.add_field(name="Rewards", value=f"• {q['rewards'].get('xp', 0)} XP\n• {q['rewards'].get('gil', 0)} Gil")
    if "item" in q['rewards']: embed.add_field(name="Bonus", value=f"🎁 {q['rewards']['item'].replace('_', ' ').title()}")
    
    view = _make_status_view(ctx, msg, uid, uname, is_owner)
    await msg.channel.send(embed=embed, view=view)


async def _handle_mail(ctx, msg, send, rest, uid, uname, is_owner):
    """!rpg mail — Moogle Mail system in Oakhaven."""
    sheet = await load(uid)
    if not sheet: return await no_character(msg)

    if sheet.get("location") not in ("oakhaven", "stone_hearth"):
        return await msg.channel.send(embed=discord.Embed(
            description="You need to be in Oakhaven (or at the Inn) to access the Moogle Mail post.",
            color=0xcc4444
        ))

    # 1. Existing Quest Delivery logic (Silent but rewarding)
    if "mognet_letter" in sheet.get("inventory", []):
        reward_gil = 25
        reward_xp  = 20
        sheet["inventory"].remove("mognet_letter")
        if "mognet_pending" in sheet.get("conditions", []):
            sheet["conditions"].remove("mognet_pending")
        sheet["gil"] += reward_gil
        sheet["xp"]  += reward_xp
        leveled_up, new_level = check_level_up(sheet)
        await save(sheet)
        
        xp_next = xp_to_next_level(sheet["level"]) or "MAX"
        quest_msg = f"📬 **Mognet letter delivered.**\n*A moogle materialises briefly, takes the letter, says 'kupo' with visible relief, and vanishes.*\n+{reward_xp} XP ({sheet['xp']}/{xp_next})  +{reward_gil} Gil"
        await msg.channel.send(embed=discord.Embed(description=quest_msg, color=0xf4a460))
        if leveled_up:
            await msg.channel.send(embed=discord.Embed(description=f"🎉 **{sheet['character_name']} reached Level {new_level}!**", color=0xffcc00))

    # 2. Main Mail Interface
    mailbox = sheet.get("mailbox", [])
    mail_count = len(mailbox)
    status_text = f"You have **{mail_count}** package(s) waiting." if mail_count > 0 else "Your mailbox is empty."
    
    embed = discord.Embed(
        title="📬 Moogle Mail Post",
        description=f"\"Kupo! Welcome to the mail post! Do you have something to send, or are you checking for a delivery?\"\n\n{status_text}",
        color=0xf4a460
    )
    
    view = MailMenuView(ctx, msg, uid, uname, is_owner, sheet)
    await msg.channel.send(embed=embed, view=view)


async def _handle_event(ctx, msg, send, rest, uid, uname, is_owner):
    if not is_owner: return

    from utils.core.background_tasks import (
        run_village_raid, run_oracle_speaks, run_moogle_festival,
        run_aeridorian_tremor, run_tonberry_procession, run_spine_storm,
        run_caravan_arrival, run_bard_performance,
        run_construct_breach, run_caravan_ambush, run_market_glut,
        run_whisperwood_bloom, run_shrine_vigil, run_missing_persons,
        run_ironclad_envoys, run_silverstream_blackwater, run_hooded_figures_vigil,
        run_caelindras_lost_verse, run_watchtower_silence, run_silvani_antidote_run,
        run_iron_magpies_heist, run_boundary_shift, run_sealed_wax_jar,
        run_elaras_private_ritual,
    )
    from utils.ttrpg import noon_events

    EVENTS = {
        "raid":       run_village_raid,
        "invasion":   run_village_raid,
        "oracle":     run_oracle_speaks,
        "moogle":     run_moogle_festival,
        "mail":       run_moogle_festival,
        "tremor":     run_aeridorian_tremor,
        "aeridor":    run_aeridorian_tremor,
        "tonberry":   run_tonberry_procession,
        "procession": run_tonberry_procession,
        "storm":      run_spine_storm,
        "caravan":    run_caravan_arrival,
        "bard":       run_bard_performance,
        "construct":  run_construct_breach,
        "ambush":     run_caravan_ambush,
        "market":     run_market_glut,
        "bloom":      run_whisperwood_bloom,
        "vigil":      run_shrine_vigil,
        "missing":    run_missing_persons,
        # The keys the system manual's noon-event table gives these.
        "ironclad_envoys":         run_ironclad_envoys,
        "silverstream_blackwater": run_silverstream_blackwater,
        "hooded_figures_vigil":    run_hooded_figures_vigil,
        "caelindras_lost_verse":   run_caelindras_lost_verse,
        "watchtower_silence":      run_watchtower_silence,
        "silvani_antidote_run":    run_silvani_antidote_run,
        "iron_magpies_heist":      run_iron_magpies_heist,
        "boundary_shift":          run_boundary_shift,
        "sealed_wax_jar":          run_sealed_wax_jar,
        "elaras_private_ritual":   run_elaras_private_ritual,
        "starfall":   noon_events.run_starfall,
        "scholar":    noon_events.run_wandering_scholar,
        "archivist":  noon_events.run_wandering_scholar,
        "migration":  noon_events.run_gilded_migration,
        "gilded":     noon_events.run_gilded_migration,
        "eclipse":    noon_events.run_hollow_sun,
        "hollow_sun": noon_events.run_hollow_sun,
        "ghost_caravan": noon_events.run_ghost_caravan,
        "random":     None,
    }

    key = rest.strip().lower()

    if key in EVENTS:
        import secrets as _sec
        fn = EVENTS[key]
        if fn is None:  # random
            fn = _sec.choice([f for k, f in EVENTS.items() if f is not None])
        await send(msg.channel, f"triggering: **{key}**...")
        await fn(ctx, msg.channel)
        return

    if not key:
        # Show available events
        available = ", ".join(f"`{k}`" for k in EVENTS)
        await msg.channel.send(embed=discord.Embed(
            description=f"**Available events:**\n{available}\n\nUsage: `!rpg event raid`",
            color=0x888888
        ))
        return

    # Legacy: free-form narrative event
    description = rest.strip()
    from utils.ttrpg.rpg_prompt_builder import build_event_prompt
    from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager, gpu_memory_manager, GPUTaskPriority
    await _log_world_event(f"📣 **WORLD EVENT:** {description}")
    prompt = build_event_prompt(description)
    persona = await load_persona_async()
    messages = [
        {"role": "system", "content": f"{persona}\n\n{prompt}"},
        {"role": "user", "content": "Narrate the event."}
    ]
    gpu_manager = OllamaGPUManager(config.chat_model)
    opts = gpu_manager.get_gpu_options(for_chat=True)
    opts["num_predict"] = 250
    opts["temperature"] = 0.85
    async with msg.channel.typing():
        try:
            resp = await gpu_memory_manager.run_with_gpu_guard(
                model_name=config.chat_model,
                priority=GPUTaskPriority.CHAT,
                coro=lambda: asyncio.wait_for(
                    ctx.ollama_client.chat(model=config.chat_model, messages=messages, options=opts, keep_alive=-1),
                    timeout=60.0
                ),
                task_id=f"rpg_event_{_uuid.uuid4().hex[:8]}"
            )
            narr = finish_cleanly(resp["message"]["content"].strip().replace("```", ""))
            if narr: await send(msg.channel, f"🌍 **WORLD EVENT**\n*{narr}*")
        except Exception as e:
            log_error(f"[rpg event] {e}")
