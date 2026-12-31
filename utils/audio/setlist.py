"""Which records lock with which, measured ahead of time, and the sets that follow.

Simulated on the real crate with the planner as it was, 34 of 40 planned blends
had no common beat at all — pop, hip-hop and synthwave pairs whose drums do not
share a pulse, laid over each other for 64 beats because their tracked ticks ran
straight — and four of the six that did were 30–55 ms apart. No grid can fix a
pair that does not lock; choosing partners that do can.

`build` plans the pairs worth playing (`candidates`: each record's likeliest
partners by tempo, key and kind of music) the way the mixer would (end of the
outgoing, the default blend length) and measures them (`mixcheck`): an edge is
kept only if the bars agree, as planned or after one measured shift. The result
— `memory/records/graph.json` — is extended, never rebuilt: a record added to
the library costs its own pairs, and a record removed drops out. `make_sets`
walks the graph into sets, each a run of records where every transition was
measured to lock; Kaia plays them in rotation (`RecordsSession._choose`), and
the live planner still measures every blend before it starts.
"""
from __future__ import annotations

import asyncio
import fcntl
import json
import math
import os
import random
import re
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, Iterable, Optional

import numpy as np

from utils.infrastructure.logging.kaia_logger import log_action, log_debug, log_info, log_warning

VERSION = 2
#: How pairs are measured. A graph measured by an earlier method is measured
#: again whole. Bump this with anything that changes what a pair measures as: an
#: edge from another method is not evidence, and neither is its absence.
METHOD = 6
# Playlist taste changes rebuild paths, not the expensive measured audio graph.
SET_METHOD = 10
#: How many partners of each record are measured. Every pair of a few hundred
#: records is minutes; of two thousand it is a million pairs, most of them two
#: records nobody would play together.
CANDIDATES = 80
#: Sets walked: one for this many records of the library, within these bounds.
RECORDS_PER_SET = 45
MIN_SETS, MAX_SETS = 16, 40
#: When the sets are at their most, this share of them stays as it is when the
#: library changes, the best of them; the rest are walked again, so that new
#: records get into sets.
KEEP_SHARE = 0.75
#: A build saves what it has measured this often.
SAVE_EVERY_S = 60.0
#: A set runs about an hour: it is walked until it reaches SET_TARGET_S of
#: played time, and one that cannot reach SET_MIN_S is not a set.
SET_TARGET_S = 3600.0
SET_MIN_S = 3000.0
#: Records longer than this are whole mixes and live sets, not records to mix.
MAX_SET_RECORD_S = 900.0
#: A record appears in at most this many sets, so the sets cover the library.
MAX_USES = 2
#: Records the walk may visit looking for an hour, per set.
WALK_BUDGET = 4000
#: An artist comes back only after this many other records, and is in a set at
#: most ARTIST_MAX times: one artist's sound five times in an hour is their
#: album, not a set.
ARTIST_GAP = 4
ARTIST_MAX = 2
#: What each step away from a set's kind of music costs against the phrase
#: preference (about -0.8 to 0.3) and the step's flow (`flow_cost`): enough that
#: a set leaves its family when the phrases inside it are poor or run out, not
#: for a slightly better phrase or a key that fits a little better.
STYLE_WEIGHT = 0.8
#: What a step costs in the walk besides its style and phrases (`flow_cost`), on
#: the same scale: a key that fits only once key sync has moved the incoming a
#: semitone, one that clashes even then, or a key unknown; each 1% of stretch
#: past TEMPO_FREE; a jump to half or double time; and each point of
#: `blend_rank`. Ranked behind the phrase preference instead, they decided
#: almost nothing: the saved sets had half their steps in clashing keys and a
#: third stretching the incoming more than 4%.
KEY_SHIFTED = 0.15
KEY_CLASH = 0.6
KEY_UNKNOWN = 0.2
TEMPO_FREE = 0.025
TEMPO_PER_PCT = 0.12
FLIP_COST = 0.4
BLEND_WEIGHT = 0.15
#: A step's change of drive (`beatgrid.drive`, how strongly a record's sound
#: repeats with its beat), past DRIVE_FREE, costs DRIVE_PER a unit. Two records
#: can lock and be a vibe apart: a big-beat anthem at 0.70 into an indie band
#: strumming at 0.32 keeps the kicks and loses the groove. A tenth of a set's
#: steps changed by more than 0.3 when nothing weighed it. A change past
#: DRIVE_MAX is not a step in a set at all: weighed only, the walk still took one
#: where the better steps after it were refused.
DRIVE_FREE = 0.15
DRIVE_PER = 3.0
DRIVE_MAX = 0.35
#: Genre families a set is held to where it can be, first match wins.
FAMILIES = (
    ("Drum & Bass", ("drum & bass", "drum and bass", "drum 'n bass", "drum n bass", "dnb", "jungle", "breakbeat",
                     "breaks", "big beat")),
    ("Techno & Trance", ("techno", "trance", "industrial", "ebm", "hardstyle", "acid")),
    ("House & Disco", ("house", "disco", "garage", "french touch")),
    ("Synthwave & New Wave", ("synthwave", "synthpop", "synth-pop", "new wave", "darkwave", "retrowave",
                              "outrun", "italo", "post-punk", "electropop")),
    ("Hip-hop & Phonk", ("hip-hop", "hip hop", "rap", "phonk", "trap", "grime")),
    ("Downtempo", ("downtempo", "chill", "ambient", "trip-hop", "trip hop", "lo-fi", "lofi")),
    ("Funk, Soul & Reggae", ("funk", "soul", "r&b", "jazz", "reggae")),
    ("Pop", ("pop",)),
)
#: Bands playing their own songs: a family of their own, whatever else the genre says.
ROCK = "Rock & Alternative"

_lock = threading.Lock()
_building = threading.Event()
_launching = threading.Lock()


def graph_path() -> Path:
    from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
    return Path(telemetry_path("memory/records/graph.json"))


#: The columns of a measured pair as it is written, in order.
_EDGE = ("ms", "agree", "bars", "ratio", "beats", "back", "cue")


def _packed(g: dict) -> dict:
    """The graph as it is written: each path once, and a pair as its two numbers
    and its columns. Written out in full, the paths were nine tenths of it, and
    reading it back held up everything else in the process."""
    index: dict[str, int] = {}
    number = lambda p: index.setdefault(p, len(index))
    edges = {str(number(a)): {str(number(b)): ([e.get(k) for k in _EDGE] if set(e) == set(_EDGE) else e)
                              for b, e in nb.items()} for a, nb in g.get("edges", {}).items()}
    checked = {str(number(a)): [number(b) for b in done] for a, done in g.get("checked", {}).items()}
    return {**g, "edges": edges, "checked": checked, "paths": list(index)}


def _unpacked(g: dict) -> dict:
    paths = g.pop("paths", None)
    if paths is None:                       # written before it was packed
        return g
    g["edges"] = {paths[int(a)]: {paths[int(b)]: (dict(zip(_EDGE, e)) if isinstance(e, list) else e)
                                  for b, e in nb.items()} for a, nb in g.get("edges", {}).items()}
    g["checked"] = {paths[int(a)]: [paths[b] for b in done] for a, done in g.get("checked", {}).items()}
    return g


def unpacked(g: dict) -> dict:
    """A graph as `_packed` wrote it, read by path again (KAIA // OPS reads the file itself)."""
    return _unpacked(g)


def load() -> dict:
    try:
        g = json.loads(graph_path().read_text(encoding="utf-8"))
        if g.get("version") == VERSION:
            return _unpacked(g)
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    return {"version": VERSION, "records": {}, "edges": {}, "checked": {}, "sets": [], "built": 0}


def save(g: dict) -> None:
    from utils.core.atomic_write import write_atomic
    write_atomic(graph_path(), json.dumps(_packed(g), ensure_ascii=False, separators=(",", ":")))


class _Side:
    """What planning needs of one record, read once per build."""

    def __init__(self, rec):
        from utils.audio import beatgrid, records as R, mixcheck
        self.rec = rec
        self.seconds = R.probe_seconds(rec.path)
        beatgrid.ensure_ticks(rec.path, rec.bpm)
        self.grid = beatgrid.grid_for(rec.path, rec.bpm)
        self.lead = beatgrid.first_sound(rec.path)
        self.bass_in = beatgrid.bass_entry(rec.path, rec.bpm)
        self.music_end = self.seconds
        if self.seconds:
            last = beatgrid.last_strong_beat(rec.path, rec.bpm, round(self.seconds, 1))
            if last:
                self.music_end = min(self.seconds, last + 240.0 / max(1.0, rec.bpm))
        self.out_grid = (R._default_grid_at(rec, max(0.0, self.music_end - 68.0), 45.0)
                         if self.seconds else None)
        self.env_ok = mixcheck.envelope(rec.path, "attack") is not None

    @property
    def ok(self) -> bool:
        from utils.audio import records as R
        return bool(self.seconds and self.seconds >= R.MIN_RECORD_S and self.grid and self.env_ok)


def measure(a: _Side, b: _Side, mix_beats: Optional[int] = None) -> Optional[dict]:
    """The blend a → b as the mixer would plan it at a's end, measured. An edge
    ({"ms": shift applied, "agree", "bars", "ratio", "beats", "back", "cue"}) if
    any of the places it could be mixed locks (`find_blend`), else None."""
    from utils.audio import records as R
    nxt = R.Next(b.rec, b.seconds, 0.0, b.grid, b.lead, b.bass_in)
    found = find_blend(max(0.0, a.music_end - 180.0), a.rec.path, 1.0, a.out_grid, a.music_end, nxt, "end",
                       mix_beats or R.MIX_BEATS, lead=2.0)
    if found is None:
        return None
    plan, v, shift, how = found
    return {"ms": round(shift * 1000, 1), "agree": v.agree, "bars": v.bars, "ratio": round(plan.ratio, 5), **how}


#: Where else a blend is tried when the first place does not lock: the outgoing
#: mixed out up to this many 8-bar phrases earlier (past a beatless outro, into
#: the last part with a groove), or a skip waiting this many 4-bar phrases…
BACK_PHRASES = 5
SKIP_WAITS = 3
#: …the incoming cued at its own choice or at one of these bars past bar one…
CUES = (None, 0, 8, 16, 32)
#: …and the blend shortened, halving down to this: a skip, or a record somebody
#: asked for that locks no longer. Sixteen beats is a switch, not a mix, so her
#: own picks are never put in that way: another record is.
SHORTEST_BEATS = 16
#: A record is left near its end: the outgoing gone no more than this long
#: before its music ends, wherever a blend locks there. The search used to take
#: the first lock walking back from the end at the longest length — a 64-beat
#: blend two minutes early over a 32-beat one on the last phrase — and records
#: were left a minute in, mid-verse, with the next one's vocal over theirs.
#: Further back than this is the last resort before an echo-out.
NEAR_END_S = 75.0
#: The first place where both records have a beat through this share of the
#: overlap is taken; one that locks on less (a breakdown, a beatless tail) is kept
#: in hand and used only if the search finds nothing better.
TOGETHER = 0.75
#: A record loaded at the booth or asked for comes in from its start, or a
#: phrase in: cued 32 bars in to find a lock, a request came in a minute into
#: the song. Kaia's own picks may still be scrubbed the whole way.
HAND_CUES = (None, 0, 8)


def cues_first(cue, asked: bool = False) -> tuple:
    """The cues a search tries, `cue` first where it is one the search would
    try: a skip into a record whose blend was planned ahead comes in where the
    plan judged it best."""
    base = HAND_CUES if asked else CUES
    return ((cue,) + tuple(c for c in base if c != cue)) if cue in base else base


def find_blend(now: float, out_path: str, out_ratio: float, out_grid, music_end: float, nxt, mode: str,
               mix_beats: int, lead: float = 2.0, verify_fn: Optional[Callable] = None,
               budget_s: Optional[float] = None, lengths: Optional[list] = None, swaps=(),
               out_rate: float = 1.0, cues: Optional[tuple] = None):
    """The first place a blend into `nxt` locks, searched the way a DJ looks for
    one: with the bass swap where the outgoing changes (`swaps`: seconds as
    played and what is there — its outro, its last breakdown; a real blend
    only, never the 16-beat one), then the last phrase before its music ends,
    then the incoming cued at another phrase, the outgoing mixed out a phrase
    or more earlier (a skip: a phrase or more later), then a shorter blend.
    `cues`: the incoming's cues in the order to try (`cues_first`), else the
    usual ones. (plan, verdict, shift, how) or None; `plan.start` already
    carries the shift."""
    from utils.audio import records as R
    verify_fn = verify_fn or verify
    started = time.time()
    if lengths is None:
        lengths, b = [], mix_beats
        while b >= SHORTEST_BEATS:
            lengths.append(b)
            b //= 2
    beat = 60.0 / (out_grid.bpm * out_ratio) if out_grid else 0.5
    seen = set()
    fair: list = []
    asked = getattr(nxt, "source", "") in ("hand", "request")
    if cues is None:
        cues = HAND_CUES if asked else CUES

    def locks(plan, how):
        key = (round(plan.drop, 2), round(plan.offset, 2), how["beats"])
        if key in seen:
            return None
        seen.add(key)
        v, shift = verify_fn(out_path, out_ratio * out_rate, nxt.record.path, plan)
        if not v.locked:
            return None
        plan.start += shift * out_rate
        plan.check = v.summary() + (f"; moved {shift * 1000:+.0f} ms" if shift else "")
        if v.kick_bars < TOGETHER * v.bars:
            fair.append((plan, v, shift, how))
            return None
        return plan, v, shift, how

    def or_fair(found):
        """What was found, else the best of those with less of a beat in them."""
        if isinstance(found, tuple):
            return found
        return max(fair, key=lambda f: (f[1].kick_bars / max(1, f[1].bars), f[3]["beats"])) if fair else None

    if mode == "end":
        for at, where in swaps:
            for beats in (b for b in lengths if b >= R.MIN_BLEND_BEATS):
                for cue in cues:
                    if budget_s and time.time() - started > budget_s / 2:
                        break
                    plan = R.plan_transition(now, out_ratio, out_grid, music_end, nxt, mode, beats, lead=lead,
                                             in_bars=cue, swap_at=at, playback_rate=out_rate)
                    if plan.kind != "blend":
                        if plan.fallback == "tempo":
                            return or_fair(None)
                        if cue is None:
                            break                # it does not fit there at this length
                        continue
                    plan.where = where
                    found = locks(plan, {"beats": beats, "back": 0, "cue": cue, "where": where})
                    if found:
                        return found

    def search(beats_list, floor_s):
        """The old order: each length at the planned spot, then a phrase or
        more away. `floor_s`: how long before the music ends an end-of-record
        blend may have the outgoing gone, or None for anywhere."""
        for beats in beats_list:
            for step in range(BACK_PHRASES + 1 if mode == "end" else SKIP_WAITS + 1):
                if mode == "end":
                    at, end = now, music_end - step * 32 * beat
                else:
                    at, end = now + step * 16 * beat, music_end
                floor = 0.0
                if mode == "end" and floor_s is not None:
                    floor = max(0.01, music_end - floor_s - beats * beat)
                    if end - beats * beat < floor:
                        break
                for cue in cues:
                    if budget_s and time.time() - started > budget_s:
                        return "out of time"
                    plan = R.plan_transition(at, out_ratio, out_grid, end, nxt, mode, beats, lead=lead, in_bars=cue,
                                             not_before=floor, playback_rate=out_rate)
                    if plan.kind != "blend":
                        if plan.fallback == "tempo":
                            return "no tempo"
                        if cue is None and plan.fallback in ("beat", "room"):
                            break                    # no blend fits from here: try the next place
                        continue
                    found = locks(plan, {"beats": beats, "back": step, "cue": cue})
                    if found:
                        return found
        return None

    if mode != "end":
        return or_fair(search(lengths, None))
    # The end of a record: a real blend near its end first, then further back —
    # where the record is still in full song, and the next one comes in over
    # its verse — and the quick one only for a record that was asked for.
    real = [b for b in lengths if b >= R.MIN_BLEND_BEATS]
    quick = [b for b in lengths if b < R.MIN_BLEND_BEATS] if asked else []
    for beats_list, floor_s in ((real, NEAR_END_S), (real, None), (quick, NEAR_END_S), (quick, None)):
        if not beats_list:
            continue
        found = search(beats_list, floor_s)
        if found is not None or (fair and floor_s is not None):
            return or_fair(found)
    return or_fair(None)


def verify(out_path: str, out_ratio: float, in_path: str, plan):
    """(verdict, shift seconds): `plan` measured; where every bar agrees the
    incoming is off by one amount, measured again shifted by it — unless the
    move is far on thin evidence or at the edge of the search
    (`mixcheck.move_refused`). The shift is what to add to `plan.start`
    (negative: earlier). A lock found at a corrected tempo is written into the
    plan (`ratio`, `start`)."""
    from utils.audio import library, mixcheck
    # Measured for as long as both are heard: to the outgoing gone, not the
    # blend's nominal length.
    rate = max(0.01, float(getattr(plan, "playback_rate", 1.0)))
    heard = (getattr(plan, "done", plan.drop + plan.length) - plan.drop) / rate
    drop, beat = plan.drop / rate, plan.beat / rate

    def measured(ratio, start, shift=0.0):
        return mixcheck.check(out_path, out_ratio, in_path, ratio, start / rate + shift, plan.offset, drop, heard, beat)

    ratio, start = plan.ratio, plan.start
    # On the beat of the bar it belongs on, whatever the two grids said.
    start -= rate * beat * mixcheck.belongs(out_path, out_ratio, in_path, ratio, start / rate, plan.offset,
                                            drop, heard, beat)
    v = measured(ratio, start)
    # The pitch is ridden until the beats stay together: while the bars slide
    # steadily, the incoming is re-tuned by the slope and measured again.
    for _ in range(TEMPO_TRIES):
        slip = mixcheck.tempo_error(v.raw, 4 * beat, beat)
        if slip is None or abs(slip) * heard < TEMPO_SLIP_S:
            break
        tuned = ratio * (1.0 + slip)
        if abs(tuned - 1.0) > library.BPM_TOLERANCE + mixcheck.MAX_SLIP or abs(tuned / plan.ratio - 1.0) > mixcheck.MAX_SLIP:
            break
        # Its bar one stays on the outgoing's bar at `drop`.
        moved = plan.drop - (plan.drop - plan.start) * plan.ratio / tuned
        again = measured(tuned, moved)
        if len([x for _, x in again.raw if x is not None]) < len([x for _, x in v.raw if x is not None]) // 2:
            break
        ratio, start, v = tuned, moved, again
    shift = 0.0
    if not v.locked and v.correction_ms is not None:
        refused = mixcheck.move_refused(v, beat)
        if refused:
            v.why = refused
        else:
            shift = -v.correction_ms / 1000.0
            v2 = measured(ratio, start, shift)
            if v2.locked:
                v = v2
            else:
                shift = 0.0
    if v.locked:
        plan.ratio, plan.start = ratio, start
    return v, shift


#: How many times the incoming's tempo is corrected, and the slide over a blend
#: (seconds) below which there is nothing to correct.
TEMPO_TRIES = 3
TEMPO_SLIP_S = 0.006


def _lock_path() -> Path:
    from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
    return Path(telemetry_path("memory/records/graph.lock"))


_held = None


def hold_build() -> bool:
    """Take the build lock for as long as this process lives: measuring, walking
    and planning are one job, and two of them write over each other's plans."""
    global _held
    _held = _held or _take_lock()
    return _held is not None


def _take_lock():
    """An exclusive lock on the build, across processes (the bot's background
    build and one run by hand); None if another build holds it."""
    import fcntl
    if _held is not None:                    # this process's own, for the whole run
        return open(os.devnull, "w")
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def building() -> bool:
    """A build is running, here or in another process."""
    if _building.is_set():
        return True
    fh = _take_lock()
    if fh is None:
        return True
    fh.close()
    return False


def _stat(path: str) -> Optional[list]:
    """What the file system says of a file: nothing can write to one and leave
    all of it as it was."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def identity(entry: Optional[dict], path: str) -> Optional[str]:
    """A record's audio identity: the graph's, where the file is the one it was
    read from, else read from the file. A scan of the library would otherwise
    read every byte of it."""
    from utils.audio import library
    entry = entry or {}
    if entry.get("sig") and entry.get("stat") and entry["stat"] == _stat(path):
        return entry["sig"]
    return library.audio_signature(path)


def _retimed(entry: Optional[dict], bpm: Optional[float]) -> bool:
    """Whether the record was measured at another tempo than the catalog gives it now.
    A corrected tempo leaves the audio as it was, and every pair judged wrongly."""
    before = (entry or {}).get("bpm")
    return bool(before and bpm and abs(float(before) - float(bpm)) > 0.001)


def _changed(entry: Optional[dict], path: str, bpm: Optional[float] = None) -> bool:
    """Whether the complete audio payload or its tempo differs from the graph's."""
    if not entry or _retimed(entry, bpm):
        return True
    current = identity(entry, path)
    # Missing/legacy identity is not evidence that the old measurements are safe.
    return current is None or entry.get("sig") != current


def _whole_mix(g: dict, path: str) -> bool:
    """A finished mix among the records, known by its length: played when asked
    for, and never a partner she could pick, so never measured."""
    return _seconds(g, path) > MAX_SET_RECORD_S


def _forget_record(g: dict, path: str) -> None:
    """Drop every measured edge and checked marker involving one changed file."""
    g.get("records", {}).pop(path, None)
    _forget_pairs(g, path)


def _forget_pairs(g: dict, path: str) -> None:
    g.get("edges", {}).pop(path, None)
    g.get("checked", {}).pop(path, None)
    for edges in g.get("edges", {}).values():
        edges.pop(path, None)
    for checked in g.get("checked", {}).values():
        if path in checked:
            checked.remove(path)


def needs_build(g: dict, crate: list) -> bool:
    """Whether measurements or their derived set paths need rebuilding.

    METHOD versions the audio evidence; SET_METHOD versions the ranking built
    from that evidence. A SET_METHOD change never invalidates measured pairs.
    `measuring` is a measurement that was stopped, or ran out of its time, with
    pairs left; `walking` a walk that was to follow and did not finish.
    """
    if (g.get("method", 2) < METHOD or g.get("sets_method", 1) < SET_METHOD or g.get("walking")
            or g.get("measuring")):
        return True
    # A removal is invisible to a scan of the remaining files. Rewalk if
    # it broke a saved path, even when every surviving file is unchanged.
    live = {r.path: r.bpm for r in crate if r.bpm}
    if any(p not in live for st in g.get("sets", []) for p in st):
        return True
    recs = g.get("records", {})
    return any(_changed(recs.get(p), p, bpm) for p, bpm in live.items() if os.path.exists(p))


def candidates(live: dict, only: Optional[Iterable] = None) -> dict:
    """{path: its CANDIDATES likeliest partners, best first}: records it can be
    stretched to, by what a step costs in a set (`flow_cost`: tempo and key, as
    key sync would play it), its kind of music, and the smaller stretch. A kind
    it is never mixed into comes last. `only`: for these records alone."""
    from utils.audio import library
    paths = [p for p in live if live[p].bpm]
    if not paths:
        return {}
    bpm = np.array([float(live[p].bpm) for p in paths])
    camelot = [library._camelot(live[p].key) for p in paths]
    number = np.array([c[0] if c else 0 for c in camelot])
    minor = np.array([bool(c and c[1] == "A") for c in camelot])
    kinds, families = [library.kinds(live[p]) for p in paths], [family(live[p]) for p in paths]
    kind_of, family_no = {k: i for i, k in enumerate(dict.fromkeys(kinds))}, {f: i for i, f in enumerate(dict.fromkeys(families))}
    kind, fam = np.array([kind_of[k] for k in kinds]), np.array([family_no[f] for f in families])
    # One record of each kind stands for the rest of it.
    one = {k: live[p] for k, p in zip(kinds, paths)}
    apart = np.array([[library.clash(one[a], one[b]) for b in kind_of] for a in kind_of], dtype=bool)
    related = np.array([[bool(a & b) for b in kind_of] for a in kind_of], dtype=bool)

    def fits(shift, i):
        around = (number[i] - ((number - 1 + 7 * shift) % 12 + 1)) % 12
        around = np.minimum(around, 12 - around)
        return np.where(minor == minor[i], around <= 1, around == 0)

    wanted = set(paths if only is None else only)
    out = {}
    for i, path in enumerate(paths):
        if path not in wanted:
            continue
        ratios = np.stack([bpm[i] / bpm, 2 * bpm[i] / bpm, 0.5 * bpm[i] / bpm])
        gap = np.abs(ratios - 1.0).min(axis=0)
        able = np.flatnonzero((gap <= library.BPM_TOLERANCE) & (np.arange(len(paths)) != i))
        key = np.where(fits(0, i), 0.0, np.where(fits(1, i) | fits(-1, i), KEY_SHIFTED, KEY_CLASH))
        key = np.where((number > 0) & (number[i] > 0), key, KEY_UNKNOWN)
        style = np.where(fam == fam[i], 0.0, np.where(related[kind[i]][kind], 0.5, 1.0) * STYLE_WEIGHT)
        cost = (key + style + TEMPO_PER_PCT * np.maximum(0.0, gap - TEMPO_FREE) * 100.0
                + np.where(np.abs(ratios[0] - 1.0) > 0.33, FLIP_COST, 0.0) + 10.0 * apart[kind[i]][kind] + gap)
        out[path] = [paths[j] for j in able[np.argsort(cost[able], kind="stable")][:CANDIDATES]]
    return out


def pending(g: dict, crate: list) -> dict:
    """What a build would measure: records new or changed, and pairs not yet checked."""
    live = {r.path: r for r in crate if r.bpm}
    changed = {p for p in live if os.path.exists(p) and _changed(g["records"].get(p), p, live[p].bpm)}
    stale = g.get("method", 2) < METHOD
    pairs = 0
    for a, likely in candidates({p: r for p, r in live.items() if not _whole_mix(g, p)}).items():
        done = set() if a in changed or stale else set(g["checked"].get(a, []))
        done -= changed
        pairs += sum(1 for b in likely if b not in done)
    return {"records": len(changed), "pairs": pairs}


_W_LIVE: dict = {}
_W_IDENTITIES: dict[str, str] = {}
_W_SIDES: dict = {}


def _side(path: str) -> Optional[_Side]:
    """A worker's analysis for this exact audio payload, read once."""
    identity = _W_IDENTITIES.get(path)
    if not identity:
        return None
    key = (path, identity)
    if key not in _W_SIDES:
        try:
            side: Optional[_Side] = _Side(_W_LIVE[path])
            from utils.audio import library
            if library.audio_signature(path, refresh=True) != identity:
                side = None
            _W_SIDES[key] = side
        except Exception as e:
            log_debug(f"[sets] {path} not readable: {e}")
            _W_SIDES[key] = None
        if len(_W_SIDES) > 2000:
            _W_SIDES.pop(next(iter(_W_SIDES)))
    side = _W_SIDES[key]
    return side if side is not None and side.ok else None


def _unread(path: str) -> bool:
    """Whether `_side` failed to read this record, rather than found nothing in it to mix by."""
    return _W_SIDES.get((path, _W_IDENTITIES.get(path))) is None


def _worker_init() -> None:
    """A measuring worker dies with the process that started it."""
    from utils.audio import mixcheck
    mixcheck.MEM_RECORDS = 400              # neighbouring rows share most of their partners
    import ctypes
    import signal
    # A forked worker keeps its parent's Python handlers; one that only sets a
    # flag would swallow both pool.terminate() and the die-with-parent signal.
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)    # PR_SET_PDEATHSIG
    except Exception:
        pass


#: Called before each piece of a build: the tool waits here while a set plays
#: (`voice_busy.hold_for_music`). A worker is forked with it.
before_piece: Callable[[], None] = lambda: None


def _measure_row(row: tuple) -> tuple:
    """(a, {b: edge}, [every b judged]) for one outgoing record. A pair with a
    record that could not be read is not judged: the next build tries it again."""
    a_path, cands = row
    a = _side(a_path)
    edges: dict = {}
    if a is None:
        return a_path, edges, [] if _unread(a_path) else list(cands)
    judged = []
    for b_path in cands:
        before_piece()
        b = _side(b_path)
        edge = measure(a, b) if b is not None else None
        if edge:
            edges[b_path] = edge
        if b is not None or not _unread(b_path):
            judged.append(b_path)
    return a_path, edges, judged


def build(crate: list, budget_s: Optional[float] = None,
          progress: Optional[Callable[[str], None]] = None, jobs: int = 1) -> Optional[dict]:
    """Measure every unmeasured pair worth playing in `crate` (`candidates`),
    extending the saved graph; drop records no longer in it. Resumable: saved as it goes.
    None if another build is running."""
    from utils.audio import library
    lock = _take_lock()
    if lock is None:
        return None
    _building.set()
    try:
        started = time.time()
        with _lock:
            g = load()
        live = {r.path: r for r in crate if r.bpm}
        if g.get("method", 2) < METHOD:
            g["checked"], g["edges"], g["method"] = {}, {}, METHOD
        for gone in [p for p in g["records"] if p not in live]:
            g["records"].pop(gone, None)
            g["edges"].pop(gone, None)
            g["checked"].pop(gone, None)
            for e in g["edges"].values():
                e.pop(gone, None)
            for c in g["checked"].values():
                if gone in c:
                    c.remove(gone)
        retimed = []
        for p in live:
            try:
                m = os.path.getmtime(p)
            except OSError:
                _forget_record(g, p)
                continue
            entry = g["records"].get(p)
            stat = _stat(p)                 # before the file is read: one written to since is read again
            signature = identity(entry, p)
            if signature is None:
                _forget_record(g, p)
                continue
            if entry and entry.get("sig") == signature and not _retimed(entry, live[p].bpm):
                # A tag-only retag changes the stat, not the audio identity.
                entry["mtime"] = m
            else:
                if _retimed(entry, live[p].bpm):
                    retimed.append(p)
                _forget_record(g, p)
                g["records"][p] = {"mtime": m, "sig": signature}
            g["records"][p].update(stat=stat, bpm=live[p].bpm)
            if not g["records"][p].get("seconds"):
                from utils.audio import records as R
                g["records"][p]["seconds"] = R.probe_seconds(p)
            if "drive" not in g["records"][p]:
                from utils.audio import beatgrid
                g["records"][p]["drive"] = beatgrid.drive(p, live[p].bpm, g["records"][p].get("seconds"))
        for p in [p for p in live if _whole_mix(g, p)]:
            _forget_pairs(g, p)
        if retimed:
            from utils.audio import set_script
            blends = set_script.forget(retimed)
            log_info(f"[sets] {len(retimed)} records have another tempo now: their pairs and {blends} planned blends "
                     "are made again")
        valid = {p for p in live if g["records"].get(p, {}).get("sig") and not _whole_mix(g, p)}
        rows = []
        for a_path, likely in candidates({p: r for p, r in live.items() if p in valid}).items():
            checked = set(g["checked"].get(a_path, []))
            cands = [b for b in likely if b not in checked]
            if cands:
                rows.append((a_path, cands))
        # Neighbours in kind, tempo and key share their partners: read once, used again.
        rows.sort(key=lambda row: (family(live[row[0]]), round((live[row[0]].bpm or 0) / 4), live[row[0]].key or ""))
        measured = locked = 0
        # In the file from the first save on: whatever stops this, the next look at the library goes on from there.
        resumed = g.pop("measuring", False)
        if rows:
            g["measuring"] = True
        if rows or retimed or resumed:
            g["walking"] = True
        jobs = max(1, min(jobs, len(rows)))
        global _W_LIVE, _W_IDENTITIES
        _W_LIVE = live
        _W_IDENTITIES = {p: g["records"][p]["sig"] for p in valid}
        if jobs > 1:
            import multiprocessing
            pool = multiprocessing.get_context("fork").Pool(jobs, initializer=_worker_init)
            results = pool.imap_unordered(_measure_row, rows)
        else:
            pool, results = None, map(_measure_row, rows)
        saved = time.time()
        try:
            for n, (a_path, edges, done) in enumerate(results, 1):
                g["edges"].setdefault(a_path, {}).update(edges)
                if not g["edges"][a_path]:
                    g["edges"].pop(a_path)
                g["checked"][a_path] = sorted(set(g["checked"].get(a_path, [])) | set(done))
                measured += len(done)
                locked += len(edges)
                if time.time() - saved > SAVE_EVERY_S or n == len(rows):
                    with _lock:
                        save(g)
                    saved = time.time()
                if progress:
                    progress(f"[{n}/{len(rows)}] {live[a_path].name}: {len(edges)} of {len(done)} lock")
                if budget_s and time.time() - started > budget_s and n < len(rows):
                    break
            else:
                g.pop("measuring", None)
        except BaseException:               # stopped: what was measured since the last save is kept
            with _lock:
                save(g)
            raise
        finally:
            if pool is not None:
                pool.terminate()
        profiles = build_profiles(live, g)
        # The sets there are play on as they are: the walk that follows
        # (`set_script.walk_sets`) makes the new ones, and changes them once.
        if not g.get("sets"):
            g["sets"] = make_sets(g, live, profiles=profiles)
        g["built"] = time.time()
        with _lock:
            save(g)
        n_edges = sum(len(e) for e in g["edges"].values())
        log_info(f"[sets] measured {measured} pairs ({locked} lock); {n_edges} locking transitions in the "
                 f"library, {len(g['sets'])} sets")
        return g
    finally:
        _building.clear()
        lock.close()


def family(rec) -> str:
    """The family of music a record is in, by its genre. A remix's genre names
    its song's music, and the remix is somebody's record of that song: it is in
    the family its title's brackets name ("Afro House Edit"), else, made from
    a song outside club music and rap, in none ("Electronic"), not its song's."""
    from utils.audio import library
    found = library.kinds(rec)
    if found == {"rock"}:
        return ROCK
    g = (getattr(rec, "genre", "") or "").lower()
    if library.remade(rec):
        named = " ".join(re.findall(r"[\(\[]([^\)\]]*)[\)\]]", (getattr(rec, "title", "") or "").lower()))
        for name, words in FAMILIES:
            if any(re.search(rf"\b{re.escape(w)}\b", named) for w in words):
                return name
        if not found <= {"dance", "rap", "phonk"}:
            return "Electronic"
    for name, words in FAMILIES:
        if any(w in g for w in words):
            return name
    return "Electronic"



def style_step(start, candidate) -> int:
    """How far a record is from the kind of music a set began with: 0 in its
    family, 1 another family of the same kind (house and techno are both dance),
    2 a kind that is only allowed. Read from the set's first record: read from
    the last, a set walked from Mobb Deep to Metallica by way of Katy Perry."""
    from utils.audio import library
    if family(candidate) == family(start):
        return 0
    return 1 if library.kinds(candidate) & library.kinds(start) else 2


def build_profiles(live: dict, graph: Optional[dict] = None) -> dict:
    """Build/read phrase profiles off the voice callback for set planning.

    songmap owns cache identity and background-only analysis. Missing or failed
    profiles are omitted; the musical policy treats them as neutral evidence.
    """
    from utils.audio import songmap
    if graph is not None:
        endpoints = set(graph.get("edges", {}))
        for destinations in graph.get("edges", {}).values():
            endpoints.update(destinations)
        live = {path: record for path, record in live.items() if path in endpoints}
    profiles = {}
    for path, record in live.items():
        if not os.path.isfile(path):
            continue
        try:
            profile = songmap.phrase_profile(path, record.bpm)
        except Exception as exc:
            log_debug(f"[sets] no musical profile for {path}: {exc}")
            continue
        if profile is not None:
            profiles[path] = profile
    return profiles


def _seconds(g: dict, path: str) -> float:
    return float((g.get("records", {}).get(path) or {}).get("seconds") or 0.0)


def drive_jump(g: dict, a: str, b: str) -> float:
    """How far the drive changes from record `a` to `b`; 0 where either's drive
    is not measured."""
    records = g.get("records", {})
    da, db = ((records.get(p) or {}).get("drive") for p in (a, b))
    if da is None or db is None:
        return 0.0
    return abs(float(da) - float(db))


def drive_cost(g: dict, a: str, b: str) -> float:
    """What the change of drive from record `a` to `b` costs a step; nothing
    where either's drive is not measured."""
    return round(DRIVE_PER * max(0.0, drive_jump(g, a, b) - DRIVE_FREE), 3)


def ensure_drive(g: dict, live: dict) -> int:
    """Measure the drive of each record in `g` that has none yet (background
    planning only: `beatgrid.drive` decodes 100 s a record). Returns how many
    were measured."""
    from utils.audio import beatgrid
    n = 0
    for p, rec in live.items():
        entry = g.get("records", {}).get(p)
        if entry is None or "drive" in entry:
            continue
        entry["drive"] = beatgrid.drive(p, rec.bpm, entry.get("seconds"))
        n += 1
    return n


def played_seconds(g: dict, path: list, live: dict, *, scripts: Optional[dict] = None,
                   mix_beats: int = 64, key_sync: bool = True) -> float:
    """About how long a set plays: every record's length, less what each
    transition overlaps or skips (the blend, an earlier mix-out, a later cue)."""
    total = sum(_seconds(g, p) for p in path)
    if scripts:
        from utils.audio import set_script
        shifts = set_script.semitone_chain(path, live, key_sync=key_sync)
    for i, (a, b) in enumerate(zip(path, path[1:])):
        if scripts:
            plan = set_script.stored_for(scripts, g, a, b, mix_beats, shifts[i:i + 2])
            if plan and plan.get("method") == set_script.METHOD:
                # The incoming starts at its cue when the outgoing reaches
                # start. Count the overlap once. Tempo glide is approximate.
                total -= _seconds(g, a) - plan["start"] + plan["offset"]
                continue
        e = g.get("edges", {}).get(a, {}).get(b, {})
        beat = 60.0 / (live[a].bpm or 120.0)
        total -= (e.get("beats", 64) + 32 * e.get("back", 0) + 4 * (e.get("cue") or 0)) * beat
    return total


#: How long a measured pair can blend, as points added to the key and genre
#: rank (lower is better): 0 for 64 beats or more, 1 for 32, 3 for 16. A 16-beat
#: blend is ~7.5 s at 128 bpm — highs, bass swap and outgoing all inside two
#: bars, a swap rather than a blend. About a third of locking pairs lock only
#: there, and without this most 16-beat blends were pairs that also lock longer.
#: Added to the key rank rather than ranked ahead of it: ahead, the hour sets lost
#: key-compatible steps (88% to 72%); added, they keep most (81%) and 16-beat
#: steps fall from a third to almost none.
def blend_rank(edge: Optional[dict]) -> int:
    beats = (edge or {}).get("beats", 0)
    return 0 if beats >= 64 else 1 if beats >= 32 else 3


def flow_cost(current, shift: int, candidate, edge: Optional[dict], key_sync: bool = True) -> tuple[float, int]:
    """(cost, the incoming's key shift) of playing `candidate` after `current`
    heard `shift` semitones from its own key: key, tempo and blend length, as
    the mixer will play them (key sync, the stretch, the measured blend)."""
    from utils.audio import library
    heard = library.shift_key(current.key, shift)
    moved = library.key_sync(heard, candidate.key) if key_sync else 0
    step = library.key_step(heard, library.shift_key(candidate.key, moved))
    if not (library._camelot(heard) and library._camelot(candidate.key)):
        cost = KEY_UNKNOWN
    elif step in (0, 1):
        cost = KEY_SHIFTED if moved else 0.0
    else:
        cost = KEY_CLASH
    measured = (edge or {}).get("ratio")
    ratio: Optional[float]
    try:
        ratio = float(measured) if measured is not None else None
    except (TypeError, ValueError):
        ratio = None
    if ratio is None:
        ratio = library.tempo_ratio(current.bpm, candidate.bpm)
    if ratio and ratio > 0:
        cost += TEMPO_PER_PCT * max(0.0, abs(math.log(ratio)) - TEMPO_FREE) * 100.0
    raw = (candidate.bpm or 0) / (current.bpm or 1)
    if raw > 1.5 or (0 < raw < 0.67):
        cost += FLIP_COST
    cost += BLEND_WEIGHT * blend_rank(edge)
    return round(cost, 3), moved


def transition_rank(current, candidate, edge: Optional[dict], *, history=(),
                     start_family: Optional[str] = None, onward: int = 0,
                     rng: Optional[random.Random] = None) -> tuple:
    """Shared taste rank for set construction, live partners and alternatives.

    Rhythm remains the gate. Blend duration is balanced with harmonic fit;
    ties prefer exact style, measured agreement confidence, artist variety,
    gentle tempo correction and useful onward partners.
    """
    from utils.audio import library

    edge = edge or {}
    bars = float(edge.get("bars") or 0.0)
    agree = float(edge.get("agree") or 0.0)
    confidence = max(0.0, min(1.0, agree / bars)) if bars > 0 else 0.0

    step = library.key_step(current.key, candidate.key)
    key_penalty = {0: 0, 1: 0, 2: 1}.get(step, 2)

    current_genre = " ".join(str(getattr(current, "genre", "") or "").casefold().split())
    next_genre = " ".join(str(getattr(candidate, "genre", "") or "").casefold().split())
    if current_genre and current_genre == next_genre:
        style_penalty = 0
    elif family(current) == family(candidate):
        style_penalty = 1
    else:
        style_penalty = 0

    target_family = start_family or family(current)
    family_penalty = 0 if family(candidate) == target_family else 2
    artist_repeats = sum(1 for old in history if library.shares_artist(candidate, old))

    measured = edge.get("ratio")
    ratio = float(measured) if measured is not None else library.tempo_ratio(current.bpm, candidate.bpm)
    stretch_penalty = round(abs(math.log(ratio)), 4) if ratio and ratio > 0 else 1.0

    return (
        blend_rank(edge) + key_penalty + style_penalty + family_penalty,
        key_penalty,
        style_penalty,
        family_penalty,
        -round(confidence, 4),
        artist_repeats,
        stretch_penalty,
        -min(max(0, int(onward)), 6),
        rng.random() if rng is not None else 0.0,
    )


def max_sets(live) -> int:
    """How many sets a library of this many records is walked into."""
    return max(MIN_SETS, min(MAX_SETS, len(live) // RECORDS_PER_SET))


def make_sets(g: dict, live: dict, rng: Optional[random.Random] = None,
              *, profiles: Optional[dict] = None, key_sync: bool = True,
              step_ok: Optional[Callable[[str, str, int, int], bool]] = None,
              keep: Optional[list] = None) -> list:
    """Build measured-lock sets, with profile preference and set-arc context.

    Technical feasibility remains the measured graph's hard boundary.
    Phrase evidence only reorders those edges: a cluttered moment is deferred
    when another measured option exists, but never silently deleted. Missing
    profiles fall back to the prior transition ranking.

    `step_ok(a, b, a's key shift, b's key shift)`, where given, is asked before
    the walk takes a step (`set_script.step_judge`: is the blend it plans there
    a good one?); a step it refuses is not taken. A lock says only that two
    beats can ride together somewhere.

    `keep`, where given, are sets taken as they are (every record still live),
    ahead of any walk: a set already heard to be good is not walked again when
    another set is, so the walk changes only the sets it has to.
    """
    from utils.audio import library, musical_plan
    rng = rng or random.Random(1)
    profiles = profiles or {}
    secs_known = any(_seconds(g, p) for p in live)

    def eligible(p):
        if p not in live:
            return False
        sec = _seconds(g, p)
        return not secs_known or (sec >= 30.0 and sec <= MAX_SET_RECORD_S)
    # A lock says two beats agree, not that the records belong together: a pair
    # that clashes (`library.clash`), or whose drive changes past DRIVE_MAX, is
    # not a step in a set.
    edges = {a: {b: e for b, e in nb.items() if eligible(b) and not library.clash(live[a], live[b])
                 and not drive_jump(g, a, b) > DRIVE_MAX}
             for a, nb in g.get("edges", {}).items() if eligible(a)}
    fam = {p: family(live[p]) for p in live}
    most = max_sets(live)
    used: dict = {}
    sets: list = []
    assessment_cache = {}
    target = SET_TARGET_S if secs_known else float("inf")
    floor = SET_MIN_S if secs_known else 0.0

    def assessment(a: str, b: str):
        key = (a, b)
        if key not in assessment_cache:
            assessment_cache[key] = musical_plan.assess_transition(
                live[a], live[b], edges.get(a, {}).get(b),
                profiles.get(a), profiles.get(b),
            )
        return assessment_cache[key]

    def length(path):
        return played_seconds(g, path, live) if secs_known else float(len(path))

    def walk(start):
        best, best_len = [start], length([start])
        budget = [WALK_BUDGET]
        path = [start]
        shifts = [0]                     # each record's key as key sync will play it

        def options(cur):
            out = [b for b in edges.get(cur, {}) if used.get(b, 0) < MAX_USES
                   and not library.clash(live[start], live[b])
                   and not any(library.same_song(live[b], live[x]) for x in path)
                   and not any(library.shares_artist(live[b], live[x]) for x in path[max(0, len(path) - ARTIST_GAP):])
                   and sum(library.shares_artist(live[b], live[x]) for x in path) < ARTIST_MAX]

            def score(b):
                ahead = sum(1 for x in edges.get(b, {}) if x not in path)
                rank = transition_rank(
                    live[cur], live[b], edges[cur][b],
                    history=[live[p] for p in path], start_family=fam[start],
                    onward=ahead,
                )
                recent_roles = [
                    assessment(a, nxt).incoming_role
                    for a, nxt in zip(path, path[1:])
                    if assessment(a, nxt).available
                ]
                candidate_assessment = assessment(cur, b)
                preference, _ = musical_plan.contextual_score(candidate_assessment, recent_roles)
                # The kind of music, the phrases, the keys and the tempo decide
                # together; the rank is the tie-breaker. All options here are
                # still measured locks.
                style = style_step(live[start], live[b])
                flow, _ = flow_cost(live[cur], shifts[-1], live[b], edges[cur][b], key_sync)
                flow += drive_cost(g, cur, b)
                return (round(STYLE_WEIGHT * style - preference + flow, 3), rank[:-1], used.get(b, 0), rng.random())
            # Keep the whole ranked frontier. The bounded DFS below widens
            # from the best five to further candidates when preferred paths
            # dead-end; truncating here made backtracking unable to see them.
            return sorted(out, key=score)

        def dfs():
            nonlocal best, best_len
            n = length(path)
            if n > best_len:
                best, best_len = list(path), n
            if n >= target or budget[0] <= 0:
                return n >= target
            ranked = options(path[-1])
            # Progressive widening: exhaust the best five first, then admit
            # the next ten, then twenty, etc. WALK_BUDGET remains the hard
            # per-start limit, so a large graph cannot cause unbounded DFS.
            width = min(5, len(ranked))
            offset = 0
            while offset < len(ranked) and budget[0] > 0:
                end = min(len(ranked), width)
                for b in ranked[offset:end]:
                    if budget[0] <= 0:
                        return False
                    budget[0] -= 1
                    shift = flow_cost(live[path[-1]], shifts[-1], live[b], edges[path[-1]][b], key_sync)[1]
                    if step_ok is not None and not step_ok(path[-1], b, shifts[-1], shift):
                        continue
                    path.append(b)
                    shifts.append(shift)
                    if dfs():
                        return True
                    path.pop()
                    shifts.pop()
                offset = end
                width = min(len(ranked), max(width + 1, width * 2))
            return False
        dfs()
        return best, best_len

    # Starts spread over the families and tempo bands, the best-connected first.
    groups: dict = {}
    for a in sorted(edges, key=lambda a: -len(edges[a])):
        if len(edges[a]) >= 2:
            groups.setdefault((fam[a], int((live[a].bpm or 0) // 8)), []).append(a)
    order = sorted(groups.values(), key=len, reverse=True)
    starts = []
    while any(order):
        for grp in order:
            if grp:
                starts.append(grp.pop(0))
    for path in keep or []:
        if len(sets) < most and len(path) >= 2 and all(p in live for p in path):
            sets.append(list(path))
            for p in path:
                used[p] = used.get(p, 0) + 1
    for start in starts:
        if len(sets) >= most:
            break
        if used.get(start, 0) >= 1:
            continue
        path, n = walk(start)
        if n < floor or len(path) < 4:
            continue
        sets.append(path)
        for p in path:
            used[p] = used.get(p, 0) + 1
    sets.sort(key=lambda st: (family_of(st, live), min(live[p].bpm or 0 for p in st)))

    # Persist only selected-decision explanations, not the potentially large
    # profile arrays. Technical facts and musical observations stay separate.
    plans = []
    for index, path in enumerate(sets):
        transitions = []
        recent_roles: list[str] = []
        for a, b in zip(path, path[1:]):
            edge = edges.get(a, {}).get(b, {})
            judged = assessment(a, b)
            contextual, arc_reasons = musical_plan.contextual_score(judged, recent_roles)
            technical = {
                "measured_lock": bool(edge),
                "beats": edge.get("beats"),
                "back": edge.get("back"),
                "cue": edge.get("cue"),
                "ratio": edge.get("ratio"),
                "agreement": edge.get("agree"),
                "bars": edge.get("bars"),
                "shift_ms": edge.get("ms"),
            }
            transitions.append({
                "from": a,
                "to": b,
                "technical": technical,
                "musical": judged.trace(),
                "arc": {
                    "recent_roles": list(recent_roles),
                    "contextual_preference": contextual,
                    "reasons": list(arc_reasons),
                },
            })
            if judged.available and judged.incoming_role != "unknown":
                recent_roles.append(judged.incoming_role)
        plans.append({"set_index": index, "transitions": transitions})
    g["set_plans"] = plans
    g["sets_method"] = SET_METHOD
    return sets

def family_of(st: list, live: dict) -> str:
    """A set's genre family: the one most of its records are in."""
    from collections import Counter
    c = Counter(family(live[p]) for p in st if p in live)
    return c.most_common(1)[0][0] if c else "Electronic"


def describe(g: dict, st: list, live: dict, *, scripts: Optional[dict] = None,
             mix_beats: int = 64, key_sync: bool = True) -> dict:
    """What the booth and the set listing say about a set."""
    bpms = [live[p].bpm for p in st if p in live and live[p].bpm]
    seconds = played_seconds(g, st, live, scripts=scripts, mix_beats=mix_beats, key_sync=key_sync)
    return {"family": family_of(st, live), "minutes": round(seconds / 60),
            "bpm": [min(bpms), max(bpms)] if bpms else None}


def partners(g: dict, path: str) -> dict:
    return g.get("edges", {}).get(path, {})


def live_sets(g: dict, crate: list) -> list:
    """The graph's sets, each cut short at the first record no longer in the
    crate. Keep a measured prefix only if it still meets the set minimum.
    Older graphs without durations retain the four-record fallback."""
    live = {r.path: r for r in crate}
    out = []
    for st in g.get("sets", []):
        run = []
        for p in st:
            if p not in live:
                break
            run.append(p)
        if len(run) < 4:
            continue
        if len(run) < len(st) and all(_seconds(g, p) > 0 for p in run) and played_seconds(g, run, live) < SET_MIN_S:
            continue
        out.append(run)
    return out


def _rotation_path() -> Path:
    from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
    return Path(telemetry_path("memory/records/set_rotation.json"))


@asynccontextmanager
async def rotation_transaction():
    """Hold the global set-selection/commit transaction across voice startup.

    The rotation file is shared by every guild (and may be shared by more
    than one bot process using the same telemetry directory). Atomic JSON
    replacement prevents partial files, but it does not serialize the
    read -> choose -> start -> advance sequence. A sidecar flock does.

    Lock acquisition and release run in worker threads so waiting for another
    guild/process never blocks Discord's event loop. If the caller is cancelled
    while acquisition is pending, wait for that acquisition to finish and
    release it before propagating cancellation.
    """
    path = _rotation_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    open_task = asyncio.create_task(asyncio.to_thread(
        lock_path.open, "a", encoding="utf-8"
    ))
    try:
        lock_file = await asyncio.shield(open_task)
    except asyncio.CancelledError:
        # Do not orphan a file descriptor if cancellation races the worker's
        # open() call.
        lock_file = await asyncio.shield(open_task)
        await asyncio.to_thread(lock_file.close)
        raise
    acquire_task = asyncio.create_task(asyncio.to_thread(
        fcntl.flock, lock_file.fileno(), fcntl.LOCK_EX
    ))
    try:
        await asyncio.shield(acquire_task)
    except asyncio.CancelledError:
        try:
            await asyncio.shield(acquire_task)
        finally:
            await asyncio.to_thread(
                fcntl.flock, lock_file.fileno(), fcntl.LOCK_UN
            )
            await asyncio.to_thread(lock_file.close)
        raise
    except BaseException:
        await asyncio.to_thread(lock_file.close)
        raise

    try:
        yield
    finally:
        await asyncio.to_thread(
            fcntl.flock, lock_file.fileno(), fcntl.LOCK_UN
        )
        await asyncio.to_thread(lock_file.close)


def peek_rotation(n_sets: int) -> Optional[int]:
    """The index the next `!music records` will start, without advancing it."""
    if not n_sets:
        return None
    try:
        return int(json.loads(_rotation_path().read_text(encoding="utf-8")).get("next", 0)) % n_sets
    except (OSError, ValueError):
        return 0


def peek_next_set(g: dict, crate: list) -> Optional[list]:
    """Return the next live set without consuming its rotation slot.

    The caller commits the rotation only after the corresponding records
    session has successfully started. A failed voice join must not skip a set.
    """
    sets = live_sets(g, crate)
    if not sets:
        return None
    k = peek_rotation(len(sets))
    return sets[k or 0]


def advance_rotation(g: dict, crate: list) -> bool:
    """Commit one rotation step after a records session successfully starts."""
    count = len(live_sets(g, crate))
    if not count:
        return False
    from utils.core.atomic_write import write_atomic
    path = _rotation_path()
    k = peek_rotation(count) or 0
    try:
        write_atomic(path, json.dumps({"next": (k + 1) % count}))
        return True
    except OSError as exc:
        log_warning(f"[sets] could not advance set rotation: {exc}")
        return False


def next_set(g: dict, crate: list) -> Optional[list]:
    """Compatibility helper: choose and immediately consume the next set."""
    chosen = peek_next_set(g, crate)
    if chosen is not None:
        advance_rotation(g, crate)
    return chosen


def build_in_background(crate: list, budget_s: Optional[float] = None,
                        on_done: Optional[Callable[[dict], None]] = None,
                        sets_only: bool = False, scripts_only: bool = False, under_music: bool = False) -> bool:
    """Rebuild graph measurements, or only derived set paths, in a niced process,
    then plan the sets' blends ahead of time (`set_script`).

    Full measurement is numpy-heavy and would hold the bot's GIL against the
    voice thread. `sets_only` is safe only when the audio graph is current and
    all compatible pairs have already been checked; `scripts_only` leaves the
    graph and sets as they are. `on_done` receives the graph. It holds while a
    set plays, unless `under_music`.
    """
    import subprocess
    import sys
    import tempfile
    from dataclasses import asdict
    from utils.infrastructure.monitoring.telemetry_paths import is_test_run
    with _launching:                     # asked twice at once, one of them starts it
        if building():
            return False
        _building.set()
    root = Path(__file__).resolve().parents[2]
    rows = ""
    options = []
    if scripts_only:
        options.append("--scripts-only")
    elif sets_only:
        options.append("--sets-only")
    if under_music:
        options.append("--under-music")
    if budget_s:
        options += ["--budget-min", f"{budget_s / 60:.2f}"]
    env = dict(os.environ)
    if is_test_run() and "KAIACORD_TELEMETRY_SUFFIX" not in env:
        env["KAIACORD_TELEMETRY_SUFFIX"] = ".test"

    def over():
        _building.clear()
        try:
            os.remove(rows)
        except OSError:
            pass

    def run():
        try:
            from utils.radio.kiwi import _die_with_parent
            cmd = [sys.executable, str(root / "tools" / "maintenance" / "records_graph.py"), "--apply", "--quiet",
                   "--jobs", "3", "--crate", rows, *options]
            # Stopped with the bot, it unwinds and what it has measured is saved.
            proc = subprocess.Popen(cmd, cwd=str(root), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, preexec_fn=_die_with_parent)
            out, _ = proc.communicate()
            if proc.returncode == 0:
                log_info(f"[sets] background build: {(out or '').strip().splitlines()[-1:] or ['done']}")
            elif proc.returncode == 3:
                log_info("[sets] another build of the sets is running; this one was not needed")
            else:
                log_warning(f"[sets] background build exited {proc.returncode}")
            if on_done:
                on_done(load())
        except Exception as e:
            log_warning(f"[sets] graph build failed: {e}")
        finally:
            over()

    # Until the thread runs, what it would clear up is cleared up here.
    try:
        fd, rows = tempfile.mkstemp(prefix="kaia-crate-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump([asdict(r) for r in crate], fh)
        threading.Thread(target=run, daemon=True, name="kaia-records-sets").start()
    except Exception as e:
        over()
        log_warning(f"[sets] the graph build could not be started: {type(e).__name__}: {e}")
        return False
    log_action("[sets] measuring which records lock with which (background process)")
    return True
