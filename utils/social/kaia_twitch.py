"""Kaia in a Twitch channel's chat: she reads it and answers whoever names her.

Chat comes in over EventSub (`channel.chat.message`, a WebSocket) and goes out
through the Send Chat Message API, both as her own account, with a user token
from Twitch's device-code login (`tools/maintenance/twitch_login.py`): a code
typed at twitch.tv/activate in a browser signed in as her, and no password or
browser cookie anywhere. The token is kept under `memory/twitch/` and refreshed
before it runs out.

She answers only a message that names her (her login, @ or not, or "Kaia" as a
word), never her own, never a command for another bot ("!…"), each person at
most once a `cooldown_s`, nobody more often than `gap_s`, and no more than
`max_per_hour` in an hour. What she says comes from the same pipeline as
Discord (one Kaia everywhere): the message goes in as a turn from that person,
in a conversation that is the channel's chat. Behind `twitch.enabled`, which
must be a literal True: credentials alone do nothing.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from utils.infrastructure.logging.kaia_logger import log_action, log_info, log_warning

ID_URL = "https://id.twitch.tv/oauth2"
API_URL = "https://api.twitch.tv/helix"
EVENTSUB_URL = "wss://eventsub.wss.twitch.tv/ws"
PLATFORM = "twitch"
#: What her token may do: read chat as her, send chat as her, and be a bot.
SCOPES = ("user:read:chat", "user:write:chat", "user:bot")
#: Twitch's limit on one chat message; hers are cut at a sentence before it.
MAX_CHARS = 450
#: A token is refreshed this long before Twitch says it expires.
REFRESH_EARLY_S = 600
#: Twitch asks apps to validate a user token at least once an hour.
VALIDATE_EVERY_S = 3600
#: Waits between reconnects, longest last.
BACKOFF_S = (2, 5, 15, 30, 60, 120)
#: A connection that lasted this long had worked: the next drop starts the
#: backoff over, or a week of ordinary drops ends in two-minute gaps for good.
SETTLED_S = 120.0
#: One API call's limit. The WebSocket has none: it is read with its own timeout.
REQUEST_S = 30


def token_path() -> Path:
    from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
    return Path(telemetry_path("memory/twitch/token.json"))


def client_id() -> str:
    """The registered app's client ID: TWITCH_CLIENT_ID, else twitch.client_id."""
    cid = (os.getenv("TWITCH_CLIENT_ID") or "").strip()
    if cid:
        return cid
    try:
        from utils.infrastructure.system.yaml_config import config
        return str(config.get("twitch.client_id", "") or "").strip()
    except Exception:
        return ""


def load_token() -> Optional[dict]:
    try:
        tok = json.loads(token_path().read_text(encoding="utf-8"))
        return tok if isinstance(tok, dict) and tok.get("access_token") else None
    except (OSError, ValueError):
        return None


def save_token(tok: dict) -> None:
    """Written whole and readable by its owner only."""
    from utils.core.atomic_write import write_secret
    path = token_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    write_secret(path, json.dumps(tok, indent=1))


def _with_expiry(answer: dict, scopes=SCOPES) -> dict:
    return {"access_token": answer["access_token"], "refresh_token": answer.get("refresh_token", ""),
            "expires_at": time.time() + float(answer.get("expires_in") or 0),
            "scopes": list(answer.get("scope") or scopes)}


# ── Who she answers ──────────────────────────────────────────────────


def names_her(text: str, login: str) -> bool:
    """Whether a chat message speaks to her: her login (with or without @) or
    "Kaia" as a word."""
    t = text or ""
    words = [re.escape(login)] if login else []
    words.append("kaia")
    return re.search(r"(?<![\w@])@?(?:" + "|".join(words) + r")\b", t, flags=re.I) is not None


def without_address(text: str, login: str) -> str:
    """The message without a leading @her: what she is being told."""
    if not login:
        return (text or "").strip()
    return re.sub(rf"^\s*@?{re.escape(login)}\b[,:]?\s*", "", text or "", flags=re.I).strip() or (text or "").strip()


def one_line(text: str, limit: int = MAX_CHARS) -> str:
    """Her reply as one chat line: no newlines, no code fences, ending on a
    sentence within the limit."""
    from utils.social.social_response_generator import whole_sentences
    t = re.sub(r"`{3}[a-z]*", "", text or "")
    t = re.sub(r"\s*\n+\s*", " ", t).strip()
    return whole_sentences(t, limit)


class Pace:
    """When she may answer: per person, between any two, and per hour."""

    def __init__(self, cooldown_s: float = 30.0, gap_s: float = 6.0, max_per_hour: int = 40,
                 clock: Callable[[], float] = time.time):
        self.cooldown_s, self.gap_s, self.max_per_hour = float(cooldown_s), float(gap_s), int(max_per_hour)
        self.clock = clock
        self._last: dict = {}
        self._sent: deque = deque()

    def why_not(self, who: str) -> str:
        now = self.clock()
        while self._sent and now - self._sent[0] > 3600:
            self._sent.popleft()
        if len(self._sent) >= self.max_per_hour:
            return f"{self.max_per_hour} replies in the last hour"
        if self._sent and now - self._sent[-1] < self.gap_s:
            return "answered someone a moment ago"
        last = self._last.get(who)
        if last is not None and now - last < self.cooldown_s:
            return f"answered {who} {now - last:.0f} s ago"
        return ""

    def spoke(self, who: str) -> None:
        now = self.clock()
        self._last[who] = now
        self._sent.append(now)


# ── Twitch ───────────────────────────────────────────────────────────


class TwitchError(RuntimeError):
    """Twitch did not do what was asked. It may the next time."""


class SignInAgain(TwitchError):
    """The token itself is refused: nothing helps but twitch_login.py."""

    def __init__(self, why: str):
        super().__init__(f"{why}: run twitch_login.py again")


class NoSuchChannel(TwitchError):
    """The channel she was asked to sit in does not exist."""


#: What Twitch answers when the token or the app is wrong. Anything else is Twitch's own trouble.
REFUSED = (400, 401, 403)


class Dropped(RuntimeError):
    """The chat connection ended. Twitch closes one now and then; it is reopened."""


async def next_message(ws, timeout: float) -> dict:
    """The next message on the socket, or `Dropped` with why there is none."""
    from aiohttp import WSMsgType
    frame = await ws.receive(timeout=timeout)
    if frame.type is WSMsgType.TEXT:
        return json.loads(frame.data)
    if frame.type is WSMsgType.ERROR:
        raise Dropped(f"socket error: {type(ws.exception()).__name__}")
    raise Dropped(f"closed by Twitch (code {ws.close_code})")


async def _json(r) -> dict:
    """A response's JSON object, or {} for an empty or non-JSON body."""
    try:
        body = await r.json(content_type=None)
    except (ValueError, TypeError):
        return {}
    return body if isinstance(body, dict) else {}


class Twitch:
    """Her account on Twitch: the token, the API calls the chat needs."""

    def __init__(self, http, cid: str, token: dict, save: Callable[[dict], None] = save_token,
                 request_timeout: Any = None):
        self.http, self.cid, self.token, self._save = http, cid, dict(token), save
        self.user_id = str(token.get("user_id") or "")
        self.login = str(token.get("login") or "")
        self._validated = 0.0
        self._kw = {"timeout": request_timeout} if request_timeout is not None else {}

    def _headers(self) -> dict:
        return {"Client-Id": self.cid, "Authorization": f"Bearer {self.token['access_token']}"}

    async def refresh(self) -> None:
        if not self.token.get("refresh_token"):
            raise SignInAgain("the token has expired and has no refresh token")
        async with self.http.post(f"{ID_URL}/token", data={
                "client_id": self.cid, "grant_type": "refresh_token",
                "refresh_token": self.token["refresh_token"]}, **self._kw) as r:
            answer = await _json(r)
            if r.status in REFUSED:
                raise SignInAgain(f"refresh refused ({r.status}) {answer.get('message', '')}".rstrip())
            if r.status != 200 or "access_token" not in answer:
                raise TwitchError(f"token not refreshed ({r.status}): {answer.get('message', '')}")
        self.token.update(_with_expiry(answer, self.token.get("scopes") or SCOPES))
        self._save(self.token)
        log_info("[twitch] token refreshed")

    async def validate(self) -> None:
        """Who the token is for, checked against Twitch (and hourly after)."""
        if time.time() > float(self.token.get("expires_at") or 0) - REFRESH_EARLY_S:
            await self.refresh()
        for again in (True, False):
            async with self.http.get(f"{ID_URL}/validate", **self._kw,
                                     headers={"Authorization": f"OAuth {self.token['access_token']}"}) as r:
                status, info = r.status, await _json(r)
            if status == 401 and again:
                await self.refresh()
                continue
            break
        if status in REFUSED:
            raise SignInAgain(f"token not valid ({status}) {info.get('message', '')}".rstrip())
        if status != 200:
            raise TwitchError(f"token not checked ({status}): {info.get('message', '')}")
        missing = [s for s in SCOPES if s not in (info.get("scopes") or [])]
        if missing:
            raise SignInAgain(f"the token lacks {', '.join(missing)}")
        self.user_id, self.login = str(info["user_id"]), str(info["login"])
        if self.token.get("user_id") != self.user_id or self.token.get("login") != self.login:
            self.token.update(user_id=self.user_id, login=self.login)
            self._save(self.token)
        self._validated = time.time()

    async def call(self, method: str, path: str, **kw) -> tuple[int, dict]:
        status, body = 0, {}
        for again in (True, False):
            async with self.http.request(method, f"{API_URL}/{path}", headers=self._headers(),
                                         **self._kw, **kw) as r:
                status, body = r.status, await _json(r)
            if status == 401 and again:
                await self.refresh()
                continue
            break
        return status, body

    async def user_id_of(self, login: str) -> str:
        status, body = await self.call("GET", "users", params={"login": login})
        rows = body.get("data") or []
        if status != 200:
            raise TwitchError(f"could not look up {login!r} ({status}): {body.get('message', '')}")
        if not rows:
            raise NoSuchChannel(f"no Twitch user called {login!r}")
        return str(rows[0]["id"])

    async def subscribe_chat(self, session_id: str, broadcaster_id: str) -> None:
        status, body = await self.call("POST", "eventsub/subscriptions", json={
            "type": "channel.chat.message", "version": "1",
            "condition": {"broadcaster_user_id": broadcaster_id, "user_id": self.user_id},
            "transport": {"method": "websocket", "session_id": session_id}})
        if status not in (200, 202):
            raise TwitchError(f"chat subscription refused ({status}): {body.get('message', '')}")

    async def send(self, broadcaster_id: str, text: str, reply_to: str = "") -> bool:
        payload = {"broadcaster_id": broadcaster_id, "sender_id": self.user_id, "message": text}
        if reply_to:
            payload["reply_parent_message_id"] = reply_to
        status, body = await self.call("POST", "chat/messages", json=payload)
        rows = body.get("data") or [{}]
        if status != 200 or not rows[0].get("is_sent"):
            drop = (rows[0].get("drop_reason") or {}).get("message", "") or body.get("message", "")
            log_warning(f"[twitch] reply not sent ({status}): {drop}")
            return False
        return True


# ── The chat ─────────────────────────────────────────────────────────


Reply = Callable[[str, str, str], Awaitable[Optional[str]]]


class Chat:
    """One channel's chat: read, decided on, answered."""

    def __init__(self, twitch: Twitch, channel: str, reply: Reply, pace: Optional[Pace] = None):
        self.twitch, self.channel, self.reply = twitch, channel.lower().lstrip("#"), reply
        self.pace = pace or Pace()
        self.broadcaster_id = ""
        self._replies: set = set()

    def wants(self, event: dict) -> str:
        """"" if she should answer this chat event, else why not."""
        who = str(event.get("chatter_user_login") or "")
        text = str((event.get("message") or {}).get("text") or "")
        if str(event.get("chatter_user_id") or "") == self.twitch.user_id or who == self.twitch.login:
            return "her own message"
        if text.lstrip().startswith("!"):
            return "a command for another bot"
        if not names_her(text, self.twitch.login):
            return "not to her"
        return self.pace.why_not(who)

    async def on_event(self, event: dict) -> bool:
        why = self.wants(event)
        if why:
            if why not in ("not to her", "her own message"):
                log_info(f"[twitch] not answering {event.get('chatter_user_login')}: {why}")
            return False
        who = str(event.get("chatter_user_login") or "")
        name = str(event.get("chatter_user_name") or who)
        text = without_address(str(event["message"].get("text") or ""), self.twitch.login)
        self.pace.spoke(who)               # held before generating: two quick lines get one reply
        draft = await self.reply(text, name, who)
        said = one_line(draft or "")
        if not said:
            log_warning(f"[twitch] nothing to say to {who}")
            return False
        sent = await self.twitch.send(self.broadcaster_id, said, reply_to=str(event.get("message_id") or ""))
        if sent:
            from utils.infrastructure.system.messaging import was_sent
            was_sent(draft, said)
            log_action(f"[twitch] answered {who} in #{self.channel} ({len(said)} chars)")
        return sent

    async def run_once(self, ws_connect: Callable, url: str = EVENTSUB_URL) -> Optional[str]:
        """One EventSub connection: subscribe, read until it closes. The URL to
        reconnect to if Twitch asked for a move, else None. A moved session
        keeps its subscription, so it is not subscribed again."""
        async with ws_connect(url) as ws:
            welcome = await next_message(ws, 15)
            if (welcome.get("metadata") or {}).get("message_type") != "session_welcome":
                raise TwitchError(f"no welcome from EventSub: {str(welcome)[:120]}")
            session = welcome["payload"]["session"]
            keepalive = float(session.get("keepalive_timeout_seconds") or 10)
            if url == EVENTSUB_URL:
                await self.twitch.subscribe_chat(session["id"], self.broadcaster_id)
                log_action(f"[twitch] reading #{self.channel} as {self.twitch.login}")
            while True:
                if time.time() - self.twitch._validated > VALIDATE_EVERY_S:
                    await self.twitch.validate()
                msg = await next_message(ws, keepalive + 10)
                kind = (msg.get("metadata") or {}).get("message_type")
                payload = msg.get("payload") or {}
                if kind == "notification":
                    if (payload.get("subscription") or {}).get("type") == "channel.chat.message":
                        task = asyncio.create_task(self._answer(payload.get("event") or {}))
                        self._replies.add(task)
                        task.add_done_callback(self._replies.discard)
                elif kind == "session_reconnect":
                    return (payload.get("session") or {}).get("reconnect_url")
                elif kind == "revocation":
                    raise TwitchError(f"chat subscription revoked: "
                                      f"{(payload.get('subscription') or {}).get('status')}")

    async def _answer(self, event: dict) -> None:
        try:
            await self.on_event(event)
        except Exception as e:
            log_warning(f"[twitch] reply failed: {e}")


async def run(reply: Reply, *, channel: str, pace: Optional[Pace] = None) -> None:
    """Sit in `channel`'s chat until cancelled, reconnecting after a drop or an
    error at Twitch. Ends (with a warning) when there is no token or app, Twitch
    refuses them, or there is no such channel."""
    import aiohttp
    cid, token = client_id(), load_token()
    if not cid or not token:
        log_warning("[twitch] not starting: " + ("no TWITCH_CLIENT_ID" if not cid else
                    "no token (run tools/maintenance/twitch_login.py)"))
        return
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=15)) as http:
        twitch = Twitch(http, cid, token, request_timeout=aiohttp.ClientTimeout(total=REQUEST_S))
        chat = Chat(twitch, channel, reply, pace)
        url, failures = EVENTSUB_URL, 0
        while True:
            started = time.monotonic()
            try:
                if not chat.broadcaster_id:
                    await twitch.validate()
                    chat.broadcaster_id = await twitch.user_id_of(chat.channel)
                moved = await chat.run_once(lambda u: http.ws_connect(u, heartbeat=None), url)
                url, failures = moved or EVENTSUB_URL, 0
            except asyncio.CancelledError:
                raise
            except (SignInAgain, NoSuchChannel) as e:
                log_warning(f"[twitch] {'stopped' if chat.broadcaster_id else 'not starting'}: {e}")
                return
            except Exception as e:
                settled = time.monotonic() - started >= SETTLED_S
                url, failures = EVENTSUB_URL, 1 if settled else failures + 1
                if isinstance(e, TwitchError):
                    log_warning(f"[twitch] {e}")
                else:
                    # One that had been up for a while and ended is ordinary.
                    said = log_info if settled and isinstance(e, Dropped) else log_warning
                    said(f"[twitch] chat connection dropped, reconnecting: {str(e) or type(e).__name__}")
            if failures:
                await asyncio.sleep(BACKOFF_S[min(failures, len(BACKOFF_S)) - 1])


def pipeline_reply(app_ctx: Any, channel: str) -> Reply:
    """A reply from her pipeline: the person's message as their turn, in the
    channel's chat as one conversation."""
    async def reply(text: str, name: str, login: str) -> Optional[str]:
        from utils.infrastructure.system.external_mention import conversation_channel_id
        from utils.infrastructure.system.messaging import Drafted, MockChannel, MockMessage, MockUser
        if not getattr(app_ctx, "message_processor", None):
            return None
        # Keyed like her other platforms' people (social_<platform>_<name>), so
        # each person on Twitch has their own history with her.
        uid: Any = f"social_twitch_{login}"
        author = MockUser(id=uid, name=name, display_name=name)
        room = MockChannel(id=conversation_channel_id(PLATFORM, channel), name=f"twitch_{channel}")
        message = MockMessage(content=text, author=author, channel=room, platform=PLATFORM, awaits_delivery=True)
        await app_ctx.message_processor.process(message)
        said = "\n".join(m for m in room.sent_messages if m).strip()
        if not said:
            return None
        # A stranger is not told about the people she talks to elsewhere.
        from utils.core import unprompted
        try:
            settled = await asyncio.to_thread(unprompted.without_server_names, said, f"{name} {login} {channel} {text}")
        except Exception as e:
            log_warning(f"[twitch] reply to {login} held: the check for server names failed ({type(e).__name__}).")
            return None
        if settled != said:
            log_info(f"[twitch] someone from the server left out of the reply to {login}.")
        return Drafted.of(settled, message) if settled else None
    return reply


def enabled() -> bool:
    try:
        from utils.infrastructure.system.yaml_config import config
        return config.get("twitch.enabled", False) is True and bool(config.get("twitch.channel", ""))
    except Exception:
        return False


def start(app_ctx: Any) -> Optional[asyncio.Task]:
    """The chat task, if `twitch.enabled` is True and a channel is set. Switched
    on with no channel, it says so rather than staying out of chat in silence."""
    if not enabled():
        try:
            from utils.infrastructure.system.yaml_config import config
            if config.get("twitch.enabled", False) is True:
                log_warning("[twitch] not starting: no twitch.channel set")
        except Exception:
            pass
        return None
    from utils.infrastructure.system.yaml_config import config
    channel = str(config.get("twitch.channel", "")).lower().lstrip("#")
    pace = Pace(cooldown_s=float(config.get("twitch.cooldown_seconds", 30)),
                gap_s=float(config.get("twitch.gap_seconds", 6)),
                max_per_hour=int(config.get("twitch.max_replies_per_hour", 40)))
    task = asyncio.create_task(run(pipeline_reply(app_ctx, channel), channel=channel, pace=pace),
                               name="kaia-twitch-chat")
    try:
        from utils.infrastructure.monitoring.async_task_registry import task_registry
        task_registry.register("twitch_chat", task)
    except Exception:
        pass
    return task
