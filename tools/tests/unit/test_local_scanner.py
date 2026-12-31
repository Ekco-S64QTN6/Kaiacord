"""The local scanner: the ledger it keeps, how a catch is classified, when it
runs, and the !scanner panel."""
from datetime import datetime
from types import SimpleNamespace as NS

import numpy as np
import pytest

from utils.radio import ledger, scanner


@pytest.fixture(autouse=True)
def tmp_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "telemetry_path", lambda p: str(tmp_path / "ledger.sqlite3"))
    monkeypatch.setattr(scanner, "_save_clip", lambda audio, f, t: "clip.ogg")
    ledger.seed(scanner.seed_channels())


def test_the_seed_names_the_listed_channels(monkeypatch):
    monkeypatch.setattr(scanner, "_cfg", lambda k, d: [{"mhz": 146.94, "label": "W1XYZ repeater (FM)"}]
                        if k == "channels" else d)
    ledger.seed(scanner.seed_channels())
    ch = ledger.channel(146_940_000)
    assert ch["label"] == "W1XYZ repeater (FM)" and ch["source"] == "listed"
    assert ledger.channel(462_562_500)["label"] == "FRS/GMRS ch 1"


def _hiss(seconds: float) -> np.ndarray:
    """FM with nothing on the channel: loud noise rising with frequency."""
    rng = np.random.default_rng(1)
    return (np.diff(rng.normal(size=int(12000 * seconds) + 1)) * 5000).astype(np.int16)


def _catch(freq, audio, seconds=8.0, *, pinned=False):
    # Every hold ends in the squelch tail it waited out.
    audio = np.concatenate([audio, _hiss(2.0)]) if len(audio) >= 12000 else audio
    return NS(freq_hz=freq, started=datetime(2026, 9, 26, 2, 30).timestamp(), seconds=seconds,
              peak_db=20.0, audio=audio, pinned=pinned)


def test_a_catch_with_words_is_voice_and_lands_in_its_hour(monkeypatch):
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: "checking in from the north side, over")
    quiet = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 8)) * 3000).astype(np.int16)
    scanner.classify(_catch(146_860_000, quiet))
    ch = ledger.channel(146_860_000)
    assert ch["voice"] == 1 and "north side" in ch["last_transcript"]
    assert __import__("json").loads(ch["hours"])[2] == 1
    assert ledger.recent(1)[0]["kind"] == "voice"


def test_a_kerchunk_is_ignored(monkeypatch):
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: "should not be called")
    scanner.classify(_catch(146_860_000, np.zeros(6000, np.int16), seconds=0.5))
    assert ledger.recent(5) == []


def test_digital_audio_is_data_and_not_transcribed(monkeypatch):
    called = []
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: called.append(1) or "")
    # FM-demodulated digital audio rises with frequency (the Fusion repeater on
    # 444.200 measured 73% above 3 kHz); differentiated noise has that shape.
    # Under a carrier, well below the hiss of an empty channel.
    noise = (np.diff(np.random.default_rng(0).normal(size=12000 * 5 + 1)) * 1000).astype(np.int16)
    scanner.classify(_catch(444_200_000, noise, seconds=5))
    assert ledger.recent(1)[0]["kind"] == "data" and not called


def test_static_is_ledgered_as_noise_and_never_transcribed_or_kept(monkeypatch):
    """Hiss that trips the trigger has no carrier under it; Whisper would
    write words onto it ("We'll be right back." on 445.51)."""
    called, saved = [], []
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: called.append(1) or "we'll be right back")
    monkeypatch.setattr(scanner, "_save_clip", lambda *a: saved.append(1) or "clip.ogg")
    scanner.classify(_catch(445_510_000, _hiss(8.0)))
    rows = ledger.catches_since(0)
    assert not called and not saved and not rows and not (ledger.channel(445_510_000) or {}).get("hits")


def test_a_digital_channel_is_not_taken_for_static(monkeypatch):
    monkeypatch.setattr(scanner, "_cfg", lambda k, d: [{"mhz": 444.2, "mode": "digital"}] if k == "channels" else d)
    scanner.classify(_catch(444_200_000, _hiss(5.0), seconds=5))
    assert ledger.recent(1)[0]["kind"] == "data"


@pytest.mark.parametrize("hhmm,inside", [("00:05", True), ("05:59", True), ("06:00", False), ("23:30", False)])
def test_scanning_hours(hhmm, inside):
    h, m = map(int, hhmm.split(":"))
    assert scanner.within_hours(datetime(2026, 9, 26, h, m)) is inside


def test_the_panel_and_presets_render():
    from utils.commands.scanner_handler import history_embed, panel_embed
    embed = panel_embed()
    assert "Local scanner" in embed.title and "00:00–06:00" in embed.description
    assert len(ledger.presets()) == 25
    assert "Nothing yet" in history_embed().description


def test_whisper_looping_on_noise_is_not_voice():
    assert not scanner.looks_like_speech("Stavros Stavrides, Stavros Stavrides, Stavros Stavrides")
    assert not scanner.looks_like_speech("Thank you.")
    assert scanner.looks_like_speech("checking in from the north side, over")


def test_business_radio_is_not_labelled_frs():
    assert scanner._service_of(463_757_500) == "business"
    assert scanner._service_of(462_562_500) == "FRS / GMRS"
    assert scanner._service_of(151_820_000) == "MURS"


def test_history_offers_recorded_catches_to_play(monkeypatch, tmp_path):
    import asyncio
    from unittest.mock import AsyncMock
    from utils.commands import scanner_handler as sh
    monkeypatch.setattr(scanner, "_clips_dir", lambda: tmp_path)
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: "net control, this is kilo five, over")
    audio = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    scanner.classify(_catch(146_860_000, audio))
    assert sh._recorded() == []                  # the clip isn't on disk: nothing to play
    (tmp_path / "clip.ogg").write_bytes(b"x")
    catches = sh._recorded()
    assert catches and catches[0]["clip"] == "clip.ogg"

    async def go():
        view = sh.HistoryView(catches)
        played = AsyncMock()
        monkeypatch.setattr("utils.radio.live.play_clip", played)
        member = NS(voice=NS(channel=NS(name="General")), display_name="Ekco")
        inter = NS(user=member, guild=NS(id=1), response=NS(defer=AsyncMock(), send_message=AsyncMock()),
                   followup=NS(send=AsyncMock()))
        await view.play.callback(inter)
        # A live set on the connection: refused, not cut off under its session.
        monkeypatch.setattr("utils.audio.strudel_session.get_session", lambda gid: object())
        await view.play.callback(inter)
        assert "music" in inter.response.send_message.await_args.args[0]
        return played
    played = asyncio.run(go())
    assert played.await_count == 1


def test_listen_along_audio_is_steady_20ms_frames(monkeypatch):
    import queue

    audio_queue = queue.Queue(maxsize=4)
    src = scanner.ScanAudio(audio_queue)
    assert src.read() == bytes(3840)                        # silence while nothing is held
    from utils.radio import rx_dashboard
    monkeypatch.setattr(rx_dashboard, "audio", lambda _chunk: None)
    with scanner._along_audio_lock:
        scanner._along_audio[1] = audio_queue
    try:
        scanner._sink(np.full(240, 1000, np.int16))
        frame = np.frombuffer(src.read(), np.int16)
        assert len(frame) == 1920 and frame.max() == 1000    # 960 stereo samples at 48 kHz
    finally:
        with scanner._along_audio_lock:
            scanner._along_audio.pop(1, None)
    scanner._sink(np.full(240, 1000, np.int16))              # nobody listening: no queued audio
    assert src.read() == bytes(3840)


def test_one_transmitter_is_one_row():
    """The waterfall rounds to 2.5 kHz, which split 462.2775 and 462.275."""
    scanner._NAMED_CACHE["rows"] = [c["freq_hz"] for c in scanner.seed_channels()]
    assert scanner.snap_channel(462_277_500) == 462_275_000
    assert scanner.snap_channel(146_861_000) == 146_860_000          # ham: 5 kHz grid
    assert scanner.snap_channel(462_563_000) == 462_562_500          # FRS/GMRS ch 1
    ledger.record(463_225_000, "carrier", 5, 3000, 0.3)
    assert scanner.snap_channel(463_221_000) == 463_225_000          # a channel already heard
    ledger.record(463_727_500, "carrier", 5, 3000, 0.3)              # an off-grid row from before snapping
    assert scanner.snap_channel(463_727_500) == 463_725_000          # does not attract its own catches


def test_a_channel_that_never_carries_voice_stops_being_transcribed(monkeypatch):
    calls = []
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: calls.append(1) or "")
    audio = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    for _ in range(scanner.QUIET_CHANNEL_HITS + 2):
        scanner.classify(_catch(462_275_000, audio, seconds=6))
    assert len(calls) == scanner.QUIET_CHANNEL_HITS           # then quiet…
    scanner.classify(_catch(462_275_000, audio, seconds=6))
    assert len(calls) == scanner.QUIET_CHANNEL_HITS + 1       # …until every tenth catch rechecks


def test_a_pinned_catch_is_transcribed_and_clipped_whatever_the_nights_budget(monkeypatch):
    """Capture-time pin context survives after the parent has changed/cleared its pin."""
    calls, clips = [], []
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: calls.append(1) or "")
    monkeypatch.setattr(scanner, "_save_clip", lambda audio, f, t: clips.append(f) or "clip.ogg")
    monkeypatch.setitem(scanner._transcribed, "date", datetime.now().strftime("%Y-%m-%d"))
    monkeypatch.setitem(scanner._transcribed, "count", scanner.TRANSCRIBE_PER_NIGHT)
    audio = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    scanner._pinned = None
    scanner.classify(_catch(147_570_000, audio, seconds=6, pinned=True))
    assert calls == [1] and clips == [147_570_000]


def test_a_scan_catch_does_not_inherit_a_later_watch_pin(monkeypatch):
    """A backlog catch from an open scan is not promoted to a net by a new watch."""
    import time
    from utils.radio import waterfall

    calls, clips = [], []
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: calls.append(1) or "")
    monkeypatch.setattr(scanner, "_save_clip", lambda audio, f, t: clips.append(f) or "clip.ogg")
    monkeypatch.setattr(scanner, "morse_id", lambda _audio: False)
    monkeypatch.setattr(waterfall, "is_packet", lambda _audio: False)
    monkeypatch.setattr(waterfall, "voice_like", lambda _audio: False)
    monkeypatch.setitem(scanner._transcribed, "date", datetime.now().strftime("%Y-%m-%d"))
    monkeypatch.setitem(scanner._transcribed, "count", scanner.TRANSCRIBE_PER_NIGHT)
    monkeypatch.setitem(scanner._transcribed, "speech", scanner.SPEECH_PER_NIGHT)
    monkeypatch.setattr(scanner, "_pinned", {
        "freq_hz": 147_570_000, "label": "a later watch", "until": time.time() + 60,
    })
    audio = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    scanner.classify(_catch(147_570_000, audio, seconds=6, pinned=False))
    assert calls == [] and clips == []
    assert ledger.recent(1)[0]["kind"] == "carrier"


def _speechlike(monkeypatch, said: str):
    from utils.radio import waterfall
    calls, clips = [], []
    monkeypatch.setattr(waterfall, "voice_like", lambda a: True)
    monkeypatch.setattr(scanner, "morse_id", lambda a: False)
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: calls.append(1) or said)
    monkeypatch.setattr(scanner, "_save_clip", lambda audio, f, t: clips.append(f) or "clip.ogg")
    monkeypatch.setitem(scanner._transcribed, "date", datetime.now().strftime("%Y-%m-%d"))
    monkeypatch.setitem(scanner._transcribed, "count", scanner.TRANSCRIBE_PER_NIGHT)
    monkeypatch.setitem(scanner._transcribed, "speech", 0)
    return calls, clips


def test_speech_is_transcribed_after_the_exploring_allowance_is_spent(monkeypatch):
    """Every night from about 01:30 dispatch was filed as bare carriers: the
    shared 60 had gone on everything else."""
    calls, clips = _speechlike(monkeypatch, "Alpha, medical emergency, rescue 22, cross of Main and Elm, map 45")
    audio = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    scanner.classify(_catch(460_575_000, audio, seconds=6))
    row = ledger.recent(1)[0]
    assert calls and row["kind"] == "voice" and clips == [460_575_000]


def test_a_speechlike_catch_with_no_words_keeps_no_clip(monkeypatch):
    """The 900 MHz hoppers and 462.275's telemetry pass the voice measure;
    Whisper hears nothing in them, and they were kept and highlighted."""
    calls, clips = _speechlike(monkeypatch, "")
    audio = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    scanner.classify(_catch(927_068_750, audio, seconds=6))
    assert len(calls) == 3 and clips == [] and ledger.recent(1)[0]["kind"] == "carrier"   # every pass, no words


def test_speech_english_misses_is_heard_in_any_language(monkeypatch):
    """Forced English returned nothing for Spanish conversations on 462.150;
    a short invention in the any-language pass ("I don't know.") is not voice."""
    calls, clips = _speechlike(monkeypatch, "")
    said = {True: "Bueno, que tenga las tapas ahí, que salga el agua, vamos", False: ""}
    monkeypatch.setattr(scanner, "_transcribe", lambda a, any_language=False, **k: said[any_language])
    audio = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    scanner.classify(_catch(462_150_000, audio, seconds=6))
    assert ledger.recent(1)[0]["kind"] == "voice" and clips == [462_150_000]
    said[True] = "I don't know."
    scanner.classify(_catch(927_068_750, audio, seconds=6))
    assert ledger.recent(1)[0]["kind"] == "carrier" and clips == [462_150_000]


def test_a_speechlike_catch_whisper_was_not_asked_about_is_kept(monkeypatch):
    calls, clips = _speechlike(monkeypatch, "should not be called")
    monkeypatch.setitem(scanner._transcribed, "speech", scanner.SPEECH_PER_NIGHT)
    audio = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    scanner.classify(_catch(460_575_000, audio, seconds=6))
    assert calls == [] and clips == [460_575_000] and ledger.recent(1)[0]["kind"] == "carrier"


def test_a_rotated_clip_is_not_named_by_the_ledger(tmp_path, monkeypatch):
    ledger.record(146_860_000, "voice", 5.0, 5000, 0.4, clip="old.ogg")
    ledger.forget_clips(["old.ogg"])
    assert ledger.recent(1)[0]["clip"] is None


def test_the_overnight_count_is_not_capped_at_the_display_limit(monkeypatch):
    """ledger.recent(500) stops at 500, and a night's watch logs about that
    many: a busier night would have been reported as exactly 500 catches."""
    import asyncio
    from datetime import timezone
    from unittest.mock import AsyncMock
    from utils.radio import overnight
    t0 = 1_790_000_000.0
    for i in range(620):
        ledger.record(462_275_000 if i % 3 else 144_390_000, "carrier", 5.0, 3000, 0.3, when=t0 + i)
    monkeypatch.setattr("utils.sky.feeds.space_weather", AsyncMock(side_effect=RuntimeError))
    monkeypatch.setattr("utils.sky.feeds.close_approaches", AsyncMock(return_value=[]))
    monkeypatch.setattr("utils.sky.feeds.quakes", AsyncMock(return_value=[]))
    facts = asyncio.run(overnight.gather(since=datetime.fromtimestamp(t0 - 1, timezone.utc)))
    local = [f for f in facts if f.section == "local"][0]
    assert "620 transmissions" in local.text and "462.2750" in local.text


def test_the_panel_counts_every_catch_of_the_night():
    """recent(200) capped "Last 12 hours" at 200 on a night of 330."""
    import time as _t
    from utils.commands import scanner_handler
    now = _t.time()
    for i in range(330):
        ledger.record(462_275_000, "carrier", 5.0, 3000, 0.3, when=now - i)
    field = next(f for f in scanner_handler.panel_embed().fields if f.name == "Last 12 hours")
    assert field.value.startswith("330 catches")


# ── Does the waterfall find the traffic? A simulated dongle ─────────────────

class _SimDongle:
    """FM transmissions (freq, start s, seconds) in noise, on a simulated clock."""

    def __init__(self, txs, until, snr_db=20, noise_step=None):
        from utils.radio import waterfall as w
        self.w, self.txs, self.until, self.t, self.center = w, txs, until, 0.0, 0
        rng = np.random.default_rng(1)
        self.rng = rng
        self.noise = ((rng.standard_normal(1_000_000) + 1j * rng.standard_normal(1_000_000)) * 0.7).astype(np.complex64)
        self.amp = 10 ** (snr_db / 20) / np.sqrt(w.FS / 12.5e3) * 4       # ~snr_db over the channel's floor
        self.stop = None
        self.noise_step = noise_step          # (from s, amplitude factor): a household noise source switching on

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def tune(self, c):
        self.center, self.t = c, self.t + 0.06
        if self.t >= self.until:
            self.stop.set()
        return True

    def read(self, n):
        w = self.w
        t = self.t + np.arange(n) / w.FS
        o = int(self.rng.integers(0, len(self.noise) - n))
        x = self.noise[o:o + n].copy()
        if self.noise_step and self.t >= self.noise_step[0]:
            x *= self.noise_step[1]
        for f, start, dur, *kind in self.txs:
            off = f - self.center
            if abs(off) < w.FS / 2 and start < t[-1] and start + dur > t[0]:
                on = (t >= start) & (t < start + dur)
                if kind == ["static"]:
                    # RF with no FM carrier: noise ~12 kHz wide on the channel
                    # (a digital or spread-spectrum burst, a spur).
                    k = int(w.FS / 12e3)
                    nb = np.convolve(self.rng.standard_normal(n + k) + 1j * self.rng.standard_normal(n + k),
                                     np.ones(k) / np.sqrt(k), "valid")[:n]
                    x += (self.amp * on * nb * np.exp(2j * np.pi * off * t)).astype(np.complex64)
                    continue
                # A tone, or a voice: the same tone swelling and fading at a syllable rate.
                dev = 3.75 * (0.1 + np.abs(np.sin(2 * np.pi * 2.5 * t))) if kind == ["voice"] else 3.75
                x += (self.amp * on * np.exp(1j * (2 * np.pi * off * t + dev * np.sin(2 * np.pi * 800 * t)))).astype(np.complex64)
        self.t += n / w.FS
        return x


def _simulate(monkeypatch, txs, seconds, snr_db=20, noise_step=None, sink=None, voices=()):
    import threading
    import utils.radio.dongle as dongle
    from utils.radio import waterfall as w
    d = _SimDongle(txs, seconds, snr_db, noise_step)
    d.stop = threading.Event()
    monkeypatch.setattr(w, "time", NS(time=lambda: d.t))
    monkeypatch.setattr(dongle, "Dongle", lambda **k: d)
    caught = []
    watcher = w.Watcher(caught.append, stop=d.stop, sink=sink, hops=w.hop_plan([c["freq_hz"] for c in scanner.seed_channels()]))
    watcher.voices = list(voices)
    watcher.run()
    import time as _t
    _t.sleep(0.2)                                   # the catch worker drains
    return sorted({round(c.freq_hz / 5000) * 5000 for c in caught}), caught


def test_the_waterfall_hears_what_the_old_plan_missed(monkeypatch):
    """Simulated against the old plan, 2 of 7 were caught: the reply 3 s after
    an over (30 s cooldown), repeaters on a slice's blind centre (147.000,
    445.000), a notebook channel between slices (463.848) and a short over
    were all lost."""
    txs = [(146_860_000, 40, 8), (146_860_000, 51, 6), (147_000_000, 65, 10),
           (463_848_000, 82, 10), (443_675_000, 96, 2.5), (445_000_000, 104, 8), (160_425_000, 116, 6)]
    freqs, caught = _simulate(monkeypatch, txs, 130)
    assert sum(1 for c in caught if abs(c.freq_hz - 146_860_000) < 5000) == 2       # the over and its reply
    for f in (147_000_000, 463_850_000, 443_675_000, 445_000_000, 160_425_000):
        assert any(abs(g - f) <= 5000 for g in freqs), f


def test_a_conversation_is_followed_into_one_recording(monkeypatch):
    """Voice keeps the watch on the channel for the reply; each over within
    FOLLOW_IDLE_S joins the same catch, the gaps cut to SILENCE_S, and the
    listener hears silence rather than hiss between overs. An over after the
    channel has sat idle is a new catch."""
    from utils.radio import waterfall as w
    heard = []
    txs = [(146_860_000, 40, 6, "voice"), (146_860_000, 52, 5, "voice"), (146_860_000, 63, 4, "voice"),
           (146_860_000, 100, 5, "voice")]
    _, caught = _simulate(monkeypatch, txs, 125, sink=heard.append)
    mine = [c for c in caught if abs(c.freq_hz - 146_860_000) < 5000]
    assert len(mine) == 2
    first = mine[0]
    assert first.seconds >= 63 + 4 - 40 + w.FOLLOW_IDLE_S - 3            # stayed through the replies, then waited
    kept = len(first.audio) / w.AUDIO_FS
    assert 15 - 2 <= kept <= 15 + 3 * (w.SILENCE_S + 0.5)                # three overs, gaps trimmed
    assert w.voice_like(first.audio) and any(not c.any() for c in heard if len(c) == int(w.AUDIO_FS * w.HOLD_CHUNK_S))


def test_a_data_burst_is_not_followed(monkeypatch):
    """A steady tone is not voice: the watch goes back to hopping after it."""
    from utils.radio import waterfall as w
    _, caught = _simulate(monkeypatch, [(146_860_000, 40, 4)], 60)
    c = next(c for c in caught if abs(c.freq_hz - 146_860_000) < 5000)
    assert not w.voice_like(c.audio) and c.seconds < 4 + w.SILENCE_S + 2


def test_noise_alone_is_never_a_catch(monkeypatch):
    freqs, caught = _simulate(monkeypatch, [], 120)
    assert caught == []


def test_a_catch_is_filed_on_its_carrier_and_one_transmitter_stays_one_channel(monkeypatch):
    """The trigger's frequency is a smoothed peak rounded to 2.5 kHz; the
    carrier is found from the hold. Dallas dispatch had been filed under
    460.575 and 460.58125 (354 and 257 voice catches); the dongle reads ~2 ppm
    high, so carriers sit a kilohertz off the grid."""
    ledger.record(460_581_250, "voice", 30, 3000, 0.3, transcript="the shadow row from before")
    txs = [(460_576_100, 40, 8, "voice"), (462_151_000, 70, 8, "voice"), (463_826_300, 100, 8, "voice")]
    _, caught = _simulate(monkeypatch, txs, 125)
    for f, *_ in txs:
        c = next(c for c in caught if abs(c.freq_hz - f) < 7000)
        assert abs(c.freq_hz - f) <= 500, (f, c.freq_hz)
    filed = {scanner.snap_channel(c.freq_hz) for c in caught}
    assert filed == {460_575_000, 462_150_000, 463_825_000}


def test_a_weak_signal_is_confirmed_on_a_second_visit(monkeypatch):
    freqs, _ = _simulate(monkeypatch, [(443_850_000, 40, 10)], 70, snr_db=12)
    assert any(abs(f - 443_850_000) <= 5000 for f in freqs)


def test_every_listed_channel_is_outside_a_blind_centre(monkeypatch):
    """Local channels are deployment facts in config; the plan is built around them."""
    from utils.radio import waterfall as w
    monkeypatch.setattr(scanner, "_cfg", lambda k, d: [{"mhz": 147.000}, {"mhz": 443.000}, {"mhz": 464.600}]
                        if k == "channels" else d)
    chans = [c["freq_hz"] for c in scanner.seed_channels()]
    fast, slow = w.hop_plan(chans)
    assert all(w.covered(f, fast + slow) for f in chans)
    for lo, hi in w.FAST_BANDS + w.SLOW_BANDS:                   # no gaps between slices
        edges = sorted(c for c in fast + slow if lo - 2_000_000 < c < hi + 2_000_000)
        assert all(b - a <= w.FS * w.USABLE for a, b in zip(edges, edges[1:]))



def test_a_rise_in_the_noise_is_not_a_run_of_catches(monkeypatch):
    """On 27 Sept from 05:46, something nearby raised the noise across the UHF
    slices: the watch held noise for a full minute on a new frequency almost
    every minute, fourteen clips of hiss, and was deaf meanwhile. The floor
    adapts only through visits, and every hot visit started another hold."""
    freqs, caught = _simulate(monkeypatch, [(460_575_000, 110, 20)], 150, snr_db=30,
                              noise_step=(60, 5.0))                      # +14 dB across every slice at 60 s
    noise = [c for c in caught if abs(c.freq_hz - 460_575_000) > 5000]
    assert noise == [], [(round(c.freq_hz / 1e6, 4), round(c.seconds)) for c in noise]
    assert any(abs(f - 460_575_000) <= 5000 for f in freqs)              # the call after the rise is still heard


def test_a_broadcast_sign_off_off_a_carrier_is_not_speech():
    assert not scanner.looks_like_speech("We'll be right back.")
    assert scanner.looks_like_speech("National 28, 8213 Meadows Road, number 1116")


def test_the_band_notebook_describes_what_was_heard_and_keeps_the_notes(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("band_nb", "tools/maintenance/band_notebook.py")
    nb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(nb)
    db = tmp_path / "ledger.sqlite3"
    monkeypatch.setattr(ledger, "telemetry_path", lambda p: str(db))
    ledger.seed(scanner.seed_channels())
    t0 = 1_790_000_000.0
    for i in range(10):
        ledger.record(462_275_000, "carrier", 5.0, 3000, 0.3, when=t0 + 60 * i)
    ledger.record(460_575_000, "voice", 25.0, 2300, 0.16, transcript="engine 28, 812 meadows road", when=t0 + 30)
    ledger.record(445_510_000, "voice", 30.0, 5600, 0.01, transcript="We'll be right back.", when=t0 + 90)
    monkeypatch.setattr(nb, "LEDGER", db)
    monkeypatch.setattr(nb, "CLIPS", tmp_path / "clips")
    monkeypatch.setattr(nb, "OUT", tmp_path / "notebook.md")
    (tmp_path / "notebook.md").write_text("old\n\n## My notes\n\nthe 462.275 thing is the water tower\n")
    monkeypatch.setattr("sys.argv", ["band_notebook.py", "--write"])
    nb.main()
    text = (tmp_path / "notebook.md").read_text()
    assert "462.2750" in text and "every ~60 s (regular" in text
    assert "meadows road" in text
    assert "not speech" in text                                          # the Whisper sign-off is flagged
    assert text.rstrip().endswith("the 462.275 thing is the water tower")


def test_scanner_scan_joins_the_callers_voice_channel(monkeypatch):
    """`!scanner scan` is the 🎧 button typed: the same listen-along."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from utils.commands import scanner_handler as sh
    from utils.radio import rtl
    started = []
    monkeypatch.setattr(rtl, "available", lambda: True)
    monkeypatch.setattr(scanner, "start_listen_along", AsyncMock(side_effect=lambda v, who: started.append((v, who))))
    vc = MagicMock()
    vc.name = "Night Shift"
    msg = MagicMock(content="!scanner scan")
    msg.author.voice.channel = vc
    msg.author.display_name = "ekco"
    msg.channel.send = AsyncMock()
    asyncio.run(sh.handle_scanner_command(None, msg))
    assert started == [(vc, "ekco")]
    assert "Night Shift" in msg.channel.send.call_args.kwargs["embed"].description


def test_the_notebook_never_calls_a_spoken_id_packet():
    """448.775's voice and Morse ID put 5% of its frames on the AFSK tones."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("band_nb", "tools/maintenance/band_notebook.py")
    nb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(nb)
    ev = [{"kind": "carrier", "seconds": 32.0, "transcript": "", "ts": 0, "id": 1}]
    spoken = {"signal_s": 20.0, "afsk_share": 0.05, "edge_hz": 3000, "voice_like": True}
    packet = dict(spoken, voice_like=False)
    assert "packet" not in nb._what(448_775_000, {}, ev, spoken)
    assert "packet" in nb._what(448_775_000, {}, ev, packet)


def test_a_drifting_constant_carrier_costs_one_minute_not_one_per_step(monkeypatch):
    """424.365–424.42 took a full-minute hold on each step it wandered to."""
    _, caught = _simulate(monkeypatch, [(147_300_000, 20, 75), (147_330_000, 100, 75)], 180)
    near = [c for c in caught if abs(c.freq_hz - 147_315_000) <= 40_000]
    assert len(near) == 1 and near[0].seconds >= 59


# A carrier that runs its minute at 147.300, then someone talking 45 kHz up.
_CARRIER_THEN_TALK = [(147_300_000, 20, 75), (147_345_000, 110, 12, "voice")]


def test_a_constant_carriers_lockout_reaches_a_channel_nobody_is_known_to_talk_on(monkeypatch):
    _, caught = _simulate(monkeypatch, _CARRIER_THEN_TALK, 150)
    assert not [c for c in caught if abs(c.freq_hz - 147_345_000) < 5000]


def test_a_constant_carriers_lockout_does_not_take_a_channel_people_talk_on(monkeypatch):
    _, caught = _simulate(monkeypatch, _CARRIER_THEN_TALK, 150, voices=[147_345_000])
    assert [c for c in caught if abs(c.freq_hz - 147_345_000) < 5000]
    assert len([c for c in caught if abs(c.freq_hz - 147_300_000) < 5000]) == 1      # the carrier: its one minute


def test_a_constant_carrier_on_a_talk_channel_is_still_left_alone(monkeypatch):
    from utils.radio import waterfall as w
    _, caught = _simulate(monkeypatch, [(146_860_000, 20, 110)], 140, voices=[146_860_000])
    mine = [c for c in caught if abs(c.freq_hz - 146_860_000) < 5000]
    assert len(mine) == 1 and w.MAX_HOLD_S - 1 <= mine[0].seconds < w.MAX_HOLD_S + 2


def test_the_ledger_knows_which_channels_people_talk_on(tmp_ledger):
    now = 1_800_000_000.0                         # a fixed moment: nothing here depends on today
    for i in range(3):
        ledger.record(462_151_000 + i * 400, "voice", 6.0, 3000, 0.3, when=now - 3600 * i)      # one channel, filed a little apart
    ledger.record(463_225_000, "voice", 6.0, 3000, 0.3, when=now - 60)                        # once is not a habit
    for i in range(5):
        ledger.record(464_800_000, "carrier", 6.0, 3000, 0.3, when=now - i)
    ledger.record(155_000_000, "voice", 6.0, 3000, 0.3, when=now - 40 * 86400)                # long ago
    assert ledger.voice_channels(now) == [462_150_000]


def test_a_conversation_that_keeps_the_repeater_keyed_is_not_locked_out(monkeypatch):
    """A linked node holds its carrier up through a conversation; at the
    minute mark speech is followed, not given the half-hour cooldown."""
    from utils.radio import waterfall as w
    _, caught = _simulate(monkeypatch, [(146_860_000, 20, 90, "voice")], 140)
    mine = [c for c in caught if abs(c.freq_hz - 146_860_000) < 5000]
    assert len(mine) == 1 and mine[0].seconds >= 90


def test_a_carrier_keyed_the_whole_minute_is_still_left_alone(monkeypatch):
    from utils.radio import waterfall as w
    _, caught = _simulate(monkeypatch, [(146_860_000, 20, 110)], 140)
    mine = [c for c in caught if abs(c.freq_hz - 146_860_000) < 5000]
    assert len(mine) == 1 and w.MAX_HOLD_S - 1 <= mine[0].seconds < w.MAX_HOLD_S + 2


def test_a_data_burst_keeps_no_clip_and_a_short_reply_does(monkeypatch):
    """Data isn't worth hearing back; a reply too short to count as voice
    ("Yes, sir.") is. Speech-like audio Whisper hears nothing in, or only the
    prompt in, is not kept (Morse IDs are kept by morse_id)."""
    from utils.radio import waterfall as w
    clips, said = [], {}
    monkeypatch.setattr(scanner, "_transcribe", lambda a, freq_hz=0, **k: said.get(freq_hz, ""))
    monkeypatch.setattr(scanner, "_save_clip", lambda audio, f, t: clips.append(f) or "clip.ogg")
    monkeypatch.setattr(scanner, "morse_id", lambda a: False)
    burst = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 4)) * 3000).astype(np.int16)
    scanner.classify(_catch(462_275_000, burst, seconds=4))
    monkeypatch.setattr(w, "voice_like", lambda a: True)
    said.update({463_831_250: "Yes, sir.", 462_281_250: "EMS dispatch.", 155_156_250: "Thank you."})
    for f in (463_831_250, 462_281_250, 155_156_250, 927_068_750):
        scanner.classify(_catch(f, burst, seconds=4))
    assert clips == [463_831_250]
    assert {e["kind"] for e in ledger.recent(5)} == {"carrier"}


def test_short_replies_are_told_from_what_whisper_writes_onto_a_carrier():
    assert scanner.short_reply("Yes, sir.", 463_831_250) and scanner.short_reply("All right.")
    assert not scanner.short_reply("") and not scanner.short_reply("you") and not scanner.short_reply("Thank you.")
    assert not scanner.short_reply("EMS dispatch.", 462_275_000)          # the dispatch prompt read back
    assert not scanner.short_reply("one two three", 146_520_000)          # three words is looks_like_speech's


def test_a_repeated_morse_id_is_kept_once_every_six_hours(monkeypatch):
    """145.690 sends its ID every few minutes; seven were kept in forty."""
    from utils.radio import waterfall as w
    clips = []
    monkeypatch.setattr(scanner, "_transcribe", lambda a, **k: "")
    monkeypatch.setattr(scanner, "_save_clip", lambda audio, f, t: clips.append(t) or "clip.ogg")
    monkeypatch.setattr(w, "voice_like", lambda a: True)
    monkeypatch.setattr(scanner, "morse_id", lambda a: True)
    monkeypatch.setattr(scanner, "_id_clips", {})
    burst = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    for minutes in (0, 10, 20, 7 * 60):
        c = _catch(145_690_000, burst, seconds=6)
        c.started += minutes * 60
        scanner.classify(c)
    assert len(clips) == 2 and clips[1] - clips[0] == 7 * 3600


def test_speech_the_strict_pass_drops_gets_a_second_pass(monkeypatch):
    """The speech filter scored real repeater voice low on 145.690 ("I can't
    believe this. Yeah, I can't either."); a speech-like catch that isn't Morse
    is transcribed again without it."""
    from utils.radio import waterfall as w
    passes = []
    monkeypatch.setattr(scanner, "_transcribe",
                        lambda a, speech_only=True, **k: passes.append(speech_only) or ("" if speech_only else "I can't believe this. Yeah, I can't either."))
    monkeypatch.setattr(w, "voice_like", lambda a: True)
    monkeypatch.setattr(scanner, "morse_id", lambda a: False)
    burst = (np.sin(np.linspace(0, 2000 * np.pi, 12000 * 6)) * 3000).astype(np.int16)
    scanner.classify(_catch(145_690_000, burst, seconds=6))
    assert passes == [True, False] and ledger.recent(1)[0]["kind"] == "voice"



def test_a_steady_keyed_tone_is_a_morse_id_and_speech_is_not():
    """W5EBQ's 1045 Hz ID was missed by the shortwave detector, which picked
    2440 Hz; an ID keys one tone at one level, speech never holds a level."""
    rng = np.random.default_rng(0)
    t = np.arange(12000 * 6) / 12000
    quiet = rng.normal(size=len(t)) * 30                                   # a carrier's quieted hiss
    keying = (np.sin(2 * np.pi * 3 * t) > 0).astype(float)                 # 3 key-downs a second
    morse = quiet + keying * np.sin(2 * np.pi * 1045 * t) * 6000
    # Syllables at uneven loudness on a pitch that glides, as a voice's does.
    pitch = 1045 + 150 * np.sin(2 * np.pi * 0.7 * t)
    loud = np.repeat(rng.uniform(0.2, 1.0, 20), len(t) // 20 + 1)[:len(t)]
    speech = quiet + np.sin(2 * np.pi * np.cumsum(pitch) / 12000) * 6000 * np.abs(np.sin(2 * np.pi * 2.3 * t)) * loud
    tail = rng.normal(size=12000 * 2) * 6000                               # squelch tail
    as_clip = lambda x: np.clip(np.concatenate([x, tail]), -32767, 32767).astype(np.int16)
    assert scanner._steady_keyed_tone(as_clip(morse))
    assert not scanner._steady_keyed_tone(as_clip(speech))


def test_packet_radio_is_told_from_carriers_voice_and_hiss():
    """APRS is in-band audio tones, which the digital-shape measure cannot
    see: one night filed 166 APRS bursts on 144.390 as carriers. Off the air
    (3 Oct) its packets hold the Bell 202 pair in 52-62% of carrier frames."""
    import numpy as np
    from utils.radio import waterfall
    rate, rng = 12000, np.random.default_rng(3)
    bits = rng.integers(0, 2, 1200 * 2)                       # two seconds at 1200 baud
    freq = np.repeat(np.where(bits, 1200.0, 2200.0), rate // 1200)
    afsk = (np.sin(2 * np.pi * np.cumsum(freq) / rate) * 9000).astype(np.int16)
    assert waterfall.is_packet(afsk)
    hiss = (rng.normal(0, 6000, rate * 2)).astype(np.int16)
    assert not waterfall.is_packet(hiss)
    t = np.arange(rate * 2) / rate                             # a voice-band mix, syllable-gated
    voice = (np.sin(2 * np.pi * 310 * t) + 0.6 * np.sin(2 * np.pi * 870 * t) + 0.3 * np.sin(2 * np.pi * 1650 * t))
    voice = (voice * (np.sin(2 * np.pi * 4 * t) > 0) * 7000).astype(np.int16)
    assert not waterfall.is_packet(voice)
    short = afsk[: rate // 4]                                  # a quarter second: a Morse-ID-length blip
    assert not waterfall.is_packet(short)


def test_whisper_hears_the_speech_not_the_squelch_tail():
    """66 s of hiss round a 2 s "audio check" gave Whisper the hiss to write on."""
    import numpy as np
    from utils.radio import waterfall as w
    rng = np.random.default_rng(3)
    hiss = (rng.standard_normal(w.AUDIO_FS * 20) * 6000).astype(np.int16)          # an empty channel's hiss
    t = np.arange(w.AUDIO_FS * 2) / w.AUDIO_FS
    voice = (3000 * np.sin(2 * np.pi * 700 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t))).astype(np.int16)
    audio = np.concatenate([hiss[:w.AUDIO_FS * 8], voice, hiss[w.AUDIO_FS * 8:]])
    on, _ = w.carried(audio)
    if not on.any():
        pytest.skip("the synthetic voice did not quiet the hiss detector")
    speech = w.speech_audio(audio)
    assert 1.5 * w.AUDIO_FS <= len(speech) <= 3.0 * w.AUDIO_FS                  # the over, a little padding


def test_the_prompt_follows_the_band_and_an_echo_is_redone():
    assert scanner.prompt_for(145_690_000) is None                         # ham: no prompt
    assert scanner.prompt_for(460_575_000) is scanner.DISPATCH_PROMPT
    assert not any(ch.isdigit() for ch in scanner.DISPATCH_PROMPT)        # vocabulary, no example numbers to copy
    echo = "Engine, truck, rescue, medic, battalion, units, medical emergency, cross of, northbound"
    real = "Engine 11, 4500 Example Boulevard, cross of First Avenue and Second Avenue, map 45, X-ray."
    assert scanner.prompt_echo(echo, scanner.DISPATCH_PROMPT)
    assert not scanner.prompt_echo(real, scanner.DISPATCH_PROMPT)
    assert not scanner.prompt_echo(echo, None)


def test_repeated_filler_is_not_speech():
    assert not scanner.looks_like_speech("Thank you. Thank you")
    assert scanner.looks_like_speech("Jackson Street and South Market Street. Jackson Street and South Market Street.")


def test_a_pulse_train_is_let_go_and_left_alone(monkeypatch):
    """463.71875 sends a 0.2 s burst every 1.5 s. Each burst kept the hold
    alive, so it held the watch for the whole minute, played its pops to
    whoever was listening, and came back every half hour. It never holds a
    carrier long enough to open the squelch: let go at PULSED_DECIDE_S,
    left alone, and nothing of it heard."""
    from utils.radio import waterfall as w
    heard = []
    pulses = [(146_860_000, 40 + 1.5 * k, 0.25) for k in range(60)]
    _, caught = _simulate(monkeypatch, pulses, 140, sink=heard.append)
    mine = [c for c in caught if abs(c.freq_hz - 146_860_000) < 5000]
    assert len(mine) == 1 and mine[0].seconds < w.PULSED_DECIDE_S + 1
    assert not any(h.any() for h in heard)


def test_rf_without_a_carrier_is_locked_out_not_held_every_pass(monkeypatch):
    """464.9625 was held 750 times in ten nights and 902–928 MHz 2,252 times in a
    month: RF over the floor with no FM carrier, ledgered as noise, then back
    after the 3 s cooldown. One hold, then the pulse train's lockout; a real
    over on the same channel after the lockout is still caught."""
    from utils.radio import waterfall as w
    bursts = [(146_860_000, 40 + 8 * k, 1.5, "static") for k in range(10)]
    _, caught = _simulate(monkeypatch, bursts, 130, snr_db=25)
    mine = [c for c in caught if abs(c.freq_hz - 146_860_000) < 5000]
    assert mine, "the burst never triggered a hold: the simulation does not exercise the path"
    assert all(w.carrier_seconds(c.audio) < w.STATIC_CARRIER_S for c in mine)
    assert len(mine) == 1, f"held {len(mine)} times"
    # After PULSED_COOLDOWN_S the channel is listened to again.
    later = [(146_860_000, 40 + 8 * k, 1.5, "static") for k in range(3)]
    later.append((146_860_000, 56 + w.PULSED_COOLDOWN_S + 10, 6))
    _, caught = _simulate(monkeypatch, later, 56 + w.PULSED_COOLDOWN_S + 30, snr_db=25)
    mine = [c for c in caught if abs(c.freq_hz - 146_860_000) < 5000]
    assert len(mine) == 2, [round(c.started) for c in mine]
    assert w.carrier_seconds(mine[0].audio) < w.STATIC_CARRIER_S < 3 < w.carrier_seconds(mine[1].audio)


def test_the_sweep_is_silent_and_a_transmission_is_heard_from_its_start(monkeypatch):
    """No tick per hop: the monitor and a listen-along hear nothing until a
    carrier holds, and then the over from its first syllable."""
    from utils.radio import waterfall as w
    heard = []
    _simulate(monkeypatch, [], 30, sink=heard.append)
    assert heard == []
    _, caught = _simulate(monkeypatch, [(146_860_000, 40, 6)], 60, sink=heard.append)
    audible = sum(np.count_nonzero(h.reshape(-1, w.FRAME).any(axis=1)) for h in heard) / 50
    c = next(c for c in caught if abs(c.freq_hz - 146_860_000) < 5000)
    assert w.carrier_seconds(c.audio) - 0.3 <= audible <= w.carrier_seconds(c.audio) + w.SQUELCH_S + 0.1


def test_history_lists_voice_and_folds_carriers_into_one_line():
    from utils.commands import scanner_handler as sh
    import time as _t
    now = _t.time()
    for k in range(30):
        ledger.record(463_218_750, "carrier", 5, 2000, 0.01, when=now - 600 + k)
    for k in range(5):
        ledger.record(144_390_000, "data", 3, 2000, 0.1, when=now - 300 + k)
    ledger.record(146_860_000, "voice", 8, 2000, 0.05, transcript="net control, this is kilo five", when=now - 60)
    text = sh.history_embed(20).description
    lines = text.splitlines()
    assert "kilo five" in lines[0] and "×5" in lines[1] and "144.3900" in lines[1]
    assert sum("463.2188" in ln for ln in lines) == 1 and "30 bare carriers on 1 channels" in text


def test_a_scan_from_the_dashboard_lasts_while_a_page_is_open(monkeypatch):
    import asyncio
    import time as _t
    from utils.radio import live
    started = []
    monkeypatch.setattr(scanner.rtl, "available", lambda: True)
    monkeypatch.setattr(live, "active", lambda: [])
    monkeypatch.setattr(scanner, "within_hours", lambda now=None: False)
    monkeypatch.setattr(scanner, "tick", lambda now=None: started.append(1) or True)
    try:
        assert "15 minutes" in asyncio.run(scanner.start_scan(15)) and started
        assert scanner.asked()
        scanner._asked["seen"] = _t.time() - scanner.DASH_GONE_S - 1           # the window was closed
        assert not scanner.asked()
        scanner.seen_by_dashboard()
        assert scanner.asked()
        assert asyncio.run(scanner.stop_scan()) == "scan stopped" and not scanner.asked()
    finally:
        scanner._asked = None


def test_a_burst_of_tunes_ends_on_the_last_and_back_to_scan_really_stops(monkeypatch):
    """Clicks on the waterfall raced two restarts; the second watch queued
    behind the first took the stop handle, and the first ignored every stop
    until its tune ran out — back to scan and SCAN did nothing."""
    import asyncio
    import threading
    from utils.radio import rtl, live
    monkeypatch.setattr(rtl, "available", lambda: True)
    monkeypatch.setattr(live, "active", lambda: [])
    monkeypatch.setattr(scanner, "within_hours", lambda now=None: False)
    monkeypatch.setattr(scanner, "due_net", lambda now=None: None)
    monkeypatch.setattr(scanner, "_failed_at", 0.0)
    monkeypatch.setattr(scanner, "_tuned", None)
    monkeypatch.setattr(scanner, "_asked", None)
    monkeypatch.setattr(scanner, "_cfg", lambda k, d: d)
    monkeypatch.setattr(scanner.ledger, "seed", lambda rows: None)
    started, running = [], []

    async def fake_watch(net=None):
        stop = threading.Event()
        scanner._stop_event, scanner._pinned, scanner._running = stop, net, True
        scanner._stops.add(stop)
        try:
            async with rtl.DEVICE:
                started.append(net["freq_hz"] if net else "scan")
                running.append(net["freq_hz"] if net else "scan")
                while not stop.is_set():
                    await asyncio.sleep(0.01)
                running.remove(net["freq_hz"] if net else "scan")
        finally:
            scanner._release(stop, net)

    monkeypatch.setattr(scanner, "_watch", fake_watch)

    async def go():
        await asyncio.gather(*(scanner.tune(f) for f in (445_490_000, 445_510_000, 445_500_000,
                                                          445_440_000, 445_505_000)))
        await asyncio.sleep(0.2)
        assert running == [scanner.snap_channel(445_505_000)]           # one watch, the last click
        await scanner.untune()
        await asyncio.sleep(0.2)
        assert running == [] and not scanner._running and not scanner._stops    # really stopped
        await scanner.tune(146_520_000)
        await asyncio.sleep(0.2)
        assert running == [scanner.snap_channel(146_520_000)]
        await scanner.untune()
        await asyncio.sleep(0.1)
    asyncio.run(go())


def test_watcher_drains_queued_catches_before_returning(monkeypatch):
    """A stop cannot let the child publish its process sentinel before the
    catch-forwarding worker has delivered every catch already in its queue."""
    import threading

    import utils.radio.dongle as dongle
    from utils.radio import waterfall as w

    entered = threading.Event()
    release = threading.Event()
    received = []

    def consume(catch):
        entered.set()
        assert release.wait(timeout=2.0), "test did not release catch consumer"
        received.append(catch)

    class FakeDongle:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    stop = threading.Event()
    stop.set()  # exercise the fastest possible child shutdown
    watcher = w.Watcher(consume, stop=stop, hops=([], []))
    queued = object()
    watcher.catches.put(queued)

    monkeypatch.setattr(dongle, "Dongle", FakeDongle)
    monkeypatch.setattr(w, "span_row", lambda _row: None)
    monkeypatch.setattr(w, "NbfmDemod", lambda _offset: None)

    run = threading.Thread(target=watcher.run, name="test-watcher-run")
    run.start()
    try:
        assert entered.wait(timeout=1.0), "queued catch was not handed to the worker"
        assert run.is_alive(), "watcher returned before its catch worker drained"
    finally:
        release.set()
    run.join(timeout=1.0)

    assert not run.is_alive(), "watcher did not finish after the worker was released"
    assert received == [queued]


def test_transcription_allowance_is_reserved_atomically_across_consumers(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(scanner, "SPEECH_PER_NIGHT", 1)
    monkeypatch.setattr(scanner, "TRANSCRIBE_PER_NIGHT", 0)
    today = datetime.now().strftime("%Y-%m-%d")
    monkeypatch.setattr(scanner, "_transcribed", {"date": today, "count": 0, "speech": 0})

    def reserve(_):
        return scanner._reserve_transcription_allowance(
            today, net=False, digital=False, packet=False,
            speechlike=True, quiet_channel=False,
        )

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(reserve, range(64)))

    assert results.count("speech") == 1
    assert results.count(None) == 63
    assert scanner._transcribed["speech"] == 1


def test_scanner_budget_rolls_over_once_under_concurrent_reservations(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(scanner, "SPEECH_PER_NIGHT", 4)
    monkeypatch.setattr(scanner, "TRANSCRIBE_PER_NIGHT", 0)
    today = datetime.now().strftime("%Y-%m-%d")
    monkeypatch.setattr(scanner, "_transcribed", {"date": "yesterday", "count": 99, "speech": 99})

    def reserve(_):
        return scanner._reserve_transcription_allowance(
            today, net=False, digital=False, packet=False,
            speechlike=True, quiet_channel=False,
        )

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(reserve, range(48)))

    assert results.count("speech") == 4
    assert scanner._transcribed == {"date": today, "count": 0, "speech": 4}


def test_morse_clip_interval_reservation_is_atomic(monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(scanner, "_id_clips", {})
    now = time.time()
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _i: scanner._reserve_morse_clip(146_520_000, now), range(64)))

    assert results.count(True) == 1
    assert results.count(False) == 63


class _Watcher:
    """A watcher child: stops on terminate or kill, after `delay` seconds, or never."""

    def __init__(self, delay=0.0, dies=True):
        import threading
        self.delay, self.dies, self.alive = delay, dies, True
        self.signalled = threading.Event()
        self.calls = []

    def is_alive(self):
        return self.alive

    def terminate(self):
        self.calls.append("terminate")
        self.signalled.set()

    def kill(self):
        self.calls.append("kill")
        self.signalled.set()

    def join(self, timeout=None):
        import time
        if self.signalled.wait(timeout) and self.dies:
            time.sleep(self.delay)
            self.alive = False


def test_the_dongle_is_released_only_once_the_watcher_is_reaped(monkeypatch):
    """The lock used to be released on leaving `async with`, before the
    finally that stopped the child; a listen-along could then open the
    dongle the old watcher still had."""
    import asyncio
    import threading
    from utils.radio import scanner

    async def scenario():
        stop = threading.Event()
        gone, cancelled = await scanner._reap_watcher(_Watcher(), stop)
        assert (gone, cancelled) == (True, False) and stop.is_set()
        stuck = _Watcher(dies=False)
        gone, _ = await scanner._reap_watcher(stuck, threading.Event())
        assert gone is False and stuck.calls == ["terminate", "kill"]
        slow = _Watcher(delay=0.2)
        task = asyncio.create_task(scanner._reap_watcher(slow, threading.Event()))
        await asyncio.sleep(0.05)
        task.cancel()
        assert await task == (True, True), "a cancelled reap gave up its join"

    asyncio.run(scenario())


def test_the_watch_reaps_before_it_releases_the_dongle():
    import inspect
    from utils.radio import scanner
    src = inspect.getsource(scanner._watch)
    assert "async with rtl.DEVICE" not in src
    assert src.index("await _reap_watcher(proc, stop)") < src.index("rtl.DEVICE.release()")


# ── More is heard than can be listened to ────────────────────────────

def _backlog(monkeypatch, room):
    import multiprocessing
    from utils.radio import waterfall as w
    monkeypatch.setattr(w, "BACKLOG_BYTES", room)
    return w, w.Backlog(multiprocessing.get_context("fork"))


def test_audio_waiting_to_be_heard_has_a_limit_and_the_catch_is_still_noted(monkeypatch):
    """The queue between the receiver and Whisper had none: a busy night's audio stayed in
    memory for as long as transcribing took."""
    w, backlog = _backlog(monkeypatch, 1000)
    catch = lambda n: w.Catch(146_520_000 + n, 100.0 + n, 5.0, 12.0, np.zeros(200, np.int16))
    sent = [backlog.admit(catch(n)) for n in range(4)]
    assert [type(c).__name__ for c in sent] == ["Catch", "Catch", "Sighting", "Sighting"] and backlog.dropped == 2
    assert (sent[2].freq_hz, sent[2].started, sent[2].peak_db, len(sent[2].audio)) == (146_520_002, 102.0, 12.0, 0)
    backlog.done(sent[2])
    assert isinstance(backlog.admit(catch(5)), w.Sighting), "a noted one took no room and gives none back"
    backlog.done(sent[0])
    assert isinstance(backlog.admit(catch(6)), w.Catch)


def test_what_has_no_audio_always_goes_through(monkeypatch):
    w, backlog = _backlog(monkeypatch, 0)
    seen = w.Sighting(146_520_000, 1.0, 9.0)
    assert backlog.admit(seen) is seen and backlog.dropped == 0
