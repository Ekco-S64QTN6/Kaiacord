"""Strudel-specific audio routing must not mutate the bot's environment."""

from utils.audio import strudel_engine


def test_chromium_receives_private_pulse_sink_environment(monkeypatch):
    monkeypatch.delenv("PULSE_SINK", raising=False)
    env = strudel_engine._browser_environment()

    assert env["PULSE_SINK"] == strudel_engine.SINK_NAME
    assert "PULSE_SINK" not in __import__("os").environ


def test_browser_environment_preserves_other_variables_without_mutating_input():
    original = {"PATH": "/test/bin", "OTHER_FLAG": "keep"}
    env = strudel_engine._browser_environment(original)

    assert env == {
        "PATH": "/test/bin",
        "OTHER_FLAG": "keep",
        "PULSE_SINK": strudel_engine.SINK_NAME,
    }
    assert original == {"PATH": "/test/bin", "OTHER_FLAG": "keep"}



def test_http_server_uses_os_assigned_port_and_closes_socket_and_thread():
    from utils.audio.strudel_engine import StrudelEngine

    engine = StrudelEngine()
    engine._serve()
    server = engine._srv
    thread = engine._srv_thread
    address = server.server_address

    assert address[0] == "127.0.0.1"
    assert engine.port == address[1]
    assert thread.is_alive()
    assert server.fileno() >= 0

    engine._close_server()

    assert server.fileno() == -1
    assert not thread.is_alive()
    assert engine._srv is None
    assert engine._srv_thread is None
    assert engine.port == 0

    # Cleanup remains safe on repeated calls.
    engine._close_server()


def test_player_attaches_to_the_app_window_without_opening_a_tab(monkeypatch):
    from unittest.mock import MagicMock
    from playwright import sync_api

    monkeypatch.setattr(strudel_engine, "assets_present", lambda: True)
    monkeypatch.setattr(strudel_engine, "ensure_sink", lambda: True)
    pw = MagicMock()
    monkeypatch.setattr(sync_api, "sync_playwright", lambda: pw)
    launch = pw.start.return_value.chromium.launch_persistent_context
    context = launch.return_value
    page = MagicMock()
    context.pages = [page]
    engine = strudel_engine.StrudelEngine(show_window=True)
    monkeypatch.setattr(engine, "_serve", lambda: None)
    engine.port = 45678
    try:
        engine.start()
        opts = launch.call_args.kwargs
        url = "http://127.0.0.1:45678/player.html"
        assert "--app=" + url in opts["args"]
        assert "about:blank" in opts["ignore_default_args"]
        assert "--enable-automation" in opts["ignore_default_args"]
        assert opts["user_data_dir"] == "" and opts["no_viewport"] and not opts["headless"]
        assert opts["env"]["PULSE_SINK"] == strudel_engine.SINK_NAME
        assert engine._page is page
        context.new_page.assert_not_called()
    finally:
        engine.close()
    context.close.assert_called_once()
