"""
fishing_handler.py — Aethelgard Fishing System Discord UI
===========================================================
Handles all fishing interactions: casting, reeling, shop, leaderboard.
Location: tricklebrook_pond
NPC: Old Gregor (sells bait/poles, buys fish)
"""
import asyncio
from typing import Optional

import discord
from utils.ttrpg import turn_buttons

from utils.commands.stale_view import StaleSafeView
import secrets
from datetime import datetime

from utils.ttrpg.broadcast import (
    log_world_event as _log_world_event,
    broadcast_world_event as _broadcast_world_event
)
from utils.ttrpg.character_manager import load, save
from utils.ttrpg.fishing import FISH, BAIT, POLES, BAG_UPGRADES, get_time_of_day
from utils.ttrpg.fishing_engine import (
    roll_catch,
    roll_fish_weight,
    calculate_catch_value,
    add_to_fishing_bag,
    sell_fishing_bag,
    get_bag_summary,
    update_world_records,
    get_world_records,
    get_fishing_leaderboard,
    get_fishing_stats_embed_fields,
    get_bite_wait_time,
    get_reel_window,
)
from utils.ttrpg.calendar import get_season
from utils.commands.embed_style import notice
from utils.infrastructure.logging.kaia_logger import log_error
from utils.ttrpg.session_manager import get_action_lock, serialize_user_action

POND_COLOR = 0x3a8fc1  # deep pond blue


async def _player_lock(uid: str):
    """The same per-player lock purchases and combat take, for a sheet
    read-modify-write that runs from a view callback."""
    return await get_action_lock(f"user:{uid}")


def _fishing_bag_capacity(sheet: dict) -> tuple[int, int, str]:
    """Return current catch count, capacity, and bag name for a fresh sheet."""
    bag_count = sum(len(catches) for catches in (sheet.get("fishing_bag", {}) or {}).values())
    bag_key = sheet.get("fishing_stats", {}).get("bag", "woven_sack")
    bag_data = BAG_UPGRADES.get(bag_key, BAG_UPGRADES["woven_sack"])
    return bag_count, int(bag_data["capacity"]), str(bag_data["name"])

CATEGORY_EMOJIS = {
    "common": "⚪",
    "uncommon": "🟢",
    "rare": "🔵",
    "epic": "🟣",
    "legendary": "🟡",
    "mythic": "🔴",
}

GREGOR_LINES = [
    "*Old Gregor doesn't look up from his line.*\n\"The fish know. When you're desperate, they know.\"",
    "*He nods at the water.*\n\"Thirty years I've been trying to catch the one at the bottom. Haven't managed yet. But I know it's there.\"",
    "*He re-ties his hook without looking.*\n\"Patience isn't a virtue here. It's the only currency that works.\"",
    "*He glances at your pole.*\n\"That'll do. Won't do well, but it'll do.\"",
    "*He spits in the water.*\n\"The ones that get away are always the heaviest. That's just how it works.\"",
    "*Gregor taps the side of his nose.*\n\"Early morning. That's when the good ones move. Most people can't be bothered.\"",
    "*He doesn't turn from the water.*\n\"The Tricklebrook connects to something older than the ruins. I don't fish at midnight anymore. Not after last time.\"",
    "*He holds up a scarred hand.*\n\"The Pale King did this. Forty years ago. I saw it once more, last winter. It looked the same.\"",
    "*Gregor scratches his beard.*\n\"Crystal bait? Don't use it carelessly. You might catch something that doesn't want to be caught.\"",
    "*He watches your technique critically.*\n\"Less tension on the line. Let it feel natural. The fish knows when you're trying too hard.\"",
]


# ── Fishing Menu View ─────────────────────────────────────────────────────────

def _status_view(ctx, interaction, uid, uname, is_owner):
    """Status buttons for a fishing reply away from the pond."""
    from utils.ttrpg.rpg_views import _make_status_view
    return _make_status_view(ctx, None, uid, uname, is_owner)


class FishingMenuView(StaleSafeView):
    """Main fishing location UI at tricklebrook_pond."""

    def __init__(self, ctx, uid: str, uname: str, is_owner: bool, sheet: dict):
        super().__init__(timeout=180)
        self._ctx = ctx
        self._uid = uid
        self._uname = uname
        self._is_owner = is_owner
        self._sheet = sheet

        stats = sheet.get("fishing_stats", {})
        pole = stats.get("pole")
        bait = stats.get("bait", "earthworm")
        if "bait_count" in stats:
            stats.setdefault("bait_stock", {})[bait] = stats.pop("bait_count", 0)
        bait_count = stats.get("bait_stock", {}).get(bait, 0)
        pole_name = POLES.get(pole, {}).get("name", "None") if pole else "None"
        bait_name = BAIT.get(bait, {}).get("name", "Earthworm")

        bag_count = sum(len(v) for v in sheet.get("fishing_bag", {}).values())
        bag_label = f"🐟 Bag ({bag_count})" if bag_count > 0 else "🐟 Bag (empty)"

        # Computed for the buttons and, until now, never put on them.
        self.bag_btn.label = bag_label
        self.switch_bait_btn.label = f"🪱 {bait_name} ×{bait_count}"[:80]

    @discord.ui.button(label="🪱 Bait", style=discord.ButtonStyle.secondary, row=0)
    async def switch_bait_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self._uid:
            await interaction.response.send_message("not yours.", ephemeral=True)
            return
        async with await _player_lock(self._uid):
            sheet = await load(self._uid)
            if sheet:
                stats = sheet.setdefault("fishing_stats", {})
                # migrate legacy
                if "bait_count" in stats:
                    old_bt = stats.get("bait", "earthworm")
                    stats.setdefault("bait_stock", {})[old_bt] = stats.pop("bait_count", 0)
                    await save(sheet)
        if not sheet:
            await interaction.response.send_message("No character found.", ephemeral=True)
            return
        bait_stock = stats.get("bait_stock", {})
        owned = {k: v for k, v in bait_stock.items() if v > 0 and k in BAIT}
        if not owned:
            await interaction.response.send_message(
                embed=discord.Embed(description="No bait in stock. Buy some from Gregor.", color=0xcc4444),
                ephemeral=True
            )
            return
        cur = stats.get("bait", "earthworm")
        options = [
            discord.SelectOption(
                label=f"{BAIT[k]['name']} ×{v}",
                value=k,
                emoji="✅" if k == cur else None
            )
            for k, v in owned.items()
        ]
        sel_view = StaleSafeView(timeout=30)
        sel = discord.ui.Select(placeholder="Select active bait...", options=options, row=0)
        async def _switch_cb(sel_interaction: discord.Interaction):
            if str(sel_interaction.user.id) != self._uid:
                await sel_interaction.response.send_message("not yours.", ephemeral=True)
                return
            chosen = sel_interaction.data["values"][0]
            async with await _player_lock(self._uid):
                s = await load(self._uid)
                if not s:
                    return
                fs = s.setdefault("fishing_stats", {})
                fs["bait"] = chosen
                await save(s)
            await sel_interaction.response.send_message(
                embed=discord.Embed(
                    description=f"🪱 Active bait switched to **{BAIT[chosen]['name']}** (×{fs.get('bait_stock', {}).get(chosen, 0)}).",
                    color=0x2ecc71
                ),
                ephemeral=True
            )
        sel.callback = _switch_cb
        sel_view.add_item(sel)
        await interaction.response.send_message("Switch active bait:", view=sel_view, ephemeral=True)

    @discord.ui.button(label="🎣 Cast", style=discord.ButtonStyle.primary, row=0)
    async def cast_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self._uid:
            await interaction.response.send_message(embed=notice("not your rod.", error=True), ephemeral=True)
            return
        await interaction.response.defer()
        await _handle_cast(self._ctx, interaction, self._uid, self._uname, self._is_owner)

    @discord.ui.button(label="🐟 Bag", style=discord.ButtonStyle.secondary, row=0)
    async def bag_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self._uid:
            await interaction.response.send_message("not yours.", ephemeral=True)
            return
        await interaction.response.defer()
        await _handle_check_bag(self._ctx, interaction, self._uid, self._uname, self._is_owner)

    @discord.ui.button(label="🛒 Shop", style=discord.ButtonStyle.secondary, row=0)
    async def shop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        if str(interaction.user.id) != self._uid:
            await interaction.followup.send("not yours.", ephemeral=True)
            return
        await _handle_fishing_shop(self._ctx, interaction, self._uid, self._uname, self._is_owner)

    @discord.ui.button(label="🏆 Records", style=discord.ButtonStyle.secondary, row=1)
    async def leaderboard_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self._uid:
            await interaction.response.send_message("not yours.", ephemeral=True)
            return
        await interaction.response.defer()
        await _handle_fishing_leaderboard(self._ctx, interaction, self._uid, self._uname, self._is_owner)

    @discord.ui.button(label="💬 Talk Gregor", style=discord.ButtonStyle.secondary, row=1)
    async def gregor_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self._uid:
            await interaction.response.send_message("not yours.", ephemeral=True)
            return
        await interaction.response.defer()
        from utils.ttrpg.rpg_social_handler import _handle_talk
        from utils.ttrpg.rpg_views import _InteractionMsg, _make_interaction_send
        fake = _InteractionMsg(interaction)
        send_fn = _make_interaction_send(interaction)
        try:
            # _handle_talk loads, settles quests and saves the sheet and takes no
            # lock of its own; the typed command runs under the dispatcher's.
            async with await _player_lock(self._uid):
                await turn_buttons.run(_handle_talk, self._ctx, fake, send_fn, "gregor", self._uid, self._uname, self._is_owner)
        except Exception as e:
            await interaction.followup.send(embed=notice(f"talk failed: {e}", error=True), ephemeral=True)

    @discord.ui.button(label="📊 My Stats", style=discord.ButtonStyle.secondary, row=1)
    async def stats_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self._uid:
            await interaction.response.send_message("not yours.", ephemeral=True)
            return
        await interaction.response.defer()
        sheet = await load(self._uid)
        if not sheet:
            await interaction.followup.send("No character found.", ephemeral=True)
            return
        embed = discord.Embed(
            title=f"🎣 {sheet['character_name']} — Fishing Stats",
            color=POND_COLOR,
        )
        for name, value in get_fishing_stats_embed_fields(sheet):
            embed.add_field(name=name, value=value, inline=True)
        await interaction.followup.send(embed=embed, view=FishingMenuView(self._ctx, self._uid, self._uname, self._is_owner, sheet))

    @discord.ui.button(label="💰 Sell All Fish", style=discord.ButtonStyle.green, row=2)
    async def sell_all_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self._uid:
            await interaction.response.send_message("not yours.", ephemeral=True)
            return
        await interaction.response.defer()
        await _handle_sell_catch(self._ctx, interaction, self._uid, self._uname, self._is_owner)


# ── Bite View (Reel mechanic) ─────────────────────────────────────────────────

def _left_the_pond() -> discord.Embed:
    return discord.Embed(description="*You're no longer at the pond. The line was reeled in behind you, bait and all.*",
                         color=0x888888)


class BiteView(StaleSafeView):
    """
    Shown after a bite is detected.
    Player has reel_window seconds to click Reel It In!
    """

    def __init__(self, ctx, uid: str, uname: str, is_owner: bool,
                 fish_key: str, fish_weight: float, fish_value: int, reel_window: int, bait_key: str,
                 pole_key: Optional[str] = None):
        super().__init__(timeout=reel_window)
        self._ctx = ctx
        self._uid = uid
        self._uname = uname
        self._is_owner = is_owner
        self._fish_key = fish_key
        self._fish_weight = fish_weight
        self._fish_value = fish_value
        self._reel_window = reel_window
        self._bait_key = bait_key
        self._pole_key = pole_key
        self._reeled = False
        self._channel = None   # set by caller

    @discord.ui.button(label="🎣 Reel It In!", style=discord.ButtonStyle.danger, row=0)
    async def reel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self._uid:
            await interaction.response.send_message("not your line.", ephemeral=True)
            return
        if self._reeled:
            await interaction.response.send_message("Already reeled.", ephemeral=True)
            return

        self._reeled = True
        self.stop()

        try:
            # Inside: when Discord refuses the click, the line is still released.
            await interaction.response.defer()
            async with await _player_lock(self._uid):
                sheet = await load(self._uid)
                if not sheet:
                    return
                if sheet.get("location") != "tricklebrook_pond":
                    # Walked off while it bit: as before the bite, nothing is caught or spent.
                    await interaction.followup.send(
                        embed=_left_the_pond(), view=_status_view(self._ctx, interaction, self._uid, self._uname, self._is_owner))
                    return

                # A fish can stay on the line while another pending bite is
                # reeled in or the bag is otherwise filled. Enforce capacity
                # against this fresh sheet at the actual claim point.
                bag_count, bag_cap, bag_name = _fishing_bag_capacity(sheet)
                if bag_count >= bag_cap:
                    fishing_stats = sheet.setdefault("fishing_stats", {})
                    if "bait_count" in fishing_stats:
                        old_bait = fishing_stats.get("bait", "earthworm")
                        fishing_stats.setdefault("bait_stock", {})[old_bait] = fishing_stats.pop("bait_count", 0)
                    bait_stock = fishing_stats.get("bait_stock", {})
                    if bait_stock.get(self._bait_key, 0) > 0:
                        bait_stock[self._bait_key] -= 1
                    fishing_stats["bait_stock"] = bait_stock
                    await save(sheet)
                    await interaction.followup.send(
                        embed=discord.Embed(
                            description=(
                                f"🐟 **Your {bag_name} filled up before you reeled it in.** "
                                "The fish slips away; no catch was added."
                            ),
                            color=0x888888,
                        ),
                        view=FishingMenuView(self._ctx, self._uid, self._uname, self._is_owner, sheet),
                    )
                    return

                fish = FISH.get(self._fish_key, {})
                cat = fish.get("category", "common")
                cat_emoji = CATEGORY_EMOJIS.get(cat, "⚪")
                fish_name = fish.get("name", self._fish_key)

                # Check personal record
                stats = sheet.get("fishing_stats", {})
                prev_record = stats.get("personal_records", {}).get(self._fish_key, {})
                is_personal_record = (
                    not prev_record or self._fish_weight > prev_record.get("weight", 0)
                )

                sheet = add_to_fishing_bag(sheet, self._fish_key, self._fish_weight, self._fish_value)

                # Consume 1 bait strictly tied to this cast
                fishing_stats = sheet.setdefault("fishing_stats", {})
                if "bait_count" in fishing_stats:
                    old_bait = fishing_stats.get("bait", "earthworm")
                    fishing_stats.setdefault("bait_stock", {})[old_bait] = fishing_stats.pop("bait_count", 0)
                bait_stock = fishing_stats.get("bait_stock", {})
        
                if bait_stock.get(self._bait_key, 0) > 0:
                    bait_stock[self._bait_key] -= 1
                fishing_stats["bait_stock"] = bait_stock

                # Check for pole breakage — all poles can snap, per-rod chance
                broke_pole = False
                cur_pole_key = fishing_stats.get("pole")
                if cur_pole_key and self._pole_key in (None, cur_pole_key):      # the rod in the water, not a new one
                    pole_data = POLES.get(cur_pole_key, {})
                    snap_chance = pole_data.get("snap_chance", 5)
                    if secrets.randbelow(10000) < snap_chance * 100:
                        broke_pole = True
                        fishing_stats["pole"] = None  # no pole — must buy a new one

                await save(sheet)
        finally:
            _LINES_OUT.discard(self._uid)

        # The catch is saved. Only now the shared record book and the broadcast,
        # outside the player's lock: a failed save must not leave a record held
        # by a fish no bag contains, and a slow post must not hold the lock.
        is_world_record = False
        try:
            is_world_record = await asyncio.to_thread(
                update_world_records, self._fish_key, self._fish_weight,
                sheet["character_name"], self._uid
            )
            if cat in ("epic", "legendary", "mythic") and is_world_record:
                msg_text = (
                    "🌍 **NEW WORLD RECORD!** "
                    f"🎣 **{self._uname}** caught a **{cat_emoji} {fish_name}** "
                    f"({self._fish_weight:.2f} lbs) at Tricklebrook Pond!"
                )
                await _log_world_event(msg_text)
                await _broadcast_world_event(
                    self._ctx, discord.Embed(description=msg_text, color=0x4db3ff))
        except Exception as e:
            log_error(f"[fishing] record or broadcast failed after the catch was saved: {e}")

        desc_lines = [
            f"**{cat_emoji} {fish_name}**",
            f"*{fish.get('desc', '')}*",
            f"",
            f"⚖️ Weight: **{self._fish_weight:.2f} lbs**",
            f"💰 Value: **{self._fish_value}g** (in bag)",
        ]
        if broke_pole:
            p_name = POLES.get(cur_pole_key, {}).get("name", "pole")
            desc_lines.append(f"\n💥 **CRACK!** Your **{p_name}** snapped under the strain! Buy a new rod from Gregor.")
        if is_world_record:
            desc_lines.append(f"🌍 **NEW WORLD RECORD!** 🌍")
        elif is_personal_record:
            desc_lines.append(f"🏅 *Personal best for this species!*")

        bag_count = sum(len(v) for v in sheet.get("fishing_bag", {}).values())
        bag_key = fishing_stats.get("bag", "woven_sack")
        bag_cap = BAG_UPGRADES.get(bag_key, BAG_UPGRADES["woven_sack"])["capacity"]
        desc_lines.append(f"\n🐟 Bag: {bag_count}/{bag_cap} fish — sell to Gregor anytime.")

        # Rarity-based colors
        colors = {
            "common": 0x888888, "uncommon": 0x2ecc71, "rare": 0x3498db,
            "epic": 0x9b59b6, "legendary": 0xf1c40f, "mythic": 0xff0000,
        }
        embed = discord.Embed(
            title="🎣 Catch!",
            description="\n".join(desc_lines),
            color=colors.get(cat, POND_COLOR),
        )

        view = FishingMenuView(self._ctx, self._uid, self._uname, self._is_owner, sheet)
        await interaction.followup.send(embed=embed, view=view)

    async def on_timeout(self):
        """Fish escapes when reel window closes."""
        if self._reeled:
            return
        self._reeled = True
        try:
            await self._escape()
        finally:
            _LINES_OUT.discard(self._uid)

    async def _escape(self):
        if self._channel:
            escape_lines = [
                "*The line goes slack. The fish is gone.*",
                "*You hesitated. The line snapped to slack. Whatever it was, it's gone.*",
                "*The rod goes still. The fish used that second well.*",
                "*Too slow. It felt the hook and left. Clean.*",
                "*The water settles. Nothing.*",
                "*You got distracted trying to hold your drink. The fish got away, and you spilled some ale on your boots. Tragic.*",
                "*The bare hook snaps out of the water and nearly catches your ear. Gregor chuckles quietly.*",
                "*You sneeze. The tension releases. The fish takes its leave.*",
                "*A dragonfly lands on your rod. By the time you notice the bite, the thief is gone with your bait.*",
                "*The fish spat the hook out. You swear it gave you a condescending look before swimming back into the dark.*",
            ]
            escape_text = escape_lines[secrets.randbelow(len(escape_lines))]
            embed = discord.Embed(
                description=escape_text,
                color=0x888888,
            )
            async with await _player_lock(self._uid):
                sheet = await load(self._uid)
                if sheet and sheet.get("location") != "tricklebrook_pond":
                    return
                if sheet:
                    # Still consume bait on escape
                    fishing_stats = sheet.setdefault("fishing_stats", {})
                    if "bait_count" in fishing_stats:
                        old_bait = fishing_stats.get("bait", "earthworm")
                        fishing_stats.setdefault("bait_stock", {})[old_bait] = fishing_stats.pop("bait_count", 0)
                    bait_stock = fishing_stats.get("bait_stock", {})
                    if bait_stock.get(self._bait_key, 0) > 0:
                        bait_stock[self._bait_key] -= 1
                    fishing_stats["bait_stock"] = bait_stock
                    await save(sheet)
            if sheet:
                view = FishingMenuView(self._ctx, self._uid, self._uname, self._is_owner, sheet)
            else:
                view = StaleSafeView()
            try:
                await self._channel.send(embed=embed, view=view)
            except Exception:
                pass


# ── Handler Functions ─────────────────────────────────────────────────────────

# Players with a line in the water, from the cast until the bite is reeled in
# or escapes. The bait and bag checks run at the cast and the bait is spent at
# the reel, so a second cast before then would pass both on the same bait.
_LINES_OUT: set[str] = set()


async def _handle_cast(ctx, interaction: discord.Interaction, uid: str, uname: str, is_owner: bool):
    """Core cast mechanic: validate → cast embed → sleep → bite/miss."""
    if uid in _LINES_OUT:
        await interaction.followup.send(embed=notice("your line is already in the water."), ephemeral=True)
        return
    _LINES_OUT.add(uid)
    bite = None
    try:
        bite = await _cast(ctx, interaction, uid, uname, is_owner)
    finally:
        # A posted bite keeps the line out; the reel or the escape releases it.
        if bite is None:
            _LINES_OUT.discard(uid)


async def _cast(ctx, interaction: discord.Interaction, uid: str, uname: str, is_owner: bool):
    sheet = await load(uid)
    if not sheet:
        await interaction.followup.send("No character found.", ephemeral=True)
        return

    from utils.ttrpg.world_state import load_world_state
    wstate = load_world_state()
    is_tainted_waters = bool(wstate.get("fishing_water_tainted", False))

    if sheet.get("location") != "tricklebrook_pond":
        await interaction.followup.send(
            embed=discord.Embed(
                description="You need to be at **Tricklebrook Pond** to fish.\n`!rpg go tricklebrook_pond`",
                color=0xcc4444,
            ), view=_status_view(ctx, interaction, uid, uname, is_owner))
        return

    stats = sheet.setdefault("fishing_stats", {})
    if "bait_count" in stats:
        old_bt = stats.get("bait", "earthworm")
        stats.setdefault("bait_stock", {})[old_bt] = stats.pop("bait_count", 0)
    
    bait_key = stats.get("bait", "earthworm")
    pole_key = stats.get("pole")
    bait_count = stats.get("bait_stock", {}).get(bait_key, 0)

    # No pole = can't fish
    if not pole_key or pole_key not in POLES:
        await interaction.followup.send(
            embed=discord.Embed(
                description=(
                    "🎣 **You don't have a fishing rod.**\n"
                    "Visit Old Gregor's shop to buy one.\n\n"
                    "*He gestures at the rack by the post. \"Can't fish with your hands.\"*"
                ),
                color=0xcc4444,
            ), view=FishingMenuView(ctx, uid, uname, is_owner, sheet))
        return

    # Bait always required — no exceptions
    if bait_count <= 0:
        await interaction.followup.send(
            embed=discord.Embed(
                description=(
                    "🪱 **No bait remaining.**\n"
                    "Visit Old Gregor's shop to restock.\n\n"
                    "*\"Nothing bites on an empty hook. Buy some bait.\"*"
                ),
                color=0xcc4444,
            ), view=FishingMenuView(ctx, uid, uname, is_owner, sheet))
        return

    # Bag capacity check (also enforced again when the fish is actually reeled in).
    bag_count, bag_cap, bag_name = _fishing_bag_capacity(sheet)
    if bag_count >= bag_cap:
        await interaction.followup.send(
            embed=discord.Embed(
                description=(
                    f"🐟 **Your {bag_name} is full!** ({bag_count}/{bag_cap})\n"
                    f"Sell your fish to Gregor or upgrade your bag in the shop."
                ),
                color=0xcc4444,
            ), view=FishingMenuView(ctx, uid, uname, is_owner, sheet))
        return

    pole_name = POLES.get(pole_key, {}).get("name", "Birchwood Rod")
    bait_name = BAIT.get(bait_key, {}).get("name", "Earthworm")

    CAST_LINES = [
        f"*{uname} casts the line. The {bait_name} disappears into the dark water.*\n\n*The pond settles.*",
        f"*The lure arcs out and drops with a quiet plunk.*\n\n*Waiting...*",
        f"*The {bait_name} hits the surface and sinks. The line goes taut and still.*",
        f"*{uname} casts out toward the deep part of the pool.*\n\n*Something down there might be interested.*",
        f"*The bait settles into the dark water. The trees around the pond go quiet.*",
        f"*You toss the line with a practiced flick. A frog croaks lazily from the reeds.*",
        f"*The {bait_name} lands perfectly near a cluster of lily pads. Prime real estate.*",
        f"*{uname} swings the rod. The line sails out, cutting through a low-hanging patch of mist.*",
        f"*A perfect cast. Now, the waiting game begins.*",
        f"*You adjust your grip and cast. Gregor nods slightly in approval. Or maybe he just nodded off.*",
        f"*The surface of Tricklebrook reflects the sky. Your {bait_name} breaks the mirror.*",
        f"*A gentle breeze ripples the water as your line sinks into the abyss.*",
    ]
    if is_tainted_waters:
        CAST_LINES.extend([
            f"*{uname} casts into the pitch-black sludge. The murky water swirls with an oily violet sheen...*",
            f"*The {bait_name} breaks through a crust of dark film into the tainted depths. Something violent stirs.*",
        ])
    cast_embed = discord.Embed(
        title=f"🎣 Casting — {pole_name}" + (" (⚠️ Tainted Waters)" if is_tainted_waters else ""),
        description=CAST_LINES[secrets.randbelow(len(CAST_LINES))],
        color=0x2c3e50 if is_tainted_waters else POND_COLOR,
    )
    cast_embed.set_footer(text=f"Bait: {bait_name} · Pole: {pole_name}")
    try:
        await interaction.followup.send(embed=cast_embed)
    except discord.HTTPException as e:
        if e.status == 429:
            await asyncio.sleep(2)
            try:
                await interaction.followup.send(embed=cast_embed)
            except discord.HTTPException:
                pass  # best-effort — don't kill the cast
        else:
            raise

    # Wait for bite
    wait_time = get_bite_wait_time(pole_key)
    await asyncio.sleep(wait_time)

    # The interaction ID stays stable if this callback is retried.
    cast_id = str(getattr(interaction, "id", "") or secrets.token_hex(12))
    if is_tainted_waters:
        # Monster hooks mutate the shared channel session. Match combat's
        # channel-then-user lock order, never user-then-channel.
        async with await get_action_lock(f"chan:{interaction.channel.id}"):
            async with await _player_lock(uid):
                return await _resolve_bite(
                    ctx, interaction, uid, uname, is_owner, pole_key,
                    bait_key, bait_name, is_tainted_waters, cast_id=cast_id,
                )

    async with await _player_lock(uid):
        return await _resolve_bite(
            ctx, interaction, uid, uname, is_owner, pole_key,
            bait_key, bait_name, is_tainted_waters, cast_id=cast_id,
        )


async def _resolve_bite(
    ctx, interaction, uid, uname, is_owner, pole_key, bait_key, bait_name,
    is_tainted_waters, *, cast_id=None,
):
    """What the line brings up. Returns the BiteView once a bite is posted,
    None for every outcome that ends the cast here."""
    # Reload sheet to prevent stale state usage from before the sleep
    sheet = await load(uid)
    if not sheet:
        return
    if sheet.get("location") != "tricklebrook_pond":
        # Walked off while the line was out: nothing bites and nothing is spent.
        await interaction.followup.send(embed=_left_the_pond(), view=_status_view(ctx, interaction, uid, uname, is_owner))
        return

    # Resolve catch
    season = get_season()
    hour = datetime.now().hour
    time_of_day = get_time_of_day(hour)
    conditions = sheet.get("conditions", [])

    if is_tainted_waters:
        # Dynamic Tainted Waters Risk/Reward Resolution
        roll_tainted = secrets.randbelow(100) + 1
        if roll_tainted <= 40:
            # 40% Aberrant Catch (sells for 2x normal price!)
            fish_key = secrets.choice(["voidfin_carp", "blackwater_eel", "sludge_catfish"])
            fish_data = FISH[fish_key]
            fish_weight = roll_fish_weight(fish_data)
        elif roll_tainted <= 70:
            # 30% Monster Hook!
            # `load_session`/`save_session` are the names this module exports;
            # `load`/`save` are the character-sheet functions imported at the
            # top of this file, and aliasing them from here raised ImportError
            # on every monster hook.
            from utils.ttrpg.session_manager import load_session, save_session
            from utils.ttrpg.monster_registry import get as get_monster
            chan_id = str(interaction.channel.id)
            hook_id = str(cast_id or getattr(interaction, "id", "") or secrets.token_hex(12))

            s = await load_session(chan_id)
            if not s:
                s = {
                    "channel_id": chan_id,
                    "active": True,
                    "monsters": [],
                    "combat_active": False,
                    "created_at": datetime.now().timestamp(),
                }

            # The session receipt makes the spawn idempotent across a retry
            # after the session write but before the character-sheet write.
            fishing_stats = sheet.setdefault("fishing_stats", {})
            consumed_casts = fishing_stats.setdefault("consumed_hook_casts", [])
            already_consumed = hook_id in consumed_casts

            receipts = s.setdefault("fishing_hook_receipts", [])
            receipt = next(
                (
                    entry for entry in receipts
                    if isinstance(entry, dict) and str(entry.get("cast_id")) == hook_id
                ),
                None,
            )
            existing_monster = next(
                (
                    monster for monster in s.get("monsters", [])
                    if isinstance(monster, dict)
                    and str(monster.get("fishing_hook_cast_id")) == hook_id
                ),
                None,
            )
            already_spawned = receipt is not None or existing_monster is not None or already_consumed

            if receipt is not None or existing_monster is not None:
                m_key = (
                    receipt.get("monster_key")
                    if receipt is not None
                    else existing_monster.get("key")
                )
                m_data = get_monster(m_key) if m_key else None
                m_inst = existing_monster
            elif already_consumed:
                # The matching session receipt may have aged out after the
                # encounter was resolved. The character marker still prevents
                # a retried interaction from spawning a second monster.
                await interaction.followup.send(
                    embed=discord.Embed(
                        description="That monster hook was already resolved. The bait charge was not repeated.",
                        color=0x888888,
                    ), view=FishingMenuView(ctx, uid, uname, is_owner, sheet))
                return
            else:
                m_key = (
                    secrets.choice(["blood_slime", "cave_crawler", "shadow_hound"])
                    if sheet.get("level", 1) <= 5
                    else secrets.choice(["wraith", "shadow_dancer", "blood_slime"])
                )
                m_data = get_monster(m_key)
                m_inst = None
                if m_data:
                    m_inst = m_data.copy()
                    m_inst["key"] = m_key
                    m_inst["hp"] = {"current": m_inst["hp"], "max": m_inst["hp"]}
                    m_inst["id"] = f"{m_key}_{secrets.token_hex(16)}"
                    m_inst["aggro_uid"] = str(uid)
                    m_inst["origin_location"] = sheet.get("location") or "tricklebrook_pond"
                    m_inst["fishing_hook_cast_id"] = hook_id
                    s.setdefault("monsters", []).append(m_inst)
                    s["combat_active"] = True
                    receipts.append({"cast_id": hook_id, "monster_key": m_key})
                    s["fishing_hook_receipts"] = receipts[-100:]
                    await save_session(s)

            if not m_data:
                if already_spawned and not already_consumed:
                    # Preserve the debit even if the registry entry was
                    # removed after the hook had already been committed.
                    if fishing_stats.setdefault("bait_stock", {}).get(bait_key, 0) > 0:
                        fishing_stats["bait_stock"][bait_key] -= 1
                    consumed_casts.append(hook_id)
                    fishing_stats["consumed_hook_casts"] = consumed_casts[-100:]
                    await save(sheet)
                    message = "That monster hook was already resolved. The bait charge was not repeated."
                else:
                    message = "The water churns, but no creature answers the hook. Your bait was not consumed."
                await interaction.followup.send(
                    embed=discord.Embed(description=message, color=0xcc4444), view=FishingMenuView(ctx, uid, uname, is_owner, sheet))
                return

            # If the session write succeeds but the sheet write is interrupted,
            # a retry reuses the receipt and applies the bait debit once.
            if not already_consumed:
                bait_stock = fishing_stats.setdefault("bait_stock", {})
                if bait_stock.get(bait_key, 0) > 0:
                    bait_stock[bait_key] -= 1
                consumed_casts.append(hook_id)
                fishing_stats["consumed_hook_casts"] = consumed_casts[-100:]
                await save(sheet)

            # Do not recreate a monster that was defeated after first delivery.
            if already_spawned and m_inst is None:
                await interaction.followup.send(
                    embed=discord.Embed(
                        description="That monster hook was already resolved. The bait charge was not repeated.",
                        color=0x888888,
                    ), view=FishingMenuView(ctx, uid, uname, is_owner, sheet))
                return

            monster_embed = discord.Embed(
                title="⚠️ MONSTER HOOKED FROM THE BLACKWATER!",
                description=(
                    f"The line jerks violently! Instead of a fish, a thrashing **{m_data['name']}** breaks the surface and attacks!\n\n"
                    f"*{m_data.get('desc', '')}*\n\n"
                    f"⚔️ **Combat initiated!** Use `!rpg attack` to defend yourself!"
                ),
                color=0x8b0000,
            )
            from utils.ttrpg.rpg_views import RPGCombatView, _InteractionMsg
            fake_msg = _InteractionMsg(interaction)
            cview = RPGCombatView(ctx, fake_msg, uid, uname, is_owner, m_key)
            await interaction.followup.send(embed=monster_embed, view=cview)
            return
        elif roll_tainted <= 90:
            # 20% Toxic Snag
            sheet["hp"]["current"] = max(1, sheet["hp"]["current"] - 3)
            conds = sheet.setdefault("conditions", [])
            if "poisoned" not in conds:
                conds.append("poisoned")
            fishing_stats = sheet.setdefault("fishing_stats", {})
            bait_stock = fishing_stats.get("bait_stock", {})
            if bait_stock.get(bait_key, 0) > 0:
                bait_stock[bait_key] -= 1
            await save(sheet)
            snag_embed = discord.Embed(
                title="☣️ Toxic Snag!",
                description=(
                    "Your hook snags on a bubbling pocket of bile! The line snaps back, splashing black sludge across your face.\n\n"
                    "💥 **-3 HP**\n"
                    "🟢 **Inflicted:** `poisoned` (2 damage per combat round)"
                ),
                color=0x2c3e50
            )
            view = FishingMenuView(ctx, uid, uname, is_owner, sheet)
            await interaction.followup.send(embed=snag_embed, view=view)
            return
        else:
            # 10% Sunken Artifact. Preserve it in Moogle Mail if the bag is full.
            from utils.ttrpg.inventory_capacity import grant_item_or_mail
            artifact_delivery = grant_item_or_mail(
                sheet, "aeridor_shard", "Sunken Artifact Dredged"
            )
            fishing_stats = sheet.setdefault("fishing_stats", {})
            bait_stock = fishing_stats.get("bait_stock", {})
            if bait_stock.get(bait_key, 0) > 0:
                bait_stock[bait_key] -= 1
            await save(sheet)
            treasure_embed = discord.Embed(
                title="💎 Sunken Artifact Dredged!",
                description=(
                    "Your hook dredges up something heavy from the disturbed creek bed!\n\n"
                    + (
                        "✨ **Acquired:** **Aeridor Crystal Shard** (Can be used to purify the pond!)"
                        if artifact_delivery == "inventory"
                        else "📬 **Aeridor Crystal Shard** was sent to Moogle Mail because your inventory is full. Check !rpg mail."
                    )
                ),
                color=0x9b59b6
            )
            view = FishingMenuView(ctx, uid, uname, is_owner, sheet)
            await interaction.followup.send(embed=treasure_embed, view=view)
            return
    else:
        try:
            fish_key, fish_data, fish_weight = roll_catch(bait_key, pole_key, season, time_of_day, conditions)
        except ValueError:
            # Miss
            MISS_LINES = [
                "*Something touched the bait. Something changed its mind.*\n\nNo catch.",
                "*The line moved. Just once. Then nothing.*",
                "*You felt it. You definitely felt it. But the line came back empty.*",
                "*A ripple. Gone. The pond doesn't explain itself.*",
                "*Whatever it was, it wasn't hungry enough.*",
                f"*You pull the line. Half the {bait_name} is gone. Clever little bastard.*",
                "*A shadow passes under the water, investigates your hook, and slowly swims away.*",
                "*You blink, and the bobber is still perfectly placed. You swear it dipped for a second.*",
                "*Nothing. Not even a nibble. Maybe the Whisperwood is too loud today.*",
                "*You pull your hook up. A clump of wet pondweed is attached to it.*",
                "*A small silver fish swims up, nudges your hook, and darts away in sheer disinterest.*",
                "*Gregor sighs faintly nearby. You probably moved too much.*",
            ]
            miss_embed = discord.Embed(
                description=MISS_LINES[secrets.randbelow(len(MISS_LINES))],
                color=0x888888,
            )
            sheet = await load(uid)
            if sheet:
                # Consume bait on miss
                fishing_stats = sheet.setdefault("fishing_stats", {})
                if "bait_count" in fishing_stats:
                    old_bait = fishing_stats.get("bait", "earthworm")
                    fishing_stats.setdefault("bait_stock", {})[old_bait] = fishing_stats.pop("bait_count", 0)
                bait_stock = fishing_stats.get("bait_stock", {})
                if bait_stock.get(bait_key, 0) > 0:
                    bait_stock[bait_key] -= 1
                fishing_stats["bait_stock"] = bait_stock
                await save(sheet)
                view = FishingMenuView(ctx, uid, uname, is_owner, sheet)
            else:
                view = StaleSafeView()
            await interaction.followup.send(embed=miss_embed, view=view)
            return

    # Something bit — show bite alert and reel view
    cha_mod = (sheet.get("stats", {}).get("cha", 10) - 10) // 2
    fish_value = calculate_catch_value(fish_key, fish_weight, cha_mod)
    reel_window = get_reel_window(pole_key)

    cat = fish_data.get("category", "common")
    cat_emoji = CATEGORY_EMOJIS.get(cat, "⚪")

    BITE_LINES = {
        "common":    [
            "The line tugs. Something small.",
            "A familiar nibble on the line. Just a regular fish.",
            "The bobber bobs twice, then under. Time to reel."
        ],
        "uncommon":  [
            "The line dips sharply. Something real.",
            "A solid tug. This one has some fight in it.",
            "The rod twitches with sudden energy!"
        ],
        "rare":      [
            "The rod bends. Something is on that line that wasn't there before.",
            "A heavy pull! The water churns as something struggles.",
            "The line hums with tension. This is a rare catch!"
        ],
        "epic":      [
            "The rod jerks hard. Something large is pulling. Very large.",
            "The reel screams as something massive dives for the bottom!",
            "You plant your feet. This is an epic struggle."
        ],
        "legendary": [
            "The rod *bows*. The water breaks. Something you weren't ready for.",
            "Golden scales flash beneath the surface! A legendary beast is on the line!",
            "The pond erupts! Hold on tight!"
        ],
        "mythic":    [
            "The line screams through the water. The pond itself seems to stop. Something ancient is on your hook.",
            "The sky seems to darken. A mythic leviathan is testing your strength!",
            "Old Gregor stands up abruptly, his pipe falling from his mouth. 'By the Silent Ones...'"
        ],
    }
    bite_text_options = BITE_LINES.get(cat, ["The line moves."])
    bite_text = bite_text_options[secrets.randbelow(len(bite_text_options))]

    bite_embed = discord.Embed(
        title=f"{cat_emoji} Something's On!",
        description=(
            f"*{bite_text}*\n\n"
            f"**Reel it in before it gets away!**\n"
            f"*You have {reel_window} seconds.*"
        ),
        color={
            "common": 0x888888, "uncommon": 0x2ecc71, "rare": 0x3498db,
            "epic": 0x9b59b6, "legendary": 0xf1c40f, "mythic": 0xff0000,
        }.get(cat, POND_COLOR),
    )

    channel = interaction.channel
    reel_view = BiteView(
        ctx, uid, uname, is_owner,
        fish_key, fish_weight, fish_value, reel_window, bait_key, pole_key
    )
    reel_view._channel = channel

    try:
        await interaction.followup.send(embed=bite_embed, view=reel_view)
    except (discord.HTTPException, discord.NotFound) as e:
        if getattr(e, 'status', 0) == 429:
            await asyncio.sleep(2)
            try:
                await interaction.followup.send(embed=bite_embed, view=reel_view)
            except Exception:
                return None
        else:
            # Interaction token expired or other HTTP error — fall back to channel
            try:
                await channel.send(embed=bite_embed, view=reel_view)
            except Exception:
                return None
    return reel_view


async def _handle_check_bag(ctx, interaction: discord.Interaction, uid: str, uname: str, is_owner: bool):
    """Show fishing bag contents."""
    sheet = await load(uid)
    if not sheet:
        return

    total_fish, total_val, lines = get_bag_summary(sheet)
    if not lines:
        embed = discord.Embed(
            title="🐟 Fishing Bag",
            description="*Your bag is empty.*\n\nCast a line to fill it.",
            color=POND_COLOR,
        )
    else:
        embed = discord.Embed(
            title=f"🐟 Fishing Bag — {total_fish} fish (~{total_val}g)",
            description="\n".join(lines[:20]),
            color=POND_COLOR,
        )
        if len(lines) > 20:
            embed.set_footer(text=f"...and {len(lines) - 20} more species. Sell to clear the bag.")
        else:
            embed.set_footer(text="Press 'Sell All Fish' to turn your haul into gil.")

    view = FishingMenuView(ctx, uid, uname, is_owner, sheet)
    await interaction.followup.send(embed=embed, view=view)


@serialize_user_action
async def _handle_sell_catch(ctx, interaction: discord.Interaction, uid: str, uname: str, is_owner: bool):
    """Sell all fish in bag to Gregor."""
    sheet = await load(uid)
    if not sheet:
        await interaction.followup.send(embed=discord.Embed(
            description="You do not exist in Aethelgard. Type `!rpg new <Name> <Race> <Class>` to begin.",
            color=0xcc4444))
        return

    if sheet.get("location") != "tricklebrook_pond":
        await interaction.followup.send(
            embed=discord.Embed(
                description="You need to be at **Tricklebrook Pond** to sell to Gregor.",
                color=0xcc4444,
            ), view=_status_view(ctx, interaction, uid, uname, is_owner))
        return

    cha_mod = (sheet.get("stats", {}).get("cha", 10) - 10) // 2
    total_gil, fish_count, summary = sell_fishing_bag(sheet, cha_mod)

    if total_gil == 0:
        embed = discord.Embed(
            description=(
                "*Gregor glances at your empty bag.*\n\n"
                "\"Nothing to sell. Catch something first.\""
            ),
            color=0x888888,
        )
    else:
        await save(sheet)
        GREGOR_BUY_LINES = [
            "*Gregor weighs each fish with practiced hands, making small sounds of approval and disapproval.*\n\n",
            "*He inspects your catch without much expression. A few of them get a nod.*\n\n",
            "*Gregor counts coins without looking at you. That's a good sign.*\n\n",
            "*He lifts a fish by the tail, examines it, places it in the bucket.*\n\n",
        ]
        intro = GREGOR_BUY_LINES[secrets.randbelow(len(GREGOR_BUY_LINES))]
        embed = discord.Embed(
            title="💰 Catch Sold",
            description=(
                f"{intro}"
                f"**{fish_count} fish sold for {total_gil}g**\n\n"
                f"```\n{summary}\n```"
                f"\nYour gil: {sheet['gil']}g"
            ),
            color=0x2ecc71,
        )

    view = FishingMenuView(ctx, uid, uname, is_owner, sheet)
    await interaction.followup.send(embed=embed, view=view)


async def _handle_fishing_shop(ctx, interaction: discord.Interaction, uid: str, uname: str, is_owner: bool):
    """Gregor's bait and pole shop."""
    sheet = await load(uid)
    if not sheet:
        return

    embed, view = _build_fishing_shop_ui(ctx, uid, uname, is_owner, sheet)
    await interaction.followup.send(embed=embed, view=view)


def _build_fishing_shop_ui(ctx, uid: str, uname: str, is_owner: bool, sheet: dict):
    stats = sheet.setdefault("fishing_stats", {})
    current_bait = stats.get("bait", "earthworm")
    current_pole = stats.get("pole")
    if "bait_count" in stats:
        old_bt = stats.get("bait", "earthworm")
        stats.setdefault("bait_stock", {})[old_bt] = stats.pop("bait_count", 0)
    bait_count = stats.get("bait_stock", {}).get(current_bait, 0)
    current_bait_name = BAIT.get(current_bait, {}).get("name", "Earthworm")
    current_pole_name = POLES.get(current_pole, {}).get("name", "None") if current_pole else "None"
    current_bag = stats.get("bag", "woven_sack")
    bag_data = BAG_UPGRADES.get(current_bag, BAG_UPGRADES["woven_sack"])
    bag_count = sum(len(v) for v in sheet.get("fishing_bag", {}).values())

    embed = discord.Embed(
        title="🪣 Gregor's Tackle & Bait",
        description=(
            f"*The old man gestures at the box of supplies by the post.*\n"
            f"\"Take what you need. Pay first.\"\n\n"
            f"**Rod:** {current_pole_name} · **Bait:** {current_bait_name} ×{bait_count}\n"
            f"**Bag:** {bag_data['name']} ({bag_count}/{bag_data['capacity']})\n"
            f"**Your Gil:** {sheet.get('gil', 0)}g"
        ),
        color=POND_COLOR,
    )

    # Bait section
    bait_lines = []
    for k, b in BAIT.items():
        ceiling = b["rarity_ceiling"]
        equipped = "✅ " if k == current_bait else "   "
        bait_lines.append(f"{equipped}**{b['name']}** (×1 pack of 10 for {b['cost'] * 10}g) — up to {ceiling} fish\n*{b['desc']}*")
    embed.add_field(name="🪱 Bait (sold in packs of 10)", value="\n".join(bait_lines), inline=False)

    # Pole section
    pole_lines = []
    for k, p in POLES.items():
        price_str = f"{p['cost']}g"
        equipped = "✅ " if k == current_pole else "   "
        pole_lines.append(f"{equipped}**{p['name']}** ({price_str}) — {p.get('snap_chance', 5)}% break chance\n*{p['desc']}*")
    embed.add_field(name="🎣 Poles (break on use — buy replacements)", value="\n".join(pole_lines), inline=False)

    # Bag section
    bag_lines = []
    for k, bg in BAG_UPGRADES.items():
        if bg["cost"] == 0:
            price_str = "Default"
        else:
            price_str = f"{bg['cost']}g"
        equipped = "✅ " if k == current_bag else "   "
        bag_lines.append(f"{equipped}**{bg['name']}** ({price_str}) — holds {bg['capacity']} fish\n*{bg['desc']}*")
    embed.add_field(name="🐟 Bag Upgrades", value="\n".join(bag_lines), inline=False)

    view = FishingShopView(ctx, uid, uname, is_owner, sheet)
    return embed, view


async def _handle_fishing_leaderboard(ctx, interaction: discord.Interaction, uid: str, uname: str, is_owner: bool):
    """Show fishing leaderboard — world records and top anglers."""
    from utils.ttrpg.character_manager import load_all_report
    records = get_world_records()

    # Build top anglers — retain catch totals even if a character sheet is unreadable.
    scan = await load_all_report()
    uid_to_name = {
        str(s["user_id"]): s.get("character_name", "Unknown Angler")
        for s in scan.records
    }
    angler_totals = records.get("angler_totals", {})

    angler_lines = []
    medals = ["🥇", "🥈", "🥉"]
    sorted_anglers = sorted(angler_totals.items(), key=lambda x: x[1], reverse=True)[:10]
    for i, (a_uid, count) in enumerate(sorted_anglers):
        medal = medals[i] if i < 3 else f"`{i+1}.`"
        name = uid_to_name.get(a_uid, "Unknown Angler")
        angler_lines.append(f"{medal} **{name}** — {count} fish")

    # Build heaviest catches
    world_records = records.get("world_records", {})
    heaviest: list[tuple[str, float, str]] = []
    for fish_key, rec in world_records.items():
        fish = FISH.get(fish_key)
        if not fish:
            continue
        heaviest.append((fish["name"], rec["weight"], rec["holder"]))
    heaviest.sort(key=lambda x: x[1], reverse=True)
    heaviest_lines = []
    for i, (fname, weight, holder) in enumerate(heaviest[:10]):
        medal = medals[i] if i < 3 else f"`{i+1}.`"
        heaviest_lines.append(f"{medal} **{fname}** — {weight:.2f} lbs (*{holder}*)")

    # Rarest catches
    species_counts = records.get("species_totals", {})
    rarest_lines = []
    # Sort by rarity category desc, then count asc
    cat_order = {"mythic": 0, "legendary": 1, "epic": 2, "rare": 3, "uncommon": 4, "common": 5}
    rare_entries = []
    for fish_key, count in species_counts.items():
        fish = FISH.get(fish_key)
        if not fish:
            continue
        rare_entries.append((fish["name"], fish["category"], count))
    rare_entries.sort(key=lambda x: (cat_order.get(x[1], 9), x[2]))
    for fname, cat, count in rare_entries[:8]:
        cat_emoji = CATEGORY_EMOJIS.get(cat, "⚪")
        rarest_lines.append(f"{cat_emoji} **{fname}** — caught {count}×")

    embed = discord.Embed(
        title="🏆 Tricklebrook Fishing Records",
        color=POND_COLOR,
    )
    if scan.failures:
        embed.description = (
            f"⚠️ Character-name lookup is incomplete: {len(scan.failures)} "
            "character record(s) could not be read. Catch totals and records are retained."
        )
    if angler_lines:
        embed.add_field(
            name="🎣 Top Anglers (Total Catches)",
            value="\n".join(angler_lines) if angler_lines else "*No catches recorded.*",
            inline=False,
        )
    if heaviest_lines:
        embed.add_field(
            name="⚖️ Heaviest Catches (World Records)",
            value="\n".join(heaviest_lines) if heaviest_lines else "*No records yet.*",
            inline=False,
        )
    if rarest_lines:
        embed.add_field(
            name="💎 Rarest Catches",
            value="\n".join(rarest_lines) if rarest_lines else "*None recorded.*",
            inline=False,
        )

    if not (angler_lines or heaviest_lines or rarest_lines):
        embed.description = "*No records yet. Be the first to cast a line.*"
        if scan.failures:
            embed.description += (
                f"\n\n⚠️ Character-name lookup is incomplete: {len(scan.failures)} "
                "character record(s) could not be read. Catch totals and records are retained."
            )

    sheet = await load(uid)
    view = FishingMenuView(ctx, uid, uname, is_owner, sheet) if sheet else StaleSafeView()
    await interaction.followup.send(embed=embed, view=view)


# ── Fishing Shop View ─────────────────────────────────────────────────────────

class FishingShopView(StaleSafeView):
    """Buy bait packs, poles, and bag upgrades from Gregor."""

    def __init__(self, ctx, uid: str, uname: str, is_owner: bool, sheet: dict):
        super().__init__(timeout=120)
        self._ctx = ctx
        self._uid = uid
        self._uname = uname
        self._is_owner = is_owner

        stats = sheet.setdefault("fishing_stats", {})
        current_bait = stats.get("bait", "earthworm")
        current_pole = stats.get("pole")
        current_bag = stats.get("bag", "woven_sack")

        # Bait select (row 0)
        bait_options = []
        for k, b in BAIT.items():
            cost_10 = b["cost"] * 10
            bait_options.append(discord.SelectOption(
                label=f"{b['name']} ×10 ({cost_10}g)",
                value=k,
                description=b["desc"][:100],
                emoji="✅" if k == current_bait else None,
            ))
        bait_sel = discord.ui.Select(
            placeholder="🪱 Buy bait (10 per pack)...", options=bait_options, row=0
        )

        async def _buy_bait(interaction: discord.Interaction):
            if str(interaction.user.id) != self._uid:
                await interaction.response.send_message("not yours.", ephemeral=True)
                return
            await interaction.response.defer()
            chosen_bait = interaction.data["values"][0]
            bait_data = BAIT[chosen_bait]
            base_cost = bait_data["cost"] * 10
            async with await _player_lock(self._uid):
                s = await load(self._uid)
                if not s:
                    return
                cha_mod = (s.get("stats", {}).get("cha", 10) - 10) // 2
                cha_discount = min(0.10, max(0.0, cha_mod * 0.02))
                cost = max(1, int(base_cost * (1.0 - cha_discount)))
                if s.get("gil", 0) < cost:
                    await interaction.followup.send(
                        f"Not enough gil. {bait_data['name']} ×10 costs {cost}g. You have {s.get('gil',0)}g.",
                        ephemeral=True,
                    )
                    return
                s["gil"] -= cost
                fs = s.setdefault("fishing_stats", {})
                if "bait_count" in fs:
                    old_bait = fs.get("bait", "earthworm")
                    fs.setdefault("bait_stock", {})[old_bait] = fs.pop("bait_count", 0)
                # Don't switch active bait on purchase — player uses Switch Bait button
                bait_stock = fs.setdefault("bait_stock", {})
                bait_stock[chosen_bait] = bait_stock.get(chosen_bait, 0) + 10
                await save(s)
            total_active_bait = fs["bait_stock"][chosen_bait]
            await interaction.followup.send(
                embed=discord.Embed(
                    description=(
                        f"*Gregor hands over a pack of {bait_data['name']}.*\n\n"
                        f"✅ **{bait_data['name']} ×10** purchased for **{cost}g**.\n"
                        f"Bait count: {total_active_bait}. Gil: {s['gil']}g"
                    ),
                    color=0x2ecc71,
                ), view=FishingMenuView(self._ctx, self._uid, self._uname, self._is_owner, s))

        bait_sel.callback = _buy_bait
        self.add_item(bait_sel)

        # Pole select (row 1) — all poles cost gil
        pole_options = []
        for k, p in POLES.items():
            label = f"{p['name']} ({p['cost']}g)"
            pole_options.append(discord.SelectOption(
                label=label[:100],
                value=k,
                description=f"{p.get('snap_chance', 5)}% break · {p['desc'][:80]}",
                emoji="✅" if k == current_pole else None,
            ))
        pole_sel = discord.ui.Select(
            placeholder="🎣 Buy a pole...", options=pole_options, row=1
        )

        async def _buy_pole(interaction: discord.Interaction):
            if str(interaction.user.id) != self._uid:
                await interaction.response.send_message("not yours.", ephemeral=True)
                return
            await interaction.response.defer()
            chosen_pole = interaction.data["values"][0]
            pole_data = POLES[chosen_pole]
            base_cost = pole_data["cost"]
            async with await _player_lock(self._uid):
                s = await load(self._uid)
                if not s:
                    return
                cha_mod = (s.get("stats", {}).get("cha", 10) - 10) // 2
                cha_discount = min(0.10, max(0.0, cha_mod * 0.02))
                cost = max(1, int(base_cost * (1.0 - cha_discount)))
                if s.get("gil", 0) < cost:
                    await interaction.followup.send(
                        f"Not enough gil. {pole_data['name']} costs {cost}g.",
                        ephemeral=True,
                    )
                    return
                s["gil"] -= cost
                fs = s.setdefault("fishing_stats", {})
                fs["pole"] = chosen_pole
                await save(s)
            await interaction.followup.send(
                embed=discord.Embed(
                    description=(
                        f"*Gregor tests the flex of the rod once before handing it over.*\n\n"
                        f"🎣 **{pole_data['name']}** purchased and equipped.\n"
                        f"*{pole_data['desc']}*\n"
                        f"Gil: {s['gil']}g"
                    ),
                    color=0x2ecc71,
                ), view=FishingMenuView(self._ctx, self._uid, self._uname, self._is_owner, s))

        pole_sel.callback = _buy_pole
        self.add_item(pole_sel)

        # Bag upgrade select (row 2)
        bag_options = []
        for k, bg in BAG_UPGRADES.items():
            if bg["cost"] == 0:
                label = f"{bg['name']} (Default)"
            else:
                label = f"{bg['name']} ({bg['cost']}g)"
            bag_options.append(discord.SelectOption(
                label=f"{label} — {bg['capacity']} fish"[:100],
                value=k,
                description=bg["desc"][:100],
                emoji="✅" if k == current_bag else None,
            ))
        bag_sel = discord.ui.Select(
            placeholder="🐟 Upgrade fishing bag...", options=bag_options, row=2
        )

        async def _buy_bag(interaction: discord.Interaction):
            if str(interaction.user.id) != self._uid:
                await interaction.response.send_message("not yours.", ephemeral=True)
                return
            await interaction.response.defer()
            chosen_bag = interaction.data["values"][0]
            bag_info = BAG_UPGRADES[chosen_bag]
            cost = bag_info["cost"]
            async with await _player_lock(self._uid):
                s = await load(self._uid)
                if not s:
                    return
                fs = s.setdefault("fishing_stats", {})
                cur_bag_key = fs.get("bag", "woven_sack")
                # Prevent downgrading
                cur_bag_cap = BAG_UPGRADES.get(cur_bag_key, BAG_UPGRADES["woven_sack"])["capacity"]
                if bag_info["capacity"] <= cur_bag_cap:
                    await interaction.followup.send(
                        f"You already have a **{BAG_UPGRADES[cur_bag_key]['name']}** ({cur_bag_cap} capacity). That's the same or better.",
                        ephemeral=True,
                    )
                    return
                cha_mod = (s.get("stats", {}).get("cha", 10) - 10) // 2
                cha_discount = min(0.10, max(0.0, cha_mod * 0.02))
                cost = max(1, int(cost * (1.0 - cha_discount))) if cost > 0 else 0
                if cost > 0 and s.get("gil", 0) < cost:
                    await interaction.followup.send(
                        f"Not enough gil. {bag_info['name']} costs {cost}g.",
                        ephemeral=True,
                    )
                    return
                if cost > 0:
                    s["gil"] -= cost
                fs["bag"] = chosen_bag
                await save(s)
            await interaction.followup.send(
                embed=discord.Embed(
                    description=(
                        f"*Gregor nods approvingly at the upgrade.*\n\n"
                        f"🐟 **{bag_info['name']}** — now holds {bag_info['capacity']} fish.\n"
                        f"*{bag_info['desc']}*"
                        + (f"\nGil: {s['gil']}g" if cost > 0 else "")
                    ),
                    color=0x2ecc71,
                ), view=FishingMenuView(self._ctx, self._uid, self._uname, self._is_owner, s))

        bag_sel.callback = _buy_bag
        self.add_item(bag_sel)

        # Sell All button (row 3)
        sell_btn = discord.ui.Button(
            label="💰 Sell All Fish", style=discord.ButtonStyle.green, row=3
        )

        async def _sell_cb(interaction: discord.Interaction):
            if str(interaction.user.id) != self._uid:
                await interaction.response.send_message("not yours.", ephemeral=True)
                return
            await interaction.response.defer()
            await _handle_sell_catch(self._ctx, interaction, self._uid, self._uname, self._is_owner)

        sell_btn.callback = _sell_cb
        self.add_item(sell_btn)


# ── Main entry points for rpg_handler.py dispatch ────────────────────────────

async def handle_fish_command(ctx, msg, send, rest, uid, uname, is_owner):
    """
    Entry for !rpg fish command.
    Routes to the fishing menu if at the pond, otherwise gives directions.
    """
    sheet = await load(uid)
    if not sheet:
        await msg.channel.send(embed=discord.Embed(
            description="No character found. Create one with `!rpg new`.",
            color=0xcc4444,
        ))
        return

    if sheet.get("location") != "tricklebrook_pond":
        await msg.channel.send(embed=discord.Embed(
            title="🎣 Tricklebrook Pond",
            description=(
                "The pond is east of the Housing District.\n\n"
                "`!rpg go tricklebrook_pond` to travel there."
            ),
            color=POND_COLOR,
        ))
        return

    await _show_fishing_menu(ctx, msg.channel, uid, uname, is_owner, sheet)


async def handle_fish_shop_command(ctx, msg, send, rest, uid, uname, is_owner):
    """Entry Point for Gregor's Shop from RPG UI buttons or !rpg fish shop."""
    sheet = await load(uid)
    if not sheet:
        from utils.ttrpg.rpg_views import no_character
        return await no_character(msg)
    if sheet.get("location") != "tricklebrook_pond":
        await msg.channel.send(embed=notice(
            "Gregor's stall is at Tricklebrook Pond. `!rpg go tricklebrook_pond`", error=True))
        return
    embed, view = _build_fishing_shop_ui(ctx, uid, uname, is_owner, sheet)
    await msg.channel.send(embed=embed, view=view)


def grant_starter_kit(stats: dict) -> bool:
    """The first-time pole, bag and five worms. Returns whether it was granted.

    Gregor's shop sells bait from anywhere, so a player's first look at the
    menu can come after they have bought some; the gift adds to the stock and
    keeps whatever they already chose instead of replacing it."""
    if "pole" in stats:
        return False
    stats["pole"] = "birchwood_rod"
    stats.setdefault("bait", "earthworm")
    stock = stats.setdefault("bait_stock", {})
    stock["earthworm"] = int(stock.get("earthworm", 0) or 0) + 5
    stats.setdefault("bag", "woven_sack")
    return True


async def _show_fishing_menu(ctx, channel, uid: str, uname: str, is_owner: bool, sheet: dict):
    """Send the fishing HUD to the channel."""
    stats = sheet.setdefault("fishing_stats", {})
    if grant_starter_kit(stats):
        await save(sheet)

    pole_key = stats.get("pole")
    pole_name = POLES.get(pole_key, {}).get("name", "None") if pole_key else "None"
    cur_bt = stats.get("bait", "earthworm")
    if "bait_count" in stats:
        stats.setdefault("bait_stock", {})[cur_bt] = stats.pop("bait_count", 0)
        await save(sheet)
    bait_name = BAIT.get(cur_bt, {}).get("name", "Earthworm")
    bait_stock_all = stats.get("bait_stock", {})
    bait_count = bait_stock_all.get(cur_bt, 0)
    # Build summary of all owned bait types
    other_bait = [f"{BAIT[k]['name']}×{v}" for k, v in bait_stock_all.items() if k != cur_bt and v > 0 and k in BAIT]
    bait_summary = f"{bait_name} (×{bait_count})"
    if other_bait:
        bait_summary += f" · Also: {', '.join(other_bait)}"

    bag_count = sum(len(v) for v in sheet.get("fishing_bag", {}).values())
    bag_key = stats.get("bag", "woven_sack")
    bag_data = BAG_UPGRADES.get(bag_key, BAG_UPGRADES["woven_sack"])

    season = get_season()
    hour = datetime.now().hour
    time_of_day = get_time_of_day(hour)

    TIME_FLAVOR = {
        "dawn":      "The mist is low on the water. The best hour.",
        "morning":   "Clear morning light. Good for surface fishing.",
        "midday":    "The sun is overhead. Fish are deep.",
        "afternoon": "The light slants golden. Fish are starting to move.",
        "evening":   "The dusk cools the water. Rare things stir.",
        "night":     "Dark. The water is black. Something is always moving at night.",
    }

    embed = discord.Embed(
        title="🎣 Tricklebrook Pond",
        description=(
            f"*{TIME_FLAVOR.get(time_of_day, 'The pond is quiet.')}*\n\n"
            f"**Pole:** {pole_name}\n"
            f"**Bait:** {bait_summary}\n"
            f"**Bag:** {bag_count}/{bag_data['capacity']} fish\n"
            f"**Season:** {season.title()} · **Time:** {time_of_day.title()}"
        ),
        color=POND_COLOR,
    )
    embed.set_footer(text="Old Gregor sits nearby, not talking. That's normal.")

    view = FishingMenuView(ctx, uid, uname, is_owner, sheet)
    await channel.send(embed=embed, view=view)
