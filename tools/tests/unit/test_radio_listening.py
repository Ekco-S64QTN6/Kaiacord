"""Kaia listening: transcripts → EAMs, the schedule, receivers, the log, !radio."""
import asyncio
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from utils.radio import kiwi, phonetic, watch
from utils.radio import log as radio_log

pytestmark = pytest.mark.usefixtures("feeds_on")

# Real transcripts of eam.watch recordings (large-v3, band-passed), with the
# message eam.watch's listeners logged for the same broadcast.
IMPLICATE = ("This is Implicate, Implicate, break. 3, golf, papa, bravo, victor, 2, standby, 3, golf, papa, "
             "bravo, victor, 2, standby, 3, 3, golf, bravo, victor, 2, standby, message follows, 3, golf, bravo, "
             "victor, 2, kilo, 6, charlie, 4, yankee, 6, alpha, juliet, yankee, 3, Echo, Mike, Papaw, Papaw, 3, "
             "Alpha, Romeo, Hotel, Mike, Tango, Uniform, Mike, Alpha, Whiskey, I say again, three, golf, bravo, "
             "victor, two, kilo, six, charlie, four, yankee, six, alpha, Jalil Thank you Three Echo Mike Papa Papa "
             "Three Alpha Romeo Hotel Mike Tango Uniform Mike Alpha Whiskey This is Impiccate out")
TICK_TOCK = ("Charlie, Bravo, Yankee, Mike, Victor, Victor, stand by. Charlie, Bravo, Yankee, Mike, Victor, Victor, "
             "stand by. Charlie, Prado, Yankees, Mike, Victor, Victor, stand by, message follows. Charlie, Grotto, "
             "Dixie, Mike, Victor, Victor, Quebec, Chico, November, Oscar, Victor, Juliet, Kilo, Sierra, Foxtrot, 5, "
             "4, Uniform, Victor, 7, Zulu, 7, Echo, 6, Foxtrot, Romeo, Quebec, Aha, 3, 2, 5 a.m., Charlie, Bravo, "
             "Hanky, Mike, Victor, Victor, Kovac, Tango, November, Oscar, Victor, Julian, Kilo, Sierra, Foxtrot, 5, "
             "4, Uniform, Victor, 7, Zulu, 7, Echo, 6, Foxtrot, Romeo, Quebec, 3, 2, this is TikTok out.")


@pytest.mark.parametrize("transcript,truth,callsign,minimum", [
    (IMPLICATE, "3GPBV2K6C4Y6AJY3EMPP3ARHMTUMAW", "IMPLICATE", 1.0),
    (TICK_TOCK, "CBYMVVQTNOVJKSF54UV7Z7E6FRQP32", "TICK TOCK", 0.95),
])
def test_real_transcripts_decode_to_the_logged_message(transcript, truth, callsign, minimum):
    p = phonetic.parse(transcript, ["IMPLICATE", "TICK TOCK", "CUFF LINK"])
    assert p.callsign == callsign
    assert p.preamble == truth[:6]
    assert phonetic.accuracy(p.message, truth) >= minimum


def test_characters_outside_the_eam_alphabet_become_unknown():
    p = phonetic.parse("message follows alpha bravo eight charlie one delta echo foxtrot golf hotel "
                       "india juliett kilo lima mike november oscar papa quebec romeo")
    assert "8" not in p.message and "1" not in p.message and p.message.count("?") == 2


def test_disagreeing_readings_are_marked_not_guessed():
    assert phonetic.merge("ABCDE", "ABXDE") == "AB?DE"
    assert phonetic.merge("AB??E", "ABCDE") == "ABCDE"


def test_a_short_word_is_not_forced_onto_the_alphabet():
    assert phonetic.symbol("aha") is None and phonetic.symbol("Papaw") == "P"


DIRECTORY = """// header
var kiwisdr_com =
[
 {"status":"active","offline":"no","name":"A","sdr_hw":"KiwiSDR 2 ⏳🚫 Limits","bands":"0-30000000",
  "users":"1","users_max":"8","ext_api":"4","gps":"(38.9, -94.8)","snr":"30,33","loc":"Olathe, KS","url":"http://a.proxy.kiwisdr.com"},
 {"status":"active","offline":"no","name":"E","sdr_hw":"KiwiSDR 2","bands":"0-30000000",
  "users":"0","users_max":"8","ext_api":"0","gps":"(38.0, -97.0)","snr":"60,60","loc":"no API clients","url":"http://e.example:8073"},
 {"status":"active","offline":"no","name":"B","sdr_hw":"KiwiSDR 1 ⏳ Limits","bands":"0-30000000",
  "users":"0","users_max":"4","ext_api":"4","gps":"(39.0, -95.0)","snr":"40,40","loc":"limited","url":"http://b.example:8073"},
 {"status":"active","offline":"no","name":"C","sdr_hw":"KiwiSDR 2","bands":"0-30000000",
  "users":"8","users_max":"8","ext_api":"4","gps":"(40.0, -100.0)","snr":"45,45","loc":"full","url":"http://c.example:8073"},
 {"status":"active","offline":"no","name":"D","sdr_hw":"KiwiSDR 2","bands":"0-30000000",
  "users":"0","users_max":"8","ext_api":"4","gps":"(52.0, 5.0)","snr":"50,50","loc":"Netherlands","url":"http://d.example:8174"},
]
"""


def test_the_directory_skips_limited_full_and_api_closed_receivers():
    """ext_api 0: the receiver accepts a recorder, sends nothing, and closes it
    ten seconds later — silent !radio and empty recordings, all night."""
    rs = kiwi.parse_directory(DIRECTORY)
    assert {r.name for r in rs} == {"A", "C", "D"}          # B: time limit; E: no API clients
    na = kiwi.choose(rs, 8992, "na")
    assert [r.name for r in na] == ["A"]                   # C has no free slot
    assert na[0].port == 8073                              # proxies are listed without one
    assert [(r.name, r.port) for r in kiwi.choose(rs, 13470, "eu")] == [("D", 8174)]


def test_a_directory_in_the_wrong_shape_is_an_error():
    from utils.radio.fetch import FeedError
    with pytest.raises(FeedError):
        kiwi.parse_directory("<html>maintenance</html>")


def test_scheduled_jobs_fall_due_once():
    from utils.radio import priyom
    now = datetime(2026, 9, 24, 9, 12, tzinfo=timezone.utc)
    e11 = priyom.parse({"summary": "E11 8423kHz USB", "start": {"dateTime": "2026-09-24T09:13:00Z"}})
    s11 = priyom.parse({"summary": "S11a 8597kHz USB", "start": {"dateTime": "2026-09-24T09:13:00Z"}})
    jobs = watch.due_jobs(now, [e11, s11], done=set())
    assert [(j["kind"], j["station"]) for j in jobs] == [
        ("hfgcs", "HFGCS"), ("numbers", "S11a"), ("numbers", "E11")]   # E11 last: mostly null messages
    assert watch.due_jobs(now, [e11], done={j["key"] for j in jobs}) == []


def _num(station, hhmm, khz=8000):
    from utils.radio import priyom
    return priyom.parse({"summary": f"{station} {khz}kHz USB", "start": {"dateTime": f"2026-09-24T{hhmm}:00Z"}})


def test_a_station_is_recorded_once_a_day():
    now = datetime(2026, 9, 24, 12, 0, tzinfo=timezone.utc)
    done = {"num:E07:2026-09-24T08:00:8000"}
    assert watch.due_jobs(now, [_num("E07", "12:01")], done) == []
    assert watch.due_jobs(now, [_num("E07", "12:01")], {"num:E07:2026-09-23T08:00:8000"})


def test_the_day_stops_at_its_cap():
    now = datetime(2026, 9, 24, 12, 0, tzinfo=timezone.utc)
    done = {f"num:X{i}:2026-09-24T0{i}:00:8000" for i in range(watch.NUMBERS_PER_DAY)}
    assert watch.due_jobs(now, [_num("E07", "12:01")], done) == []


def test_the_station_heard_longest_ago_goes_first():
    now = datetime(2026, 9, 24, 12, 0, tzinfo=timezone.utc)
    done = {"num:E07:2026-09-23T08:00:8000", "num:V07:2026-09-20T08:00:8000"}
    jobs = watch.due_jobs(now, [_num("E07", "12:01"), _num("V07", "12:01", 9000)], done)
    assert [j["station"] for j in jobs if j["kind"] == "numbers"] == ["V07", "E07"]


def test_a_transcription_is_checked_against_eam_watch():
    from utils.radio import eam_watch
    radio_log.log_path().unlink(missing_ok=True)
    started = datetime(2026, 9, 1, 3, 35, tzinfo=timezone.utc)
    radio_log.add({"id": "t1", "kind": "hfgcs", "station": "HFGCS", "khz": 8992.0, "started": started.isoformat(),
                   "parsed": {"message": "CBYMVVQ?TNOVJKSF54UV7Z7E6FRQ?32"}, "check": None})
    human = eam_watch.parse({"id": "x", "type": "ALLSTATIONS", "sender": "TICK TOCK", "receiver": "CBYMVV",
                             "message": "CBYMVVQTNOVJKSF54UV7Z7E6FRQP32", "time": "2026-09-01 03:41:00"})
    unrelated = eam_watch.parse({"id": "y", "type": "ALLSTATIONS", "sender": "X", "receiver": "",
                                 "message": "ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ", "time": "2026-09-01 03:40:00"})
    assert watch.cross_check([unrelated, human]) == 1
    check = radio_log.entries()[0]["check"]
    assert check["eam_id"] == "x" and check["accuracy"] >= 0.9
    assert watch.cross_check([human]) == 0                 # checked once
    radio_log.log_path().unlink(missing_ok=True)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_noise_and_non_eam_voice_are_dropped(tmp_path, monkeypatch):
    # This test exercises the classification pipeline, not the external ffprobe
    # executable; provide the known durations for its generated tone fixtures.
    monkeypatch.setattr(watch, "_seconds", lambda p: float(p.stem[1:]))
    def tone(seconds):
        p = tmp_path / f"t{seconds}.wav"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency=800:duration={seconds}", "-ar", "12000", str(p)], check=True)
        return p
    rec = kiwi.Receiver("h", 8073, "n", "loc", 0, 0, 0, 8, 10, 0, 30_000_000)
    job = {"kind": "hfgcs", "station": "HFGCS", "khz": 8992.0, "mode": "usb"}
    now = datetime.now(timezone.utc)
    with patch.object(watch.transcribe, "available", return_value=True), \
         patch.object(watch.transcribe, "transcribe", AsyncMock(return_value="just someone talking about the weather")):
        assert asyncio.run(watch.process(job, tone(5), rec, now)) is None        # too short
        assert asyncio.run(watch.process(job, tone(40), rec, now)) is None       # not an EAM
    assert job["dropped"] == {"under 25 s": 1, "not an EAM": 1}
    with patch.object(watch.transcribe, "available", return_value=True), \
         patch.object(watch.transcribe, "transcribe", AsyncMock(side_effect=RuntimeError("out of memory"))):
        assert asyncio.run(watch.process(job, tone(40), rec, now)) is None
    assert job["dropped"]["not transcribed"] == 1 and "no words" not in job["dropped"]      # nobody heard it to be empty
    with patch.object(watch.transcribe, "available", return_value=True), \
         patch.object(watch.transcribe, "transcribe", AsyncMock(return_value=IMPLICATE)):
        entry = asyncio.run(watch.process(job, tone(40), rec, now))
    assert entry["parsed"]["preamble"] == "3GPBV2"
    assert (radio_log.clips_dir() / entry["clip"]).is_file()
    (radio_log.clips_dir() / entry["clip"]).unlink()
    radio_log.log_path().unlink(missing_ok=True)


def test_radio_history_is_kept_out_of_the_knowledge_base():
    assert "knowledge_base" not in str(radio_log.log_path())
    assert "knowledge_base" not in str(radio_log.clips_dir())


def _msg(content, in_voice=False):
    m = MagicMock()
    m.content = content
    m.channel.send = AsyncMock()
    m.guild.id = 1
    m.author.voice = MagicMock() if in_voice else None
    return m


def test_radio_status_and_live_refusals():
    from utils.commands import radio_handler as rh
    radio_log.log_path().unlink(missing_ok=True)
    m = _msg("!radio")
    asyncio.run(rh.handle_radio_command(MagicMock(), m))
    embed = m.channel.send.await_args.kwargs["embed"]
    assert "What Kaia has heard" in embed.title and "!nightshift" in embed.footer.text
    m = _msg("!radio hfgcs", in_voice=False)
    asyncio.run(rh.handle_radio_command(MagicMock(), m))
    assert "voice channel" in m.channel.send.await_args.kwargs["embed"].description


def test_radio_answers_a_bad_request_with_the_usage():
    """`!radio station` read as a station called STATION; a mode or frequency
    no receiver has went straight to kiwirecorder."""
    from utils.commands import radio_handler as rh
    for text in ("!radio station", "!radio 7000 foo", "!radio 145000"):
        m = _msg(text, in_voice=True)
        with patch.object(rh.priyom, "refresh", AsyncMock(return_value={"items": []})), \
                patch("utils.radio.live.start", AsyncMock()) as start:
            asyncio.run(rh.handle_radio_command(MagicMock(), m))
        assert "!radio hfgcs" in m.channel.send.await_args.kwargs["embed"].description, text
        start.assert_not_awaited()


def test_no_free_receiver_is_said_not_logged_as_a_fault():
    from utils.commands import radio_handler as rh
    m = _msg("!radio hfgcs", in_voice=True)
    with patch("utils.radio.live.start", AsyncMock(side_effect=RuntimeError("no free receiver covers 8992 kHz right now"))), \
            patch("utils.audio.strudel_session.get_session", return_value=None):
        asyncio.run(rh.handle_radio_command(MagicMock(), m))
    assert "no free receiver" in m.channel.send.await_args.kwargs["embed"].description


def test_no_radio_subprocess_writes_to_the_bots_terminal():
    """ffmpeg inherits fd 2 unless told otherwise — beneath the logging
    redirect — and its output broke the curses dashboard."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[3] / "utils" / "radio"
    live_src = (root / "live.py").read_text(encoding="utf-8")
    # A real file: discord.py calls .fileno() on it, and subprocess.DEVNULL
    # (an int) sent it down a thread that crashed on .write() every play.
    assert "stderr=_DEVNULL" in live_src and "open(_os.devnull" in live_src
    assert "FFmpegPCMAudio(" in live_src and "stderr=subprocess.DEVNULL" not in live_src
    for name in ("watch.py", "transcribe.py"):
        src = (root / name).read_text(encoding="utf-8")
        for call in src.split("subprocess.run(")[1:]:
            assert "capture_output=True" in call.split(")\n")[0] + call[:400], name


def test_a_recording_is_dated_by_its_own_file_not_the_watch():
    start = datetime(2026, 9, 24, 3, 10, tzinfo=timezone.utc)
    assert watch.heard_at(Path("20260924T031742Z_8992000_hfgcs_usb.wav"), start) == \
        datetime(2026, 9, 24, 3, 17, 42, tzinfo=timezone.utc)
    assert watch.heard_at(Path("odd.wav"), start) == start


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_without_a_transcript_an_hfgcs_opening_is_not_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(watch, "_seconds", lambda _p: 40.0)
    p = tmp_path / "t.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=duration=40",
                    "-ar", "12000", str(p)], check=True)
    rec = kiwi.Receiver("h", 8073, "n", "loc", 0, 0, 0, 8, 10, 0, 30_000_000)
    with patch.object(watch.transcribe, "available", return_value=False):
        assert asyncio.run(watch.process({"kind": "hfgcs", "station": "HFGCS", "khz": 8992.0, "mode": "usb"},
                                         p, rec, datetime.now(timezone.utc))) is None



@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_number_station_is_kept_as_a_recording_without_a_transcript(tmp_path, monkeypatch):
    monkeypatch.setattr(watch, "_seconds", lambda _p: 40.0)
    """Whisper looped on E11's digit groups — "8-1-4-0-8-0-0" forty times,
    "he was born on the hill". The catch is posted as a recording instead."""
    from utils.commands import radio_handler as rh
    import numpy as np
    t = np.arange(12000 * 40) / 12000
    p = _wav(tmp_path, "e11.wav", np.sin(2 * np.pi * 800 * t) * 8000 * ((t * 4).astype(int) % 2)
             + np.random.default_rng(4).normal(size=t.size) * 300)
    rec = kiwi.Receiver("h", 8073, "n", "loc", 0, 0, 0, 8, 10, 0, 30_000_000)
    job = {"kind": "numbers", "station": "E11", "khz": 9951.0, "mode": "usb"}
    with patch.object(watch.transcribe, "available", return_value=True), \
         patch.object(watch.transcribe, "transcribe", AsyncMock(return_value="8-1-4-0-8-0-0")) as tr:
        entry = asyncio.run(watch.process(job, p, rec, datetime.now(timezone.utc)))
    tr.assert_not_awaited()
    assert entry["transcript"] == "" and (radio_log.clips_dir() / entry["clip"]).is_file()
    assert "40 seconds of E11 — the clip is attached" in rh.entry_embed(entry).description
    assert "recorded" in rh._entry_line(1, entry)
    old = {**entry, "transcript": "Thank you. 8-1-4-0-8-0-0 8-1-4-0-8-0-0"}
    assert "8-1-4" not in rh._entry_line(1, old) and "8-1-4" not in rh.entry_embed(old).description
    (radio_log.clips_dir() / entry["clip"]).unlink()
    radio_log.log_path().unlink(missing_ok=True)

def test_a_recorder_dies_with_the_process_that_started_it(tmp_path):
    """A recorder holds a slot on someone else's receiver. Orphaned by a crash
    or a killed script, two kept their slots for six hours."""
    import os, signal, subprocess, sys, textwrap, time
    script = tmp_path / "parent.py"
    script.write_text(textwrap.dedent(f"""
        import subprocess, sys, time
        sys.path.insert(0, {str(Path.cwd())!r})
        from utils.radio.kiwi import _die_with_parent
        p = subprocess.Popen(["sleep", "60"], preexec_fn=_die_with_parent)
        print(p.pid, flush=True)
        time.sleep(60)
    """))
    parent = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    child = int(parent.stdout.readline())
    parent.kill()
    parent.wait()
    for _ in range(20):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    os.kill(child, signal.SIGKILL)
    raise AssertionError("the recorder outlived its parent")


def test_every_recorder_spawn_dies_with_its_parent():
    for f in ("utils/radio/kiwi.py", "utils/radio/rtl.py"):
        src = Path(f).read_text(encoding="utf-8")
        spawns = src.count("create_subprocess_exec(") + src.count("subprocess.Popen(")
        assert spawns and src.count("preexec_fn=_die_with_parent") == spawns, f


def test_the_scanner_child_dies_with_the_bot():
    """The bot exits by os._exit, which skips multiprocessing's cleanup: an
    orphaned watcher held the dongle and every watch after a restart failed
    "busy or could not be opened"."""
    src = Path("utils/radio/waterfall.py").read_text(encoding="utf-8")
    body = src.split("def child_main(")[1]
    assert body.index("_die_with_parent()") < body.index("Watcher(")


def test_a_failed_voice_join_closes_the_receiver_stream(monkeypatch):
    """The stream held a slot on someone's KiwiSDR with nothing left to stop it."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from utils.radio import live
    rec = kiwi.Receiver("rx", 8073, "rx", "", 50, 0, 0, 4, 20, 0, 30_000_000)
    closed = []
    monkeypatch.setattr(kiwi, "directory", AsyncMock(return_value=[rec]))
    monkeypatch.setattr(kiwi, "choose", lambda *a, **k: [rec])
    from dataclasses import replace
    monkeypatch.setattr(kiwi, "resolve_receiver",
                        AsyncMock(return_value=replace(rec, connect_host="8.8.8.8")))
    monkeypatch.setattr(kiwi, "open_stream", lambda *a: MagicMock())
    monkeypatch.setattr(kiwi, "first_audio", lambda p: True)
    monkeypatch.setattr(live, "_read_up_to", lambda pipe, n, timeout: b"\x00\x10" * 100)
    monkeypatch.setattr(kiwi, "note_ok", lambda *a: None)
    monkeypatch.setattr(kiwi, "close_stream", lambda p: closed.append(p))
    monkeypatch.setattr(live, "free_voice", AsyncMock())
    channel = MagicMock()
    channel.guild.voice_client = None
    channel.connect = AsyncMock(side_effect=RuntimeError("voice gateway timeout"))
    with pytest.raises(RuntimeError, match="voice gateway"):
        asyncio.run(live.start(channel, 8992, "usb", "na", "HFGCS", "tester"))
    assert len(closed) == 1 and not live.active()


FAKE_RECORDER = '''
import sys, os
args = sys.argv[1:]
out = args[args.index("-d") + 1]
if "--crash" in open(os.path.join(os.path.dirname(__file__), "mode")).read():
    print("FileNotFoundError: no such directory", file=sys.stderr)
    sys.exit(0)
import wave
def _wav(name, seconds):
    # Real audio, not zeros: digital silence is a muted receiver (kiwi.is_silent).
    with wave.open(os.path.join(out, name), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(12000)
        f.writeframes(b"\\x00\\x10" * 12000 * seconds)
_wav("20260925T000000Z_8423000_e11_usb.wav", 5)
if "--short" in open(os.path.join(os.path.dirname(__file__), "mode")).read():
    _wav("20260925T000100Z_8423000_e11_usb.wav", 1)
'''


def _fake_kiwiclient(tmp_path, monkeypatch, mode=""):
    from utils.radio import kiwi
    client = tmp_path / "kiwiclient"
    client.mkdir()
    (client / "kiwirecorder.py").write_text(FAKE_RECORDER)
    (client / "mode").write_text(mode)
    monkeypatch.setattr(kiwi, "KIWICLIENT", client)
    monkeypatch.setattr(kiwi, "RECORDER", client / "kiwirecorder.py")
    return kiwi.Receiver("rx.example", 8073, "rx", "", 0, 0, 0, 4, 20, 0, 30_000_000,
                         connect_host="8.8.8.8")


def test_a_recording_lands_in_a_relative_work_folder(tmp_path, monkeypatch):
    """The recorder runs in assets/kiwiclient/; memory/radio/work handed to it
    as-is pointed at a folder that doesn't exist, and every listen came back
    with 0 recordings."""
    import asyncio
    from utils.radio import kiwi
    r = _fake_kiwiclient(tmp_path, monkeypatch)
    monkeypatch.chdir(tmp_path)
    wavs = asyncio.run(kiwi.record(r, 8423, "usb", 5, Path("memory/radio/work"), label="e11"))
    assert [w.name for w in wavs] == ["20260925T000000Z_8423000_e11_usb.wav"]
    assert (tmp_path / "memory/radio/work" / wavs[0].name).is_file()


def test_a_noise_length_squelch_opening_is_deleted_not_just_skipped(tmp_path, monkeypatch):
    """Openings under three seconds were left out of the result and left on
    disk: a one-second HFGCS file sat in memory/radio/work/ from then on."""
    import asyncio
    from utils.radio import kiwi
    r = _fake_kiwiclient(tmp_path, monkeypatch, mode="--short")
    wavs = asyncio.run(kiwi.record(r, 8992, "usb", 5, tmp_path / "work", label="hfgcs", squelch_db=12))
    assert [w.name for w in wavs] == ["20260925T000000Z_8423000_e11_usb.wav"]
    assert sorted(p.name for p in (tmp_path / "work").iterdir()) == [wavs[0].name]


def test_a_second_readback_fills_the_first_ones_gaps():
    """A real HFGCS catch: Whisper heard "message followed", the marker went
    unrecognised, and only the first readback was used; its "7th, 6th" became
    '??' though the second read "Seven Six" plainly."""
    from utils.radio import phonetic
    t = ("All stations, all stations, this is K-State, K-State, breaks, K-Back, hotel, K-Back, 6, Yankee, Echo, "
         "standby. Quebec, 6, Yankee, Echo, standby, message followed, Quebec, Hotel, Quebec, 6, Yankee, Echo, 5, 7, "
         "3, Oscar, 3, Delta, 3, X-Ray, 6, Yankee, Echo, Golf, Oscar, 5, Yankee, Oscar, Oscar, Kilo, Alpha, Yankees, "
         "7th, 6th, November, Tango, I see you again, Quebec, Hotel, Quebec, 6, Yankee, Echo, 5, 7, 3, Oscar, 3, Delta, "
         "3, X-Ray, 6, Yankee, Echo Gold Oscar Five Yankee Oscar Oscar Kilo Alpha Yankee Seven Six November Tango "
         "This is TakeFake out.")
    p = phonetic.parse(t)
    assert p.message == "QHQ6YE573O3D3X6YEGO5YOOKAY76NT" and p.uncertain == 0


def test_a_recorder_that_quits_with_nothing_is_a_failure(tmp_path, monkeypatch):
    """kiwirecorder exits 0 when one of its threads crashes; that must reach the
    log and move on to the next receiver, not read as a quiet frequency."""
    import asyncio
    from utils.radio import kiwi
    from utils.radio.fetch import FeedError
    r = _fake_kiwiclient(tmp_path, monkeypatch, mode="--crash")
    with pytest.raises(FeedError, match="stopped early: FileNotFoundError"):
        asyncio.run(kiwi.record(r, 8423, "usb", 30, tmp_path / "work", label="e11"))


def test_uvb76_samples_fall_due_at_night_once():
    now = datetime(2026, 9, 26, 0, 2, tzinfo=timezone.utc)
    jobs = [j for j in watch.due_jobs(now, [], done=set()) if j["kind"] == "uvb76"]
    assert len(jobs) == 1 and jobs[0]["region"] == "ne" and jobs[0]["khz"] == 4625.0
    assert not [j for j in watch.due_jobs(now, [], done={jobs[0]["key"]}) if j["kind"] == "uvb76"]
    noon = datetime(2026, 9, 26, 12, 0, tzinfo=timezone.utc)
    assert not [j for j in watch.due_jobs(noon, [], done=set()) if j["kind"] == "uvb76"]


def _wav(tmp_path, name, audio, rate=12000):
    import wave
    import numpy as np
    p = tmp_path / name
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(np.asarray(audio, dtype=np.int16).tobytes())
    return p


def test_a_number_station_recording_of_static_is_not_kept(tmp_path):
    """E07 on 18287 kHz recorded seven minutes of noise and posted it."""
    import numpy as np
    noise = np.random.default_rng(0).normal(size=12000 * 10) * 3000
    morse = np.sin(2 * np.pi * 800 * np.arange(12000 * 10) / 12000) * 8000 * (np.arange(12000 * 10) // 3000 % 2)
    with patch.object(watch.transcribe, "available", return_value=True), \
         patch.object(watch.transcribe, "transcribe_speech", return_value=""):
        assert watch.numbers_signal(_wav(tmp_path, "static.wav", noise))[0] == ""
        assert watch.numbers_signal(_wav(tmp_path, "morse.wav", morse + noise * 0.1))[0] == "tones"
    with patch.object(watch.transcribe, "available", return_value=True), \
         patch.object(watch.transcribe, "transcribe_speech", return_value="one two three four five one two three"):
        assert watch.numbers_signal(_wav(tmp_path, "voice.wav", noise))[0] == "speech"


def _cw_filter(x, rate=12000, lo=470, hi=900):
    import numpy as np
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / rate)
    spec[(f < lo) | (f > hi)] *= 1e-4
    return np.fft.irfft(spec, len(x))


def test_static_through_the_cw_filter_is_not_a_tone(tmp_path):
    """Measured against the whole speech band, CW mode's narrow filter made
    every recording tonal: an M12 slot of pure static was kept and posted."""
    import numpy as np
    noise = _cw_filter(np.random.default_rng(1).normal(size=12000 * 30) * 6000)
    assert not watch.keyed_tone(_wav(tmp_path, "m12_static.wav", noise))["keyed"]


def test_a_steady_carrier_in_static_is_not_a_tone(tmp_path):
    """A stray whistle stands out but never keys: an E11 slot was kept on one."""
    import numpy as np
    t = np.arange(12000 * 30) / 12000
    x = np.random.default_rng(2).normal(size=t.size) * 3000 + np.sin(2 * np.pi * 1500 * t) * 2500
    assert not watch.keyed_tone(_wav(tmp_path, "carrier.wav", x))["keyed"]


def test_morse_in_the_cw_filter_is_a_tone(tmp_path):
    import numpy as np
    t = np.arange(12000 * 30) / 12000
    keying = ((t * 8).astype(int) % 3 != 0)              # dots and gaps at about 20 wpm
    x = _cw_filter(np.random.default_rng(3).normal(size=t.size) * 3000
                   + np.sin(2 * np.pi * 700 * t) * 4000 * keying)
    got = watch.keyed_tone(_wav(tmp_path, "m12_morse.wav", x))
    assert got["keyed"] and abs(got["hz"] - 700) < 30, got


def test_scheduled_radio_key_is_marked_done_only_after_the_attempt_finishes(monkeypatch):
    """A failed/offline attempt must remain due for retry on the next tick."""
    from types import SimpleNamespace
    from utils.audio import voice_busy
    from utils.infrastructure.monitoring import async_task_registry
    from utils.radio import priyom

    async def scenario():
        job = {
            "key": "num:E07:2026-10-23T12:00:8000",
            "kind": "numbers",
            "station": "E07",
            "khz": 8000.0,
            "mode": "usb",
            "seconds": 10,
            "region": "eu",
        }
        gate = asyncio.Event()
        started = []
        marked = []
        registered = []

        async def fake_run_job(job, poster=None):
            started.append(job["key"])
            await gate.wait()
            return []

        monkeypatch.setattr(voice_busy, "music", lambda: False)
        monkeypatch.setattr(watch, "read_cache", lambda _path: {})
        monkeypatch.setattr(priyom, "upcoming", lambda *a, **kw: [])
        monkeypatch.setattr(watch, "due_jobs", lambda *a, **kw: [job])
        monkeypatch.setattr(watch, "_lock_for", lambda _job: asyncio.Lock())
        monkeypatch.setattr(watch, "_done", lambda: set())
        monkeypatch.setattr(watch, "_mark_done", marked.append)
        monkeypatch.setattr(watch, "run_job", fake_run_job)
        monkeypatch.setattr(
            async_task_registry,
            "task_registry",
            SimpleNamespace(register=lambda _name, task: registered.append(task)),
        )

        await watch.tick(now=datetime(2026, 10, 23, 12, 0, tzinfo=timezone.utc))
        assert marked == [], "tick marked this job done before the worker ran"
        assert len(registered) == 1

        await asyncio.sleep(0)
        assert started == [job["key"]]
        assert marked == [], "in-progress job was persisted as done too early"

        gate.set()
        await registered[0]
        assert marked == [job["key"]]

    asyncio.run(scenario())


def test_unavailable_radio_attempt_is_not_persisted_as_done(monkeypatch):
    """None means no recording attempt completed; the scheduler should retry."""
    async def scenario():
        job = {"key": "hfgcs:2026-10-23T15:10", "kind": "hfgcs"}
        marked = []
        monkeypatch.setattr(watch, "run_job", AsyncMock(return_value=None))
        monkeypatch.setattr(watch, "_mark_done", marked.append)

        await watch._run_scheduled(job)
        assert marked == []

        monkeypatch.setattr(watch, "run_job", AsyncMock(return_value=[]))
        await watch._run_scheduled(job)
        assert marked == [job["key"]]

    asyncio.run(scenario())


def test_station_rotation_preserves_minutes_in_last_heard_timestamp():
    now = datetime(2026, 9, 24, 12, 50, tzinfo=timezone.utc)
    done = {
        "num:E07:2026-09-23T12:45:8000",
        "num:V07:2026-09-23T12:05:9000",
    }

    _, last = watch._numbers_done(done, now)
    assert last["E07"] == "2026-09-23T12:45"
    assert last["V07"] == "2026-09-23T12:05"

    jobs = watch.due_jobs(now, [_num("E07", "12:51"), _num("V07", "12:51", 9000)], done)
    assert [j["station"] for j in jobs if j["kind"] == "numbers"] == ["V07", "E07"]


def _piece(folder, stamp, seconds, value, rate=12000):
    import wave as _wave
    path = folder / f"{stamp}Z_8000000_usb.wav"
    with _wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(int(value).to_bytes(2, "little", signed=True) * int(seconds * rate))
    return path


def test_a_reconnected_recording_is_one_file_with_its_gaps(tmp_path):
    import wave as _wave
    import numpy as np
    fallback = datetime(2026, 10, 7, 3, 20, tzinfo=timezone.utc)
    pieces = [_piece(tmp_path, "20261007T032004", 3, 100), _piece(tmp_path, "20261007T032009", 2, 200),
              _piece(tmp_path, "20261007T032011", 1, 300)]
    out = watch.stitch(list(reversed(pieces)), fallback)
    assert out == [pieces[0]], "keeps the first piece's name, which says when it started"
    assert sorted(p.name for p in tmp_path.iterdir()) == [pieces[0].name], "the pieces are gone"
    with _wave.open(str(out[0]), "rb") as w:
        assert w.getframerate() == 12000
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    assert len(audio) == 8 * 12000                       # 3 s, a 2 s gap, 2 s, 1 s
    assert audio[0] == 100 and audio[4 * 12000] == 0 and audio[6 * 12000] == 200 and audio[-1] == 300
    assert watch.heard_at(out[0], fallback).second == 4


def test_a_long_dropout_is_a_short_silence(tmp_path):
    import wave as _wave
    fallback = datetime(2026, 10, 7, 3, 20, tzinfo=timezone.utc)
    pieces = [_piece(tmp_path, "20261007T032000", 1, 100), _piece(tmp_path, "20261007T032100", 1, 200)]
    out = watch.stitch(pieces, fallback)
    with _wave.open(str(out[0]), "rb") as w:
        assert w.getnframes() == int((1 + watch.STITCH_MAX_GAP_S + 1) * 12000)


def test_pieces_that_cannot_be_joined_are_left_alone(tmp_path):
    fallback = datetime(2026, 10, 7, 3, 20, tzinfo=timezone.utc)
    pieces = [_piece(tmp_path, "20261007T032000", 1, 100), _piece(tmp_path, "20261007T032002", 1, 200, rate=8000)]
    assert watch.stitch(pieces, fallback) == pieces
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(p.name for p in pieces)


def test_one_unsquelched_window_is_one_post_and_a_squelched_one_is_not_stitched(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    from types import SimpleNamespace

    async def scenario(squelch):
        folder = tmp_path / str(squelch)
        folder.mkdir()
        made = [_piece(folder, "20261007T032004", 1, 100), _piece(folder, "20261007T032006", 1, 200)]
        receiver = SimpleNamespace(host="r", location="here")
        monkeypatch.setattr(watch.kiwi, "available", lambda: True)
        monkeypatch.setattr(watch.kiwi, "directory", AsyncMock(return_value=[receiver]))
        monkeypatch.setattr(watch.kiwi, "choose", lambda *a: [receiver])
        monkeypatch.setattr(watch.kiwi, "record", AsyncMock(return_value=made))
        seen = []

        async def fake_process(job, wav, rcv, started):
            seen.append(wav)
            return None

        monkeypatch.setattr(watch, "process", fake_process)
        monkeypatch.setattr(watch, "_lock_for", lambda _job: asyncio.Lock())
        monkeypatch.setattr(watch.transcribe, "release_if_idle", lambda: None)
        job = {"key": "k", "kind": "numbers", "station": "E11", "khz": 8000.0, "mode": "usb",
               "seconds": 10, "region": "eu", "squelch": squelch}
        await watch.run_job(job)
        return seen

    assert len(asyncio.run(scenario(None))) == 1
    assert len(asyncio.run(scenario(-90.0))) == 2


def test_a_short_clip_in_the_list_is_not_zero_minutes():
    from utils.commands.radio_handler import _entry_line
    line = _entry_line(1, {"started": "2026-11-01T21:21:00+00:00", "khz": 8102.0, "station": "E11",
                           "kind": "numbers", "seconds": 13.1, "parsed": None, "transcript": ""})
    assert "13 seconds" in line and "0 min" not in line


def test_a_listen_is_remembered_by_when_it_was_due(monkeypatch):
    """The keys were kept in order of their names, so two hundred samples of the buzzer pushed out a listen
    of anything named before them the moment it was made, and it counted as never heard."""
    kept = {}
    monkeypatch.setattr(watch, "read_cache", lambda name: kept)
    monkeypatch.setattr(watch, "write_cache", lambda name, data: kept.update(data))
    day = datetime(2026, 12, 2, tzinfo=timezone.utc)
    kept["done"] = ["num:V07:2026-01-04T20:00:6500"] + [
        f"uvb76:{day - timedelta(hours=8 * i):%Y-%m-%dT%H:%M}" for i in range(watch.DONE_KEPT)]
    for key in ("hfgcs:2026-12-03T01:00", "num:E07:2026-12-03T20:30:7437"):
        watch._mark_done(key)
        assert key in watch._done()
    assert "num:V07:2026-01-04T20:00:6500" in watch._done()         # the last of a station long unheard: it is next
    assert len(watch._done()) <= watch.DONE_KEPT + 4 and f"uvb76:{day:%Y-%m-%dT%H:%M}" in watch._done()
    today, last = watch._numbers_done(watch._done(), datetime(2026, 12, 3, 23, tzinfo=timezone.utc))
    assert today == {"E07": 1} and last["V07"] == "2026-01-04T20:00"


def test_what_could_not_be_read_is_not_called_quiet(tmp_path, monkeypatch):
    import numpy as np
    noise = np.random.default_rng(1).normal(0, 0.05, 12000 * 40)
    rec = MagicMock(host="h", location="l")
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(watch.transcribe, "available", lambda: False)
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ffprobe", 30)):
        assert 39 < watch._seconds(_wav(tmp_path, "a.wav", noise)) < 41       # its own header says it
        (tmp_path / "broken.wav").write_bytes(b"not a recording")
        assert watch._seconds(tmp_path / "broken.wav") is None
    for kind, station in (("numbers", "E11"), ("hfgcs", "HFGCS")):
        job = {"kind": kind, "station": station, "khz": 6500.0, "mode": "usb"}
        assert asyncio.run(watch.process(job, _wav(tmp_path, "b.wav", noise), rec, now)) is None
        assert job["dropped"] == {"not transcribed": 1}, kind
        (tmp_path / "broken.wav").write_bytes(b"not a recording")
        job.pop("dropped")
        assert asyncio.run(watch.process(job, tmp_path / "broken.wav", rec, now)) is None
        assert job["dropped"] == {"not processed": 1}, kind
