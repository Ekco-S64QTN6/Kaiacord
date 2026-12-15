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
identity.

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

from utils.infrastructure.logging.kaia_logger import log_debug, log_info

#: Version 2 keeps a plan per blend length (`pairs[a][b]["64"]`); a version 1
#: file, one plan per pair at the length it was built at, is read into it.
VERSION = 2
#: The booth's blend lengths (`records.CrossfadeSource.BLEND_CHOICES`): every
#: pair is planned at each, so a set played at another length is still a replay.
LENGTHS = (32, 64, 256)
#: The length a listing describes when none is named (`records.MIX_BEATS`).
DEFAULT_BEATS = 64
#: How a pair is planned and judged. A stored plan from another method is
#: planned again: bump this with anything that changes what wins.
METHOD = 1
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
#: A stored plan is used only when it starts at least this long after the
#: moment it is looked up: the incoming's decoder has to start and fill.
MIN_LEAD_S = 2.5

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


def entry(scripts: dict, a: str, b: str, mix_beats: int = DEFAULT_BEATS) -> Optional[dict]:
    """What is stored for a → b at the booth's blend length `mix_beats`: a plan,
    a note that nothing locks, or None."""
    by_length = ((scripts or {}).get("pairs") or {}).get(a, {}).get(b) or {}
    return by_length.get(str(int(mix_beats)))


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
    voices = None
    if out_map is not None or in_map is not None:
        try:
            voices = stems.arrange(plan, 1.0, out_map, in_map, semitones=semitones)
        except Exception as e:
            log_debug(f"[script] voices not arranged: {e}")
    if voices is not None:
        said = voices.note or ""
        for words, worth in (("old voice cut on the bar", -0.5), ("new voice on the bar", -0.5),
                             ("melodies agree", 0.4), ("melodies clash", -0.3),
                             ("new voice over the old record", 0.2)):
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
    frames = []
    t = pre
    try:
        deadline = time.time() + 120.0
        while src._queued is None and time.time() < deadline:
            time.sleep(0.01)
        src._begin_planning("end")
        seen = False
        while t < stop and time.time() < deadline:
            cur = src.current
            if cur is None:
                break
            seen = seen or src.plan is not None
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
    rate = R.RATE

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
        "frames": len(frames),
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
        stored.update({"points": round(points + lost, 3), "judged": points, "notes": notes + heard_notes,
                       "heard": heard, "places": len(found)})
        if best is None or stored["points"] > best["points"]:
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


def stored_for(scripts: dict, graph: dict, a: str, b: str, mix_beats: int) -> Optional[dict]:
    """The blend stored for a → b at this blend length, if it was planned on
    these very files; None otherwise."""
    stored = entry(scripts, a, b, mix_beats)
    if not stored or stored.get("kind") != "blend" or int(stored.get("mix_beats") or 0) != int(mix_beats):
        return None
    sigs = (graph or {}).get("records", {})
    if stored.get("sig_from") != (sigs.get(a) or {}).get("sig") or stored.get("sig_to") != (sigs.get(b) or {}).get("sig"):
        return None
    return stored


def lookup(scripts: dict, graph: dict, deck, nxt, mix_beats: int):
    """The stored plan for this pair, if it was planned on these very files at
    this blend length."""
    if nxt is None or getattr(nxt, "source", "") == "hand":
        return None
    stored = stored_for(scripts, graph, deck.record.path, nxt.record.path, mix_beats)
    if stored is None:
        return None
    if getattr(nxt, "source", "") == "request" and stored.get("cue") not in (None, 0, 8):
        return None
    return plan_for(stored, deck, nxt)


# ── Every set ────────────────────────────────────────────────────────


_W: dict = {}


def _plan_row(row: tuple) -> tuple:
    a_path, b_path, out_semis, in_semis, mix_beats = row
    from utils.audio import setlist
    try:
        a, b = setlist._Side(_W["live"][a_path]), setlist._Side(_W["live"][b_path])
        if not (a.ok and b.ok):
            return a_path, b_path, mix_beats, None
        return a_path, b_path, mix_beats, plan_pair(a, b, mix_beats, out_semis, in_semis, render=_W["render"])
    except Exception as e:
        log_debug(f"[script] {a_path} → {b_path} at {mix_beats} beats not planned: {e}")
        return a_path, b_path, mix_beats, None


def _current(old: Optional[dict], sigs: dict, a: str, b: str, mix_beats: int, shifts: list) -> bool:
    """Whether a stored pair (a plan, or a note that nothing locks) was made by
    this method, on these files, at this blend length and these key shifts."""
    return bool(old and old.get("method") == METHOD and int(old.get("mix_beats") or 0) == int(mix_beats)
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


def _rows(scripts: dict, g: dict, sets: list, live: dict, mix_beats, key_sync: bool) -> tuple[list, set]:
    sigs = g.get("records", {})
    rows, wanted = [], set()
    for length in _lengths(mix_beats):
        for path in sets:
            shifts = semitone_chain(path, live, key_sync=key_sync)
            for i, (a, b) in enumerate(zip(path, path[1:])):
                wanted.add((a, b))
                if not _current(entry(scripts, a, b, length), sigs, a, b, length, shifts[i:i + 2]):
                    rows.append((a, b, shifts[i], shifts[i + 1], length))
    return rows, wanted


def needs_build(scripts: dict, g: dict, sets: list, live: dict, mix_beats=LENGTHS, key_sync: bool = True) -> bool:
    """Whether any transition of these sets has not been planned ahead at
    these blend lengths (one, or several)."""
    return bool(_rows(scripts, g, sets, live, mix_beats, key_sync)[0])


def build(g: dict, sets: list, live: dict, mix_beats=LENGTHS, render: bool = True, jobs: int = 1,
          progress: Optional[Callable[[str], None]] = None, key_sync: bool = True) -> dict:
    """Plan every transition of every set at each blend length (one, or
    several), keeping what is already planned on the same files at that length.
    Saved as it goes."""
    scripts = load()
    pairs = scripts["pairs"]
    sigs = g.get("records", {})
    rows, wanted = _rows(scripts, g, sets, live, mix_beats, key_sync)
    # Pairs no set holds any more are dropped: the file is what the sets play.
    for a in list(pairs):
        for b in list(pairs[a]):
            if (a, b) not in wanted:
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
    planned = 0
    try:
        for n, (a, b, length, stored) in enumerate(results, 1):
            shifts = next(([r[2], r[3]] for r in rows if r[0] == a and r[1] == b and r[4] == length), [0, 0])
            if stored is not None:
                planned += 1
            else:
                # Kept too, so it is not tried again until something changes:
                # the mixer searches this one live.
                stored = {"method": METHOD, "mix_beats": int(length), "kind": "none"}
            stored.update(sig_from=(sigs.get(a) or {}).get("sig"), sig_to=(sigs.get(b) or {}).get("sig"),
                          semitones=shifts, stems=_separated(a, b))
            pairs.setdefault(a, {}).setdefault(b, {})[str(int(length))] = stored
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
    log_info(f"[script] {planned} transitions planned ahead; stored for {len(sets)} sets: "
             + ", ".join(f"{k} at {L} beats" for L, k in stored_at.items()))
    return scripts


def summary(scripts: dict, sets: list, mix_beats: int = DEFAULT_BEATS) -> dict:
    """How much of the sets is planned ahead at one blend length:
    {"pairs", "stored", "points": median}."""
    pts, stored, n = [], 0, 0
    for path in sets:
        for a, b in zip(path, path[1:]):
            n += 1
            e = entry(scripts, a, b, mix_beats)
            if e and e.get("kind") == "blend":
                stored += 1
                pts.append(e.get("points", 0.0))
    return {"pairs": n, "stored": stored, "points": round(float(np.median(pts)), 2) if pts else None}
