"""
Test: Bluesky Integration
=========================

Unit tests for the Bluesky posting module.
"""

import pytest
from unittest.mock import Mock, AsyncMock, patch
from utils.infrastructure.system.yaml_config import config


class TestBlueskyModule:
    """Tests for kaia_bluesky.py"""
    
    def test_is_bluesky_configured_without_env(self):
        """Test that unconfigured Bluesky returns False"""
        with patch.dict('os.environ', {'DISCORD_TOKEN': 'dummy'}, clear=True):
            from utils.social.kaia_bluesky import is_bluesky_configured
            assert is_bluesky_configured() is False
    
    def test_is_bluesky_configured_with_env(self):
        """Test that configured Bluesky returns True.

        is_bluesky_configured() checks BOTH credentials and the bluesky.enabled flag, so
        this test pins the flag on rather than inheriting the deployment config. The live
        config has Bluesky disabled (the account was deleted in Sept 2026); that is a
        deployment choice and must not decide whether credential detection is covered.
        """
        with patch.dict('os.environ', {
            'DISCORD_TOKEN': 'dummy',
            'BLUESKY_HANDLE': 'test.bsky.social',
            'BLUESKY_APP_PASSWORD': 'test-password'
        }), patch.object(type(config), 'bluesky_enabled', property(lambda self: True)):
            from utils.social.kaia_bluesky import is_bluesky_configured
            # Need to reimport to pick up env change
            import importlib
            import utils.social.kaia_bluesky as bsky_module
            importlib.reload(bsky_module)
            assert bsky_module.is_bluesky_configured() is True

    def test_is_bluesky_configured_respects_disabled_flag(self):
        """Credentials alone are not enough: the enabled flag gates the integration.

        Regression guard for the Sept 2026 shutdown — with the account deleted, leaving
        credentials in .env must not be enough to bring the integration back to life.
        """
        with patch.dict('os.environ', {
            'DISCORD_TOKEN': 'dummy',
            'BLUESKY_HANDLE': 'test.bsky.social',
            'BLUESKY_APP_PASSWORD': 'test-password'
        }), patch.object(type(config), 'bluesky_enabled', property(lambda self: False)):
            import importlib
            import utils.social.kaia_bluesky as bsky_module
            importlib.reload(bsky_module)
            assert bsky_module.is_bluesky_configured() is False
    
    @pytest.mark.asyncio
    async def test_post_to_bluesky_without_client(self):
        """Test posting fails gracefully without credentials"""
        with patch.dict('os.environ', {'DISCORD_TOKEN': 'dummy'}, clear=True):
            from utils.social.kaia_bluesky import post_to_bluesky
            import importlib
            import utils.social.kaia_bluesky as bsky_module
            importlib.reload(bsky_module)
            
            # Clear the client
            bsky_module._client = None
            
            success, result = await bsky_module.post_to_bluesky("Test post")
            assert success is False
            assert "not available" in result.lower() or "not configured" in result.lower()
    
    @pytest.mark.asyncio
    async def test_post_truncation(self):
        """A long post goes out as a thread, every part within Bluesky's 300 characters."""
        long_text = "word " * 80
        
        with patch.dict('os.environ', {
            'BLUESKY_HANDLE': 'test.bsky.social',
            'BLUESKY_APP_PASSWORD': 'test-password'
        }):
            from utils.social.kaia_bluesky import post_to_bluesky
            
            # Mock the client
            mock_client = AsyncMock()
            mock_client.send_post = AsyncMock(return_value=Mock(uri="at://test/post/123", cid="cid"))
            
            with patch('utils.social.kaia_bluesky.get_bluesky_client', return_value=mock_client):
                success, result = await post_to_bluesky(long_text)

            assert success is True
            posted = [call.args[0] for call in mock_client.send_post.await_args_list]
            assert len(posted) == 2
            assert all(len(text) <= 300 for text in posted)
            assert sum(text.count("word") for text in posted) == 80


# ── A retry must never re-post what is already live ───────────────────

@pytest.fixture
def atproto_loaded():
    """The library loads on first use, and a test that stands in for its client
    skips that load, which brings the post models too."""
    import utils.social.kaia_bluesky as bs
    bs._ensure_atproto()


@pytest.mark.asyncio
async def test_a_mid_thread_failure_does_not_repost_the_root(monkeypatch, atproto_loaded):
    """The retry used to wrap the whole thread, root included. A blip on post 2
    of 3 sent it back to the top and put a second identical root on a public
    timeline, with the first one orphaned under a partial thread."""
    import utils.social.kaia_bluesky as bs

    sent: list[str] = []

    class _Ref:
        def __init__(self, n): self.uri, self.cid = f"at://post/{n}", f"cid{n}"

    class _Client:
        def __init__(self): self.fail_next = False
        async def send_post(self, text, reply_to=None):
            sent.append(text)
            if text == "second" and sum(s == "second" for s in sent) == 1:
                raise RuntimeError("transient blip")
            return _Ref(len(sent))

    client = _Client()

    async def _get(force_new=False):
        return client

    monkeypatch.setattr(bs, "get_bluesky_client", _get)
    monkeypatch.setattr(bs, "AsyncClient", object)

    ok, uri = await bs.post_thread_to_bluesky(["first", "second", "third"])

    assert ok is True
    assert sent.count("first") == 1, f"the root was posted {sent.count('first')} times: {sent}"
    assert sent.count("third") == 1
    assert uri == "at://post/1"


@pytest.mark.asyncio
async def test_a_live_root_reports_success_even_if_the_tail_fails(monkeypatch, atproto_loaded):
    """Reporting failure while the root is live invites the caller to post the
    whole thing again — the exact duplicate this guards against."""
    import utils.social.kaia_bluesky as bs

    class _Ref:
        uri, cid = "at://post/root", "cidroot"

    class _Client:
        async def send_post(self, text, reply_to=None):
            if reply_to is not None:
                raise RuntimeError("always fails on continuations")
            return _Ref()

    async def _get(force_new=False):
        return _Client()

    monkeypatch.setattr(bs, "get_bluesky_client", _get)
    monkeypatch.setattr(bs, "AsyncClient", object)

    ok, uri = await bs.post_thread_to_bluesky(["root text", "tail text"])
    assert ok is True and uri == "at://post/root"


@pytest.mark.asyncio
async def test_a_failure_before_anything_is_posted_reports_failure(monkeypatch, atproto_loaded):
    import utils.social.kaia_bluesky as bs

    class _Client:
        async def send_post(self, text, reply_to=None):
            raise RuntimeError("auth rejected")

    async def _get(force_new=False):
        return _Client()

    monkeypatch.setattr(bs, "get_bluesky_client", _get)
    monkeypatch.setattr(bs, "AsyncClient", object)

    ok, err = await bs.post_thread_to_bluesky(["only"])
    assert ok is False and "auth rejected" in err


@pytest.mark.asyncio
async def test_a_live_root_is_reported_when_there_is_no_client_to_finish_with(monkeypatch, atproto_loaded):
    import utils.social.kaia_bluesky as bs
    sent = []

    class _Client:
        async def send_post(self, text, reply_to=None):
            if reply_to is not None:
                raise RuntimeError("session expired")
            sent.append(text)
            return type("Ref", (), {"uri": "at://post/root", "cid": "c"})()

    async def _get(force_new=False):
        return None if force_new else _Client()

    monkeypatch.setattr(bs, "get_bluesky_client", _get)
    monkeypatch.setattr(bs, "AsyncClient", object)
    assert await bs.post_thread_to_bluesky(["root text", "tail text"]) == (True, "at://post/root")
    assert sent == ["root text"]
