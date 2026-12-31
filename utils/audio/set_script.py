"""Each saved set's blends planned, judged and kept before the set is played.

Played live, a blend into the next record of a set is searched for in the
seconds before it is needed, and the first place it locks is taken. Here,
offline in a niced process, every place a blend between two records of a set
could go is measured (`candidates`): each blend length the booth's setting
allows, the bass swap at the outgoing's outro or last breakdown, the last
phrase before its music ends and up to five phrases earlier, and the incoming
cued at each phrase the live search tries. Each one that locks is judged
(`judge`): how well the beats agree, how much of either record is never heard,
whose voice is up across it, whether the two melodies go together. The best
few are rendered through the mixer itself (`Deck` and `CrossfadeSource`,
replaying the plan as the set will) and heard for level (`audition`): a hole
in the middle of a blend, or the two records piled up on each other, loses.
The winner is kept in `memory/records/set_scripts.json`, keyed by the pair,
the booth's blend length (each of `LENGTHS` is planned) and both records' audio
identity and key shifts.

The mixer replays it (`plan_for`) when that pair comes up at the end of a
record and nothing has been touched: no cue set at the booth, the pitch fader
at zero, the two files the ones it was planned on. Anything else (a skip, a
record asked for or loaded by hand) is searched live, as before; a skip into
the pair's incoming tries first the cue its plan chose (`stored_for`).

Times are kept in the outgoing record's own seconds. A record still stretched
when it is mixed out has them scaled, with the incoming's stretch, by the same
amount: the alignment of two beats is the same at any common tempo.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

import numpy as np

from utils.infrastructure.logging.kaia_logger import log_debug, log_info, log_warning

#: Version 2 keeps a plan per blend length (`pairs[a][b]["64"]`); a version 1
#: file, one plan per pair at the length it was built at, is read into it.
VERSION = 2
#: The booth's blend lengths (`records.CrossfadeSource.BLEND_CHOICES`): every
#: pair is planned at each, so a set played at another length is still a replay.
LENGTHS = (32, 64, 256)
#: The length a listing describes when none is named (`records.MIX_BEATS`).
DEFAULT_BEATS = 64
#: How a pair is planned and judged. A stored plan from another method is
#: planned again: bump this with anything that changes what wins, or how the
#: mixer that renders it sounds.
METHOD = 4
#: The best this many places, by `judge`, are rendered and heard.
AUDITION = 3
#: Seconds of music a blend may leave unheard, of either record, before it
#: starts to cost: the last bar or two of an outgoing and an incoming's run-up
#: to its first beat are not music anyone misses.
UNHEARD_GRACE_S = 8.0
#: What each further this many seconds unheard costs, in `judge` points. A
#: blend that leaves the outgoing a verse early, or starts the incoming a minute
#: in, has to be far better at everything else to win.
UNHEARD_PER_S = 30.0
#: A dip in the middle of a blend deeper than this below the quieter record
#: alone, or a rise above the louder one, is heard (dB).
DIP_DB = 3.0
BULGE_DB = 2.0
#: The low end alone (below LOW_HZ) up this far over either record: two
#: basslines at once, the bass swap not happening.
LOW_HZ = 150.0
LOW_BULGE_DB = 3.0
#: The incoming alone after the blend this far under the outgoing alone before
#: it: the room left on a quiet intro, which no dip measured against the
#: quieter record hears (dB).
FALL_DB = 6.0
#: How long a rehearsal's mixer waits for the incoming's decoder (s).
REHEARSAL_FILL_S = 30.0
#: The note on a plan whose rendering was asked for and not had: the mixer
#: did not replay it (`audition`), so a set would not either.
NOT_HEARD = "not heard"
#: A stored plan is used only when it starts at least this long after the
#: moment it is looked up: the incoming's decoder has to start and fill.
MIN_LEAD_S = 2.5
#: A blend a set may hold (`good`): this many `judge` points at least, after
#: what its rendering heard, and no clash of melodies. A clean lock at the blend
#: length asked for is about 4; each further 30 s of either record left unheard
#: costs one.
MIN_POINTS = 2.5
#: Rounds of walking the sets through good blends, planning and hearing them,
#: and walking again around any the hearing refused (`walk_sets`).
ROUNDS = 6

_lock = threading.Lock()


def script_path() -> Path:
    from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
    return Path(telemetry_path("memory/records/set_scripts.json"))


def load() -> dict:
    try:
        s = json.loads(script_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = None
    if isinstance(s, dict) and isinstance(s.get("pairs"), dict):
        if s.get("version") == VERSION:
            return s
        if s.get("version") == 1:
            return _from_v1(s)
    return {"version": VERSION, "pairs": {}, "built": 0}


def _from_v1(s: dict) -> dict:
    """A version 1 file: each pair's one plan kept under the length it was
    planned at, so only the other lengths are planned."""
    pairs: dict = {}
    for a, row in s["pairs"].items():
        for b, e in (row or {}).items():
            if isinstance(e, dict) and e.get("mix_beats"):
                pairs.setdefault(a, {})[b] = {str(int(e["mix_beats"])): e}
    return {"version": VERSION, "pairs": pairs, "built": s.get("built", 0)}


def _lengths(mix_beats) -> tuple:
    """One blend length or several, as a tuple of ints."""
    if isinstance(mix_beats, (int, np.integer)):
        return (int(mix_beats),)
    return tuple(int(m) for m in mix_beats)


def save(s: dict) -> None:
    from utils.core.atomic_write import write_atomic
    with _lock:
        write_atomic(script_path(), json.dumps(s, ensure_ascii=False))


def forget(paths: Iterable[str]) -> int:
    """Drop every blend planned into or out of these records. Returns how many pairs went."""
    paths, scripts = set(paths), load()
    pairs = scripts.get("pairs", {})
    gone = [(a, b) for a, into in pairs.items() for b in into if a in paths or b in paths]
    for a, b in gone:
        del pairs[a][b]
        if not pairs[a]:
            del pairs[a]
    if gone:
        save(scripts)
    return len(gone)


def _variant(length: int, shifts: list) -> str:
    return f"{int(length)}@{int(shifts[0])},{int(shifts[1])}"


def entry(scripts: dict, a: str, b: str, mix_beats: int = DEFAULT_BEATS,
          shifts: Optional[list] = None) -> Optional[dict]:
    """What is stored for a → b at the booth's blend length `mix_beats`: a plan,
    a note that nothing locks, or None."""
    by_length = ((scripts or {}).get("pairs") or {}).get(a, {}).get(b) or {}
    # Keep the ordinary length key for existing scripts and callers that only
    # need a representative plan. Another route into a may put it in a
    # different key, in which case the two auditions are independent.
    plan = by_length.get(str(int(mix_beats)))
    if shifts is None or not plan or plan.get("semitones") in (None, list(shifts)):
        return plan
    return by_length.get(_variant(mix_beats, shifts))


# ── Planning one pair ────────────────────────────────────────────────


def semitone_chain(path: list, live: dict, key_sync: bool = True) -> list:
    """The key shift each record of a set will be played at, as the mixer's key
    sync moves each incoming against the record before it as heard."""
    from utils.audio import library
    shifts = [0]
    for a, b in zip(path, path[1:]):
        if not key_sync:
            shifts.append(0)
            continue
        heard = library.shift_key(live[a].key, shifts[-1])
        shifts.append(library.key_sync(heard, live[b].key))
    return shifts


def _next(side, source: str = "set"):
    from utils.audio import records as R
    return R.Next(side.rec, side.seconds, 0.0, side.grid, side.lead, side.bass_in, source=source)


def candidates(a, b, mix_beats: int, out_semis: int = 0, in_semis: int = 0,
               verify_fn: Optional[Callable] = None) -> list:
    """Every place a blend from `a` into `b` (`setlist._Side`s) locks at a's
    end, at a's own tempo: [(plan, verdict, how)]. `plan.start` carries the
    measured shift."""
    from utils.audio import library, records as R, setlist, songmap
    verify_fn = verify_fn or setlist.verify
    if a.out_grid is None or b.grid is None:
        return []
    out_key = library.shift_key(a.rec.key, out_semis)
    in_key = library.shift_key(b.rec.key, in_semis)
    lengths = [n for n in R.blend_lengths(mix_beats, out_key, in_key) if n >= R.MIN_BLEND_BEATS]
    try:
        outs = songmap.out_points(a.rec.path, a.music_end, a.rec.bpm, a.seconds)
    except Exception as e:
        log_debug(f"[script] no way out found for {a.rec.name}: {e}")
        outs = []
    beat = 60.0 / a.out_grid.bpm
    now = max(0.0, a.music_end - 300.0)
    nxt = _next(b)
    seen: set = set()
    found: list = []
    for beats in lengths:
        places = [(t, where, 0) for where, t in outs] + [(None, "", s) for s in range(setlist.BACK_PHRASES + 1)]
        for at, where, back in places:
            end = a.music_end - back * 32 * beat
            for cue in setlist.CUES:
                plan = R.plan_transition(now, 1.0, a.out_grid, end, nxt, "end", beats, lead=2.0,
                                         in_bars=cue, swap_at=at)
                if plan.kind != "blend":
                    if plan.fallback == "tempo":
                        return found
                    if cue is None:
                        break
                    continue
                key = (round(plan.drop, 2), round(plan.offset, 2), beats)
                if key in seen:
                    continue
                seen.add(key)
                v, shift = verify_fn(a.rec.path, 1.0, b.rec.path, plan)
                if not v.locked:
                    continue
                plan.start += shift
                plan.where = where
                plan.check = v.summary() + (f"; moved {shift * 1000:+.0f} ms" if shift else "")
                found.append((plan, v, {"beats": beats, "back": back, "cue": cue, "where": where}))
    return found


#: What the bar the incoming's bassline comes in (`beatgrid.bass_entry`) is
#: worth against the blend's bass swap, the halfway bar. A DJ phrases the mix
#: so the new record's drop is the swap. Dropped in the ride it plays under the
#: kill, unheard, and the swap then fades in a bassline already running; after
#: the swap the low end is its kick alone until it comes.
BASS_ON_SWAP = 0.4
BASS_MISSED = -0.4


def bass_landing(plan, b, beats: int) -> tuple[float, str]:
    """(points, note) for where the incoming's bassline comes in against the
    swap; (0, "") where it plays from the incoming's start, or no grid or
    bass entry is known. Its drop under the kill costs only where a cue could
    have put it on the swap: where it comes in before the swap bar, it can't."""
    bass, grid = getattr(b, "bass_in", None), getattr(b, "grid", None)
    if not bass or grid is None or not getattr(grid, "bar_known", False):
        return 0.0, ""
    # The incoming's own time at the drop, from its bar one, in its bars.
    at_drop = plan.offset + (plan.drop - plan.start) * plan.ratio / (getattr(plan, "playback_rate", 1.0) or 1.0)
    comes = bass - int(round((at_drop - grid.downbeat) / (4 * grid.beat)))
    swap = beats // 8
    if comes <= 0:
        return 0.0, ""
    if abs(comes - swap) <= 1:
        return BASS_ON_SWAP, "its bassline drops on the swap"
    if comes > swap:
        return BASS_MISSED, "the swap hands over to its kick alone"
    if bass >= swap - 1:
        return BASS_MISSED, "its bassline drops under the kill"
    return 0.0, ""


def judge(plan, v, how: dict, a, b, mix_beats: int, out_map=None, in_map=None,
          semitones: int = 0) -> tuple[float, list]:
    """(points, reasons) for one locking place: more is better. Reasons are the
    booth's words for what decided it."""
    from utils.audio import stems
    notes = []
    bars = max(1, v.bars)
    points = 2.0 * v.agree / bars + 1.0 * v.kick_bars / bars
    beats = how["beats"]
    points += 1.0 if beats == mix_beats else 0.5
    left = max(0.0, a.music_end - plan.done)
    skipped = max(0.0, plan.offset - (b.lead or 0.0))
    for what, s in (("of the outgoing left unheard", left), ("of the incoming skipped", skipped)):
        if s > UNHEARD_GRACE_S:
            points -= (s - UNHEARD_GRACE_S) / UNHEARD_PER_S
            notes.append(f"{s:.0f} s {what}")
    if how.get("where") == "outro":
        points += 0.5
        notes.append("swap at its outro")
    elif how.get("where") == "break":
        points += 0.3
        notes.append("swap into its last breakdown")
    worth, said = bass_landing(plan, b, beats)
    if said:
        points += worth
        notes.append(said)
    voices = None
    if out_map is not None or in_map is not None:
        try:
            voices = stems.arrange(plan, 1.0, out_map, in_map, semitones=semitones)
        except Exception as e:
            log_debug(f"[script] voices not arranged: {e}")
    if voices is not None:
        said = voices.note or ""
        # Two melodies out of key with each other are a blend heard as wrong
        # however well the beats lock: a place where they clash loses to any
        # that locks without, and a set does not hold one (`good`).
        for words, worth in (("old voice cut on the bar", -0.5), ("new voice on the bar", -0.5),
                             ("melodies agree", 0.4), ("melodies clash", -1.5)):
            if words in said:
                points += worth
                notes.append(words)
    return round(points, 3), notes


# ── Hearing it ───────────────────────────────────────────────────────


def _db(x: np.ndarray) -> float:
    return float(10.0 * np.log10(float((x * x).mean()) + 1e-12)) if len(x) else -120.0


def audition(stored: dict, a, b, out_semis: int = 0, in_semis: int = 0,
             factory: Optional[Callable] = None) -> Optional[dict]:
    """The blend rendered through the mixer, replaying `stored` as a set would,
    and measured: {"dip", "bulge", "low_bulge" (dB), "frames"}. None if it
    could not be rendered, or the mixer did not replay this plan."""
    from utils.audio import records as R
    factory = factory or R.open_pcm
    beat = stored["beat"]
    bar = 4 * beat
    pre = max(0.0, min(stored["start"] - 6.0, stored["drop"] - 8 * bar))
    done = stored["done"]
    stop = done + 8 * bar
    out_gain, in_gain = R.gain_db(a.rec.path), R.gain_db(b.rec.path)
    first = R.Deck(a.rec, 1.0, a.seconds, factory, gain=out_gain, offset=pre, semitones=out_semis)
    nxt = _next(b)
    nxt.gain = in_gain
    picked = {"done": False}

    def pick(deck):
        if deck.record.path != a.rec.path or picked["done"]:
            return None
        picked["done"] = True
        return nxt

    src = R.CrossfadeSource(first, pick, stream_factory=factory,
                            scripted=lambda deck, n: plan_for(stored, deck, n))
    src.tempo_glide = False
    src.journal = False                          # a rehearsal: nothing played, nothing journalled
    # Rendered niced beside other renders, a decoder can take longer to fill
    # than the mixer's seconds; how the blend sounds is what is measured here.
    src.script_fill_s = REHEARSAL_FILL_S
    frames = []
    t = pre
    try:
        deadline = time.time() + 300.0                  # a hang, not a slow render
        while src._queued is None and time.time() < deadline:
            time.sleep(0.01)
        src._begin_planning("end")
        seen = False
        while t < stop and time.time() < deadline:
            cur = src.current
            if cur is None:
                break
            seen = seen or src.plan is not None
            if not seen and src._planning:
                # Live, the planner has real time while the record plays on;
                # rendered faster than that, the render waits for it. Run
                # ahead, the planner's wait for the incoming's decoder shrank to
                # a second, it asked again under MIN_LEAD_S and searched live.
                time.sleep(0.005)
                continue
            if not seen and t >= stored["start"] - 1.5:
                # Live, the planner has the whole run-up to publish; rendered
                # faster than real time, the render waits for it.
                if not src._planning:
                    return None
                time.sleep(0.005)
                continue
            for d in (cur, src.incoming):
                if d is None:
                    continue
                wait = time.time() + 5.0
                while not d.ready(1) and time.time() < wait:
                    time.sleep(0.002)
            f = src.read()
            if not f:
                break
            frames.append(np.frombuffer(f, dtype=np.int16))
            t += R.FRAME_MS / 1000.0
        if not any(h.get("scripted") for h in src.history):
            return None
    finally:
        src.cleanup()
    if not frames:
        return None
    x = np.concatenate(frames).astype(np.float32).reshape(-1, 2).mean(axis=1) / 32768.0
    heard = measure(x, pre, stored, R.RATE)
    return None if heard is None else {**heard, "frames": len(frames)}


def measure(x: np.ndarray, pre: float, stored: dict, rate: int) -> Optional[dict]:
    """What a rendered blend (`x`, mono, starting at the outgoing's second
    `pre`) sounds like against each record alone: {"dip", "bulge",
    "low_bulge", "fall" (dB)}. None if the render is too short to tell."""
    bar = 4 * stored["beat"]
    done = stored["done"]
    stop = done + 8 * bar

    def span(t0: float, t1: float) -> np.ndarray:
        i, j = int(max(0.0, t0 - pre) * rate), int(max(0.0, t1 - pre) * rate)
        return x[i:j]

    from scipy.signal import butter, sosfilt
    low = sosfilt(butter(4, LOW_HZ, "lowpass", fs=rate, output="sos"), x).astype(np.float32)

    def low_span(t0: float, t1: float) -> np.ndarray:
        i, j = int(max(0.0, t0 - pre) * rate), int(max(0.0, t1 - pre) * rate)
        return low[i:j]

    before_t = (max(pre, stored["drop"] - 8 * bar), stored["start"])
    after_t = (done, stop)
    if before_t[1] - before_t[0] < bar or after_t[1] - after_t[0] < bar:
        return None
    levels, lows = [], []
    k = stored["drop"]
    while k + bar <= done + 1e-6:
        levels.append(_db(span(k, k + bar)))
        lows.append(_db(low_span(k, k + bar)))
        k += bar
    if not levels:
        return None
    before, after = _db(span(*before_t)), _db(span(*after_t))
    low_before, low_after = _db(low_span(*before_t)), _db(low_span(*after_t))
    return {
        "dip": round(max(0.0, min(before, after) - min(levels)), 2),
        "bulge": round(max(0.0, max(levels) - max(before, after)), 2),
        "low_bulge": round(max(0.0, max(lows) - max(low_before, low_after)), 2),
        "fall": round(max(0.0, before - after), 2),
    }


def heard_penalty(heard: Optional[dict]) -> tuple[float, list]:
    if not heard:
        return 0.0, []
    notes, points = [], 0.0
    if heard["dip"] > DIP_DB:
        points -= (heard["dip"] - DIP_DB) / DIP_DB
        notes.append(f"dips {heard['dip']:.1f} dB")
    if heard["bulge"] > BULGE_DB:
        points -= (heard["bulge"] - BULGE_DB) / BULGE_DB
        notes.append(f"rises {heard['bulge']:.1f} dB")
    if heard["low_bulge"] > LOW_BULGE_DB:
        points -= (heard["low_bulge"] - LOW_BULGE_DB) / LOW_BULGE_DB
        notes.append(f"low end up {heard['low_bulge']:.1f} dB")
    if heard.get("fall", 0.0) > FALL_DB:
        points -= (heard["fall"] - FALL_DB) / FALL_DB
        notes.append(f"falls {heard['fall']:.1f} dB after")
    return round(points, 3), notes


def _stored(plan, v, how: dict, a, b, mix_beats: int) -> dict:
    from utils.audio import records as R
    return {
        "method": METHOD, "mix_beats": int(mix_beats), "kind": "blend",
        "start": round(plan.start, 5), "drop": round(plan.drop, 5), "length": round(plan.length, 5),
        "beat": round(plan.beat, 6), "ratio": round(plan.ratio, 6), "offset": round(plan.offset, 5),
        "done": round(plan.done, 4), "where": plan.where, "check": plan.check,
        "beats": how["beats"], "back": how["back"], "cue": how["cue"],
        "agree": v.agree, "bars": v.bars, "kick_bars": v.kick_bars,
        "left_s": round(max(0.0, a.music_end - plan.done), 1),
        "skipped_s": round(max(0.0, plan.offset - (b.lead or 0.0)), 1),
        "min_record_s": R.MIN_RECORD_S,
    }


def plan_pair(a, b, mix_beats: int, out_semis: int = 0, in_semis: int = 0, render: bool = True,
              verify_fn: Optional[Callable] = None, factory: Optional[Callable] = None) -> Optional[dict]:
    """The best blend from `a` into `b`, judged and (with `render`) heard, as
    stored; None where nothing locks."""
    from utils.audio import stems
    found = candidates(a, b, mix_beats, out_semis, in_semis, verify_fn=verify_fn)
    if not found:
        return None
    out_map, in_map = stems.load(a.rec.path), stems.load(b.rec.path)
    judged = []
    for plan, v, how in found:
        points, notes = judge(plan, v, how, a, b, mix_beats, out_map, in_map, in_semis - out_semis)
        judged.append((points, notes, plan, v, how))
    judged.sort(key=lambda j: -j[0])
    best = None
    for points, notes, plan, v, how in judged[:AUDITION if render else 1]:
        stored = _stored(plan, v, how, a, b, mix_beats)
        heard = None
        if render:
            try:
                heard = audition(stored, a, b, out_semis, in_semis, factory=factory)
            except Exception as e:
                log_debug(f"[script] {a.rec.name} → {b.rec.name} not rendered: {e}")
        lost, heard_notes = heard_penalty(heard)
        if render and heard is None:
            heard_notes.append(NOT_HEARD)
        stored.update({"points": round(points + lost, 3), "judged": points, "notes": notes + heard_notes,
                       "heard": heard, "places": len(found)})
        # A place the rehearsal could not replay is not one the mixer will:
        # any place heard comes first.
        rank = lambda st: (NOT_HEARD not in st["notes"], st["points"])
        if best is None or rank(stored) > rank(best):
            best = stored
    return best


# ── Replaying it ─────────────────────────────────────────────────────


def plan_for(stored: Optional[dict], deck, nxt):
    """The stored blend as a `records.Plan` for `deck` (on air) into `nxt`,
    scaled to the tempo `deck` is playing at; None where it does not apply."""
    from utils.audio import records as R
    if not stored or stored.get("method") != METHOD or stored.get("kind") != "blend":
        return None
    if abs(float(getattr(deck, "pitch_rate", 1.0)) - 1.0) > 1e-6:
        return None
    r = float(deck.ratio)
    if not r > 0:
        return None
    plan = R.Plan("blend", stored["start"] / r, stored["drop"] / r, stored["length"] / r,
                  stored["beat"] / r, stored["ratio"] * r, nxt, stored["offset"], mode="end",
                  where=stored.get("where", ""),
                  check=(stored.get("check") or "") + "; planned ahead")
    if plan.start - deck.at() < MIN_LEAD_S:
        return None
    if plan.done > deck.end + 0.05:
        return None
    return plan


def stored_for(scripts: dict, graph: dict, a: str, b: str, mix_beats: int,
               shifts: Optional[list] = None) -> Optional[dict]:
    """The blend stored for a → b at this blend length, if it was planned on
    these very files; None otherwise."""
    stored = entry(scripts, a, b, mix_beats, shifts)
    if not stored or stored.get("kind") != "blend" or int(stored.get("mix_beats") or 0) != int(mix_beats):
        return None
    sigs = (graph or {}).get("records", {})
    if stored.get("sig_from") != (sigs.get(a) or {}).get("sig") or stored.get("sig_to") != (sigs.get(b) or {}).get("sig"):
        return None
    return stored


def lookup(scripts: dict, graph: dict, deck, nxt, mix_beats: int, shifts: Optional[list] = None):
    """The stored plan for this pair, if it was planned on these very files at
    this blend length."""
    if nxt is None or getattr(nxt, "source", "") == "hand":
        return None
    stored = stored_for(scripts, graph, deck.record.path, nxt.record.path, mix_beats, shifts)
    if stored is None:
        return None
    if getattr(nxt, "source", "") == "request" and stored.get("cue") not in (None, 0, 8):
        return None
    return plan_for(stored, deck, nxt)


# ── Every set ────────────────────────────────────────────────────────


_W: dict = {}


#: A pair that could not be judged: nothing is kept of it, and the next build tries again.
FAILED = "failed"


def _plan_row(row: tuple) -> tuple:
    a_path, b_path, out_semis, in_semis, mix_beats = row
    from utils.audio import setlist
    setlist.before_piece()
    try:
        a, b = setlist._Side(_W["live"][a_path]), setlist._Side(_W["live"][b_path])
        if not (a.ok and b.ok):
            return row, None
        return row, plan_pair(a, b, mix_beats, out_semis, in_semis, render=_W["render"])
    except Exception as e:
        log_debug(f"[script] {a_path} → {b_path} at {mix_beats} beats not planned: {type(e).__name__}: {e}")
        return row, FAILED


def _only_judged(stored: Optional[dict]) -> bool:
    """A blend planned without rendering: nobody has tried to hear it yet. One that
    was tried and could not be replayed says so (`NOT_HEARD`)."""
    return bool(stored and stored.get("kind") == "blend" and stored.get("heard", "unknown") is None
            and NOT_HEARD not in (stored.get("notes") or []))


def _current(old: Optional[dict], sigs: dict, a: str, b: str, mix_beats: int, shifts: list, hear: bool = True) -> bool:
    """Whether a stored pair (a plan, or a note that nothing locks) was made by
    this method, on these files, at this blend length and these key shifts, and,
    to `hear`, was heard."""
    return bool(old and not (hear and _only_judged(old))
                and old.get("method") == METHOD and int(old.get("mix_beats") or 0) == int(mix_beats)
                and old.get("sig_from") == (sigs.get(a) or {}).get("sig")
                and old.get("sig_to") == (sigs.get(b) or {}).get("sig")
                and old.get("semitones") == list(shifts)
                and old.get("stems") == _separated(a, b))


def _separated(a: str, b: str) -> list:
    """Which of the two records are in parts: a pair judged before its records
    were separated is judged again, now whose voice is where is known."""
    try:
        from utils.audio import stems
        return [stems.audio(a) is not None, stems.audio(b) is not None]
    except Exception:
        return [False, False]


def _keep(pairs: dict, sigs: dict, a: str, b: str, length: int, shifts: list, stored: Optional[dict]) -> dict:
    """Store a pair's plan at this length, stamped with what makes it current
    (`_current`). A pair nothing locks is kept too, so it is not tried again
    until something changes: the mixer searches that one live."""
    if stored is None:
        stored = {"method": METHOD, "mix_beats": int(length), "kind": "none"}
    stored.update(sig_from=(sigs.get(a) or {}).get("sig"), sig_to=(sigs.get(b) or {}).get("sig"),
                  semitones=[int(x) for x in shifts], stems=_separated(a, b))
    plans = pairs.setdefault(a, {}).setdefault(b, {})
    key = str(int(length))
    prior = plans.get(key)
    if prior and prior.get("semitones") not in (None, stored["semitones"]):
        key = _variant(length, shifts)
    plans[key] = stored
    return stored


def good(stored: Optional[dict]) -> bool:
    """Whether a stored plan is a blend a set may hold: `MIN_POINTS`, no clash
    of melodies, and heard where it was meant to be. A pair where nothing locks
    is not."""
    notes = (stored or {}).get("notes") or []
    return bool(stored and stored.get("kind") == "blend"
                and float(stored.get("points", -99.0)) >= MIN_POINTS
                and "melodies clash" not in notes and NOT_HEARD not in notes)


def _rejections(plans: dict, length: int):
    """The walk remembers rejected plans even if a different route was good."""
    for plan in plans.values():
        if plan.get("method") == METHOD and plan.get("mix_beats") == length and not good(plan):
            yield plan


class StepJudge:
    """`setlist.make_sets`'s step check: whether the blend from a into b, at
    these key shifts and `mix_beats`, is `good` — as planned, heard and stored,
    where it was; otherwise planned here, without rendering (well under a
    second) or, with `hear`, heard too and stored, so the step a walk takes is
    one its hearing passed. A pair heard to be no good at other key shifts is
    refused as it is: a semitone does not lift a fall or a dip, or play what a
    blend leaves unheard. Answers are kept for the walk (`seen`)."""

    def __init__(self, g: dict, live: dict, mix_beats: int = DEFAULT_BEATS, scripts: Optional[dict] = None,
                 hear: bool = False):
        self.live, self.mix_beats, self.hear = live, int(mix_beats), bool(hear)
        self.scripts = scripts if scripts is not None else load()
        self.sigs = g.get("records", {})
        self.sides: dict = {}
        self.seen: dict[tuple, bool] = {}
        self.heard = 0

    def _side(self, path: str):
        from utils.audio import setlist
        if path not in self.sides:
            self.sides[path] = setlist._Side(self.live[path])
        return self.sides[path]

    def __call__(self, a: str, b: str, out_semis: int, in_semis: int) -> bool:
        key = (a, b, int(out_semis), int(in_semis))
        if key not in self.seen:
            shifts = [int(out_semis), int(in_semis)]
            old = entry(self.scripts, a, b, self.mix_beats, shifts)
            plans = self.scripts.get("pairs", {}).get(a, {}).get(b, {})
            if _current(old, self.sigs, a, b, self.mix_beats, shifts, self.hear):
                self.seen[key] = good(old)
            elif any(rejected.get("kind") == "blend"
                     and _current(rejected, self.sigs, a, b, self.mix_beats, rejected.get("semitones") or [], False)
                     for rejected in _rejections(plans, self.mix_beats)):
                self.seen[key] = False
            else:
                if self.hear:
                    from utils.audio import setlist
                    setlist.before_piece()
                try:
                    A, B = self._side(a), self._side(b)
                    plan = (plan_pair(A, B, self.mix_beats, shifts[0], shifts[1], render=self.hear)
                            if A.ok and B.ok else None)
                    if self.hear:
                        _keep(self.scripts["pairs"], self.sigs, a, b, self.mix_beats, shifts, plan)
                        self.heard += 1
                    self.seen[key] = good(plan)
                except Exception as e:
                    log_debug(f"[script] {a} → {b} not judged: {e}")
                    self.seen[key] = False
        return self.seen[key]


def step_judge(g: dict, live: dict, key_sync: bool = True, mix_beats: int = DEFAULT_BEATS,
               scripts: Optional[dict] = None, hear: bool = False) -> StepJudge:
    """The walk's step check (`StepJudge`) over these stored plans."""
    return StepJudge(g, live, mix_beats, scripts, hear=hear)


def standing(g: dict, scripts: dict, live: dict, key_sync: bool, judged_at: int, hear: bool = True) -> list:
    """The graph's sets worth keeping as they are when it is walked again: made
    by this taste, every record still there and every blend heard to be `good`
    (without `hear`, judged to be).
    Where they would fill every place, only the best KEEP_SHARE of them, so the
    records that came since have sets to be in."""
    from utils.audio import setlist
    if g.get("sets_method", 1) < setlist.SET_METHOD:
        return []
    found = []
    for path in g.get("sets", []):
        if len(path) < 2 or not all(p in live for p in path):
            continue
        shifts = semitone_chain(path, live, key_sync=key_sync)
        plans = [stored_for(scripts, g, a, b, judged_at, shifts[i:i + 2]) for i, (a, b) in enumerate(zip(path, path[1:]))]
        if all(good(p) and not (hear and _only_judged(p)) for p in plans):
            found.append((sum(p["points"] for p in plans if p) / len(plans), path))
    most = setlist.max_sets(live)
    if len(found) >= most:
        found = sorted(found, key=lambda f: -f[0])[:int(most * setlist.KEEP_SHARE)]
    return [path for _, path in found]


def walk_sets(g: dict, live: dict, *, profiles: Optional[dict] = None, key_sync: bool = True,
              lengths=LENGTHS, mix_beats: int = DEFAULT_BEATS, render: bool = True, jobs: int = 1,
              progress: Optional[Callable[[str], None]] = None, fresh: bool = False) -> tuple[list, dict]:
    """The sets walked only through good blends (`step_judge` at `mix_beats`),
    each set's blends planned ahead at every length and heard (`build`); then
    the sets holding a step whose heard plan is not `good` walked again around
    it, the others kept as they are, up to ROUNDS times. From the second walk
    on, a step not yet heard is heard before it is taken: judged without
    rendering, about one step in six the walk took was not good once heard,
    and walking again around those found as many new ones. The sets already
    standing are kept where every blend was heard to be good (`standing`),
    unless `fresh`. What the deck plays changes once, at the end: until the new
    sets are heard, the graph on disk holds the old ones and their plans stay.
    The round with the fewest weak blends is the one kept. Returns (sets, scripts)."""
    from utils.audio import setlist
    judged_at = int(mix_beats) if int(mix_beats) in _lengths(lengths) else _lengths(lengths)[0]
    scripts = load()
    sets: list = []
    playing = [list(p) for p in g.get("sets", [])]
    best: Optional[tuple] = None                 # (weak steps, sets, what made them)
    keep = [] if fresh else standing(g, scripts, live, key_sync, judged_at, render)
    for n in range(1, ROUNDS + 1):
        judge = step_judge(g, live, key_sync, judged_at, scripts=scripts, hear=render and n > 1)
        sets = setlist.make_sets(g, live, profiles=profiles, key_sync=key_sync, step_ok=judge, keep=keep)
        if judge.heard:
            save(judge.scripts)
        scripts = build(g, sets, live, lengths, render=render, jobs=jobs, progress=progress, key_sync=key_sync,
                        also=playing + (best[1] if best else []))
        # Only rewalk sets with a weak step at the shifts they actually play.
        keep = []
        weak = []
        for path in sets:
            shifts = semitone_chain(path, live, key_sync=key_sync)
            failures = [(a, b) for i, (a, b) in enumerate(zip(path, path[1:]))
                        if not good(stored_for(scripts, g, a, b, judged_at, shifts[i:i + 2]))]
            if failures:
                weak.extend(failures)
            else:
                keep.append(path)
        judged = len(judge.seen)
        refused = sum(1 for v in judge.seen.values() if not v)
        log_info(f"[script] round {n}: {len(sets)} sets, {judged} steps judged ({judge.heard} heard, "
                 f"{refused} refused), {len(weak)} not good once heard")
        if progress:
            progress(f"round {n}: {len(sets)} sets; {judged} steps judged, {judge.heard} heard, {refused} refused; "
                     f"{len(weak)} not good once heard")
        if best is None or len(weak) < len(best[0]):
            best = (weak, sets, g.get("set_plans"))
        if not weak:
            break
    assert best is not None                      # there is always a first round
    weak, sets, plans = best
    g["sets"] = sets
    if plans is not None:
        g["set_plans"] = plans
    g.pop("walking", None)
    with setlist._lock:
        setlist.save(g)
    if weak:
        name = lambda p: live[p].name if p in live else os.path.basename(p)
        log_warning(f"[script] {len(weak)} blends in the sets are still not good after {ROUNDS} rounds")
        if progress:
            for a, b in weak:
                progress(f"still not good: {name(a)} → {name(b)}")
    return sets, scripts


def _rows(scripts: dict, g: dict, sets: list, live: dict, mix_beats, key_sync: bool,
          hear: bool = True) -> tuple[list, set]:
    sigs = g.get("records", {})
    rows, wanted = [], set()
    for length in _lengths(mix_beats):
        for path in sets:
            shifts = semitone_chain(path, live, key_sync=key_sync)
            for i, (a, b) in enumerate(zip(path, path[1:])):
                wanted.add((a, b))
                row = (a, b, shifts[i], shifts[i + 1], length)
                # A step two sets share is planned once.
                old = entry(scripts, a, b, length, shifts[i:i + 2])
                if row not in rows and not _current(old, sigs, a, b, length, shifts[i:i + 2], hear):
                    rows.append(row)
    return rows, wanted


def needs_build(scripts: dict, g: dict, sets: list, live: dict, mix_beats=LENGTHS, key_sync: bool = True) -> bool:
    """Whether any transition of these sets has not been planned ahead and heard
    at these blend lengths (one, or several)."""
    return bool(_rows(scripts, g, sets, live, mix_beats, key_sync)[0])


def build(g: dict, sets: list, live: dict, mix_beats=LENGTHS, render: bool = True, jobs: int = 1,
          progress: Optional[Callable[[str], None]] = None, key_sync: bool = True, also: Iterable = ()) -> dict:
    """Plan every transition of every set at each blend length (one, or
    several), keeping what is already planned on the same files at that length,
    and whatever is planned for the sets in `also`. Saved as it goes."""
    scripts = load()
    pairs = scripts["pairs"]
    sigs = g.get("records", {})
    rows, wanted = _rows(scripts, g, sets, live, mix_beats, key_sync, render)
    wanted |= {pair for path in also for pair in zip(path, path[1:])}
    # Pairs no set holds any more are dropped: the file is what the sets play,
    # and what this method heard to be no good, so no set takes it again.
    for a in list(pairs):
        for b in list(pairs[a]):
            if (a, b) not in wanted and not any(_rejections(pairs[a][b], DEFAULT_BEATS)):
                pairs[a].pop(b)
        if not pairs[a]:
            pairs.pop(a)
    _W.update(live=live, render=render)
    jobs = max(1, min(int(jobs), len(rows) or 1))
    pool = None
    results: Iterable[tuple]
    if jobs > 1:
        import multiprocessing
        from utils.audio import setlist
        pool = multiprocessing.get_context("fork").Pool(jobs, initializer=setlist._worker_init)
        results = pool.imap_unordered(_plan_row, rows)
    else:
        results = map(_plan_row, rows)
    planned = failed = 0
    try:
        # Workers finish out of order. The pair and length alone cannot
        # identify which transposition the worker actually rendered.
        for n, ((a, b, out_semis, in_semis, length), stored) in enumerate(results, 1):
            shifts = [out_semis, in_semis]
            if stored == FAILED:
                failed += 1
                continue
            if stored is not None:
                planned += 1
            stored = _keep(pairs, sigs, a, b, length, shifts, stored)
            if progress:
                name = lambda p: live[p].name if p in live else os.path.basename(p)
                progress(f"[{n}/{len(rows)}] {name(a)} → {name(b)} at {length}: "
                         + (f"{stored['beats']} beats, {stored['points']:+.2f} ({'; '.join(stored['notes']) or 'clean'})"
                            if stored.get("kind") == "blend" else "nothing locks"))
            if n % 8 == 0:
                save(scripts)
    finally:
        if pool is not None:
            pool.terminate()
    scripts["built"] = time.time()
    scripts.pop("mix_beats", None)
    save(scripts)
    stored_at = {L: sum(1 for v in pairs.values() for e in v.values()
                        if (e.get(str(L)) or {}).get("kind") == "blend") for L in _lengths(mix_beats)}
    if failed:
        log_warning(f"[script] {failed} of {len(rows)} transitions could not be judged; the next build tries them again")
    log_info(f"[script] {planned} transitions planned ahead; stored for {len(sets)} sets: "
             + ", ".join(f"{k} at {L} beats" for L, k in stored_at.items()))
    return scripts


def summary(scripts: dict, sets: list, mix_beats: int = DEFAULT_BEATS, *,
            live: Optional[dict] = None, key_sync: bool = True) -> dict:
    """How much of the sets is planned ahead at one blend length:
    {"pairs", "stored", "points": median}."""
    pts, stored, n = [], 0, 0
    for path in sets:
        shifts = semitone_chain(path, live, key_sync) if live else None
        for i, (a, b) in enumerate(zip(path, path[1:])):
            n += 1
            e = entry(scripts, a, b, mix_beats, shifts[i:i + 2] if shifts else None)
            if e and e.get("kind") == "blend":
                stored += 1
                pts.append(e.get("points", 0.0))
    return {"pairs": n, "stored": stored, "points": round(float(np.median(pts)), 2) if pts else None}
