#!/usr/bin/env python3
"""Sign Kaia's Twitch account in for chat, once: a device code, no password.

    venv/bin/python3 tools/maintenance/twitch_login.py

It needs the client ID of an app registered at dev.twitch.tv/console, in
TWITCH_CLIENT_ID in .env or `twitch.client_id` in config. The app's fields:

    OAuth Redirect URLs   "https://localhost"
    Category              "Chat Bot"
    Client Type           "Public"
 It prints a code and a link; open the link in a
browser signed in to Twitch as her, check the code and press Authorize. The
token is saved under memory/twitch/ (readable by its owner only) and the bot
refreshes it from then on. Run it again if the bot logs that the token was
refused, or after 30 days with the bot off (a refresh token not used for that
long expires).

`--check` says whether a token is saved, whose it is and whether Twitch still
takes it, without signing in.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


async def login(cid: str) -> int:
    import aiohttp
    from utils.social import kaia_twitch as T
    scopes = " ".join(T.SCOPES)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as http:
        async with http.post(f"{T.ID_URL}/device", data={"client_id": cid, "scopes": scopes}) as r:
            start = await T._json(r)
            if r.status != 200 or "device_code" not in start:
                print(f"Twitch refused the sign-in ({r.status}): {start.get('message', '')}", file=sys.stderr)
                print('Check the client ID, and that the app\'s Client Type is "Public"', file=sys.stderr)
                return 1
        print(f"\nOpen this link in a browser signed in to Twitch as Kaia:\n\n    {start['verification_uri']}\n\n"
              f"Check the code it shows is:\n\n    {start['user_code']}\n\nthen press Authorize.\n")
        deadline = time.time() + float(start.get("expires_in") or 1800)
        gap = max(1.0, float(start.get("interval") or 5))
        while time.time() < deadline:
            await asyncio.sleep(gap)
            async with http.post(f"{T.ID_URL}/token", data={
                    "client_id": cid, "scopes": scopes, "device_code": start["device_code"],
                    "grant_type": DEVICE_GRANT}) as r:
                answer = await T._json(r)
            if r.status == 200 and "access_token" in answer:
                break
            why = str(answer.get("message") or "")
            if why == "authorization_pending":
                continue
            if why == "slow_down":
                gap += 5
                continue
            print(f"Not signed in ({r.status}): {why or 'no answer'}", file=sys.stderr)
            return 1
        else:
            print("The code expired before it was authorised: run this again.", file=sys.stderr)
            return 1
        twitch = T.Twitch(http, cid, T._with_expiry(answer))
        try:
            await twitch.validate()
        except T.TwitchError as e:
            print(f"Signed in, but Twitch would not confirm the token: {e}", file=sys.stderr)
            return 1
        T.save_token(twitch.token)
    print(f"Signed in as {twitch.login}. Token saved to {T.token_path()}.")
    print("Set twitch.enabled: true and twitch.channel in config/kaia.yaml, then restart the bot.")
    return 0


async def check(cid: str) -> int:
    import aiohttp
    from utils.social import kaia_twitch as T
    token = T.load_token()
    if not token:
        print(f"No token at {T.token_path()}: run this without --check.")
        return 1
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as http:
        twitch = T.Twitch(http, cid, token)
        try:
            await twitch.validate()
        except T.TwitchError as e:
            print(f"The saved token is not usable: {e}", file=sys.stderr)
            return 1
    left = (float(twitch.token.get("expires_at") or 0) - time.time()) / 60
    print(f"Token for {twitch.login} ({twitch.user_id}), good for {left:.0f} more minutes; the bot refreshes it.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="check the saved token instead of signing in")
    args = ap.parse_args(argv)
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    except ImportError:
        pass
    from utils.social import kaia_twitch as T
    cid = T.client_id()
    if not cid:
        print("No client ID. Register an app at https://dev.twitch.tv/console with these fields:\n"
              '    OAuth Redirect URLs   "https://localhost"\n'
              '    Category              "Chat Bot"\n'
              '    Client Type           "Public"\n'
              "then put its client ID in .env as TWITCH_CLIENT_ID=<the ID>", file=sys.stderr)
        return 2
    return asyncio.run(check(cid) if args.check else login(cid))


if __name__ == "__main__":
    sys.exit(main())
