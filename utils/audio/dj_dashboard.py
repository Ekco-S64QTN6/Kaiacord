"""The DJ booth: a pop-out window showing two CDJs and a mixer for `!music records`.

Everything on it is the mixer's own state, read from the running
`records.CrossfadeSource` — the decks it holds, where each is, its beat grid,
the transition it planned, the band gains it is applying this frame and the
levels it is producing. Nothing is animated for show: a knob turns because
the mix moved it.

A small HTTP server on 127.0.0.1 serves `assets/dj/index.html`, a state
stream (`/events`, server-sent events, 20 a second), each record's three-band
waveform (`/wave/<id>`), the engine's local PFL/master headphone PCM stream
(`/phones/stream`, fixed 20 ms frames), a legacy local record-file range endpoint
(`/audio/<id>`, not used for PHONES), and the controls: mixer (`/control`, `/reset`, `/blend`), decks
(`/play`, `/cue`, `/load`), headphone selection (`/phones`), momentary
performance controls (`/bend`, `/roll`) and `/skip`, the same skip
`!music skip` makes.
When a set starts the page is opened as an app window in an installed
browser, and closed when the set ends.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import json
import math
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional, cast

import numpy as np

from utils.infrastructure.logging.kaia_logger import log_debug, log_info, log_warning
from utils.audio import record_cues

PAGE = Path(__file__).resolve().parents[2] / "assets" / "dj" / "index.html"
WAVE_RATE = 8000
#: Waveform columns per second of the record, each a low / mid / high level.
WAVE_COLS_PER_S = 100
STREAM_HZ = 20
FRAMES_PER_S = 50

_server: Optional[ThreadingHTTPServer] = None
_port = 0
_window: Optional[subprocess.Popen] = None
#: Booth pages connected to the stream right now. An open booth window is one
#: of these whatever process opened it: Flatpak Chrome's launcher exits once it
#: has handed the window over, so the process we started says "closed" while
#: the window is still on screen — and a new set opened a second one.
_viewers = 0
_viewers_lock = threading.Lock()
_served_at = 0.0
_profile_dir: Optional[str] = None
_waves: dict[str, Optional[dict]] = {}          # id -> waveform, None while computing
_paths: dict[str, str] = {}                     # id -> file
_wave_identity: dict[str, str] = {}             # id -> complete source-audio identity
_wave_stats: dict[str, tuple[int, int, int, int] | None] = {}  # fast change hint; not an identity
_wave_checked: dict[str, float] = {}            # monotonic time of last full identity check
_wave_checking: set[str] = set()
WAVE_ID_RECHECK_S = 300.0                       # detect timestamp-preserving replacements in background
WAVE_ERROR_RETRY_S = 15.0                        # retry failed reads without polling each frame
_lock = threading.Lock()
_mood_cache = {"at": 0.0, "value": {}}


def _cfg(key: str, default):
    from utils.infrastructure.system.yaml_config import config
    return config.get(f"music.{key}", default)


def track_id(path: str) -> str:
    return hashlib.sha1(path.encode("utf-8")).hexdigest()[:12]


def set_key(paths) -> str:
    """Which set this is, by its records in their order: its number is another set's once they are made again."""
    return track_id("\n".join(paths))


def row_of(rows: list, body: dict) -> Optional[int]:
    """Where in `rows` the set or mix a button was drawn for is now, or None when it is gone."""
    key = body.get("key")
    if key is None:
        return int(body["i"])                # none at all, or not a number, is a bad request
    return next((row["i"] for row in rows if row["key"] == key), None)


def cover(path: str) -> bytes:
    """The picture inside a record's file, as it is there (PNG or JPEG); b"" for none."""
    if not path:
        return b""
    try:
        out = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", "0:v:0", "-frames:v", "1",
                              "-c:v", "copy", "-f", "image2pipe", "-"], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return b""
    return out.stdout if out.stdout.startswith((b"\x89PNG", b"\xff\xd8")) else b""


# ── Waveforms ────────────────────────────────────────────────────────

def waveform(path: str) -> Optional[dict]:
    """Low / mid / high levels of a record, WAVE_COLS_PER_S columns a second
    of its own time, each scaled 0–255 against its own loudest. ffmpeg does the
    decoding and the band split; numpy only averages, in slices, so the voice
    thread is never kept waiting on the GIL."""
    graph = ("[0:a]aresample=8000,pan=mono|c0=0.5*c0+0.5*c1,asplit=3[a][b][c];"
             "[a]lowpass=f=180,lowpass=f=180[l];[b]highpass=f=180,lowpass=f=2500[m];"
             "[c]highpass=f=2500[h];[l][m][h]amerge=inputs=3[out]")
    step = WAVE_RATE // WAVE_COLS_PER_S
    row_bytes = step * 3 * 2                      # one column: step samples of 3 bands, s16
    # Read the decode as it comes and reduce each slice to its columns: the whole
    # stream is ~48 KB a second, so holding it (a three-hour mix is ~520 MB) was
    # the cost, not the average.
    try:
        proc = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-filter_complex", graph,
                                 "-map", "[out]", "-f", "s16le", "-ar", str(WAVE_RATE), "-ac", "3", "pipe:1"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    stdout = proc.stdout
    if stdout is None:
        proc.kill()
        return None
    parts, pending, deadline = [], b"", time.monotonic() + 120
    try:
        while True:
            if time.monotonic() > deadline:
                return None
            data = stdout.read(row_bytes * 2000)
            if not data:
                break
            pending += data
            rows = len(pending) // row_bytes
            if rows:
                x = np.frombuffer(pending[: rows * row_bytes], dtype=np.int16).reshape(rows, step, 3)
                chunk = x.astype(np.float32)
                parts.append(np.sqrt(np.mean(chunk * chunk, axis=1)))
                pending = pending[rows * row_bytes:]
                time.sleep(0)
    except (OSError, ValueError):
        return None
    finally:
        try:
            stdout.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
    out = np.concatenate(parts) if parts else np.zeros((0, 3), dtype=np.float32)
    cols = len(out)
    if cols < 10:
        return None
    scale = np.percentile(out, 99.5, axis=0)
    scale[scale == 0] = 1.0
    levels = np.clip(out / scale * 255.0, 0, 255).astype(np.uint8)
    return {"cols_per_s": WAVE_COLS_PER_S, "seconds": round(cols / WAVE_COLS_PER_S, 2),
            "data": base64.b64encode(levels.tobytes()).decode("ascii")}


def _want_wave(path: str) -> str:
    """Return the track's waveform id and refresh it off-thread when audio changes.

    The booth asks for state frequently. It only stats the path on that hot
    dashboard path; full hashing and waveform decoding happen in this worker.
    The periodic identity check detects replacements that preserve size/mtime.
    """
    tid = track_id(path)
    try:
        st = os.stat(path)
        stat_key = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        stat_key = None
    now = time.monotonic()
    with _lock:
        last = _wave_checked.get(tid, 0.0)
        changed_stat = _wave_stats.get(tid) != stat_key
        cached_wave = _waves.get(tid)
        cached_error = isinstance(cached_wave, dict) and bool(cached_wave.get("error"))
        retry_after = WAVE_ERROR_RETRY_S if cached_error else WAVE_ID_RECHECK_S
        due = now - last >= retry_after
        if tid in _waves and not changed_stat and not due:
            return tid
        if tid in _wave_checking:
            return tid
        _wave_checking.add(tid)
        _paths[tid] = path
        _wave_stats[tid] = stat_key
        _waves.setdefault(tid, None)
        while len(_waves) > 24:                  # a set's worth; the oldest go
            old = next(iter(_waves))
            _waves.pop(old, None)
            _paths.pop(old, None)
            _wave_identity.pop(old, None)
            _wave_stats.pop(old, None)
            _wave_checked.pop(old, None)
            _wave_checking.discard(old)

    def run():
        from utils.audio.library import audio_signature

        try:
            signature = audio_signature(path, refresh=True)
            with _lock:
                previous = _wave_identity.get(tid)
                if not signature:
                    if tid in _paths:
                        _waves[tid] = {"error": "could not read"}
                    _wave_checked[tid] = time.monotonic()
                    return
                cached_wave = _waves.get(tid)
                if (previous == signature and cached_wave is not None
                        and not (isinstance(cached_wave, dict) and cached_wave.get("error"))):
                    _wave_checked[tid] = time.monotonic()
                    return
                _wave_identity[tid] = signature
                _waves[tid] = None

            w = waveform(path)
            still_same = audio_signature(path, refresh=True) == signature
            try:
                current = os.stat(path)
                current_stat = (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)
            except OSError:
                current_stat = None
            with _lock:
                if tid in _paths and _paths[tid] == path:
                    if still_same:
                        _waves[tid] = w or {"error": "could not read"}
                        _wave_checked[tid] = time.monotonic()
                        _wave_stats[tid] = current_stat
                    else:
                        _waves[tid] = None
                        _wave_checked[tid] = 0.0
                        # Force the next snapshot to schedule a clean analysis.
                        _wave_stats.pop(tid, None)
        except Exception as exc:
            log_debug(f"[dj] waveform refresh failed for {path}: {exc}")
            with _lock:
                if tid in _paths and _paths[tid] == path:
                    _waves[tid] = {"error": "could not read"}
                    _wave_checked[tid] = time.monotonic()
        finally:
            with _lock:
                _wave_checking.discard(tid)

    threading.Thread(target=run, daemon=True, name="kaia-dj-wave").start()
    return tid


# ── State ────────────────────────────────────────────────────────────

def _mood() -> dict:
    if time.time() - _mood_cache["at"] > 10:
        try:
            from utils.core.kaia_art_intent import mood
            _mood_cache["value"] = {k: round(float(v), 2) for k, v in (mood() or {}).items()
                                    if isinstance(v, (int, float))}
        except Exception:
            _mood_cache["value"] = {}
        _mood_cache["at"] = time.time()
    return _mood_cache["value"]


def _grid(g) -> Optional[dict]:
    if g is None:
        return None
    return {"bpm": round(g.bpm, 3), "downbeat": round(g.downbeat, 4), "contrast": round(g.contrast, 2),
            "bar_known": bool(g.bar_known)}


def _record(rec) -> dict:
    return {"id": _want_wave(rec.path), "title": rec.title, "artist": rec.artist, "name": rec.name,
            "bpm": rec.bpm, "key": rec.key, "genre": rec.genre}


def _stems(d) -> Optional[dict]:
    """The record's voice and melody as heard, where the deck has it in parts."""
    levels = getattr(d, "stem_levels", None)
    return None if levels is None else {"vocal": round(levels[0], 2), "melody": round(levels[1], 2)}


def _deck(d, state: str) -> dict:
    g = d.grid
    return {**_record(d.record), "slot": d.slot, "state": state, "ratio": round(d.ratio, 5),
            "pitch": round((d.ratio * d.playback_rate - 1.0) * 100, 2),
            "playback_rate": round(d.playback_rate, 5), "pitch_control": d.pitch_control, "gain_db": d.gain,
            "pos": round(d.at() * d.ratio, 4),            # seconds of the record's own time
            "length": round(d.end * d.ratio, 3),
            "tempo": round(g.bpm * d.ratio * d.playback_rate, 2) if g else (round(d.record.bpm * d.ratio * d.playback_rate, 2) if d.record.bpm else None),
            "grid": _grid(g), "buffering": not d.ready(5), "key_now": d.key, "semitones": d.semitones,
            "loop": d.loop, "roll": d.roll, "bend": d.bend,
            "stems": _stems(d)}


#: How many times the booth has been launched (`open_window`, once per
#: `!music records`). A page already open reloads when it changes, so every
#: launch shows a fresh portrait of her even in a window that stayed open.
_launch = 0


def snapshot(session) -> dict:
    """The booth as it stands, sampled at a committed mixer frame boundary.

    Cue-bank disk reads and audio identity checks happen after releasing the
    renderer lock; they are cached and never run on the 20 ms audio path.
    """
    if session is None or session.source is None:
        try:
            from utils.audio import voice_busy
            loading = voice_busy.loading()
        except ImportError:
            loading = {}
        return {"live": False, "t": time.time(), "launch": _launch, "loading": loading}
    src = session.source
    mood = _mood()
    with src._lock:
        state = _snapshot_locked(session, src, mood)
        records_by_slot = {}
        for deck in (src.current, src.incoming, src.hand):
            if deck is not None:
                records_by_slot[deck.slot] = deck.record
        if src._queued is not None:
            records_by_slot.setdefault(src.free_slot(), src._queued.record)
    for slot, record in records_by_slot.items():
        deck_state = state.get("decks", {}).get(str(slot))
        if deck_state is not None and deck_state.get("id") == track_id(record.path):
            deck_state["cue_bank"] = record_cues.load(record)
    return state


def _snapshot_locked(session, src, mood: Optional[dict] = None) -> dict:
    from utils.audio import records as R
    from utils.audio.records import ramp
    cur, inc, plan, queued, hand = src.current, src.incoming, src.plan, src._queued, src.hand
    decks = {}
    free = src.free_slot()
    if cur is not None:
        decks[str(cur.slot)] = {**_deck(cur, "playing"), "on_air": True}
    if inc is not None:
        started = src._start_frame is not None and cur is not None and cur.played >= src._start_frame
        decks[str(inc.slot)] = {**_deck(inc, "playing" if started else "cued"), "hand": src.by_hand}
    elif hand is not None:
        decks[str(hand.slot)] = {**_deck(hand, "playing" if src._hand_on else "cued"), "hand": True,
                                 "synced": src.hand_synced, "cue": src.cue}
    elif queued is not None and cur is not None:
        from utils.audio import library
        master = cur.grid.bpm * cur.ratio if cur.grid else (cur.record.bpm or 0) * cur.ratio
        bpm = queued.grid.bpm if queued.grid else queued.record.bpm
        ratio = library.tempo_ratio(master, bpm) or 1.0
        cue = src.cue if src.cue is not None else src.default_cue(queued)
        decks[str(free)] = {**_record(queued.record), "slot": free,
                            "state": "planning" if src._planning else "loaded",
                            "ratio": round(ratio, 5), "pitch": round((ratio - 1) * 100, 2), "gain_db": queued.gain,
                            "pos": round(cue, 4), "cue": round(cue, 4), "length": round(queued.seconds, 3),
                            "tempo": round(bpm * ratio, 2) if bpm else None, "grid": _grid(queued.grid),
                            "buffering": False, "hand": src.by_hand, "key_now": queued.record.key, "semitones": 0,
                            "bass_in": (queued.grid.downbeat + queued.bass_in * 4 * queued.grid.beat)
                            if queued.bass_in is not None and queued.grid else None, "synced": ratio != 1.0 or bool(bpm and master
                                                                                       and abs(bpm - master) < 0.05)}
    a_low, a_mid, a_high, b_low, b_mid, b_high = src.applied
    out_slot = str(cur.slot) if cur else "1"
    in_slot = str(3 - cur.slot) if cur else "2"
    h = getattr(src, "hands_now", (1.0,) * 6)
    channels = {
        out_slot: {"low": a_low, "mid": a_mid, "high": a_high, "level": src.levels["a"],
                   "kaia": {"low": h[0], "mid": h[1], "high": h[2]}},
        in_slot: {"low": b_low, "mid": b_mid, "high": b_high, "level": src.levels["b"],
                  "kaia": {"low": h[3], "mid": h[4], "high": h[5]}},
    }
    mix = None
    if plan is not None and cur is not None:
        now = cur.at()
        mix = {"kind": plan.kind, "mode": plan.mode, "why": plan.why, "out_slot": out_slot, "in_slot": in_slot,
               "fallback": plan.fallback, "check": getattr(plan, "check", ""), "where": getattr(plan, "where", ""),
               "started": src.blend_started(),
               "ramp": round(ramp(plan), 3) if plan.kind == "blend" else None,
               "start": round(plan.start, 3), "drop": round(plan.drop, 3), "length": round(plan.length, 3),
               "beat": round(plan.beat, 4), "done": round(plan.done, 3), "now": round(now, 3),
               "ratio": round(plan.ratio, 5), "out_ratio": round(cur.ratio, 5)}
    # Callback timing moved to BufferedRecordsSource when the mixer was
    # placed behind the non-blocking audio buffer. Prefer those lifetime
    # diagnostics; retain the old renderer sample as a compatibility fallback.
    voice_src = getattr(session, "voice_source", None)
    # The mixer renders ahead of the voice thread by the frames waiting in the
    # buffer: `heard` is the frame being handed to Discord now, which is what
    # the page times its meters and playheads by.
    try:
        buffered = int(voice_src._frames.qsize()) if voice_src is not None else 0
    except Exception:
        buffered = 0
    if voice_src is not None:
        late_count = int(getattr(voice_src, "late_count", 0))
        worst_late = float(getattr(voice_src, "worst_late", 0.0))
    else:
        late = getattr(src, "late", ())
        late_count = len(late)
        worst_late = max(late, default=0.0)
    headphone_deck = getattr(src, "_headphones_deck", None)
    return {
        "live": True, "t": time.time(), "channel": session.channel_name, "by": session.requested_by,
        "headphones": {"slot": getattr(src, "_headphones_slot", None),
                       "id": track_id(headphone_deck.record.path) if headphone_deck is not None else None},
        "started": session.started_at, "played": len(session.names), "listeners": session._humans(),
        "launch": _launch,
        "decks": decks, "channels": channels, "master": src.levels["master"], "mix": mix,
        "fx": {"echo": src.effects.snapshot()},
        "planning": src.planning_mode, "late": {"count": late_count, "worst_ms": round(worst_late * 1000)},
        # frames a decoder was behind and played as silence this set
        "starved": R.DECKS_STARVED - getattr(session, "starved_at_start", R.DECKS_STARVED),
        "history": src.history[-12:], "names": session.names[-30:], "mood": _mood() if mood is None else mood,
        "chatter": list(getattr(session, "chatter", []))[-14:],
        # Per-frame levels (20 ms each) from the frame being heard to the newest
        # rendered: the meters play them back on the page's own clock instead
        # of jumping to one sample.
        "meter": [list(r) for r in list(getattr(src, "meter", []))[-(25 + buffered):]],
        "frame": src.frames_sent, "heard": max(0, src.frames_sent - buffered), "buffered": buffered,
        "mix_beats": src._mix_beats, "blend_choices": list(src.BLEND_CHOICES), "controls": src.controls.state(), "paused": sorted(src.paused),
        "requests": [_name_of(session, p) for p in session.requests],
        "on_air": cur.slot if cur else None, "free": free, "loading": getattr(session, "loading", None),
        "last_load": getattr(session, "last_load", None),
        "handover": round(src._hand_quiet / FRAMES_PER_S, 2) if hand is not None else None,
        "key_sync": src.key_sync, "rides": src.rides,
        "gesture": src.gesture if src.rides else "",
        "skills": src.skill_scheduler.snapshot(),
        "energy": round(src.energy, 2),
    }


def _cue_target(src, slot: int):
    """Capture a deck's record and source-time playhead without doing disk I/O."""
    with src._lock:
        deck = next((item for item in (src.current, src.hand, src.incoming)
                     if item is not None and item.slot == slot), None)
        if deck is not None:
            return deck.record, max(0.0, deck.at() * deck.ratio)
        queued = src._queued if src.free_slot() == slot else None
        if queued is not None:
            position = src.cue if src.cue is not None else src.default_cue(queued)
            return queued.record, max(0.0, float(position))
    return None


def _name_of(session, path: str) -> str:
    rec = next((r for r in session.crate if r.path == path), None)
    return rec.name if rec else os.path.basename(path)


_new_songs: tuple = (0.0, [])
NEW_SONGS_S = 60.0


def new_songs() -> list:
    """The names of the songs in the music folder the catalog does not hold,
    looked for once a minute at most. One too long to be a record is a mix."""
    global _new_songs
    from utils.audio import library, stems
    if time.time() - _new_songs[0] > NEW_SONGS_S:
        found = library.uncatalogued(_cfg("library_catalog", "") or "")
        if len(found) <= 60:                    # each one's length is read from its file
            found = [p for p in found if (_length(p) or 0) * 60 <= stems.MAX_RECORD_S]
        _new_songs = (time.time(), [Path(p).stem for p in found])
    return _new_songs[1]


def _length(path: str) -> Optional[int]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return _minutes(path, (st.st_size, st.st_mtime_ns))


def crate(session) -> dict:
    """The library by genre, for the booth's crate browser, and what is in the
    music folder but not in the library yet."""
    if session is None:
        return {"live": False, "genres": {}, "new": []}
    played = set(session.played)
    asked = set(session.requests)
    genres: dict[str, list] = {}
    for r in sorted(session.crate, key=lambda r: ((r.genre or "~").lower(), (r.artist or "").lower(), r.title.lower())):
        genres.setdefault(r.genre or "Unsorted", []).append({
            "id": track_id(r.path), "title": r.title, "artist": r.artist, "bpm": r.bpm, "key": r.key,
            "played": r.path in played, "requested": r.path in asked})
    return {"live": True, "count": len(session.crate), "genres": genres, "new": new_songs()}


@functools.lru_cache(maxsize=512)
def _minutes(path: str, stat: tuple) -> Optional[int]:
    """How long a file plays, read once for each version of it."""
    from utils.audio import records
    seconds = records.probe_seconds(path)
    return round(seconds / 60) if seconds else None


def finished(session) -> list:
    """The finished mixes, for the top of the SETS tab, numbered as
    `!music records <n>` plays them. One whose file is gone says so."""
    from utils.audio import library
    on_air = session.now.path if session.now else None
    out = []
    for i, mix in enumerate(library.finished_mixes()):
        out.append({"i": i, "n": i + 1, "key": track_id(mix.path), "title": mix.title, "minutes": _length(mix.path), "playing": mix.path == on_air})
    return out


def sets(session) -> dict:
    """The booth's SETS tab: the finished mixes, then Kaia's pre-measured sets,
    every transition in each measured to lock (`setlist`). `n` is the number
    `!music records <n>` plays it by."""
    if session is None:
        return {"live": False, "sets": [], "mixes": []}
    from utils.audio import setlist
    mixes = finished(session)
    before = len(mixes)
    by_path = {r.path: r for r in session.crate}
    live = setlist.live_sets(getattr(session, "graph", {}) or {}, session.crate)
    played = set(session.played)
    on_air = session.now.path if session.now else None
    current = getattr(session, "set_list", None)
    out = []
    for i, st in enumerate(live):
        recs = [by_path[p] for p in st]
        bpms = [r.bpm for r in recs if r.bpm]
        out.append({"i": i, "n": before + i + 1, "key": set_key(st), "playing": current == st,
                    "bpm": [min(bpms), max(bpms)] if bpms else None,
                    "keys": [recs[0].key, recs[-1].key],
                    "tracks": [{"id": track_id(r.path), "title": r.title, "artist": r.artist, "bpm": r.bpm,
                                "key": r.key, "played": r.path in played, "on_air": r.path == on_air}
                               for r in recs]})
    return {"live": True, "sets": out, "mixes": mixes, "next": setlist.peek_rotation(len(live)),
            "building": setlist.building()}


def _session():
    from utils.audio import records
    for s in list(records._sessions.values()):
        return s
    return None


# ── HTTP ─────────────────────────────────────────────────────────────

class _Handler(BaseHTTPRequestHandler):
    server_version = "KaiaBooth/1"
    protocol_version = "HTTP/1.1"
    # A reply's head and body are two writes; on a kept-alive connection the
    # second waited some 40 ms for the first to be acknowledged.
    disable_nagle_algorithm = True

    def log_message(self, *a, **k):          # every request would land in the bot's stderr
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _local(self) -> bool:
        from utils.core.sanitizer import local_request_ok
        return local_request_ok(self.headers.get("Host"), self.headers.get("Origin"), cast(ThreadingHTTPServer, self.server).server_port)

    def do_GET(self):
        if not self._local():
            return self._send(403, b"", "text/plain")
        path = self.path.split("?", 1)[0]
        try:
            if path in ("/", "/index.html"):
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif path == "/state":
                self._send(200, json.dumps(snapshot(_session())).encode(), "application/json")
            elif path == "/crate":
                self._send(200, json.dumps(crate(_session())).encode(), "application/json")
            elif path == "/sets":
                self._send(200, json.dumps(sets(_session())).encode(), "application/json")
            elif path.startswith("/kaia/"):                    # the shared Kaia avatar
                from utils.infrastructure.system import kaia_avatar
                hit = kaia_avatar.resolve(path[len("/kaia/"):])
                if hit is None:
                    self._send(404, b"", "text/plain")
                else:
                    self._send(200, hit[0].read_bytes(), hit[1])
            elif path == "/phones/stream":
                self._phones_stream()
            elif path.startswith("/audio/"):
                self._audio(path.rsplit("/", 1)[-1])
            elif path.startswith("/cover/"):
                picture = cover(self._file(path.rsplit("/", 1)[-1]))
                self._send(200 if picture else 404, picture,
                           "image/png" if picture.startswith(b"\x89PNG") else "image/jpeg" if picture else "text/plain")
            elif path.startswith("/wave/"):
                tid = path.rsplit("/", 1)[-1]
                with _lock:
                    w = _waves.get(tid, "missing")
                if w == "missing":
                    self._send(404, b"{}", "application/json")
                elif w is None:
                    self._send(202, b'{"pending": true}', "application/json")
                else:
                    self._send(200, json.dumps(w).encode(), "application/json")
            elif path == "/events":
                global _viewers
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                with _viewers_lock:
                    _viewers += 1
                try:
                    # Paced by a deadline, not a sleep after the work: a sleep of a
                    # whole period on top of each snapshot ran the stream slow and uneven.
                    due = time.monotonic()
                    while _server is not None:
                        self.wfile.write(b"data: " + json.dumps(snapshot(_session()), separators=(",", ":")).encode() + b"\n\n")
                        self.wfile.flush()
                        due += 1.0 / STREAM_HZ
                        wait = due - time.monotonic()
                        if wait > 0:
                            time.sleep(wait)
                        else:
                            due = time.monotonic()
                finally:
                    with _viewers_lock:
                        _viewers -= 1
            else:
                self._send(404, b"not here", "text/plain")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log_debug(f"[dj] {path}: {e}")

    def _phones_stream(self) -> None:
        """Stream bounded 48 kHz stereo PCM frames to the local booth only.

        The renderer publishes the monitor bus into a per-client bounded queue;
        the HTTP thread never reads a deck or blocks the Discord audio callback.
        """
        session = _session()
        if session is None or session.source is None or getattr(session, "_closing", False):
            return self._send(409, b"", "text/plain")
        source = session.source
        voice = getattr(session, "voice_source", None)
        try:
            buffered = int(voice._frames.qsize()) if voice is not None else 0
        except Exception:
            buffered = 0
        stream = source.attach_headphone_stream(buffered)
        if stream is None:
            return self._send(503, b"headphone listener limit reached", "text/plain")
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Kaia-PCM", "s16le;rate=48000;channels=2;frame_ms=20")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            while _server is not None and not getattr(session, "_closing", False):
                try:
                    frame = stream.get(timeout=0.02)
                except queue.Empty:
                    frame = b"\x00" * 3840
                if len(frame) != 3840:
                    frame = b"\x00" * 3840
                self.wfile.write(f"{len(frame):X}\r\n".encode("ascii"))
                self.wfile.write(frame)
                self.wfile.write(b"\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            source.detach_headphone_stream(stream)
            try:
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    def _file(self, tid: str) -> str:
        """The record's file by its id, "" when there is none."""
        s = _session()
        rec = next((r for r in (s.crate if s else []) if track_id(r.path) == tid), None)
        path = (rec.path if rec else _paths.get(tid)) or ""
        return path if os.path.isfile(path) else ""

    def _audio(self, tid: str) -> None:
        """Legacy local range endpoint; PHONES now uses the engine's PFL PCM bus."""
        path = self._file(tid)
        if not path:
            return self._send(404, b"", "text/plain")
        size = os.path.getsize(path)
        ctype = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".flac": "audio/flac", ".ogg": "audio/ogg",
                 ".opus": "audio/ogg", ".wav": "audio/wav", ".aac": "audio/aac"}.get(Path(path).suffix.lower(),
                                                                                   "application/octet-stream")
        start, end = 0, size - 1
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            if a.strip():
                start = int(a)
                end = int(b) if b.strip() else end
            elif b.strip():
                start = max(0, size - int(b))
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with open(path, "rb") as fh:
            fh.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = fh.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n or n > 4096:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def do_POST(self):
        try:
            self._do_post()
        except (TypeError, ValueError, OverflowError):
            # A field that is not the number it should be ({"slot": "x"}): a 400,
            # not a traceback and a dropped connection.
            self._send(400, b"", "text/plain")

    def _do_post(self):
        # Loopback Host and Origin only: a page elsewhere cannot work the mixer.
        if not self._local():
            return self._send(403, b"", "text/plain")
        s = _session()
        if s is None or s.source is None:
            return self._send(409, b"", "text/plain")
        body, src = self._body(), s.source
        if self.path == "/phones":
            raw_slot = body.get("slot")
            if raw_slot is None or raw_slot == "":
                slot = None
            elif isinstance(raw_slot, bool):
                return self._send(400, b"", "text/plain")
            elif isinstance(raw_slot, int):
                slot = raw_slot
            elif isinstance(raw_slot, str) and raw_slot.strip() in ("1", "2"):
                slot = int(raw_slot.strip())
            else:
                return self._send(400, b"", "text/plain")
            if slot not in (None, 1, 2):
                return self._send(400, b"", "text/plain")
            ok = src.set_headphones(slot, force=body.get("force") is True)
            return self._send(204 if ok else 400, b"", "text/plain")
        if self.path == "/loop":
            raw_slot = body.get("slot")
            if isinstance(raw_slot, bool):
                return self._send(400, b"", "text/plain")
            if raw_slot in (1, 2):
                slot = raw_slot
            elif isinstance(raw_slot, str) and raw_slot.strip() in ("1", "2"):
                slot = int(raw_slot.strip())
            else:
                return self._send(400, b"", "text/plain")
            action = body.get("action")
            if action == "exit":
                beats = None
            elif action == "set":
                beats = body.get("beats")
                if isinstance(beats, bool) or not isinstance(beats, int) or beats not in (1, 2, 4, 8):
                    return self._send(400, b"", "text/plain")
            else:
                return self._send(400, b"", "text/plain")
            ok = src.set_loop(slot, beats)
            return self._send(204 if ok else 409, b"", "text/plain")
        if self.path == "/pitch":
            raw_slot, raw_rate = body.get("slot"), body.get("rate")
            if isinstance(raw_slot, bool) or raw_slot not in (1, 2, "1", "2"):
                return self._send(400, b"", "text/plain")
            slot = int(raw_slot)
            if isinstance(raw_rate, bool) or not isinstance(raw_rate, (int, float)):
                return self._send(400, b"", "text/plain")
            try:
                rate = float(raw_rate)
            except (TypeError, ValueError, OverflowError):
                return self._send(400, b"", "text/plain")
            if not math.isfinite(rate) or not 0.92 <= rate <= 1.08:
                return self._send(400, b"", "text/plain")
            ok = src.set_pitch(slot, rate)
            return self._send(204 if ok else 409, b"", "text/plain")
        if self.path == "/bend":
            raw_slot, action = body.get("slot"), body.get("action")
            if isinstance(raw_slot, bool):
                return self._send(400, b"", "text/plain")
            if raw_slot in (1, 2):
                slot = raw_slot
            elif isinstance(raw_slot, str) and raw_slot.strip() in ("1", "2"):
                slot = int(raw_slot.strip())
            else:
                return self._send(400, b"", "text/plain")
            if action == "release":
                rate = 1.0
            elif action == "set":
                rate = body.get("rate")
                if isinstance(rate, bool) or not isinstance(rate, (int, float)):
                    return self._send(400, b"", "text/plain")
                try:
                    requested_rate = float(rate)
                except (TypeError, ValueError, OverflowError):
                    return self._send(400, b"", "text/plain")
                if not math.isfinite(requested_rate) or not 0.92 <= requested_rate <= 1.08:
                    return self._send(400, b"", "text/plain")
                rate = requested_rate
            else:
                return self._send(400, b"", "text/plain")
            ok = src.set_bend(slot, rate, release=(action == "release"))
            return self._send(204 if ok else 409, b"", "text/plain")
        if self.path == "/roll":
            raw_slot = body.get("slot")
            if isinstance(raw_slot, bool):
                return self._send(400, b"", "text/plain")
            if raw_slot in (1, 2):
                slot = raw_slot
            elif isinstance(raw_slot, str) and raw_slot.strip() in ("1", "2"):
                slot = int(raw_slot.strip())
            else:
                return self._send(400, b"", "text/plain")
            action = body.get("action")
            if action == "hold":
                beats = body.get("beats")
                if isinstance(beats, bool) or not isinstance(beats, int) or beats not in (1, 2, 4, 8):
                    return self._send(400, b"", "text/plain")
                ok = src.set_roll(slot, beats, pressed=True)
            elif action == "release":
                ok = src.set_roll(slot, 1, pressed=False)
            else:
                return self._send(400, b"", "text/plain")
            return self._send(204 if ok else 409, b"", "text/plain")
        if self.path == "/cuebank":
            raw_slot, raw_index = body.get("slot"), body.get("index")
            if isinstance(raw_slot, bool) or raw_slot not in (1, 2, "1", "2"):
                return self._send(400, b"", "text/plain")
            slot = int(raw_slot)
            kind = body.get("kind")
            if kind not in ("hot", "memory"):
                return self._send(400, b"", "text/plain")
            index = None
            if kind == "hot":
                if isinstance(raw_index, bool) or not isinstance(raw_index, int) or not 0 <= raw_index < record_cues.HOT_CUE_COUNT:
                    return self._send(400, b"", "text/plain")
                index = raw_index
            target = _cue_target(src, slot)
            if target is None:
                return self._send(409, b"", "text/plain")
            record, current_position = target
            bank = record_cues.load(record)
            cue = bank["memory"] if kind == "memory" else bank["hot"][index]
            action = body.get("action", "toggle")
            if action == "clear":
                ok = record_cues.clear_memory(record) if kind == "memory" else record_cues.clear_hot(record, index)
                action = "cleared"
            elif action == "store" or (action == "toggle" and cue is None):
                ok = (record_cues.set_memory(record, current_position) if kind == "memory"
                      else record_cues.set_hot(record, index, current_position))
                action = "stored"
            elif action in ("toggle", "jump"):
                ok = src.jump_to_cue(slot, cue, expected_path=record.path)
                action = "jumped"
            else:
                return self._send(400, b"", "text/plain")
            if not ok:
                return self._send(409, b"", "text/plain")
            result = {"ok": True, "action": action, "cue_bank": record_cues.load(record)}
            return self._send(200, json.dumps(result).encode(), "application/json")
        if self.path == "/fx/echo":
            action = body.get("action")
            if action == "off":
                ok = src.set_echo(False)
            elif action == "on":
                ok = src.set_echo(
                    True,
                    beats=body.get("beats", 1),
                    feedback=body.get("feedback", 0.35),
                    wet=body.get("wet", 0.30),
                )
            else:
                return self._send(400, b"", "text/plain")
            return self._send(204 if ok else 409, b"", "text/plain")
        # Keep booth mutations at an audio-frame boundary. RecordsSession.load()
        # follows the same mixer -> load lock order to avoid a lock cycle.
        with src._lock:
            if self.path == "/skip":
                log_info("[records] skip from the DJ booth")
                s.skip()
                ok = True
            elif self.path == "/control":
                slot = body.get("slot")
                ok = src.set_control(
                    int(slot) if slot not in (None, "") else None,
                    str(body.get("name", "")), body.get("value"),
                )
            elif self.path == "/rides":
                with src._lock:
                    src.rides = not src.rides
                    src.skill_scheduler.set_enabled(src.rides)
                    src.gesture = ""
                log_info(f"[records] Kaia's hands on the mixer {'on' if src.rides else 'off'} from the booth")
                ok = True
            elif self.path == "/blend":
                ok = src.set_mix_beats(int(body.get("beats") or 0))
                if ok:
                    log_info(f"[records] blends from the booth: {src._mix_beats} beats")
            elif self.path == "/reset":
                if src.current is not None and src.current.bend["active"]:
                    src.set_bend(src.current.slot, 1.0, release=True)
                with src._lock:
                    if src.hand is not None:
                        src.finish()                 # she takes the mix from where the hands left it
                    src.controls.reset()
                    src.effects.cancel()
                    src.paused.clear()
                    src.skill_scheduler.hand_back_all()
                    src.rides = True
                    src.gesture = ""
                log_info("[records] the booth handed the mix back to Kaia")
                ok = True
            elif self.path in ("/pause", "/play"):
                # On air: pause / resume in place. The free deck: play it by hand
                # (synced, on the beat) or pause it.
                slot = int(body.get("slot") or 0)
                ok = slot in (1, 2)
                if ok and src.current is not None and slot == src.current.slot:
                    if src.current.bend["active"]:
                        src.set_bend(slot, 1.0, release=True)
                    src.paused.symmetric_difference_update({slot})
                elif ok and src.hand is not None:
                    ok = src.stop_hand()
                elif ok and s.loading:
                    s.after_load(src.play_hand)          # ▶ on a record still loading plays it once it lands
                elif ok:
                    ok = src.play_hand() == "starting"
            elif self.path == "/cue":
                # CUE on the free deck: with "pos", move the cue point there; with
                # none, a deck playing by hand stops back at its cue point.
                pos = body.get("pos")
                ok = src.set_cue(float(pos)) if pos is not None else src.stop_hand(back_to_cue=True)
            elif self.path == "/set":
                try:
                    i = row_of(sets(s)["sets"], body)
                except (KeyError, TypeError, ValueError):
                    return self._send(400, b"", "text/plain")
                if i is None:
                    return self._send(409, b"", "text/plain")
                started = s.play_set(i)
                if started is None:
                    return self._send(400, b"", "text/plain")
                return self._send(200, json.dumps({"next": started[0], "on_air": started[1]}).encode(), "application/json")
            elif self.path == "/mix":
                try:
                    i = row_of(finished(s), body)
                except (KeyError, TypeError, ValueError):
                    return self._send(400, b"", "text/plain")
                if i is None:
                    return self._send(409, b"", "text/plain")
                name = s.play_mix(i)
                if name is None:
                    return self._send(400, b"", "text/plain")
                return self._send(200, json.dumps({"name": name}).encode(), "application/json")
            elif self.path in ("/load", "/queue"):
                rec = next((r for r in s.crate if track_id(r.path) == body.get("id")), None)
                if rec:
                    s.load(rec)
                ok = rec is not None
            else:
                return self._send(404, b"", "text/plain")
        self._send(204 if ok else 400, b"", "text/plain")


def url() -> str:
    return f"http://127.0.0.1:{_port}/" if _server else ""


def serve() -> str:
    """Start the booth's server if it isn't running; returns its address."""
    global _server, _port, _served_at
    if _server is not None:
        return url()
    want = int(_cfg("dj_dashboard_port", 47431) or 0)
    for port in (want, 0):
        try:
            _server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
            break
        except OSError:
            continue
    if _server is None:
        return ""
    _server.daemon_threads = True
    _port = _server.server_address[1]
    threading.Thread(target=_server.serve_forever, daemon=True, name="kaia-dj-http").start()
    _served_at = time.time()
    log_info(f"[records] DJ booth at {url()}")
    return url()


_chromium: Optional[str] = None


def _browser() -> Optional[str]:
    """The browser the booth opens in: `music.dj_browser` if set, else an
    installed Chromium, Brave, Chrome or Edge — Chromium first, the owner's
    browser, so a Chrome flatpak's wrappers on PATH are not found ahead of it —
    else Playwright's Chromium.
    Playwright's build is Chrome for Testing, which pins a "for testing"
    banner across the top of the window; a normal browser in app mode shows
    none."""
    global _chromium
    if _chromium is None:
        chosen = str(_cfg("dj_browser", "") or "").strip()
        if not chosen:
            for name in ("chromium", "chromium-browser", "brave-browser", "brave",
                         "google-chrome-stable", "google-chrome", "microsoft-edge-stable"):
                chosen = shutil.which(name) or ""
                if chosen:
                    break
        if not chosen:
            root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or Path.home() / ".cache" / "ms-playwright")
            found = sorted(root.glob("chromium-*/chrome-linux*/chrome"), reverse=True)
            chosen = str(found[0]) if found else ""
        _chromium = chosen
    return _chromium or None


def viewers() -> int:
    with _viewers_lock:
        return _viewers


def open_window() -> None:
    """Pop the booth out as an app window (blocking: run it off the loop) —
    unless a booth page is already connected, which then simply shows the set."""
    global _window, _profile_dir, _launch
    if not _cfg("dj_dashboard", True) or not serve():
        return
    _launch += 1
    # Just after the server (re)starts, an open booth page is still
    # reconnecting (EventSource retries every few seconds): give it the chance.
    deadline = _served_at + 6.0
    while viewers() == 0 and time.time() < deadline:
        time.sleep(0.25)
    if viewers() > 0:
        log_info("[records] the DJ booth is already open; using that window")
        return
    if _window is not None and _window.poll() is None:
        return
    from utils.infrastructure.system import app_window
    from utils.radio.kiwi import _die_with_parent
    # Its own window first (GTK + WebKitGTK): no browser around it, no
    # pointer-lock notices, no page zoom. A browser's app mode if not.
    _window = app_window.launch(url(), "KAIA // Booth", "KaiaBooth", icon="audio-x-generic",
                                preexec_fn=_die_with_parent)
    if _window is not None:
        return
    exe = _browser()
    if not exe:
        log_warning(f"[records] no browser for the DJ booth; it's at {url()}")
        return
    _profile_dir = _profile_dir or tempfile.mkdtemp(prefix="kaia-dj-")
    try:
        from utils.radio.kiwi import _die_with_parent
        _window = subprocess.Popen(
            [exe, f"--app={url()}", f"--user-data-dir={_profile_dir}", "--window-size=1600,1000",
             "--no-first-run", "--no-default-browser-check", "--disable-features=Translate",
             "--class=KaiaBooth"] + (["--test-type"] if "ms-playwright" in exe else []),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            preexec_fn=_die_with_parent, env={**os.environ})
    except OSError as e:
        log_warning(f"[records] the DJ booth window would not open: {e}; it's at {url()}")


def close_window() -> None:
    global _window
    w, _window = _window, None
    if w is not None and w.poll() is None:
        try:
            w.terminate()
            w.wait(timeout=5)
        except Exception:
            try:
                w.kill()
            except Exception:
                pass
