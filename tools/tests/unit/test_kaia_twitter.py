"""The X client cache: a failed session must not be handed to the next caller."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import utils.social.kaia_twitter as kx


def test_a_failed_login_leaves_no_client_behind(monkeypatch, tmp_path):
    """One failed login used to end X posting until a restart: the client
    that never logged in stayed cached and was returned to every caller."""
    monkeypatch.setattr(kx, "is_x_configured", lambda: True)
    monkeypatch.setattr(kx, "_cookies_path", tmp_path / "x_cookies.json")
    monkeypatch.setattr(kx, "_client", None)
    fake = MagicMock()
    fake.login = AsyncMock(side_effect=RuntimeError("bad password"))
    monkeypatch.setattr(kx, "Client", lambda *a: fake)
    assert asyncio.run(kx.get_x_client()) is None
    assert kx._client is None


def test_an_auth_error_drops_the_cached_session(monkeypatch, tmp_path):
    cookies = tmp_path / "x_cookies.json"
    cookies.write_text("{}")
    monkeypatch.setattr(kx, "_cookies_path", cookies)
    dead = SimpleNamespace(create_tweet=AsyncMock(side_effect=RuntimeError("401 Unauthorized")))
    monkeypatch.setattr(kx, "_client", dead)
    monkeypatch.setattr(kx, "get_x_client", AsyncMock(return_value=dead))
    ok, _ = asyncio.run(kx.post_to_x("hello"))
    assert not ok and kx._client is None and not cookies.exists()


def test_browser_cookie_extraction_logs_lock_failures_and_uses_wal_safe_profile_copy(
    monkeypatch, tmp_path
):
    import sqlite3
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    profile_root = tmp_path / ".mozilla" / "firefox"
    profile = profile_root / "custom-profile"
    profile.mkdir(parents=True)
    database = profile / "cookies.sqlite"
    database.write_bytes(b"sqlite-main-db")
    Path(str(database) + "-wal").write_bytes(b"sqlite-wal")
    Path(str(database) + "-shm").write_bytes(b"sqlite-shm")

    warnings = []
    monkeypatch.setattr(kx, "log_warning", lambda msg, *a, **k: warnings.append(str(msg)))
    monkeypatch.setattr(kx, "log_debug", lambda *a, **k: None)
    monkeypatch.setattr(kx, "log_info", lambda *a, **k: None)
    monkeypatch.setattr(kx, "_COOKIE_EXTRACTION_WARNED", set())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    # Isolate the WAL-safe extraction path. Profile discovery is covered by its
    # own test below; injecting the discovered candidate avoids coupling this
    # test to pathlib's platform-specific home-directory implementation.
    monkeypatch.setattr(
        kx, "_browser_cookie_db_candidates",
        lambda: [("Firefox", "firefox", profile_root, database)],
    )

    def locked_loader(**kwargs):
        if "cookie_file" not in kwargs:
            raise sqlite3.OperationalError("database is locked")
        copied = Path(kwargs["cookie_file"])
        assert copied.is_file()
        assert Path(str(copied) + "-wal").read_bytes() == b"sqlite-wal"
        # A live -shm file contains process coordination state and must not be copied.
        assert not Path(str(copied) + "-shm").exists()
        if kwargs["domain_name"] == "x.com":
            return [SimpleNamespace(name="auth_token", value="test-session")]
        raise sqlite3.OperationalError("database is locked")

    fake = SimpleNamespace(
        chrome=locked_loader,
        chromium=locked_loader,
        brave=locked_loader,
        firefox=locked_loader,
        librewolf=locked_loader,
    )
    monkeypatch.setitem(sys.modules, "browser_cookie3", fake)

    cookies = kx._extract_browser_cookies()

    assert cookies == {"auth_token": "test-session"}
    assert any("OperationalError" in msg and "database is locked" in msg for msg in warnings)
    assert any(str(database) in msg for msg in warnings)
    # The fallback copy is temporary; the browser's original DB and sidecars remain.
    assert database.read_bytes() == b"sqlite-main-db"
    assert Path(str(database) + "-wal").read_bytes() == b"sqlite-wal"


def test_cookie_profile_discovery_includes_librewolf_brave_and_sandbox_paths(tmp_path):
    from pathlib import Path

    roots = [
        tmp_path / ".librewolf" / "profile" / "cookies.sqlite",
        tmp_path / ".firedragon" / "profile" / "cookies.sqlite",
        tmp_path / ".config" / "BraveSoftware" / "Brave-Browser" / "Default" / "Network" / "Cookies",
        tmp_path / "snap" / "firefox" / "common" / ".mozilla" / "firefox" / "profile" / "cookies.sqlite",
    ]
    for candidate in roots:
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_bytes(b"db")

    candidates = kx._browser_cookie_db_candidates(tmp_path)
    found = {db.resolve(): (label, loader) for label, loader, _root, db in candidates}

    assert found[roots[0].resolve()][1] == "librewolf"
    assert found[roots[1].resolve()][1] == "firefox"
    assert found[roots[2].resolve()][1] == "brave"
    assert found[roots[3].resolve()][1] == "firefox"


def test_cookie_extraction_never_pairs_auth_and_csrf_from_different_profiles(
    monkeypatch, tmp_path
):
    import sys
    from types import SimpleNamespace

    warnings = []
    monkeypatch.setattr(kx, "log_warning", lambda msg, *a, **k: warnings.append(str(msg)))
    monkeypatch.setattr(kx, "log_debug", lambda *a, **k: None)
    monkeypatch.setattr(kx, "log_info", lambda *a, **k: None)
    monkeypatch.setattr(kx, "_COOKIE_EXTRACTION_WARNED", set())
    monkeypatch.setattr(kx.Path, "home", classmethod(lambda cls: tmp_path))

    def chrome(**kwargs):
        if kwargs.get("domain_name") == "x.com":
            return [SimpleNamespace(name="auth_token", value="chrome-auth")]
        return []

    def firefox(**kwargs):
        if kwargs.get("domain_name") == "twitter.com":
            return [SimpleNamespace(name="ct0", value="firefox-csrf")]
        return []

    empty = lambda **kwargs: []
    fake = SimpleNamespace(
        chrome=chrome, chromium=empty, brave=empty,
        firefox=firefox, librewolf=empty,
    )
    monkeypatch.setitem(sys.modules, "browser_cookie3", fake)

    cookies = kx._extract_browser_cookies()

    assert cookies == {"auth_token": "chrome-auth"}
    assert "ct0" not in cookies
    assert any("no matching ct0" in warning for warning in warnings)


def test_x_auth_classifier_recognizes_structured_403_and_cloudflare_challenges():
    class HttpError(Exception):
        def __init__(self, status_code, message):
            super().__init__(message)
            self.status_code = status_code

    assert kx.is_x_auth_or_challenge_error(HttpError(401, "Unauthorized"))
    assert kx.is_x_auth_or_challenge_error(HttpError(403, "Cloudflare challenge page"))
    assert not kx.is_x_auth_or_challenge_error(HttpError(403, "Forbidden: Cannot find specified user"))
    assert kx.is_x_auth_or_challenge_error(RuntimeError("Cloudflare challenge page"))
    assert not kx.is_x_auth_or_challenge_error(RuntimeError("HTTP 403"))
    assert not kx.is_x_auth_or_challenge_error(RuntimeError("status: 403, message: Cannot find specified user."))
    assert not kx.is_x_auth_or_challenge_error(RuntimeError("tweet is too long"))


def test_a_403_from_posting_invalidates_the_cached_client_and_cookie_file(monkeypatch, tmp_path):
    cookies = tmp_path / "x_cookies.json"
    cookies.write_text('{"auth_token":"secret","ct0":"csrf"}')
    monkeypatch.setattr(kx, "_cookies_path", cookies)
    client = SimpleNamespace(create_tweet=AsyncMock(side_effect=RuntimeError("status: 403, message: Cloudflare challenge page")))
    monkeypatch.setattr(kx, "_client", client)
    monkeypatch.setattr(kx, "get_x_client", AsyncMock(return_value=client))

    ok, _ = asyncio.run(kx.post_to_x("hello"))

    assert not ok
    assert kx._client is None
    assert not cookies.exists()


def test_x_auth_classifier_uses_twikit_exception_names_without_status_code():
    from utils.social.kaia_twitter import is_x_auth_or_challenge_error

    # Twikit errors expose their HTTP meaning via exception class and message;
    # the exception itself does not necessarily expose .status_code.
    Unauthorized = type("Unauthorized", (Exception,), {})
    Forbidden = type("Forbidden", (Exception,), {})
    AccountLocked = type("AccountLocked", (Exception,), {})

    assert is_x_auth_or_challenge_error(Unauthorized("status: 401, message: expired"))
    assert is_x_auth_or_challenge_error(Forbidden("status: 403, message: Cloudflare challenge page"))
    assert not is_x_auth_or_challenge_error(Forbidden("status: 403, message: Cannot find specified user."))
    assert not is_x_auth_or_challenge_error(AccountLocked("account locked"))
    assert not is_x_auth_or_challenge_error(RuntimeError("status: 403, message: access denied"))
    assert is_x_auth_or_challenge_error(RuntimeError("HTTP 401 Unauthorized"))
    assert not is_x_auth_or_challenge_error(RuntimeError("HTTP 403 Forbidden"))
    assert not is_x_auth_or_challenge_error(RuntimeError("HTTP 403"))
    assert not is_x_auth_or_challenge_error(
        RuntimeError("this post explains what an HTTP 403 response means")
    )
    assert not is_x_auth_or_challenge_error(
        RuntimeError("tweet content includes the digits 403")
    )


def test_account_locked_does_not_delete_cookies_or_invalidate_client(monkeypatch, tmp_path):
    cookies = tmp_path / "x_cookies.json"
    cookies.write_text('{"auth_token":"keep-for-manual-unlock"}')
    monkeypatch.setattr(kx, "_cookies_path", cookies)
    locked = type("AccountLocked", (Exception,), {})
    client = SimpleNamespace(create_tweet=AsyncMock(side_effect=locked("account challenge")))
    monkeypatch.setattr(kx, "_client", client)
    invalidate = AsyncMock()
    monkeypatch.setattr(kx, "invalidate_x_session", invalidate)

    ok, _ = asyncio.run(kx.post_to_x("hello"))

    assert not ok
    assert kx._client is client
    assert cookies.exists()
    invalidate.assert_not_awaited()


def _x(monkeypatch, tmp_path, *, whose, saved=True, login=None, browser=None):
    """get_x_client() with a session that X says is `whose` (an exception: X does not answer)."""
    import json
    cookies = tmp_path / "x_cookies.json"
    if saved:
        cookies.write_text(json.dumps({"auth_token": "a", "ct0": "b"}))
        cookies.chmod(0o644)

    class Client:
        def __init__(self, *_a):
            self.jar = {}
            self.v11 = SimpleNamespace(settings=self.settings)

        async def settings(self):
            if isinstance(whose, Exception):
                raise whose
            return {"screen_name": whose}, None

        async def login(self, **_k):
            if login:
                raise login
            self.jar = {"auth_token": "fresh"}

        def load_cookies(self, path): self.jar = json.loads(Path(path).read_text())
        def set_cookies(self, jar, clear_cookies=False): self.jar = dict(jar)
        def get_cookies(self): return dict(self.jar)

        def save_cookies(self, path): Path(path).write_text(json.dumps(self.jar))

    from pathlib import Path
    monkeypatch.setenv("X_USERNAME", "@KaiaKuroshi")
    monkeypatch.setenv("X_PASSWORD", "not a real one")
    monkeypatch.setattr(kx, "is_x_configured", lambda: True)
    monkeypatch.setattr(kx, "_cookies_path", cookies)
    monkeypatch.setattr(kx, "_client", None)
    monkeypatch.setattr(kx, "Client", Client)
    monkeypatch.setattr(kx, "_extract_browser_cookies", lambda: browser or {})
    return asyncio.run(kx.get_x_client()), cookies


def test_a_session_of_another_account_is_never_used(monkeypatch, tmp_path):
    client, cookies = _x(monkeypatch, tmp_path, whose="somebody_else")
    assert client is None and kx._client is None and cookies.exists()


def test_a_session_whose_owner_x_does_not_say_is_not_used(monkeypatch, tmp_path):
    client, cookies = _x(monkeypatch, tmp_path, whose=ConnectionError("no route"))
    assert client is None and cookies.exists()


def test_the_right_session_is_used(monkeypatch, tmp_path):
    client, _ = _x(monkeypatch, tmp_path, whose="kaiakuroshi")
    assert client is not None


def test_a_session_found_in_a_browser_is_checked_before_it_is_kept(monkeypatch, tmp_path):
    found = {"auth_token": "x", "ct0": "y"}
    blocked = RuntimeError("Cloudflare challenge page")
    client, cookies = _x(monkeypatch, tmp_path, whose="somebody_else", saved=False, login=blocked, browser=found)
    assert client is None and not cookies.exists()
    client, cookies = _x(monkeypatch, tmp_path, whose="KaiaKuroshi", saved=False, login=blocked, browser=found)
    assert client is not None and cookies.stat().st_mode & 0o777 == 0o600


def test_a_fresh_login_is_saved_for_its_owner_only(monkeypatch, tmp_path):
    client, cookies = _x(monkeypatch, tmp_path, whose="KaiaKuroshi", saved=False)
    assert client is not None and cookies.stat().st_mode & 0o777 == 0o600


def test_the_export_tool_takes_no_secret_as_an_argument(monkeypatch, tmp_path):
    import getpass
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location("export_x_under_test", "tools/social/export_x_cookies.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setattr(tool, "OUT", tmp_path / "x_cookies.json")
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "typed")
    monkeypatch.setattr(sys, "argv", ["export_x_cookies.py", "--manual"])
    assert tool.main() == 0
    assert tool.OUT.stat().st_mode & 0o777 == 0o600 and '"ct0": "typed"' in tool.OUT.read_text()
