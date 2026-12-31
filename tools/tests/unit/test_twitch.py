"""Kaia in Twitch chat: who she answers, how often, and the connection's protocol."""
import asyncio
import json

import aiohttp
import pytest

from utils.social import kaia_twitch as T


def run(coro):
    return asyncio.run(coro)


# ── Who she answers ──────────────────────────────────────────────────


@pytest.mark.parametrize("text", ["@kaiakuroshi hi", "kaiakuroshi what's up", "hey Kaia, you there?",
                                  "KAIA!", "what do you think @KaiaKuroshi"])
def test_a_message_that_names_her_is_to_her(text):
    assert T.names_her(text, "kaiakuroshi")


@pytest.mark.parametrize("text", ["kaiasomething happened", "email me at x@kaia.dev", "great stream",
                                  "the kaiakuroshiX account"])
def test_a_message_that_does_not_name_her_is_not(text):
    assert not T.names_her(text, "kaiakuroshi")


def test_her_handle_at_the_start_is_not_what_she_is_told():
    assert T.without_address("@kaiakuroshi, how are you?", "kaiakuroshi") == "how are you?"
    assert T.without_address("hey kaia how are you", "kaiakuroshi") == "hey kaia how are you"
    assert T.without_address("@kaiakuroshi", "kaiakuroshi") == "@kaiakuroshi"


def test_her_reply_is_one_chat_line_cut_at_a_sentence():
    text = "First line.\n\nSecond line here. " + "More words. " * 60
    line = T.one_line(text)
    assert "\n" not in line and len(line) <= T.MAX_CHARS
    assert line.startswith("First line. Second line here.") and line.endswith(".")


def test_the_pace_holds_a_person_everyone_and_the_hour():
    now = [1000.0]
    p = T.Pace(cooldown_s=30, gap_s=6, max_per_hour=3, clock=lambda: now[0])
    assert p.why_not("ann") == ""
    p.spoke("ann")
    now[0] += 2
    assert "moment ago" in p.why_not("bob")
    now[0] += 10
    assert p.why_not("bob") == ""
    assert "answered ann" in p.why_not("ann")
    p.spoke("bob")
    now[0] += 30
    p.spoke("ann")
    now[0] += 30
    assert "3 replies" in p.why_not("cat")
    now[0] += 3600
    assert p.why_not("cat") == ""


# ── Fakes for Twitch ─────────────────────────────────────────────────


class FakeResp:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def json(self, content_type=None):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeHttp:
    """Answers each (method, url) from a queue of (status, body)."""

    def __init__(self, answers):
        self.answers = {k: list(v) for k, v in answers.items()}
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        return FakeResp(*self.answers[(method, url)].pop(0))

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def get(self, url, **kw):
        return self.request("GET", url, **kw)


TOKEN = {"access_token": "old", "refresh_token": "r1", "expires_at": 9e12, "scopes": list(T.SCOPES),
         "user_id": "900", "login": "kaiakuroshi"}
VALID = {"user_id": "900", "login": "kaiakuroshi", "scopes": list(T.SCOPES)}


def twitch(answers, token=TOKEN, saved=None):
    saved = saved if saved is not None else []
    return T.Twitch(FakeHttp(answers), "cid", token, save=saved.append), saved


def test_an_expired_token_is_refreshed_and_the_new_one_kept():
    tw, saved = twitch({
        ("GET", f"{T.API_URL}/users"): [(401, {"message": "Invalid OAuth token"}),
                                        (200, {"data": [{"id": "42"}]})],
        ("POST", f"{T.ID_URL}/token"): [(200, {"access_token": "new", "refresh_token": "r2",
                                               "expires_in": 14000, "scope": list(T.SCOPES)})]})
    assert run(tw.user_id_of("ekcothewizard")) == "42"
    assert tw.token["access_token"] == "new" and tw.token["refresh_token"] == "r2"
    assert saved and saved[-1]["refresh_token"] == "r2"
    assert tw.http.calls[-1][2]["headers"]["Authorization"] == "Bearer new"


def test_a_refused_refresh_says_to_sign_in_again():
    tw, _ = twitch({("GET", f"{T.API_URL}/users"): [(401, {})],
                    ("POST", f"{T.ID_URL}/token"): [(400, {"message": "Invalid refresh token"})]})
    with pytest.raises(T.TwitchError, match="twitch_login"):
        run(tw.user_id_of("ekcothewizard"))


def test_a_token_without_the_chat_scopes_is_refused():
    tw, _ = twitch({("GET", f"{T.ID_URL}/validate"): [(200, dict(VALID, scopes=["user:read:chat"]))]})
    with pytest.raises(T.TwitchError, match="user:write:chat"):
        run(tw.validate())


def test_a_token_that_stays_unauthorised_is_not_retried_forever():
    tw, _ = twitch({("GET", f"{T.ID_URL}/validate"): [(401, {}), (401, {"message": "invalid access token"})],
                    ("POST", f"{T.ID_URL}/token"): [(200, {"access_token": "new", "refresh_token": "r2",
                                                           "expires_in": 14000})]})
    with pytest.raises(T.TwitchError, match="not valid"):
        run(tw.validate())


def test_validate_learns_whose_token_it_is():
    tw, saved = twitch({("GET", f"{T.ID_URL}/validate"): [(200, VALID)]},
                       token=dict(TOKEN, user_id="", login=""))
    run(tw.validate())
    assert (tw.user_id, tw.login) == ("900", "kaiakuroshi") and saved[-1]["login"] == "kaiakuroshi"


def test_a_dropped_reply_is_not_counted_as_sent():
    tw, _ = twitch({("POST", f"{T.API_URL}/chat/messages"): [
        (200, {"data": [{"is_sent": False, "drop_reason": {"message": "msg_duplicate"}}]})]})
    assert run(tw.send("42", "hello")) is False


# ── The chat ─────────────────────────────────────────────────────────


def event(text, who="viewer", uid="7", mid="m1"):
    return {"chatter_user_login": who, "chatter_user_name": who.title(), "chatter_user_id": uid,
            "message_id": mid, "message": {"text": text}}


def chat_with(replies, sent_ok=True, pace=None):
    tw, _ = twitch({("POST", f"{T.API_URL}/chat/messages"): [
        (200, {"data": [{"is_sent": sent_ok}]})] * 5})
    asked = []

    async def reply(text, name, login):
        asked.append((text, name, login))
        return replies.pop(0) if replies else None

    c = T.Chat(tw, "#EkcoTheWizard", reply, pace or T.Pace(clock=lambda: 0.0))
    c.broadcaster_id = "42"
    return c, tw, asked


def test_she_answers_a_message_to_her_as_a_reply_in_the_channel():
    c, tw, asked = chat_with(["Hi! Line two."])
    assert run(c.on_event(event("@kaiakuroshi hi there", mid="abc")))
    assert asked == [("hi there", "Viewer", "viewer")]
    body = tw.http.calls[-1][2]["json"]
    assert body == {"broadcaster_id": "42", "sender_id": "900", "message": "Hi! Line two.",
                    "reply_parent_message_id": "abc"}


@pytest.mark.parametrize("ev, why", [
    (event("great stream"), "not to her"),
    (event("!kaia commands"), "a command for another bot"),
    (event("kaia said hi", who="kaiakuroshi", uid="900"), "her own message"),
])
def test_she_leaves_what_is_not_hers_to_answer(ev, why):
    c, tw, asked = chat_with(["x"])
    assert c.wants(ev) == why
    assert not run(c.on_event(ev)) and not asked and not tw.http.calls


def test_two_quick_lines_from_one_person_get_one_reply():
    c, tw, asked = chat_with(["one", "two"])
    assert run(c.on_event(event("kaia hi")))
    assert not run(c.on_event(event("kaia hello?", mid="m2")))
    assert len(asked) == 1


def test_nothing_to_say_sends_nothing():
    c, tw, asked = chat_with([])
    assert not run(c.on_event(event("kaia hi")))
    assert asked and not tw.http.calls


class FakeWs:
    def __init__(self, frames):
        self.frames = list(frames)

    close_code = 1006

    async def receive(self, timeout=None):
        if not self.frames:
            return aiohttp.WSMessage(aiohttp.WSMsgType.CLOSED, None, None)
        return aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, json.dumps(self.frames.pop(0)), None)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def frame(kind, payload):
    return {"metadata": {"message_type": kind}, "payload": payload}


WELCOME = frame("session_welcome", {"session": {"id": "s1", "keepalive_timeout_seconds": 10}})


def test_a_connection_subscribes_answers_and_follows_a_move():
    c, tw, asked = chat_with(["hello"])
    tw.http.answers[("POST", f"{T.API_URL}/eventsub/subscriptions")] = [(202, {"data": [{}]})]
    tw._validated = 9e12
    urls = []
    ws = FakeWs([WELCOME,
                 frame("session_keepalive", {}),
                 frame("notification", {"subscription": {"type": "channel.chat.message"},
                                        "event": event("kaia hi")}),
                 frame("session_reconnect", {"session": {"reconnect_url": "wss://moved"}})])

    async def go():
        moved = await c.run_once(lambda u: (urls.append(u), ws)[1])
        await asyncio.gather(*c._replies)
        return moved

    assert run(go()) == "wss://moved"
    sub = [k for m, u, k in tw.http.calls if u.endswith("/eventsub/subscriptions")]
    assert sub[0]["json"]["condition"] == {"broadcaster_user_id": "42", "user_id": "900"}
    assert sub[0]["json"]["transport"] == {"method": "websocket", "session_id": "s1"}
    assert asked == [("kaia hi", "Viewer", "viewer")]


def test_a_moved_connection_is_not_subscribed_again():
    c, tw, _ = chat_with([])
    tw._validated = 9e12
    ws = FakeWs([WELCOME, frame("session_reconnect", {"session": {"reconnect_url": "wss://again"}})])
    assert run(c.run_once(lambda u: ws, "wss://moved")) == "wss://again"
    assert not any(u.endswith("/eventsub/subscriptions") for _, u, _ in tw.http.calls)


def test_a_closed_socket_is_a_drop_with_its_code_not_a_strange_message():
    """An ordinary close was read as text: "Received message 257:None is not
    WSMsgType.TEXT", 19 times in a week."""
    c, tw, _ = chat_with([])
    tw._validated = 9e12
    tw.http.answers[("POST", f"{T.API_URL}/eventsub/subscriptions")] = [(202, {})]
    ws = FakeWs([WELCOME])
    ws.close_code = 4005
    with pytest.raises(T.Dropped, match="code 4005"):
        run(c.run_once(lambda u: ws))


def test_a_drop_after_a_long_session_starts_the_backoff_over(monkeypatch):
    """Failures were only cleared by Twitch moving the connection, so ordinary
    drops, days apart, added up to a two-minute gap after every one."""
    clock, waits, said = [0.0], [], {"info": [], "warning": []}
    lasted = iter([1, 1, 1, 3600, 3600, 1])

    class Chat:
        def __init__(self, *a):
            self.channel, self.broadcaster_id = "ekco", ""

        async def run_once(self, connect, url):
            try:
                clock[0] += next(lasted)
            except StopIteration:
                raise asyncio.CancelledError
            raise T.Dropped("closed by Twitch (code 1006)")

    class Twitch:
        def __init__(self, *a, **k): pass
        async def validate(self): pass
        async def user_id_of(self, name): return "42"

    async def sleep(s):
        waits.append(s)

    monkeypatch.setattr(T, "client_id", lambda: "id")
    monkeypatch.setattr(T, "load_token", lambda: dict(TOKEN))
    monkeypatch.setattr(T, "Chat", Chat)
    monkeypatch.setattr(T, "Twitch", Twitch)
    monkeypatch.setattr(T, "log_info", said["info"].append)
    monkeypatch.setattr(T, "log_warning", said["warning"].append)
    monkeypatch.setattr(T.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(T.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        run(T.run(None, channel="ekco"))
    assert waits == [2, 5, 15, 2, 2, 5]
    assert len(said["info"]) == 2 and len(said["warning"]) == 4, "a drop after an hour is ordinary"


def test_a_revoked_subscription_ends_the_connection():
    c, tw, _ = chat_with([])
    tw.http.answers[("POST", f"{T.API_URL}/eventsub/subscriptions")] = [(202, {})]
    tw._validated = 9e12
    ws = FakeWs([WELCOME, frame("revocation", {"subscription": {"status": "authorization_revoked"}})])
    with pytest.raises(T.TwitchError, match="revoked"):
        run(c.run_once(lambda u: ws))


# ── Switches and the token file ──────────────────────────────────────


class FakeConfig:
    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.mark.parametrize("flag, channel, on", [(True, "ekcothewizard", True), ("true", "ekcothewizard", False),
                                               (1, "ekcothewizard", False), (True, "", False)])
def test_only_a_literal_true_with_a_channel_starts_it(monkeypatch, flag, channel, on):
    from utils.infrastructure.system import yaml_config
    monkeypatch.setattr(yaml_config, "config", FakeConfig({"twitch.enabled": flag, "twitch.channel": channel}))
    assert T.enabled() is on
    if not on:
        assert T.start(object()) is None


def test_switched_on_without_a_channel_it_says_why(monkeypatch):
    from utils.infrastructure.system import yaml_config
    said = []
    monkeypatch.setattr(T, "log_warning", said.append)
    monkeypatch.setattr(yaml_config, "config", FakeConfig({"twitch.enabled": True, "twitch.channel": ""}))
    assert T.start(object()) is None
    assert said == ["[twitch] not starting: no twitch.channel set"]
    said.clear()
    monkeypatch.setattr(yaml_config, "config", FakeConfig({"twitch.enabled": False, "twitch.channel": ""}))
    assert T.start(object()) is None
    assert said == []          # switched off is not a fault


def test_the_token_is_kept_for_its_owner_only(tmp_path, monkeypatch):
    path = tmp_path / "twitch" / "token.json"
    monkeypatch.setattr(T, "token_path", lambda: path)
    T.save_token(dict(TOKEN))
    assert T.load_token()["refresh_token"] == "r1"
    assert path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700
    path.write_text(json.dumps({"no": "token"}))
    assert T.load_token() is None


def test_the_token_path_is_redirected_under_pytest():
    assert ".test" in str(T.token_path())


def test_the_login_tool_imports_and_needs_a_client_id(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "twitch_login_under_test", Path(__file__).resolve().parents[3] / "tools/maintenance/twitch_login.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(T, "client_id", lambda: "")
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None, raising=False)
    assert mod.main([]) == 2
    assert "TWITCH_CLIENT_ID" in capsys.readouterr().err


def test_switched_on_without_an_app_or_token_it_says_so_and_stops(monkeypatch):
    from utils.infrastructure.system import yaml_config
    monkeypatch.setattr(yaml_config, "config", FakeConfig({"twitch.enabled": True, "twitch.channel": "#EkcoTheWizard"}))
    monkeypatch.setattr(T, "client_id", lambda: "")
    said = []
    monkeypatch.setattr(T, "log_warning", said.append)

    async def go():
        task = T.start(object())
        assert task is not None
        await asyncio.wait_for(task, 5)

    run(go())
    assert said == ["[twitch] not starting: no TWITCH_CLIENT_ID"]


@pytest.mark.parametrize("status", [429, 500, 503])
def test_trouble_at_twitch_is_not_a_refused_token(monkeypatch, status):
    """The hourly check met one server error, called it a token to sign in again
    for, and her chat was over until a restart."""
    down, up = (status, {"message": "try later"}), (200, VALID)
    http = FakeHttp({("GET", f"{T.ID_URL}/validate"): [down, up, up, down, up],
                     ("GET", f"{T.API_URL}/users"): [(200, {"data": [{"id": "42"}]})]})
    waits, said, runs = [], [], []

    class Session:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return http
        async def __aexit__(self, *a): return False

    async def run_once(self, connect, url):
        runs.append(self.broadcaster_id)
        if len(runs) == 3:
            raise asyncio.CancelledError
        await self.twitch.validate()

    async def sleep(s):
        waits.append(s)

    import aiohttp
    monkeypatch.setattr(aiohttp, "ClientSession", Session)
    monkeypatch.setattr(T, "client_id", lambda: "id")
    monkeypatch.setattr(T, "load_token", lambda: dict(TOKEN, expires_at=9e12))
    monkeypatch.setattr(T.Chat, "run_once", run_once)
    monkeypatch.setattr(T, "log_warning", said.append)
    monkeypatch.setattr(T.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        run(T.run(None, channel="ekco"))
    assert runs == ["42"] * 3 and waits == [2, 2]
    assert not any("twitch_login" in line for line in said)


def test_a_refused_token_still_ends_it(monkeypatch):
    http = FakeHttp({("GET", f"{T.ID_URL}/validate"): [(401, {}), (401, {})],
                     ("POST", f"{T.ID_URL}/token"): [(400, {"message": "Invalid refresh token"})]})

    class Session:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return http
        async def __aexit__(self, *a): return False

    import aiohttp
    said = []
    monkeypatch.setattr(aiohttp, "ClientSession", Session)
    monkeypatch.setattr(T, "client_id", lambda: "id")
    monkeypatch.setattr(T, "load_token", lambda: dict(TOKEN, expires_at=9e12))
    monkeypatch.setattr(T, "log_warning", said.append)
    run(asyncio.wait_for(T.run(None, channel="ekco"), 5))
    assert len(said) == 1 and "twitch_login" in said[0]
