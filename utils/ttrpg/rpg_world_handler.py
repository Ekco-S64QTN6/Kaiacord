"""World-information commands for Aethelgard.

The command/view interfaces stay stable in rpg_core_handler.py; this module
owns the seasonal calendar, deterministic weather, and tavern-rumor responses.
"""
import discord

from utils.social.kaia_social_responder import load_persona_async
from utils.ttrpg.character_manager import load
from utils.ttrpg.rpg_views import _make_status_view
from utils.ttrpg.storyteller import tell


async def _handle_rumor(ctx, msg, send, rest, uid, uname, is_owner):
    from utils.ttrpg.rpg_prompt_builder import build_rumor_prompt
    
    sheet = await load(uid)
    if sheet and sheet.get("location") != "stone_hearth":
        return await msg.channel.send(embed=discord.Embed(description="You must be at the Stone Hearth to hear rumors. (`!rpg go stone_hearth`)", color=0xcc4444))
        
    prompt = build_rumor_prompt()
    persona = await load_persona_async()
    messages = [
        {"role": "system", "content": f"{persona}\n\n{prompt}"},
        {"role": "user", "content": "I sit at the bar. What are people talking about?"}
    ]
    
    async with msg.channel.typing():
        rumor = await tell(ctx, messages, task="rpg_rumor", num_predict=100, temperature=0.95, timeout=30.0)
    embed = discord.Embed(
        title="🗣️ Rumor Heard",
        description=f"*{rumor or 'The tavern is too loud to hear anything. Try again in a moment.'}*",
        color=0x888888
    )
    await msg.channel.send(embed=embed, view=_make_status_view(ctx, msg, uid, uname, is_owner))


async def _handle_calendar(ctx, msg, send, rest, uid, uname, is_owner):
    from utils.ttrpg.calendar import get_today_summary, SPECIAL_DAYS
    from datetime import date

    summary = get_today_summary()
    season = summary["season"]
    special = summary["special_day"]

    # Build upcoming events (next 14 days)
    today = date.today()
    upcoming = []
    for i in range(1, 15):
        from datetime import timedelta
        check = today + timedelta(days=i)
        day_data = SPECIAL_DAYS.get((check.month, check.day))
        if day_data:
            upcoming.append(f"**{check.strftime('%b %d')}** — {day_data['name']}")

    color_map = {
        "spring": 0x88cc88,
        "summer": 0xf5c842,
        "autumn": 0xd4703c,
        "winter": 0x88aacc,
    }

    embed = discord.Embed(
        title=f"{summary['season_emoji']} {summary['season_name']} — {summary['date']}",
        description=f"*{summary['season_flavor']}*",
        color=color_map[season]
    )

    if special:
        embed.add_field(
            name=f"✨ {special['name']}",
            value=f"{special['desc']}\n\n**Today's effect:** {special.get('buff_desc', 'None')}",
            inline=False
        )
    else:
        embed.add_field(
            name="Today",
            value="An ordinary day. The Whisperwood does not care about ordinary days.",
            inline=False
        )

    if upcoming:
        embed.add_field(
            name="Upcoming",
            value="\n".join(upcoming[:5]),
            inline=False
        )

    embed.set_footer(text="!rpg calendar — updated daily at dawn")
    view = _make_status_view(ctx, msg, uid, uname, is_owner)
    await msg.channel.send(embed=embed, view=view)


async def _handle_weather(ctx, msg, send, rest, uid, uname, is_owner):
    """!rpg weather — check today's deterministic weather conditions."""
    from utils.ttrpg.calendar import get_weather, get_today_summary

    weather = get_weather()
    summary = get_today_summary()

    color_map = {
        "clear":        0xf5c842,
        "overcast":     0x9aabb5,
        "rain":         0x5b8fa8,
        "storm":        0x4a4a7a,
        "fog":          0xb0b8bb,
        "hot":          0xe8742a,
        "drought_wind": 0xd4a030,
        "snow":         0xc8ddf0,
        "blizzard":     0x8aaac8,
        "frost":        0x88ccee,
        "wind":         0xa0b8c0,
    }

    desc_lines = [f"*{weather['desc']}*"]

    effect = weather.get("effect")
    if effect:
        desc_lines.append(f"\n⚠️ **Today:** {effect['desc']}")

    embed = discord.Embed(
        title=f"{weather['emoji']} {weather['name']} — {summary['date']}",
        description="\n".join(desc_lines),
        color=color_map.get(weather["key"], 0x888888)
    )
    embed.set_footer(text=f"{summary['season_name']} · Weather changes at dawn")
    view = _make_status_view(ctx, msg, uid, uname, is_owner)
    await msg.channel.send(embed=embed, view=view)
