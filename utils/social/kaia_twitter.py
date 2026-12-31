"""
Kaia X (Twitter) Integration
=============================

Async client for posting to X/Twitter using twikit (unofficial API).

Uses username/password authentication, no API keys needed.
"""

import os
import asyncio
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Optional
from utils.infrastructure.logging.kaia_logger import log_info, log_success, log_warning, log_error, log_debug

# Twikit Client is imported lazily to prevent massive startup stalls
Client: Any = None

# Lazy client instance
_client: Any = None
_client_lock = asyncio.Lock()
_cookies_path = Path("memory/x_cookies.json")


def is_x_auth_or_challenge_error(error: BaseException) -> bool:
    """Whether an X error indicates a stale session or explicit auth challenge.

    Twikit raises named Unauthorized/Forbidden classes from HTTP responses, but
    Forbidden covers every 403, including ordinary resource/policy denials.
    Only treat 401 as auth by status/class; a 403 needs evidence of a challenge,
    login/session failure or Cloudflare block before deleting valid cookies.
    """
    if error is None:
        return False

    status = getattr(error, "status_code", None)
    if status == 401:
        return True

    error_types = {cls.__name__.lower() for cls in type(error).__mro__}
    if "unauthorized" in error_types:
        return True

    message = str(error or "").strip().lower()
    if any(marker in message for marker in (
        "cloudflare", "captcha", "challenge page", "arkose",
        "login required", "session expired", "authentication failed",
        "unauthorized", "cookies are invalid", "cookie has expired",
    )):
        return True

    # Twikit's canonical message begins with status: 401, message: ...
    # Do not classify a plain status: 403 or HTTP 403 as an auth failure:
    # the endpoint may deny access while the existing session remains valid.
    return bool(re.match(
        r"^(?:(?:status\s*:\s*)|(?:http(?:/[\d.]+)?\s+))?"
        r"(?:401\s+unauthorized|401)\b",
        message,
    ))


def is_x_manual_recovery_error(error: BaseException) -> bool:
    """True when X requires manual account action, not another cookie reset.

    Twikit's AccountLocked/AccountSuspended are account states rather than
    evidence of a stale cookie. Repeatedly deleting cookies and logging in does
    not solve them and may aggravate automated-login protections.
    """
    if error is None:
        return False
    error_types = {cls.__name__.lower() for cls in type(error).__mro__}
    if error_types.intersection({"accountlocked", "accountsuspended"}):
        return True
    message = str(error or "").lower()
    return any(marker in message for marker in (
        "account is locked", "account locked", "account suspended",
    ))


def is_x_configured() -> bool:
    """Check if X credentials and enabled flag are configured."""
    from utils.infrastructure.system.yaml_config import config
    if not config.x_enabled:
        return False
        
    username = os.getenv("X_USERNAME", "")
    password = os.getenv("X_PASSWORD")
    return bool(username and password)


class WrongXAccount(RuntimeError):
    """The session is not, or cannot be shown to be, the configured account's."""


async def _verify_account(client, username: str) -> None:
    """Raise unless X says this session is `username`'s. Cookies come from a file
    or from whichever browser had some, and neither says whose they are: she must
    not post as somebody else."""
    response, _ = await client.v11.settings()
    name = str((response or {}).get("screen_name") or "")
    if not name:
        raise WrongXAccount("X did not say whose session this is")
    if name.casefold() != username.strip().lstrip("@").casefold():
        raise WrongXAccount("the session belongs to another account than X_USERNAME (which must be the "
                            "handle, not an email); export the right one with tools/social/export_x_cookies.py")


async def invalidate_x_session(reason: str = "persistent authentication/challenge failures") -> None:
    """Clear the cached X client and cookie file under the client lifecycle lock.

    Caller can let the circuit breaker cool down after this; the next permitted
    request will create a new client and perform a clean login/cookie recovery.
    """
    global _client
    async with _client_lock:
        _client = None
        try:
            _cookies_path.unlink(missing_ok=True)
        except OSError as e:
            log_warning(f"Could not remove X session cookie file ({type(e).__name__}).")
    log_warning(f"Invalidated cached X session after {reason}; next poll must re-authenticate.")


async def get_x_client(force_new: bool = False):
    """Get or create the X client (lazy initialization with cookie persistence)."""
    global _client
    
    if force_new:
        async with _client_lock:
            _client = None
            if _cookies_path.exists():
                _cookies_path.unlink()
                log_warning(f"Forced reset of X client session (unlinked {_cookies_path})")
    
    if not is_x_configured():
        return None
    
    async with _client_lock:
        if _client is None:
            try:
                username = os.getenv("X_USERNAME", "")
                password = os.getenv("X_PASSWORD")
                
                # Lazy import twikit to avoid 20s+ event loop stalls during module load
                global Client
                if Client is None:
                    try:
                        from twikit import Client
                    except ImportError:
                        log_error("twikit library not found. X integration disabled.")
                        return None

                from utils.core.atomic_write import write_secret
                _client = await asyncio.to_thread(Client, 'en-US')
                
                # Try to load existing cookies first
                if _cookies_path.exists():
                    try:
                        # Offload the cookie loading as well
                        await asyncio.to_thread(_client.load_cookies, _cookies_path)
                    except Exception as e:
                        log_warning(f"Failed to load X cookies: {e}")
                    else:
                        try:
                            await _verify_account(_client, username)
                        except Exception as e:
                            # A dead session is logged in again below. Anything else
                            # keeps the file and sends nothing until it is settled.
                            if not is_x_auth_or_challenge_error(e):
                                raise
                            log_warning(f"The saved X session is no longer accepted: {type(e).__name__}")
                            _client = await asyncio.to_thread(Client, 'en-US')
                        else:
                            log_debug(f"Loaded X session from {_cookies_path}")
                            return _client
                
                # Fresh login
                email = os.getenv("X_EMAIL")
                
                try:
                    await _client.login(
                        auth_info_1=username,
                        auth_info_2=email if email else username,
                        password=password
                    )
                    # Save cookies for future sessions
                    await asyncio.to_thread(write_secret, _cookies_path, json.dumps(_client.get_cookies()))
                    log_success(f"X client logged in as @{username}")
                    return _client
                except Exception as login_err:
                    error_type = type(login_err).__name__
                    if "cloudflare" in str(login_err).lower() or "403" in str(login_err):
                        log_warning(f"Direct X login blocked by Cloudflare ({error_type}). Attempting background cookie extraction...")
                        
                        # OFF-THREAD COOKIE EXTRACTION
                        cookie_dict = await asyncio.to_thread(_extract_browser_cookies)
                        
                        if cookie_dict:
                            log_info("Found browser cookies. Checking whose they are...")
                            try:
                                _client.set_cookies(cookie_dict, clear_cookies=True)
                                await _verify_account(_client, username)
                                await asyncio.to_thread(write_secret, _cookies_path,
                                                        json.dumps(cookie_dict, indent=2))
                                log_success("Successfully injected browser session into X client")
                                return _client
                            except Exception as e:
                                log_error(f"Browser session not used ({type(e).__name__}): {e}")
                    
                    log_error(f"Failed to create X client ({error_type}): {login_err}")
                    # Not kept: a client that never logged in was being handed to
                    # every later caller, so one failed login ended X posting
                    # until a restart.
                    _client = None
                    return None
            except Exception as e:
                log_error(f"Unexpected error creating X client ({type(e).__name__}): {e}")
                import traceback
                log_debug(f"X client error traceback:\n{traceback.format_exc()}")
                _client = None
                return None
        
        return _client


async def post_to_x(text: str) -> tuple[bool, Optional[str]]:
    """
    Post text to X (Twitter).
    
    Args:
        text: The post content (max 280 chars for X)
        
    Returns:
        (success, tweet_id or error_message)
    """
    client = await get_x_client()
    
    if client is None:
        return False, "X client not available"
    
    # Truncate to X's 280 char limit if needed
    if len(text) > 280:
        text = text[:277] + "..."
        log_warning(f"Truncated X post to 280 chars")
    
    try:
        tweet = await client.create_tweet(text)
        log_success(f"Posted to X: {text[:50]}...")
        return True, tweet.id
    except Exception as e:
        error_msg = str(e)
        error_type = type(e).__name__
        log_error(f"X post failed ({error_type}): {error_msg}")
        
        # If auth error (401), clear cookies so they can be re-extracted on next use
        # More robust check using status_code if available, falling back to string match
        if is_x_manual_recovery_error(e):
            log_warning(
                "X reports that the account is locked or suspended; retaining cookies. "
                "Resolve the account challenge/status in a browser before retrying."
            )
        elif is_x_auth_or_challenge_error(e):
            # The cached client holds the dead session too; drop it with the
            # cookies so the next call logs in again.
            await invalidate_x_session(f"post failed with {error_type}")
        
        return False, f"{error_type}: {error_msg}"


async def post_quip_to_x(quip: str) -> bool:
    """
    Post an idle quip to X (convenience wrapper).
    
    Args:
        quip: The quip text to post
        
    Returns:
        True if posted successfully, False otherwise
    """
    success, result = await post_to_x(quip)
    return success


_COOKIE_EXTRACTION_WARNED: set[tuple[str, str, str, str]] = set()


def _cookie_extraction_warning(source: str, domain: str, error: BaseException,
                               path: Optional[Path] = None) -> None:
    """Log each repeated browser/profile failure once without exposing cookie values."""
    key = (source, domain, str(path or ""), type(error).__name__)
    if key in _COOKIE_EXTRACTION_WARNED:
        return
    _COOKIE_EXTRACTION_WARNED.add(key)
    location = f" at {path}" if path is not None else ""
    detail = str(error).replace("\n", " ")[:180]
    log_warning(
        f"[X COOKIE] {source} extraction failed for {domain}{location} "
        f"({type(error).__name__}): {detail}"
    )


def _browser_cookie_db_candidates(home: Optional[Path] = None) -> list[tuple[str, str, Path, Path]]:
    """Known Linux browser profile databases as (label, loader, root, database)."""
    home = home or Path.home()
    roots = [
        ("Firefox", "firefox", home / ".mozilla" / "firefox"),
        ("Firefox Snap", "firefox", home / "snap" / "firefox" / "common" / ".mozilla" / "firefox"),
        ("Firefox Flatpak", "firefox", home / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox"),
        ("LibreWolf", "librewolf", home / ".librewolf"),
        ("LibreWolf Flatpak", "librewolf", home / ".var" / "app" / "io.gitlab.librewolf-community" / ".librewolf"),
        ("Firedragon", "firefox", home / ".firedragon"),
        ("Firedragon Flatpak", "firefox", home / ".var" / "app" / "org.garudalinux.firedragon" / ".firedragon"),
        ("Chrome", "chrome", home / ".config" / "google-chrome"),
        ("Chrome Snap", "chrome", home / "snap" / "chromium" / "common" / "chromium"),
        ("Chromium", "chromium", home / ".config" / "chromium"),
        ("Chromium Flatpak", "chromium", home / ".var" / "app" / "org.chromium.Chromium" / "config" / "chromium"),
        ("Brave", "brave", home / ".config" / "BraveSoftware" / "Brave-Browser"),
        ("Brave Flatpak", "brave", home / ".var" / "app" / "com.brave.Browser" / "config" / "BraveSoftware" / "Brave-Browser"),
    ]
    candidates: list[tuple[str, str, Path, Path]] = []
    seen: set[Path] = set()
    for label, loader_name, root in roots:
        if not root.is_dir():
            continue
        # Firefox-family profile roots normally hold <profile>/cookies.sqlite.
        if loader_name in ("firefox", "librewolf"):
            possible = [root / "cookies.sqlite"]
            try:
                possible.extend(root.glob("*/cookies.sqlite"))
                # Custom profiles can be nested in a non-default subdirectory.
                possible.extend(root.glob("*/*/cookies.sqlite"))
            except OSError as e:
                _cookie_extraction_warning(label, "x.com", e, root)
        else:
            # Chromium migrated to Network/Cookies, but older versions used
            # <profile>/Cookies. Cover both layouts and a root-level profile.
            possible = [
                root / "Cookies",
                root / "Network" / "Cookies",
            ]
            try:
                possible.extend(root.glob("*/Network/Cookies"))
                possible.extend(root.glob("*/Cookies"))
            except OSError as e:
                _cookie_extraction_warning(label, "x.com", e, root)
        for database in possible:
            try:
                resolved = database.resolve()
            except OSError:
                resolved = database
            if database.is_file() and resolved not in seen:
                seen.add(resolved)
                candidates.append((label, loader_name, root, database))
    return candidates


def _load_cookies_from_profile_copy(loader, loader_name: str, profile_root: Path,
                                    database: Path, domain: str) -> list:
    """Copy a live SQLite cookie DB and its WAL sidecars before parsing it.

    SQLite WAL data is not necessarily checkpointed into the main database while
    a browser is open. Copy the -wal sidecar too, so recent cookies remain visible.
    Do not copy -shm: its coordination/lock state belongs to the live database
    participants, and SQLite will rebuild a fresh shared-memory index for the copy.
    The copy is short-lived and never modifies the browser's original profile.
    """
    with tempfile.TemporaryDirectory(prefix="kaiacord-x-cookies-") as temp_dir:
        temp_root = Path(temp_dir)
        try:
            relative = database.relative_to(profile_root)
        except ValueError:
            relative = Path(database.name)
        copied_db = temp_root / relative
        copied_db.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(database, copied_db)
        for suffix in ("-wal",):
            sidecar = Path(str(database) + suffix)
            if sidecar.is_file():
                # A sidecar can disappear between is_file and copy2 while the
                # browser checkpoints it. Keep the main copy usable if that
                # happens, but report the race so session failures are explainable.
                try:
                    shutil.copy2(sidecar, Path(str(copied_db) + suffix))
                except OSError as e:
                    _cookie_extraction_warning(
                        f"{loader_name} SQLite {suffix} sidecar", domain, e, sidecar
                    )
        kwargs = {"cookie_file": str(copied_db), "domain_name": domain}
        # Chromium decryption may consult Local State; pass the original key
        # file explicitly where the browser profile exposes one.
        local_state = profile_root / "Local State"
        if loader_name not in ("firefox", "librewolf") and local_state.is_file():
            kwargs["key_file"] = str(local_state)
        return list(loader(**kwargs))


def _cookie_dict_for_source(cookies) -> dict:
    """Build a cookie map from one browser/profile only (never mix sessions)."""
    result = {}
    for cookie in cookies:
        name = getattr(cookie, "name", None)
        value = getattr(cookie, "value", None)
        if name and value is not None:
            result[name] = value
    return result


def _extract_browser_cookies() -> dict:
    """Extract X cookies from supported browsers, including common Linux profiles.

    Try browser_cookie3's own detection first; on a locked SQLite database,
    retry known profile paths from a short-lived copy including the WAL file.
    Cookies from different profiles are never merged, as that could pair an
    auth_token from one login with the CSRF cookie from another.
    """
    try:
        import browser_cookie3
    except ImportError as e:
        log_error("browser_cookie3 not installed. Cannot recover the X session from browser cookies.")
        _cookie_extraction_warning("browser_cookie3 import", "x.com", e)
        return {}

    domains = ("x.com", "twitter.com")
    browser_loaders = (
        ("Chrome", "chrome"),
        ("Chromium", "chromium"),
        ("Brave", "brave"),
        ("Firefox", "firefox"),
        ("LibreWolf", "librewolf"),
    )
    attempted = 0
    auth_only_fallback = None

    def consider(source: str, cookies: list) -> Optional[dict]:
        nonlocal auth_only_fallback
        jar = _cookie_dict_for_source(cookies)
        if "auth_token" not in jar:
            return None
        if "ct0" in jar:
            log_info(f"[X COOKIE] Found an auth_token and matching ct0 from {source}.")
            return jar
        # Preserve the prior contract as a final fallback, but never fill ct0
        # from another browser/profile.
        if auth_only_fallback is None:
            auth_only_fallback = jar
        log_debug(f"[X COOKIE] {source} had auth_token but no ct0; trying other profiles.")
        return None

    # First use package autodetection, collecting both domains per browser so
    # the auth cookie and CSRF cookie come from the same detected source.
    for label, loader_name in browser_loaders:
        loader = getattr(browser_cookie3, loader_name, None)
        if not callable(loader):
            log_debug(f"[X COOKIE] browser_cookie3 has no {loader_name} loader; skipping {label}.")
            continue
        source_cookies = []
        for domain in domains:
            attempted += 1
            try:
                source_cookies.extend(list(loader(domain_name=domain)))
            except Exception as e:
                _cookie_extraction_warning(f"{label} autodetection", domain, e)
        valid = consider(f"{label} autodetection", source_cookies)
        if valid is not None:
            return valid

    # If autodetection failed (locked/open profile, non-standard location, or
    # sandboxed install), retry each explicit database as its own cookie source.
    for label, loader_name, profile_root, database in _browser_cookie_db_candidates():
        loader = getattr(browser_cookie3, loader_name, None)
        # The database format is family-based. LibreWolf uses Firefox's
        # cookies.sqlite schema; Chromium/Brave-compatible readers may also
        # be exposed only through browser_cookie3.chrome in older releases.
        if not callable(loader) and loader_name == "librewolf":
            loader = getattr(browser_cookie3, "firefox", None)
        if not callable(loader) and loader_name in ("brave", "chromium"):
            loader = getattr(browser_cookie3, "chrome", None)
        if not callable(loader):
            _cookie_extraction_warning(
                f"{label} profile loader unavailable", "x.com",
                RuntimeError(f"browser_cookie3 has no {loader_name}/compatible loader"), database,
            )
            continue
        source_cookies = []
        for domain in domains:
            attempted += 1
            try:
                source_cookies.extend(_load_cookies_from_profile_copy(
                    loader, loader_name, profile_root, database, domain
                ))
            except Exception as e:
                _cookie_extraction_warning(f"{label} copied-profile", domain, e, database)
        valid = consider(f"{label} profile {database}", source_cookies)
        if valid is not None:
            return valid

    if auth_only_fallback is not None:
        log_warning(
            "[X COOKIE] Found auth_token but no matching ct0 in any single browser/profile; "
            "using the auth_token-only fallback. X may still require a fresh login."
        )
        return auth_only_fallback

    log_warning(
        f"[X COOKIE] No auth_token found after {attempted} browser/profile extraction attempts. "
        "Check that a browser is logged in to X and that its profile is readable."
    )
    return {}
