"""Real-browser pointer tests for cue banks, beat loops, slip rolls and live jog recovery."""
from __future__ import annotations

import io
import json
import time
import types

import numpy as np
import pytest
from playwright.sync_api import sync_playwright

from utils.audio import dj_dashboard as D
from utils.audio import library
from utils.audio import records as R
from utils.audio.beatgrid import Grid


@pytest.fixture
def booth(monkeypatch, tmp_path):
    """Run the actual loopback booth against one deterministic in-memory deck."""
    guild_id = 918273
    grid = Grid(120.0, 0.0, 8.0)
    frame_count = 20 * R.FRAMES_PER_S
    values = (np.arange(frame_count, dtype=np.int16) % 14000) + 1000
    payload = np.repeat(values, R.FRAME_SAMPLES * 2).tobytes()

    def factory(_path, ratio, gain=0.0, offset=0.0, semitones=0):
        start = int(round(offset / ratio * R.FRAMES_PER_S))
        return io.BytesIO(payload[start * R.FRAME_BYTES:])

    record = library.Record(
        path="/virtual/dj-booth-playwright-track.wav",
        artist="Browser Test",
        title="Gesture Track",
        bpm=120,
        key="8A",
        genre="House",
    )
    first = R.Deck(record, 1.0, 300.0, factory)
    first.grid = grid
    deadline = time.monotonic() + 3.0
    while not first.ready(100) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert first.ready(100), "the deterministic deck decoder did not warm"

    voice = types.SimpleNamespace(
        guild=types.SimpleNamespace(id=guild_id),
        channel=types.SimpleNamespace(name="Browser Booth", members=[]),
    )
    monkeypatch.setattr(R, "_measure_library", lambda *a, **k: None)     # it put the library's sets over a test's own
    session = R.RecordsSession(voice, [], "Playwright")
    source = R.CrossfadeSource(
        first,
        lambda _deck: None,
        stream_factory=factory,
        grid_at=lambda *_args: grid,
    )
    source.rides = False
    session.source = source
    session._humans = lambda: ["Browser Test"]
    session.names = ["Browser Test — Gesture Track"]

    monkeypatch.setattr(
        D, "_cfg",
        lambda key, default=None: 0 if key == "dj_dashboard_port" else default,
    )
    monkeypatch.setattr(D, "_mood", lambda: {"arousal": 0.5})
    monkeypatch.setattr(D, "_want_wave", lambda track_path: D.track_id(track_path))
    monkeypatch.setattr(D.record_cues, "record_key", lambda item: item.path)
    monkeypatch.setattr(
        D.record_cues,
        "telemetry_path",
        lambda _name: str(tmp_path / "cues.json"),
    )
    D.record_cues.clear_cache()
    monkeypatch.setitem(R._sessions, guild_id, session)

    base = D.serve()
    assert base.startswith("http://127.0.0.1:"), "the DJ booth HTTP server did not start"
    yield session, source, record, base

    server, D._server = D._server, None
    if server is not None:
        server.shutdown()
        server.server_close()
    source.cleanup()
    R._sessions.pop(guild_id, None)
    D.record_cues.clear_cache()


def _wait_for_ui_state(page, selector: str, value: str) -> None:
    page.wait_for_function(
        """({selector, value}) => {
          const element = document.querySelector(selector);
          return !!element && element.textContent.trim() === value;
        }""",
        arg={"selector": selector, "value": value},
        timeout=10000,
    )


def _real_post_click(page, locator, route: str, expected_status: int = 200, **options) -> None:
    with page.expect_response(
        lambda response: response.url.endswith(route)
        and response.request.method == "POST"
    ) as response_info:
        locator.click(**options)
    assert response_info.value.status == expected_status


def test_real_clicks_store_overwrite_recall_clear_cues_and_control_beat_loops(booth):
    _session, source, record, base = booth
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.add_init_script("localStorage.setItem('kaia.fx', '0')")
        try:
            response = page.goto(base, wait_until="domcontentloaded", timeout=15000)
            assert response is not None and response.ok
            _wait_for_ui_state(page, "#deck1 [data-f=state]", "ON AIR")

            memory = page.locator('#deck1 [data-cue-kind="memory"]')
            _real_post_click(page, memory, "/cuebank")
            page.wait_for_function(
                "() => document.querySelector('#deck1 [data-cue-kind=memory]').classList.contains('filled')",
                timeout=5000,
            )
            first_memory = D.record_cues.load(record)["memory"]
            assert first_memory == pytest.approx(source.current.at() * source.current.ratio)

            for _ in range(40):
                source.read()
            _real_post_click(page, memory, "/cuebank", modifiers=["Shift"])
            overwritten_memory = D.record_cues.load(record)["memory"]
            assert overwritten_memory > first_memory + 0.5

            _real_post_click(page, memory, "/cuebank", button="right")
            page.wait_for_function(
                "() => !document.querySelector('#deck1 [data-cue-kind=memory]').classList.contains('filled')",
                timeout=5000,
            )
            assert D.record_cues.load(record)["memory"] is None

            hot = page.locator('#deck1 [data-cue-kind="hot"][data-cue-index="0"]')
            _real_post_click(page, hot, "/cuebank")
            page.wait_for_function(
                """() => document.querySelector('#deck1 [data-cue-kind="hot"][data-cue-index="0"]').classList.contains('filled')""",
                timeout=5000,
            )
            first_hot = D.record_cues.load(record)["hot"][0]
            for _ in range(35):
                source.read()
            _real_post_click(page, hot, "/cuebank", modifiers=["Shift"])
            overwritten_hot = D.record_cues.load(record)["hot"][0]
            assert overwritten_hot > first_hot + 0.5

            for _ in range(30):
                source.read()
            old_deck = source.current
            _real_post_click(page, hot, "/cuebank")
            assert source.current is not old_deck
            assert source.current.at() * source.current.ratio == pytest.approx(
                overwritten_hot, abs=0.04
            )
            _real_post_click(page, hot, "/cuebank", button="right")
            page.wait_for_function(
                """() => !document.querySelector('#deck1 [data-cue-kind="hot"][data-cue-index="0"]').classList.contains('filled')""",
                timeout=5000,
            )
            assert D.record_cues.load(record)["hot"][0] is None

            one_beat = page.locator('#deck1 [data-loop-beats="1"]')
            _real_post_click(page, one_beat, "/loop", expected_status=204)
            _wait_for_ui_state(page, "#deck1 [data-loop-status]", "ARM 1")
            loop_deck = source.current
            loop = loop_deck._loop
            assert loop is not None and loop.beats == 1

            while loop_deck.played < loop.start_played:
                source.read()
            _wait_for_ui_state(page, "#deck1 [data-loop-status]", "LOOP 1")
            exit_button = page.locator("#deck1 [data-loop-exit]")
            assert exit_button.is_enabled()
            _real_post_click(page, exit_button, "/loop", expected_status=204)
            assert source._pending_loop_exit is not None
            for _ in range(len(loop.frames) + 3):
                if source.current is not loop_deck:
                    break
                source.read()
            assert source.current is not loop_deck
            assert source.current._loop is None
            assert source.current.at(0) * source.current.ratio == pytest.approx(
                loop.end_own, abs=0.04
            )
            _wait_for_ui_state(page, "#deck1 [data-loop-status]", "OFF")
        finally:
            page.close()
            browser.close()


def test_real_browser_controls_the_tempo_synced_master_echo(booth):
    _session, source, _record, base = booth
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.add_init_script("localStorage.setItem('kaia.fx', '0')")
        try:
            response = page.goto(base, wait_until="domcontentloaded", timeout=15000)
            assert response is not None and response.ok
            _wait_for_ui_state(page, "#deck1 [data-f=state]", "ON AIR")

            echo = page.locator("#echoToggle")
            assert echo.text_content().strip() == "ECHO OFF"

            # Set up the next throw while it is idle. Polling renderer state
            # must not overwrite the operator's next-throw settings.
            page.locator("#echoBeats").select_option("2")
            feedback = page.locator("#echoFeedback")
            feedback.focus()
            feedback.press("ArrowRight")
            page.wait_for_timeout(250)
            assert page.locator("#echoBeats").input_value() == "2"
            assert feedback.input_value() == "0.4"

            with page.expect_response(
                lambda result: result.url.endswith("/fx/echo")
                and result.request.method == "POST"
            ) as enabled_response:
                echo.click()
            assert enabled_response.value.status == 204
            assert source.effects.active
            assert source.effects.snapshot()["beats"] == 2.0
            assert source.effects.snapshot()["feedback"] == pytest.approx(0.4)
            _wait_for_ui_state(page, "#echoToggle", "ECHO ON")
            for _ in range(26):
                source.read()
            assert source.effects.snapshot()["enabled"] is True
            assert np.max(np.abs(source.effects._buffer)) > 0

            with page.expect_response(
                lambda result: result.url.endswith("/fx/echo")
                and result.request.method == "POST"
            ) as stopped_response:
                echo.click()
            assert stopped_response.value.status == 204
            assert source.effects.tail_active
            _wait_for_ui_state(page, "#echoToggle", "ECHO TAIL")

            with page.expect_response(
                lambda result: result.url.endswith("/reset")
                and result.request.method == "POST"
            ) as reset_response:
                page.locator("#auto").click()
            assert reset_response.value.status == 204
            assert not source.effects.active and not source.effects.tail_active
        finally:
            page.close()
            browser.close()


def test_real_browser_holds_and_releases_a_slip_roll_on_the_live_deck(booth):
    _session, source, _record, base = booth
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.add_init_script("localStorage.setItem('kaia.fx', '0')")
        try:
            response = page.goto(base, wait_until="domcontentloaded", timeout=15000)
            assert response is not None and response.ok
            _wait_for_ui_state(page, "#deck1 [data-f=state]", "ON AIR")

            roll = page.locator('#deck1 [data-roll-beats="1"]')
            assert roll.is_enabled()
            box = roll.bounding_box()
            assert box is not None
            x = box["x"] + box["width"] / 2
            y = box["y"] + box["height"] / 2
            page.mouse.move(x, y)
            with page.expect_response(
                lambda result: result.url.endswith("/roll")
                and result.request.method == "POST"
            ) as hold_response:
                page.mouse.down()
            assert hold_response.value.status == 204

            deck = source.current
            assert deck is not None and deck._roll is not None
            armed = deck._roll
            while deck.played < armed.start_played:
                source.read()
            _wait_for_ui_state(page, "#deck1 [data-loop-status]", "SLIP 1")

            # The first pass is entered from the record before the roll, every
            # later one from the roll's own end: the crossover's tail of that
            # join differs, so passes repeat to the sample from the second on.
            [source.read() for _ in range(len(armed.frames))]
            second_cycle = [source.read() for _ in range(len(armed.frames))]
            third_cycle = [source.read() for _ in range(len(armed.frames))]
            assert second_cycle == third_cycle
            assert deck._roll is not None
            assert deck.played >= armed.start_played + 3 * len(armed.frames)
            live_after_hold = (
                deck.played * R.FRAME_SAMPLES - deck.pad
            ) / R.RATE + deck.offset / deck.ratio
            assert live_after_hold > armed.end_own / deck.ratio

            with page.expect_response(
                lambda result: result.url.endswith("/roll")
                and result.request.method == "POST"
            ) as release_response:
                page.mouse.up()
            assert release_response.value.status == 204
            assert deck._roll is not None and deck._roll.release_played is not None
            for _ in range(R.SLIP_ROLL_RELEASE_FRAMES):
                source.read()
            assert deck._roll is None
            assert deck.at() == pytest.approx(
                (deck.played * R.FRAME_SAMPLES - deck.pad) / R.RATE + deck.offset / deck.ratio
            )
            _wait_for_ui_state(page, "#deck1 [data-loop-status]", "OFF")
        finally:
            page.mouse.up()
            page.close()
            browser.close()


def test_real_browser_jog_platter_bends_live_playback_and_returns_to_neutral(booth):
    _session, source, _record, base = booth
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.add_init_script("localStorage.setItem('kaia.fx', '0')")
        try:
            response = page.goto(base, wait_until="domcontentloaded", timeout=15000)
            assert response is not None and response.ok
            _wait_for_ui_state(page, "#deck1 [data-f=state]", "ON AIR")

            jog = page.locator('#deck1 [data-c="jog"]')
            box = jog.bounding_box()
            assert box is not None
            cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            radius = min(box["width"], box["height"]) * 0.36
            page.mouse.move(cx, cy - radius)
            page.mouse.down()

            with page.expect_response(
                lambda result: result.url.endswith("/bend")
                and result.request.method == "POST"
                and json.loads(result.request.post_data or "{}").get("action") == "set"
            ) as bend_response:
                # A clockwise quarter-turn on the platter is a +4% temporary bend.
                page.mouse.move(cx + radius, cy, steps=8)
            assert bend_response.value.status == 204
            deck = source.current
            assert deck is not None
            # The first value goes out at once and the newest follows it. Real
            # pointer events sample the chord at browser-pixel positions: a clear
            # clockwise speed-up, not an exact geometric quarter-turn.
            deadline = time.monotonic() + 3.0
            while deck.bend["target"] <= 1.03 and time.monotonic() < deadline:
                page.wait_for_timeout(20)
            assert 1.03 < deck.bend["target"] <= 1.08

            start_samples = deck._source_samples
            for _ in range(20):
                source.read()
            # Additional coalesced pointer events may update the target while
            # the renderer advances; the applied rate need not equal the first
            # request observed above, but it must remain a clockwise speed-up.
            assert 1.01 < deck.bend["rate"] <= 1.08
            assert deck._source_samples - start_samples > 20 * R.FRAME_SAMPLES
            assert deck.at() > start_samples / R.RATE

            with page.expect_response(
                lambda result: result.url.endswith("/bend")
                and result.request.method == "POST"
                and json.loads(result.request.post_data or "{}").get("action") == "release"
            ) as release_response:
                page.mouse.up()
            assert release_response.value.status == 204
            for _ in range(R.PITCH_BEND_RAMP_FRAMES + 1):
                source.read()
            assert deck.bend["active"] is False
            assert deck.bend["rate"] == pytest.approx(1.0)
            page.wait_for_function(
                "() => { const e = document.querySelector('#deck1 [data-f=meta]'); return !!e && e.textContent.includes('JOG READY'); }",
                timeout=5000,
            )
        finally:
            page.mouse.up()
            page.close()
            browser.close()


def test_real_browser_can_acknowledge_an_expired_jog_hold_from_the_platter(booth):
    _session, source, _record, base = booth
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.add_init_script("localStorage.setItem('kaia.fx', '0')")
        try:
            response = page.goto(base, wait_until="domcontentloaded", timeout=15000)
            assert response is not None and response.ok
            _wait_for_ui_state(page, "#deck1 [data-f=state]", "ON AIR")

            deck = source.current
            assert deck is not None
            # Model the engine's 10-second safety return after the originating
            # tab/pointer state was lost. The samples are already at unity;
            # only the explicit acknowledgement latch remains.
            with source._lock:
                deck._bend_target = 1.0
                deck._bend_rate = 1.0
                deck._bend_ramp_remaining = 0
                deck._bend_hold_active = False
                deck._bend_expired = True

            page.wait_for_function(
                "() => { const e = document.querySelector('#deck1 [data-f=meta]'); return !!e && e.textContent.includes('JOG RELEASE'); }",
                timeout=5000,
            )
            jog = page.locator('#deck1 [data-c="jog"]')
            assert "acknowledge" in (jog.get_attribute("title") or "")
            box = jog.bounding_box()
            assert box is not None

            with page.expect_response(
                lambda result: result.url.endswith("/bend")
                and result.request.method == "POST"
                and json.loads(result.request.post_data or "{}").get("action") == "release"
            ) as release_response:
                page.mouse.click(box["x"] + box["width"] / 2,
                                 box["y"] + box["height"] / 2)
            assert release_response.value.status == 204
            assert deck.bend["expired"] is False
            page.wait_for_function(
                "() => { const e = document.querySelector('#deck1 [data-f=meta]'); return !!e && e.textContent.includes('JOG READY'); }",
                timeout=5000,
            )
        finally:
            page.close()
            browser.close()



def test_real_browser_pitch_fader_is_persistent_and_resets_to_unity(booth):
    _session, source, _record, base = booth
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.add_init_script("localStorage.setItem('kaia.fx', '0')")
        try:
            response = page.goto(base, wait_until="domcontentloaded", timeout=15000)
            assert response is not None and response.ok
            _wait_for_ui_state(page, "#deck1 [data-f=state]", "ON AIR")
            pitch = page.locator('#deck1 [data-f="pitch-slider"]')
            assert pitch.is_enabled()
            with page.expect_response(
                lambda result: result.url.endswith("/pitch")
                and result.request.method == "POST"
                and json.loads(result.request.post_data or "{}").get("rate") == pytest.approx(1.06)
            ) as speed_response:
                pitch.evaluate(
                    "(el) => { el.focus(); el.value = '106'; el.dispatchEvent(new Event('input', {bubbles: true})); }"
                )
            assert speed_response.value.status == 204
            deck = source.current
            assert deck is not None
            for _ in range(R.PITCH_BEND_RAMP_FRAMES + 1):
                source.read()
            assert deck.pitch_rate == pytest.approx(1.06)
            assert deck.playback_rate == pytest.approx(1.06)
            page.wait_for_function(
                "() => document.querySelector('#deck1 [data-f=pitch-value]')?.textContent === '+6.0%'",
                timeout=5000,
            )
            with page.expect_response(
                lambda result: result.url.endswith("/pitch")
                and result.request.method == "POST"
                and json.loads(result.request.post_data or "{}").get("rate") == pytest.approx(1.0)
            ) as neutral_response:
                pitch.evaluate(
                    "(el) => { el.value = '100'; el.dispatchEvent(new Event('input', {bubbles: true})); }"
                )
            assert neutral_response.value.status == 204
            for _ in range(R.PITCH_BEND_RAMP_FRAMES + 1):
                source.read()
            assert deck.pitch_rate == pytest.approx(1.0)
            assert deck.playback_rate == pytest.approx(1.0)
        finally:
            page.close()
            browser.close()


def test_real_browser_cancelled_touch_lets_go_of_the_crossfader(booth):
    _session, source, _record, base = booth
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1600, "height": 1100}, has_touch=True)
        page = context.new_page()
        page.add_init_script("localStorage.setItem('kaia.fx', '0')")
        try:
            page.goto(base, wait_until="domcontentloaded", timeout=15000)
            _wait_for_ui_state(page, "#deck1 [data-f=state]", "ON AIR")
            fader = page.locator("#xf")
            fader.scroll_into_view_if_needed()
            box = fader.bounding_box()
            x, y = box["x"] + box["width"] * 0.25, box["y"] + box["height"] / 2
            cdp = context.new_cdp_session(page)
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
            deadline = time.monotonic() + 3.0
            while source.controls.xfader is None and time.monotonic() < deadline:
                page.wait_for_timeout(50)
            put = source.controls.xfader
            assert put is not None and put < 0.4, "the touch did not move the crossfader"
            cdp.send("Input.dispatchTouchEvent", {"type": "touchCancel", "touchPoints": []})
            page.mouse.move(box["x"] + box["width"] * 0.6, y)
            page.mouse.move(box["x"] + box["width"] * 0.9, y)
            page.wait_for_timeout(400)
            assert source.controls.xfader == pytest.approx(put)
        finally:
            context.close()
            browser.close()


def test_real_browser_gaze_and_lanes_follow_the_deck_the_stream_names(booth):
    _session, source, _record, base = booth
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.add_init_script("localStorage.setItem('kaia.fx', '0')")
        try:
            page.goto(base, wait_until="domcontentloaded", timeout=15000)
            _wait_for_ui_state(page, "#deck1 [data-f=state]", "ON AIR")
            # The stream names slots as strings: {"in_slot": "1"}.
            looks = page.evaluate("""() => {
              const seen = [];
              kaiaBooth.codec = {setMood() {}, speak() {}, react() {}, animator: {
                setOffsets() {}, setBehavior() {}, lookAt(x) { seen.push(x); }}};
              for (const slot of ["1", "2"]) kaiaAvatar({}, {started: true, in_slot: slot});
              return seen;
            }""")
            assert looks[0] < 0 < looks[1]

            assert source.current.set_pitch(1.06)
            for _ in range(R.PITCH_BEND_RAMP_FRAMES + 1):
                source.read()
            page.wait_for_function("S && S.decks[1].playback_rate > 1.05", timeout=5000)
            # A mark on the plan's clock nears the needle as fast as the pitched record plays.
            rate = page.evaluate("() => { S.mix = {out_slot: '1', now: 10}; const r = mixRate(); S.mix = null; return r; }")
            assert rate == pytest.approx(1.06, abs=1e-3)
        finally:
            page.close()
            browser.close()


def _open_booth(playwright, base, *, fx="0", init="", size=(1600, 1000)):
    browser = playwright.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    page.add_init_script(f"localStorage.setItem('kaia.fx', '{fx}');" + init)
    response = page.goto(base, wait_until="domcontentloaded", timeout=15000)
    assert response is not None and response.ok
    _wait_for_ui_state(page, "#deck1 [data-f=state]", "ON AIR")
    return browser, page


def test_a_knob_is_heard_while_it_is_still_being_turned(booth):
    """Sends were held back until the hand paused: a steady turn sent nothing at all."""
    _session, source, _record, base = booth
    with sync_playwright() as playwright:
        browser, page = _open_booth(playwright, base)
        try:
            sent = []
            page.on("request", lambda r: sent.append(json.loads(r.post_data or "{}"))
                    if r.url.endswith("/control") else None)
            box = page.locator('#strip1 [data-k="low"]').bounding_box()
            assert box is not None
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            for step in range(30):                  # a real turn: a move every ~10 ms, never pausing
                page.mouse.move(x, y + 2 * step)
                page.wait_for_timeout(10)
            while_turning = len(sent)
            page.mouse.up()
            assert while_turning >= 4
            assert while_turning < 30                # and not one request per pointer event
            deadline = time.monotonic() + 3.0
            want = None
            while time.monotonic() < deadline:
                want = page.evaluate("ctl(1, 'low')")
                if want is not None and abs(source.controls.channels[1]["low"] - want) < 1e-6:
                    break
                page.wait_for_timeout(20)
            assert source.controls.channels[1]["low"] == pytest.approx(want)   # the newest value lands
            assert want < 1.0
        finally:
            page.mouse.up()
            browser.close()


def test_the_booth_does_not_blur_every_frame(booth):
    """A canvas shadow is a blur, and some two hundred a frame held the whole
    booth at 30 frames a second; what glows is drawn once and stamped."""
    _session, source, _record, base = booth
    count = """
      window.__blurs = 0;
      const C = CanvasRenderingContext2D.prototype;
      for (const name of ['stroke', 'fill', 'fillRect', 'fillText', 'drawImage']) {
        const draw = C[name];
        C[name] = function (...a) { if (this.shadowBlur > 0) window.__blurs++; return draw.apply(this, a); };
      }
    """
    with sync_playwright() as playwright:
        browser, page = _open_booth(playwright, base, fx="1", init=count)
        try:
            page.wait_for_timeout(2500)             # every layer drawn once
            page.evaluate("window.__blurs = 0")
            page.wait_for_timeout(1000)
            assert page.evaluate("window.__blurs") < 60
        finally:
            browser.close()


@pytest.mark.parametrize("size", [(1600, 1000), (1920, 1040), (1366, 900), (1600, 720)])
def test_every_control_is_visible_in_the_booth_window(booth, size):
    """Rows added to the mixer and decks pushed the LOW knob out of the strip
    and the readouts over the waveform, at the size the window opens at."""
    _session, _source, _record, base = booth
    with sync_playwright() as playwright:
        browser, page = _open_booth(playwright, base, fx="1", size=size)
        try:
            look = """() => {
              const out = [], box = (e) => e.getBoundingClientRect(), one = (s) => document.querySelector(s);
              const strips = box(one('.strips')), mixer = box(one('.mixer'));
              for (const slot of [1, 2]) {
                for (const k of document.querySelectorAll(`#strip${slot} .knob`))
                  if (box(k).bottom > strips.bottom + 1) out.push(`knob ${slot} ${k.dataset.n}`);
                const deck = box(one('#deck' + slot)), ov = box(one(`#deck${slot} .ov`)), title = box(one(`#deck${slot} .dtitle`));
                for (const r of document.querySelectorAll(`#deck${slot} .ro`))
                  if (box(r).bottom > ov.top + 1 || box(r).top < title.bottom - 1) out.push(`readout ${slot}`);
                if (box(one(`#deck${slot} .loopbank`)).bottom > deck.bottom) out.push(`loops ${slot}`);
                for (const b of document.querySelectorAll(`#deck${slot} .stem`)) {
                  const r = box(b), ph = box(one(`#deck${slot} [data-f="ph"]`));
                  if (r.right > deck.right || r.bottom > deck.bottom || r.left < ph.right || r.width < 40) out.push(`stem ${slot}`);
                  for (const o of document.querySelectorAll(`#deck${slot} .transport > *:not(.stembank), #deck${slot} .loopbank > *`)) {
                    const q = box(o);
                    if (q.width && r.left < q.right - 1 && r.right > q.left + 1 && r.top < q.bottom - 1 && r.bottom > q.top + 1) out.push(`stem ${slot} over ${o.className}`);
                  }
                }
                if (box(one(`#deck${slot} .jog`)).height < 180) out.push(`jog ${slot} ${box(one(`#deck${slot} .jog`)).height}`);
              }
              if (box(one('.btns')).bottom > mixer.bottom) out.push('buttons');
              return out;
            }"""
            page.evaluate("document.fonts.ready.then(() => 0)")
            deadline = time.monotonic() + 3.0
            while page.evaluate(look) and time.monotonic() < deadline:     # fonts and panels settle
                page.wait_for_timeout(50)
            assert page.evaluate(look) == []
        finally:
            browser.close()


def test_vocal_and_melody_turn_a_records_voice_and_tune_on_and_off(booth):
    """A button per channel, as on a controller with stems: lit is what is heard."""
    _session, source, _record, base = booth
    deck = source.current
    with sync_playwright() as playwright:
        browser, page = _open_booth(playwright, base, fx="0")
        try:
            vocal, melody = page.locator('#deck1 [data-stem="vocal"]'), page.locator('#deck1 [data-stem="melody"]')
            assert vocal.is_disabled() and melody.is_disabled(), "a record not separated has no parts to turn off"
            deck._frames.extend([b"\0" * R.FRAME_BYTES * R.STEM_STREAMS] * 3)
            deck.streams = R.STEM_STREAMS
            page.wait_for_selector('#deck1 [data-stem="vocal"].on:not([disabled])', timeout=10000)
            _real_post_click(page, vocal, "/control", 204)
            assert source.controls.stems[1] == {"vocal": 0.0, "melody": None}
            # The button follows what is heard, not what was asked for.
            deck._stem_now = (0.0, 1.0)
            page.wait_for_selector('#deck1 [data-stem="vocal"].hand:not(.on)', timeout=10000)
            assert "on" in (melody.get_attribute("class") or "").split()
            _real_post_click(page, vocal, "/control", 204, button="right")
            assert source.controls.stems[1] == {"vocal": None, "melody": None}
            page.wait_for_selector('#deck1 [data-stem="vocal"]:not(.hand)', timeout=10000)
            _real_post_click(page, melody, "/control", 204)
            assert source.controls.stems[1]["melody"] == 0.0 and source.controls.stems[2]["melody"] is None
        finally:
            browser.close()


def test_matches_is_not_rebuilt_under_a_moving_jog(booth):
    """A bend moves the tempo every frame, and each move sorted and rebuilt the
    whole crate under the hand on the platter."""
    session, _source, record, base = booth
    session.crate = [record] + [
        library.Record(path=f"/virtual/{i}.wav", artist="Crate", title=f"Track {i}", bpm=118 + i, key="8A", genre="House")
        for i in range(6)]
    with sync_playwright() as playwright:
        browser, page = _open_booth(playwright, base)
        try:
            page.evaluate("loadCrate()")
            page.locator('.tab[data-tab="match"]').click()
            page.wait_for_function("() => document.querySelectorAll('#cratepane .trk').length === 6", timeout=5000)
            page.wait_for_timeout(300)
            rebuilt = page.evaluate("""async () => {
              let n = 0; const seen = new MutationObserver(() => { n++; });
              seen.observe(document.getElementById('cratepane'), { childList: true });
              const deck = S.decks[S.on_air], wait = (ms) => new Promise((r) => setTimeout(r, ms));
              for (let i = 0; i < 20; i++) {          // the stream, with a hand on the platter
                const d = S.decks[S.on_air]; d.bend = { ...d.bend, active: true }; d.tempo = 120 * (1 + 0.004 * i);
                await wait(0); renderCrate(); await wait(20);
              }
              seen.disconnect(); return n;
            }""")
            assert rebuilt <= 1
        finally:
            browser.close()


def test_a_set_made_again_is_drawn_again_and_an_old_button_says_so(booth, monkeypatch):
    """A list of the same shape was left as it was: PLAY on one set started the one that had taken its place."""
    from utils.audio import library as lib
    session, _source, record, base = booth
    tracks = [lib.Record(path=f"/virtual/{n}.wav", artist="Crate", title=f"Track {n}", bpm=120, key="8A", genre="House")
              for n in "abcdefgh"]
    session.crate = [record] + tracks
    first, second = [t.path for t in tracks[:4]], [t.path for t in tracks[4:]]
    session.graph = {"sets": [first, second]}
    monkeypatch.setattr(lib, "finished_mixes", lambda: [])
    monkeypatch.setattr("utils.audio.setlist.peek_rotation", lambda n: 0)
    chosen = []
    monkeypatch.setattr(session, "play_set", lambda i: chosen.append(session.graph["sets"][i]) or ("Crate — Track", False))
    top = "#setspane .mset:first-child .meta"
    with sync_playwright() as playwright:
        browser, page = _open_booth(playwright, base)
        try:
            page.locator('.tab[data-tab="sets"]').click()
            page.wait_for_function("(s) => (document.querySelector(s) || {textContent: ''}).textContent.includes('Track a')", arg=top)
            session.graph["sets"] = [second, first]
            _real_post_click(page, page.locator("#setspane [data-play]").first, "/set")
            assert chosen == [first]                                    # the set whose button it was
            page.wait_for_function("(s) => document.querySelector(s).textContent.includes('Track e')", arg=top)
            session.graph["sets"] = [first, second[::-1]]
            _real_post_click(page, page.locator("#setspane [data-play]").first, "/set", 409)
            page.wait_for_function("() => document.getElementById('toast').textContent.includes('the list has changed')")
            page.wait_for_function("(s) => document.querySelector(s).textContent.includes('Track a')", arg=top)
            assert chosen == [first]
        finally:
            browser.close()


def test_the_idle_booth_shows_what_the_music_is_waiting_for(monkeypatch):
    """Before a set starts there is nothing to draw but how far the load has got."""
    from utils.audio import voice_busy
    monkeypatch.setattr(D, "_cfg", lambda key, default=None: 0 if key == "dj_dashboard_port" else default)
    base = D.serve()
    voice_busy._loading.clear()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 900})
            page.goto(base)
            page.wait_for_selector("#idle.show")
            assert not page.locator("#loadbar").is_visible()
            voice_busy.loading_step("indices", "loading her memory", 3, 5)
            page.wait_for_selector("#loadbar.show", timeout=5000)
            assert "LOADING HER MEMORY 3/5" in page.locator("#loadbar .what").inner_text()
            assert page.evaluate("document.querySelector('#loadbar .fill').style.width") == "60%"
            voice_busy.loading_done("indices")
            page.wait_for_selector("#loadbar.show", state="detached", timeout=5000)
            browser.close()
    finally:
        voice_busy._loading.clear()
