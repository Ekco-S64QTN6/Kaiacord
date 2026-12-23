"""Panels whose buttons still work after she restarts.

Discord keeps a message's buttons for good; what answers a press lives in the
bot's memory and is gone with a restart. A button with a fixed `custom_id` can be
answered by a view registered at start-up in place of the one it was sent with.
Only a panel that holds nothing about the person or the moment belongs here: a
game's card carries whose turn it was, and is asked for again instead.
"""
from __future__ import annotations

from utils.infrastructure.logging.kaia_logger import log_debug, log_error


def keep_panels(bot, ctx) -> int:
    """Register `!help` and `!nightshift` for presses on messages from before this
    start. Called once, on the running loop. Returns how many buttons answer."""
    from utils.commands.help_handler import RADIO, help_view
    from utils.commands.nightshift import panel_view
    answered = 0
    # The owner's help on the radio page is the one holding every button help has.
    for name, make in (("!help", lambda: help_view(ctx, True, RADIO)), ("!nightshift", lambda: panel_view(ctx))):
        try:
            view = make()
            bot.add_view(view)
            answered += len(view.children)
        except Exception as e:
            log_error(f"[panels] buttons on an older {name} won't answer: {type(e).__name__}: {e}")
    log_debug(f"[panels] {answered} buttons answer on panels sent before this start")
    return answered
