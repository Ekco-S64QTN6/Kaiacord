"""A press on a !help or !nightshift panel sent before a restart is answered after
it, through discord.py's own dispatch: a new bot has never seen the message."""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
import pytest
from discord.ext import commands

from utils.commands import help_handler, nightshift, registry  # noqa: F401  (registry imports every handler)
from utils.commands.panels import keep_panels

BUTTON = discord.ComponentType.button.value
CTX = NS(config=NS(is_owner=lambda name, display, uid: name == "ekco"))


def _press(custom_id, user="ekco"):
    return NS(user=NS(name=user, display_name=user, id=1), guild=NS(id=1), channel=NS(), message=NS(id=555),
              data={"custom_id": custom_id, "component_type": BUTTON}, custom_id=custom_id, extras={}, _state=None,
              response=NS(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock(), is_done=lambda: True),
              followup=NS(send=AsyncMock()))


async def _pressed(*presses):
    """Each press, delivered to a bot that has just started."""
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
    keep_panels(bot, CTX)
    for press in presses:
        bot._connection._view_store.dispatch_view(BUTTON, press.custom_id, press)
    await asyncio.sleep(0.05)


def _ids(view):
    return [b.custom_id for b in view.children]


def test_every_button_that_was_ever_sent_is_answered():
    async def go():
        sent = set()
        for owner in (True, False):
            for page in [help_handler.HOME] + help_handler.sections(owner):
                sent |= set(_ids(help_handler.help_view(CTX, owner, page)))
        presses = [_press(i) for i in sorted(sent)]
        await _pressed(*presses)
        return presses
    presses = asyncio.run(go())
    assert len(presses) >= 9
    for p in presses:
        assert p.response.edit_message.await_count + p.response.send_message.await_count == 1, p.custom_id


def test_a_night_shift_button_runs_its_own_command():
    ran = []
    fakes = {k: AsyncMock(side_effect=lambda ctx, msg, _k=k: ran.append((_k, msg.content))) for k in nightshift._handlers()}

    async def go():
        with patch.object(nightshift, "_handlers", return_value=fakes):
            await _pressed(_press("nightshift:!iss"), _press("nightshift:!radio off"))
    asyncio.run(go())
    assert ran == [("iss", "!iss"), ("radio", "!radio off")]


def test_admin_stays_closed_to_others_after_a_restart():
    press = _press("help:admin", user="someone")
    asyncio.run(_pressed(press))
    embed = press.response.send_message.await_args.kwargs["embed"]
    assert "owners" in embed.description and press.response.send_message.await_args.kwargs["ephemeral"]


@pytest.mark.parametrize("make", [lambda: help_handler.help_view(CTX, True, help_handler.RADIO),
                                  lambda: nightshift.panel_view(CTX)])
def test_the_ids_are_fixed_and_all_different(make):
    async def go():
        return _ids(make()), _ids(make()), make().is_persistent()
    first, second, persistent = asyncio.run(go())
    assert first == second and len(set(first)) == len(first) and persistent
