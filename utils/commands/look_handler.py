"""!look: Kaia takes a picture with the webcam and says what she sees.

Owner only: the camera looks into somebody's home. `!look` alone asks what is
going on in the room; `!look <words>` asks her that instead. She sees the
photo; it goes out under her reply only where `kaia_webcam.shows_photo` allows
(a DM, or a server channel with webcam.photo_in_channels on), and is not kept
anywhere else.
"""
from __future__ import annotations

import io
import time

import discord

from utils.commands.embed_style import notice
from utils.infrastructure.logging.kaia_logger import log_action, log_warning

#: What `!look` with no words asks.
PLAIN_LOOK = "what's going on in the room right now?"
#: The box her reply goes out in.
LOOK_TITLE = "📷 a look around"


def _question(content: str) -> str:
    parts = (content or "").strip().split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


async def handle_look_command(ctx, msg):
    is_owner = ctx.config.is_owner(msg.author.name, msg.author.display_name, str(msg.author.id))
    if not is_owner:
        await msg.channel.send(embed=notice("you aren't my architect. restricted.", error=True))
        return

    from utils.core import kaia_webcam, private_turn
    if not kaia_webcam.enabled():
        await msg.channel.send(embed=notice("the webcam is switched off (`webcam.enabled` in config).",
                                            error=True))
        return

    log_action(f"!look requested by {msg.author.display_name}")
    typed = _question(msg.content)
    async with msg.channel.typing():
        try:
            frame = await kaia_webcam.capture()
        except kaia_webcam.CameraError as e:
            log_warning(f"[webcam] !look: {e}")
            await msg.channel.send(embed=notice(f"couldn't take a picture: {e}", error=True))
            return
        text = await kaia_webcam.look(ctx, frame, typed or PLAIN_LOOK,
                                      author_name=msg.author.display_name or msg.author.name,
                                      author_id=msg.author.id, platform="look")

    shown = kaia_webcam.shows_photo(msg.channel)
    photo = {"file": discord.File(io.BytesIO(frame), filename=kaia_webcam.PHOTO_NAME)} if shown else {}
    if not text:
        # The picture was taken; say that nothing came of looking at it.
        embed = kaia_webcam.embed_for("took the picture, but couldn't put anything about it into words.",
                                      LOOK_TITLE, shown)
        await msg.channel.send(embed=embed, **photo)
        return
    await msg.channel.send(embed=kaia_webcam.embed_for(text, LOOK_TITLE, shown), **photo)

    # In the channel's history, so a follow-up about the picture has her
    # answer to go on; a DM's turns are marked private and leave no trace in
    # her day.
    private = private_turn.active()
    try:
        bot_state = getattr(ctx, "bot_state", None)
        if bot_state is not None:
            mark = {"private": True} if private else {}
            author = msg.author.display_name or msg.author.name
            bot_state.append_channel_turns(msg.channel.id, [
                {"role": "user", "content": f"{author}: {msg.content.strip()}", "timestamp": time.time(), **mark},
                {"role": "assistant", "content": text, "timestamp": time.time(), **mark},
            ], maxlen=ctx.config.max_memory_messages)
    except Exception as e:
        log_warning(f"[webcam] !look not added to the channel's history: {e}")
    if not private:
        kaia_webcam.remember_look()
