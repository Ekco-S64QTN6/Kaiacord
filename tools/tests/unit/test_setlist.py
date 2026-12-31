"""Sets prefer partners that blend long.

31% of locking pairs lock only for 16 beats (~7.5 s at 128 bpm), and nothing
preferred the long ones: on 31 Oct a third of the hour sets' transitions were
16-beat blends, which Ekco heard as "mixes into the next song super quick".
"""
import json
import random
from types import SimpleNamespace

import numpy as np
import pytest

from utils.audio import library, mixcheck, setlist
from utils.audio.library import Record

N = 14


def _graph(key_b="8A"):
    """Two chains, A and B. Each record blends 64 beats into the next of its
    own chain and 16 beats into the next of the other."""
    recs, edges = {}, {}
    for chain, key in (("A", "8A"), ("B", key_b)):
        for i in range(N):
            recs[f"/m/{chain}{i}.mp3"] = Record(f"/m/{chain}{i}.mp3", chain, f"{chain}{i}", 124.0, key, "house")
    for i in range(N - 1):
        for own, other in (("A", "B"), ("B", "A")):
            edges[f"/m/{own}{i}.mp3"] = {
                f"/m/{own}{i + 1}.mp3": {"beats": 64, "back": 0, "cue": 0, "agree": 16},
                f"/m/{other}{i + 1}.mp3": {"beats": 16, "back": 0, "cue": 0, "agree": 4},
            }
    g = {"records": {p: {"seconds": 420.0} for p in recs}, "edges": edges}
    return g, recs


def _transitions(g, sets):
    return [g["edges"][a][b]["beats"] for st in sets for a, b in zip(st, st[1:])]


def test_a_planned_cue_goes_first_only_where_the_search_would_try_it():
    assert setlist.cues_first(8) == (8, None, 0, 16, 32)
    assert setlist.cues_first(None) == setlist.CUES
    assert setlist.cues_first(8, asked=True) == (8, None, 0)
    # A record somebody asked for never comes in a minute into the song.
    assert setlist.cues_first(32, asked=True) == setlist.HAND_CUES


def test_sets_take_the_partner_that_blends_long():
    g, live = _graph()
    sets = setlist.make_sets(g, live, random.Random(1))
    assert sets
    assert 16 not in _transitions(g, sets)


def test_without_the_preference_short_blends_get_in(monkeypatch):
    """The test above would pass vacuously if the walk never met a 16-beat edge."""
    monkeypatch.setattr(setlist, "blend_rank", lambda edge: 0)
    g, live = _graph()
    assert 16 in _transitions(g, setlist.make_sets(g, live, random.Random(1)))


def test_a_step_the_judge_refuses_is_not_taken():
    """A lock says two beats can ride together somewhere, not that the blend
    planned there is a good one: the walk asks before it takes a step."""
    g, live = _graph()
    asked = []

    def step_ok(a, b, out_semis, in_semis):
        asked.append((a, b))
        return (a, b) != ("/m/A3.mp3", "/m/A4.mp3")
    sets = setlist.make_sets(g, live, random.Random(1), step_ok=step_ok)
    assert sets and ("/m/A3.mp3", "/m/A4.mp3") in asked
    assert not any((a, b) == ("/m/A3.mp3", "/m/A4.mp3") for st in sets for a, b in zip(st, st[1:]))


def test_a_set_kept_is_taken_as_it_is_and_its_records_are_spent():
    g, live = _graph()
    walked = setlist.make_sets(g, live, random.Random(1))
    assert walked
    kept = walked[0]
    again = setlist.make_sets(g, live, random.Random(1), keep=[kept])
    assert kept in again
    others = [st for st in again if st != kept]
    assert not any(p == kept[0] for st in others for p in st[:1])     # its start is not walked again
    gone = setlist.make_sets(g, {p: r for p, r in live.items() if p != kept[-1]}, random.Random(1), keep=[kept])
    assert kept not in gone                                           # a record gone: the set is walked anew


def _one_artist_graph():
    """Seven records by one band in the set's key, nine by others out of it:
    the walk's key costs would make it the band's album."""
    recs = {}
    for i in range(7):
        recs[f"/m/band{i}.mp3"] = Record(f"/m/band{i}.mp3", "Alpha Band", f"Band {i}", 124.0, "8A", "house")
    for i in range(9):
        recs[f"/m/solo{i}.mp3"] = Record(f"/m/solo{i}.mp3", f"Singer{i}", f"Solo {i}", 124.0, "3A", "house")
    edges = {a: {b: {"beats": 64, "back": 0, "cue": 0, "agree": 16, "bars": 16} for b in recs if b != a} for a in recs}
    return {"records": {p: {"seconds": 600.0} for p in recs}, "edges": edges}, recs


def _band_runs(sets, live):
    worst_gap, most = 99, 0
    for st in sets:
        at = [i for i, p in enumerate(st) if live[p].artist == "Alpha Band"]
        most = max(most, len(at))
        worst_gap = min([worst_gap] + [j - i for i, j in zip(at, at[1:])])
    return worst_gap, most


def test_an_artist_is_spaced_out_and_capped_in_a_set():
    g, live = _one_artist_graph()
    sets = setlist.make_sets(g, live, random.Random(1), key_sync=False)
    assert sets
    gap, most = _band_runs(sets, live)
    assert gap > setlist.ARTIST_GAP and most <= setlist.ARTIST_MAX


def test_without_the_artist_rule_one_band_takes_the_set(monkeypatch):
    monkeypatch.setattr(setlist, "ARTIST_GAP", 0)
    monkeypatch.setattr(setlist, "ARTIST_MAX", 99)
    g, live = _one_artist_graph()
    gap, most = _band_runs(setlist.make_sets(g, live, random.Random(1), key_sync=False), live)
    assert most > setlist.ARTIST_MAX or gap <= 4


def test_blend_length_does_not_outweigh_a_bad_key_by_itself():
    assert setlist.blend_rank({"beats": 64}) < setlist.blend_rank({"beats": 32}) < setlist.blend_rank({"beats": 16})
    # 32 beats in key (1 + 0) beats 64 beats two steps away (0 + 1)? No — equal
    # rank, so key compatibility is never sacrificed for a shorter difference.
    assert setlist.blend_rank({"beats": 32}) + 0 <= setlist.blend_rank({"beats": 64}) + 1
    assert setlist.blend_rank({}) == setlist.blend_rank({"beats": 16})


def test_set_builder_widens_beyond_five_dead_ends_to_find_a_full_set():
    """The sixth-ranked edge is the only route to a set above SET_MIN_S."""
    live = {}

    def add(name):
        path = f"/m/{name}.mp3"
        rec = Record(path, f"Artist {name}", name, 124.0, "8A", "house")
        live[path] = rec
        return rec

    start = add("Start")
    dead_ends = [add(f"Dead{i}") for i in range(5)]
    viable = [add(f"Viable{i}") for i in range(8)]

    long_edge = {"beats": 64, "back": 0, "cue": 0, "agree": 16}
    short_edge = {"beats": 16, "back": 0, "cue": 0, "agree": 4}
    edges = {start.path: {r.path: dict(long_edge) for r in dead_ends}}
    # This valid route ranks sixth because its first measured blend is shorter.
    edges[start.path][viable[0].path] = dict(short_edge)
    for a, b in zip(viable, viable[1:]):
        edges[a.path] = {b.path: dict(long_edge)}

    graph = {
        "records": {path: {"seconds": 500.0} for path in live},
        "edges": edges,
    }
    sets = setlist.make_sets(graph, live, random.Random(1))

    assert sets
    assert sets[0][0] == start.path
    assert viable[0].path in sets[0]
    assert len(sets[0]) >= 7


def test_selection_rank_prefers_exact_style_before_family_neighbours():
    current = Record("/m/current.mp3", "Alpha", "Current", 124.0, "8A", "House")
    exact = Record("/m/exact.mp3", "Beta", "Exact", 124.0, "8A", "House")
    disco = Record("/m/disco.mp3", "Gamma", "Disco", 124.0, "8A", "Disco")
    techno = Record("/m/techno.mp3", "Delta", "Techno", 124.0, "8A", "Techno")
    edge = {"beats": 64, "agree": 14, "bars": 16, "ratio": 1.0}

    exact_rank = setlist.transition_rank(current, exact, edge, history=[current])
    disco_rank = setlist.transition_rank(current, disco, edge, history=[current])
    techno_rank = setlist.transition_rank(current, techno, edge, history=[current])
    assert exact_rank < disco_rank < techno_rank


def test_selection_rank_softly_prefers_artist_variety():
    current = Record("/m/current.mp3", "Alpha", "Current", 124.0, "8A", "House")
    fresh = Record("/m/fresh.mp3", "Beta", "Fresh", 124.0, "8A", "House")
    repeat = Record("/m/repeat.mp3", "Alpha", "Repeat", 124.0, "8A", "House")
    edge = {"beats": 64, "agree": 14, "bars": 16, "ratio": 1.0}

    assert setlist.transition_rank(current, fresh, edge, history=[current]) < setlist.transition_rank(
        current, repeat, edge, history=[current]
    )
    # It remains a preference, not an exclusion from the graph.
    assert setlist.transition_rank(current, repeat, edge, history=[current])


def test_selection_rank_uses_agreement_fraction_not_raw_count():
    current = Record("/m/current.mp3", "Alpha", "Current", 124.0, "8A", "House")
    wide_low_confidence = {"beats": 128, "agree": 20, "bars": 32, "ratio": 1.0}
    shorter_high_confidence = {"beats": 64, "agree": 14, "bars": 16, "ratio": 1.0}
    candidate = Record("/m/candidate.mp3", "Beta", "Candidate", 124.0, "8A", "House")

    assert setlist.blend_rank(wide_low_confidence) == setlist.blend_rank(shorter_high_confidence)
    assert setlist.transition_rank(current, candidate, shorter_high_confidence) < setlist.transition_rank(
        current, candidate, wide_low_confidence
    )


def test_selection_rank_keeps_the_existing_key_and_blend_tradeoff():
    current = Record("/m/current.mp3", "Alpha", "Current", 124.0, "8A", "House")
    same_key = Record("/m/same-key.mp3", "Beta", "Same key", 124.0, "8A", "House")
    two_steps = Record("/m/two-steps.mp3", "Gamma", "Two steps", 124.0, "10A", "House")
    short = {"beats": 32, "agree": 8, "bars": 8, "ratio": 1.0}
    long = {"beats": 64, "agree": 14, "bars": 16, "ratio": 1.0}

    assert setlist.transition_rank(current, same_key, short) < setlist.transition_rank(current, two_steps, long)


def test_artist_matching_ignores_compilation_placeholders():
    from utils.audio import library
    various = Record("/m/various.mp3", "Various Artists", "Compilation", 124.0, "8A", "House")
    named = Record("/m/named.mp3", "Beta", "Named", 124.0, "8A", "House")
    assert not library.shares_artist(various, named)


def test_set_method_upgrade_rebuilds_sets_without_invalidating_audio_edges():
    graph = {
        "method": setlist.METHOD,
        "sets_method": setlist.SET_METHOD - 1,
        "records": {},
        "edges": {},
        "checked": {},
    }
    assert setlist.needs_build(graph, [])
    assert setlist.pending(graph, []) == {"records": 0, "pairs": 0}
    graph["sets_method"] = setlist.SET_METHOD
    assert not setlist.needs_build(graph, [])


def test_peeking_a_set_does_not_consume_rotation(tmp_path, monkeypatch):
    from utils.audio.library import Record

    path = tmp_path / "set_rotation.json"
    monkeypatch.setattr(setlist, "_rotation_path", lambda: path)
    crate = [
        Record(f"/m/{i}.mp3", "Artist", f"Track {i}", 124.0, "8A", "House")
        for i in range(8)
    ]
    graph = {"sets": [
        [r.path for r in crate[:4]],
        [r.path for r in crate[4:]],
    ]}

    first = setlist.peek_next_set(graph, crate)
    assert first == [r.path for r in crate[:4]]
    assert setlist.peek_next_set(graph, crate) == first
    assert not path.exists(), "peeking must not write/advance rotation"

    assert setlist.advance_rotation(graph, crate) is True
    assert setlist.peek_next_set(graph, crate) == [r.path for r in crate[4:]]
    assert setlist.advance_rotation(graph, crate) is True
    assert setlist.peek_next_set(graph, crate) == first


def test_legacy_next_set_still_selects_and_advances(tmp_path, monkeypatch):
    from utils.audio.library import Record

    path = tmp_path / "set_rotation.json"
    monkeypatch.setattr(setlist, "_rotation_path", lambda: path)
    crate = [
        Record(f"/m/{i}.mp3", "Artist", f"Track {i}", 124.0, "8A", "House")
        for i in range(8)
    ]
    graph = {"sets": [
        [r.path for r in crate[:4]],
        [r.path for r in crate[4:]],
    ]}
    assert setlist.next_set(graph, crate) == [r.path for r in crate[:4]]
    assert setlist.peek_next_set(graph, crate) == [r.path for r in crate[4:]]


def test_set_builder_prefers_a_coherent_handoff_over_a_cluttered_measured_pair():
    from utils.audio.songmap import PhraseProfile, PhraseState

    def rec(name, genre="House"):
        return Record(f"/m/{name}.mp3", f"Artist {name}", name, 120.0, "8A", genre)

    def profile(section, *, level=-12.0):
        state = PhraseState(
            start=0.0, end=64.0, aligned=True, bars=4,
            full_db=level, bass_db=level, lead_db=level,
            upper_db=level, transient_db=level, energy_change_db=0.0,
            section=section, section_strength=0.8,
        )
        return PhraseProfile(64.0, 4, 120.0, 8.0, True, (state,))

    start, crowded, coherent = rec("Start"), rec("Crowded"), rec("Surprise", "Techno")
    c1, c2, s1, s2 = rec("C1"), rec("C2"), rec("S1"), rec("S2")
    live = {r.path: r for r in (start, crowded, coherent, c1, c2, s1, s2)}
    edge = {"beats": 64, "back": 0, "cue": 0, "agree": 16, "bars": 16, "ratio": 1.0}
    graph = {
        "records": {},
        "edges": {
            start.path: {crowded.path: dict(edge), coherent.path: dict(edge)},
            crowded.path: {c1.path: dict(edge)},
            c1.path: {c2.path: dict(edge)},
            coherent.path: {s1.path: dict(edge)},
            s1.path: {s2.path: dict(edge)},
        },
    }
    profiles = {
        start.path: profile("build_candidate", level=-2.0),
        crowded.path: profile("drop_candidate", level=-2.0),
        coherent.path: profile("drop_candidate", level=-18.0),
    }

    sets = setlist.make_sets(graph, live, random.Random(7), profiles=profiles)

    assert sets and sets[0][0] == start.path
    assert sets[0][1] == coherent.path
    chosen = graph["set_plans"][0]["transitions"][0]
    assert chosen["technical"]["measured_lock"] is True
    assert chosen["technical"]["beats"] == 64
    assert chosen["musical"]["preference"] == "prefer"
    assert chosen["musical"]["incoming_section"] == "drop_candidate"
    assert chosen["arc"]["contextual_preference"] > 0


def test_set_builder_keeps_technical_lock_and_musical_score_separate_without_profiles():
    records = [Record(f"/m/{i}.mp3", "Artist", f"Track {i}", 120.0, "8A", "House") for i in range(4)]
    edge = {"beats": 64, "agree": 16, "bars": 16, "ratio": 1.0}
    graph = {
        "records": {},
        "edges": {
            records[0].path: {records[1].path: dict(edge), records[2].path: dict(edge)},
            records[1].path: {records[2].path: dict(edge)},
            records[2].path: {records[3].path: dict(edge)},
        },
    }
    live = {r.path: r for r in records}
    sets = setlist.make_sets(graph, live, random.Random(2))

    assert sets
    first = graph["set_plans"][0]["transitions"][0]
    assert first["technical"]["measured_lock"] is True
    assert first["musical"]["available"] is False
    assert first["musical"]["score"] == 0.0



def test_verify_converts_pitch_rated_source_clock_plan_to_wall_time(monkeypatch):
    plan = SimpleNamespace(
        playback_rate=1.06,
        start=10.6,
        drop=18.02,
        length=8.48,
        offset=0.25,
        ratio=1.04,
        beat=0.53,
        done=26.5,
    )
    observed = {}

    def check(out_path, out_ratio, in_path, in_ratio, start, offset, drop, heard, beat):
        observed.update(
            out_path=out_path,
            out_ratio=out_ratio,
            in_path=in_path,
            in_ratio=in_ratio,
            start=start,
            offset=offset,
            drop=drop,
            heard=heard,
            beat=beat,
        )
        return SimpleNamespace(locked=True, correction_ms=None, raw=[])

    monkeypatch.setattr(mixcheck, "check", check)
    verdict, shift = setlist.verify("out.wav", 1.06, "in.wav", plan)

    assert verdict.locked
    assert shift == 0.0
    assert observed["out_path"] == "out.wav"
    assert observed["out_ratio"] == pytest.approx(1.06)
    assert observed["in_path"] == "in.wav"
    assert observed["in_ratio"] == pytest.approx(1.04)
    assert observed["start"] == pytest.approx(10.0)
    assert observed["offset"] == 0.25
    assert observed["drop"] == pytest.approx(17.0)
    assert observed["heard"] == pytest.approx(8.0)
    assert observed["beat"] == pytest.approx(0.5)


def _kind(genre, title="Song", artist="Someone"):
    return Record(f"/m/{artist}-{title}-{genre}.mp3", artist, title, 128.0, "8A", genre)


@pytest.mark.parametrize("a, b, clashes", [
    (_kind("Indie Rock", "Dashboard", "Modest Mouse"), _kind("House"), True),
    (_kind("Alternative Rock"), _kind("Electronic"), True),
    (_kind("Metal"), _kind("Drum & Bass"), True),
    (_kind("Progressive Metal"), _kind("Techno"), True),
    (_kind("Industrial Rock"), _kind("EBM / Industrial"), True),
    (_kind("Hip-Hop"), _kind("Trance"), True),
    (_kind("Hip-Hop"), _kind("Metal"), True),
    (_kind("Indie Rock", "Wolf (Boy Harsher Remix)"), _kind("Techno"), False),
    (_kind("Indie Rock", "Wolf (Boy Harsher Remix)"), _kind("Alternative Rock"), False),
    (_kind("Classic Rock", "Out Of Touch (dj moy remix)"), _kind("House"), False),
    (_kind("Classic Rock", "Running Up That Hill (Paul Kold Edit)"), _kind("House"), False),
    (_kind("Indie Rock", "Dashboard (Radio Edit)"), _kind("House"), True),
    (_kind("Indie Rock", "Dashboard (Official Music Video)"), _kind("House"), True),
    (_kind("Indie Rock", "Style (Taylor's Version)"), _kind("House"), True),
    (_kind("Indie Rock"), _kind("New Wave"), False),
    (_kind("New Wave"), _kind("House"), False),
    (_kind("Indie Rock"), _kind("Alternative Rock"), False),
    (_kind("Electro Hip-Hop"), _kind("House"), False),
    (_kind("Drum & Bass / Trip-Hop"), _kind("Hip-Hop"), False),
    (_kind("Pop"), _kind("House"), False),
    (_kind("Post-Punk / New Wave"), _kind("Synthwave"), False),
    (_kind(""), _kind("House"), False),
    (_kind("Music"), _kind("Indie Rock"), False),
])
def test_a_band_and_a_club_record_clash_unless_one_is_a_remix(a, b, clashes):
    from utils.audio import library
    assert library.clash(a, b) is clashes and library.clash(b, a) is clashes


def test_a_set_never_steps_from_a_band_to_a_club_record():
    """Modest Mouse into Junkie XL: a pair that locks, and does not belong together."""
    names = [f"r{i}" for i in range(12)]
    live = {f"/m/{n}.mp3": Record(f"/m/{n}.mp3", f"Artist {n}", n, 128.0, "8A", "House") for n in names}
    rock = Record("/m/rock.mp3", "Modest Mouse", "Dashboard", 128.0, "8A", "Indie Rock")
    live[rock.path] = rock
    edge = {"beats": 64, "agree": 14, "bars": 16, "ratio": 1.0}
    graph = {"records": {p: {"seconds": 400.0} for p in live},
             "edges": {a: {b: dict(edge) for b in live if b != a} for a in live}}
    sets = setlist.make_sets(graph, live, random.Random(1))
    assert sets and all(rock.path not in s for s in sets)


@pytest.mark.parametrize("artist, title, remade", [
    ("Lil Flip", "I Can Do Dat", False),
    ("lil flip", "Lil Flip - (Freestyle) I Got 5 On It", False),
    ("Someone", "Song (Somebody Flip)", True),
    ("Pegboard Nerds", "Emoji VIP", True),
    ("A vs B", "Song", True),
    ("Someone", "Song (Robert Norton Remix)", True),
    ("Someone", "Song (Explicit Album Version)", False),
])
def test_a_remix_is_read_from_the_title_not_the_artists_name(artist, title, remade):
    from utils.audio import library
    assert library.remade(_kind("Hip-Hop", title, artist)) is remade


@pytest.mark.parametrize("genre, title, family", [
    ("Electropop / Downtempo", "What Else Is There? (ARTBAT Remix)", "Electronic"),
    ("Pop", "Lavender Haze (Robert Norton Remix)", "Electronic"),
    ("Hip-Hop", "Paint The Town Red (MAATT Afro House Edit)", "House & Disco"),
    ("Soundtrack", "Floating Museum (Old Skool Drum 'n Bass Remix)", "Drum & Bass"),
    ("Hip-Hop", "Kutt Free (Remix)", "Hip-hop & Phonk"),
    ("Techno", "Song (Somebody Remix)", "Techno & Trance"),
    ("Electropop / Downtempo", "What Else Is There?", "Synthwave & New Wave"),
])
def test_a_remix_is_not_in_its_songs_family_of_music(genre, title, family):
    """A melodic-techno remix tagged with its song's electropop walked a synthpop
    set and stepped from it into a 1985 new-wave record."""
    assert setlist.family(_kind(genre, title)) == family


def test_a_bands_records_are_a_family_of_their_own():
    assert setlist.family(_kind("Indie Rock")) == setlist.ROCK
    assert setlist.family(_kind("Garage Rock")) == setlist.ROCK
    assert setlist.family(_kind("Indie Rock", "Wolf (Boy Harsher Remix)")) != setlist.ROCK
    assert setlist.family(_kind("Disco")) == "House & Disco"


def test_the_next_record_is_never_a_clash_while_anything_else_fits():
    from utils.audio import library
    current = _kind("Indie Rock", "Dashboard", "Modest Mouse")
    closest = Record("/m/closest.mp3", "B", "Closest", 128.0, "8A", "House")
    further = Record("/m/further.mp3", "C", "Further", 90.0, "2A", "Alternative Rock")
    assert library.next_record(current, [closest, further], [], random.Random(1)) is further
    assert library.next_record(current, [closest], [], random.Random(1)) is closest


def test_a_set_stays_in_its_kind_of_music_over_a_slightly_better_phrase(monkeypatch):
    """Phrase preference sorted first, so genre was never consulted: 59 of the 201
    steps on 2 Dec stayed in a family."""
    from utils.audio import musical_plan
    recs, edges = {}, {}
    for name, genre in (("H", "House"), ("T", "Techno"), ("P", "Pop")):
        for i in range(N):
            p = f"/m/{name}{i}.mp3"
            recs[p] = Record(p, name, f"{name}{i}", 124.0, "8A", genre)
    for i in range(N - 1):
        for name in "HTP":
            edges[f"/m/{name}{i}.mp3"] = {f"/m/{o}{i + 1}.mp3": {"beats": 64, "back": 0, "cue": 0, "agree": 16} for o in "HTP"}
    better = {"H": -0.2, "T": 0.0, "P": 0.2}

    def assess(a, b, *rest):
        return musical_plan.MusicalAssessment(True, better[b.artist], "neutral", "", None, None, "unknown", False, False, {}, ())
    monkeypatch.setattr(musical_plan, "assess_transition", assess)
    g = {"records": {p: {"seconds": 420.0} for p in recs}, "edges": edges}
    sets = setlist.make_sets(g, recs, random.Random(1))
    steps = [(a, b) for s in sets for a, b in zip(s, s[1:])]
    assert steps and all(setlist.family(recs[a]) == setlist.family(recs[b]) for a, b in steps)


def test_how_far_a_record_is_from_the_sets_kind_of_music():
    house, techno, pop = (Record(f"/m/{g}.mp3", g, g, 124.0, "8A", g) for g in ("House", "Techno", "Pop"))
    assert [setlist.style_step(house, r) for r in (house, techno, pop)] == [0, 1, 2]


def test_a_set_does_not_walk_to_music_its_first_record_would_not_go_into():
    """Rap goes into pop and pop into rock; Mobb Deep into Metallica was one set."""
    recs, edges = {}, {}
    for i in range(N):
        genre = "Hip-Hop" if i < 5 else "Pop" if i < 9 else "Metal"
        recs[f"/m/{i}.mp3"] = Record(f"/m/{i}.mp3", f"a{i}", f"t{i}", 100.0, "8A", genre)
    for i in range(N - 1):
        edges[f"/m/{i}.mp3"] = {f"/m/{j}.mp3": {"beats": 64, "back": 0, "cue": 0, "agree": 16}
                                for j in (i + 1, i + 2) if j < N}
    g = {"records": {p: {"seconds": 480.0} for p in recs}, "edges": edges}
    sets = setlist.make_sets(g, recs, random.Random(1))
    assert sets and any(recs[s[0]].genre == "Hip-Hop" for s in sets)
    for s in sets:
        assert not any(library.clash(recs[s[0]], recs[p]) for p in s), [recs[p].genre for p in s]


@pytest.mark.parametrize("genre, family", [
    ("Soul / R&B", "Funk, Soul & Reggae"), ("Reggae", "Funk, Soul & Reggae"), ("Nu-Disco / Funk", "House & Disco"),
    ("Post-Punk", "Synthwave & New Wave"), ("Big Beat", "Drum & Bass"), ("Dubstep", "Electronic"), ("Metal", setlist.ROCK)])
def test_the_family_a_genre_is_in(genre, family):
    assert setlist.family(Record("/m/a.mp3", "A", "a", 124.0, "8A", genre)) == family


def _flow_graph():
    """From every record two measured partners: one in key and close in tempo
    (C), one whose phrases score a little better but clashes in key and jumps
    6% (X)."""
    recs, edges = {}, {}
    for i in range(N):
        recs[f"/m/C{i}.mp3"] = Record(f"/m/C{i}.mp3", "C", f"C{i}", 124.0, "8A", "house")
        recs[f"/m/X{i}.mp3"] = Record(f"/m/X{i}.mp3", "X", f"X{i}", 131.5, "11B", "house")
    for i in range(N - 1):
        for own in "CX":
            edges[f"/m/{own}{i}.mp3"] = {
                f"/m/C{i + 1}.mp3": {"beats": 64, "back": 0, "cue": 0, "agree": 16},
                f"/m/X{i + 1}.mp3": {"beats": 64, "back": 0, "cue": 0, "agree": 16},
            }
    return {"records": {p: {"seconds": 420.0} for p in recs}, "edges": edges}, recs


def _x_phrases_better(monkeypatch):
    from utils.audio import musical_plan

    def assess(a, b, *rest):
        return musical_plan.MusicalAssessment(True, 0.1 if b.artist == "X" else 0.0, "neutral", "", None, None,
                                              "unknown", False, False, {}, ())
    monkeypatch.setattr(musical_plan, "assess_transition", assess)


def test_a_set_keeps_its_keys_and_tempo_over_a_slightly_better_phrase(monkeypatch):
    """Key and stretch were ranked behind the phrase preference and decided
    almost nothing: half the saved sets' steps clashed in key."""
    _x_phrases_better(monkeypatch)
    g, live = _flow_graph()
    sets = setlist.make_sets(g, live, random.Random(1))
    steps = [b for s in sets if live[s[0]].artist == "C" for b in s[1:]]
    assert steps and sum(live[b].artist == "C" for b in steps) > 0.8 * len(steps)


def _drive_graph():
    """From every record measured partners alike in key and tempo, one and two
    records on: as driving (D), and a band strumming (S)."""
    recs, edges = {}, {}
    for i in range(N):
        recs[f"/m/D{i}.mp3"] = Record(f"/m/D{i}.mp3", "D", f"D{i}", 128.0, "8A", "Rock")
        recs[f"/m/S{i}.mp3"] = Record(f"/m/S{i}.mp3", "S", f"S{i}", 128.0, "8A", "Rock")
    for i in range(N - 1):
        for own in "DS":
            edges[f"/m/{own}{i}.mp3"] = {f"/m/{o}{j}.mp3": {"beats": 64, "back": 0, "cue": 0, "agree": 16}
                                         for o in "DS" for j in (i + 1, i + 2) if j < N}
    records = {p: {"seconds": 420.0, "drive": 0.7 if r.artist == "D" else 0.32} for p, r in recs.items()}
    return {"records": records, "edges": edges}, recs


def test_a_set_keeps_its_drive_over_a_slightly_better_phrase(monkeypatch):
    """Ready to Go into Queenstown: the kicks locked and the groove fell away."""
    from utils.audio import musical_plan

    def assess(a, b, *rest):
        return musical_plan.MusicalAssessment(True, 0.1 if b.artist == "S" else 0.0, "neutral", "", None, None,
                                              "unknown", False, False, {}, ())
    monkeypatch.setattr(musical_plan, "assess_transition", assess)
    g, live = _drive_graph()
    sets = setlist.make_sets(g, live, random.Random(1))
    steps = [(a, b) for s in sets for a, b in zip(s, s[1:])]
    assert steps and sum(live[a].artist == live[b].artist for a, b in steps) > 0.8 * len(steps)


def test_a_set_never_steps_across_a_change_of_drive_past_the_cap(monkeypatch):
    """Dashboard into Queenstown into Be a Rebel: weighed only, the walk took
    both where better steps after them were refused."""
    from utils.audio import musical_plan

    def assess(a, b, *rest):
        return musical_plan.MusicalAssessment(True, 1.0 if b.artist != a.artist else 0.0, "neutral", "", None, None,
                                              "unknown", False, False, {}, ())
    monkeypatch.setattr(musical_plan, "assess_transition", assess)
    g, live = _drive_graph()
    assert setlist.drive_jump(g, "/m/D0.mp3", "/m/S1.mp3") > setlist.DRIVE_MAX
    sets = setlist.make_sets(g, live, random.Random(1))
    steps = [(a, b) for s in sets for a, b in zip(s, s[1:])]
    assert steps and all(live[a].artist == live[b].artist for a, b in steps)


def test_what_a_change_of_drive_costs_a_step():
    g = {"records": {"/a": {"drive": 0.70}, "/b": {"drive": 0.32}, "/c": {"drive": 0.62}, "/d": {}}}
    assert setlist.drive_cost(g, "/a", "/b") == pytest.approx(setlist.DRIVE_PER * (0.38 - setlist.DRIVE_FREE))
    assert setlist.drive_cost(g, "/b", "/a") == setlist.drive_cost(g, "/a", "/b")
    assert setlist.drive_cost(g, "/a", "/c") == 0.0                  # within DRIVE_FREE
    assert setlist.drive_cost(g, "/a", "/d") == 0.0                  # not measured
    assert setlist.drive_cost(g, "/a", "/nowhere") == 0.0


@pytest.mark.parametrize("bpm", [90.0, 128.0, 137.0])
def test_a_steady_beat_drives_and_a_loose_one_does_not(bpm):
    """The same kicks, on the beat and at random: a beat that is not a whole
    number of frames still reads as repeating."""
    from utils.audio import beatgrid
    rate = 22050
    rng = np.random.default_rng(1)
    t = np.arange(int(rate * 20)) / rate
    k = np.arange(int(0.25 * rate)) / rate
    kick = np.sin(2 * np.pi * (50 + 80 * np.exp(-k * 30)) * k) * np.exp(-k * 12)

    def track(times):
        x = np.zeros_like(t)
        for at in times:
            i = int(at * rate)
            n = len(x[i:i + len(kick)])
            x[i:i + n] += kick[:n] * 0.8
        return (x + 0.02 * rng.standard_normal(len(t))).astype(np.float32)
    beat = 60.0 / bpm
    hits = int(19.9 / beat)
    steady = beatgrid.drive_of(track([j * beat for j in range(hits)]), bpm)
    loose = beatgrid.drive_of(track(np.sort(rng.uniform(0, 19.9, size=hits))), bpm)
    assert steady > 0.7 and loose < 0.2
    assert beatgrid.drive_of(np.zeros(100, np.float32), bpm) is None


def test_without_the_flow_cost_the_better_phrase_wins(monkeypatch):
    """The test above would pass vacuously if the walk preferred C anyway."""
    _x_phrases_better(monkeypatch)
    monkeypatch.setattr(setlist, "flow_cost", lambda current, shift, candidate, edge, key_sync=True: (0.0, 0))
    g, live = _flow_graph()
    sets = setlist.make_sets(g, live, random.Random(1))
    steps = [b for s in sets if live[s[0]].artist == "C" for b in s[1:]]
    assert steps and sum(live[b].artist == "X" for b in steps) > 0.5 * len(steps)


def test_what_a_step_costs_for_key_tempo_and_half_time():
    a = Record("/a", "A", "a", 124.0, "8A", "house")
    same = Record("/b", "B", "b", 125.0, "8A", "house")
    clash = Record("/c", "C", "c", 125.0, "11B", "house")                 # no semitone brings it near
    far = Record("/d", "D", "d", 131.0, "8A", "house")
    half = Record("/e", "E", "e", 63.0, "8A", "house")
    edge = {"beats": 64}
    assert setlist.flow_cost(a, 0, same, edge)[0] == 0.0
    assert setlist.flow_cost(a, 0, clash, edge)[0] >= setlist.KEY_CLASH
    assert setlist.flow_cost(a, 0, far, edge)[0] > 0.3                    # 5.5% of stretch
    assert setlist.flow_cost(a, 0, half, edge)[0] >= setlist.FLIP_COST    # half time
    assert setlist.flow_cost(a, 0, same, {"beats": 16})[0] > setlist.flow_cost(a, 0, same, edge)[0]
    shifted = Record("/f", "F", "f", 124.0, "3A", "house")                 # a fifth away: a semitone fixes it
    cost, moved = setlist.flow_cost(a, 0, shifted, edge)
    assert moved != 0 and cost == setlist.KEY_SHIFTED


def test_missing_middle_record_invalidates_saved_set_and_drops_short_prefix():
    g, live = _graph()
    path = list(live)[:10]
    g.update(method=setlist.METHOD, sets_method=setlist.SET_METHOD, sets=[path])
    assert not setlist.needs_build(g, list(live.values()))
    del live[path[5]]
    crate = list(live.values())
    assert setlist.needs_build(g, crate)
    assert setlist.live_sets(g, crate) == []
    assert setlist.peek_next_set(g, crate) is None
    # A missing file outside any saved path needn't keep triggering a walk.
    g["sets"] = [list(live)[-10:]]
    assert not setlist.needs_build(g, crate)
    assert setlist.live_sets(g, crate) == g["sets"]


# ── a library of thousands ───────────────────────────────────────────

def _library(n, genre="Trance", start=0, **kw):
    keys = [f"{i % 12 + 1}{'AB'[i % 2]}" for i in range(n)]
    return {f"/m/{genre}{i}.mp3": Record(f"/m/{genre}{i}.mp3", f"{genre} artist {i}", f"t{i}",
                                         kw.get("bpm", 132.0 + i % 12), keys[i], genre)
            for i in range(start, start + n)}


def test_a_record_is_measured_with_its_likeliest_partners_only():
    live = _library(300)
    likely = setlist.candidates(live)
    assert set(likely) == set(live) and all(len(c) == setlist.CANDIDATES for c in likely.values())
    a = "/m/Trance0.mp3"
    assert a not in likely[a]
    for b in likely[a]:
        assert library.tempo_ratio(live[a].bpm, live[b].bpm) is not None
    # The keys that sit together, as they are or a semitone moved, before the ones that clash.
    fits = [library.key_step(live[a].key, library.shift_key(live[b].key, library.key_sync(live[a].key, live[b].key))) in (0, 1)
            for b in likely[a]]
    assert fits[0] and fits == sorted(fits, reverse=True)


def test_a_partner_costs_what_the_walk_says_it_costs():
    """The ranking is `flow_cost` worked out for the whole library at once."""
    live = _library(40)
    a = live["/m/Trance0.mp3"]
    order = setlist.candidates(live)[a.path]
    costs = [setlist.flow_cost(a, 0, live[b], None)[0] for b in order]
    assert costs == pytest.approx(sorted(costs), abs=0.02)


def test_a_kind_she_never_mixes_in_is_measured_last():
    live = {**_library(5, "Metal", bpm=138.0), **_library(100, bpm=138.0)}
    likely = setlist.candidates(live)["/m/Trance0.mp3"]
    assert len(likely) == setlist.CANDIDATES and not any("Metal" in b for b in likely)
    few = setlist.candidates({**_library(5, "Metal", bpm=138.0), **_library(10, bpm=138.0)})["/m/Trance0.mp3"]
    assert ["Metal" in b for b in few] == [False] * 9 + [True] * 5       # a small library is measured whole


def test_the_graph_is_written_small_and_reads_back_the_same(monkeypatch, tmp_path):
    monkeypatch.setattr(setlist, "graph_path", lambda: tmp_path / "graph.json")
    edge = {"ms": -3.5, "agree": 14, "bars": 16, "ratio": 0.99, "beats": 64, "back": 1, "cue": None}
    g = {"version": setlist.VERSION, "records": {"/m/a": {"sig": "s"}, "/m/b": {"sig": "t"}},
         "edges": {"/m/a": {"/m/b": dict(edge), "/m/c": {"beats": 32}}}, "checked": {"/m/b": ["/m/a", "/m/c"]},
         "sets": [["/m/a", "/m/b"]], "built": 1}
    setlist.save(g)
    assert setlist.load() == g
    assert (tmp_path / "graph.json").read_text().count("/m/c") == 1
    (tmp_path / "graph.json").write_text(json.dumps(g))                 # as it was written before
    assert setlist.load() == g


def test_a_file_nobody_touched_is_not_read_again(monkeypatch, tmp_path):
    """Checking the library for changes read every byte of it at each set's start."""
    f = tmp_path / "a.mp3"
    f.write_bytes(b"one")
    read = []
    monkeypatch.setattr(library, "audio_signature", lambda p, refresh=False: read.append(p) or "v2:new")
    entry = {"sig": "v2:held", "stat": setlist._stat(str(f))}
    assert setlist.identity(entry, str(f)) == "v2:held" and not setlist._changed(entry, str(f)) and not read
    f.write_bytes(b"two")
    assert setlist.identity(entry, str(f)) == "v2:new" and setlist._changed(entry, str(f)) and read
    assert setlist.identity({"sig": "v2:held"}, str(f)) == "v2:new"     # a graph that never looked


def _measured_world(monkeypatch, tmp_path, live, seconds=400.0):
    from utils.audio import beatgrid
    from utils.audio import records as R
    monkeypatch.setattr(setlist, "graph_path", lambda: tmp_path / "graph.json")
    monkeypatch.setattr(setlist, "_lock_path", lambda: tmp_path / "graph.lock")
    monkeypatch.setattr(library, "audio_signature", lambda p, refresh=False: f"v2:{p}")
    monkeypatch.setattr(R, "probe_seconds", lambda p: seconds(p) if callable(seconds) else seconds)
    monkeypatch.setattr(beatgrid, "drive", lambda *a: 0.6)
    monkeypatch.setattr(setlist, "build_profiles", lambda live, g: {})
    monkeypatch.setattr(setlist, "_stat", lambda p: [1])
    monkeypatch.setattr(setlist.os.path, "getmtime", lambda p: 1.0)
    asked = []

    def row(r):
        asked.append(r)
        return r[0], {b: {"ms": 0.0, "agree": 16, "bars": 16, "ratio": 1.0, "beats": 64, "back": 0, "cue": None}
                      for b in r[1]}, list(r[1])
    monkeypatch.setattr(setlist, "_measure_row", row)
    return asked


def test_a_build_measures_what_pending_says_and_then_nothing(monkeypatch, tmp_path):
    live = _library(120)
    crate = list(live.values())
    asked = _measured_world(monkeypatch, tmp_path, live)
    monkeypatch.setattr(setlist, "make_sets", lambda *a, **k: [])
    monkeypatch.setattr(setlist.os.path, "exists", lambda p: True)
    todo = setlist.pending(setlist.load(), crate)
    g = setlist.build(crate)
    assert todo == {"records": 120, "pairs": sum(len(c) for _, c in asked)} and todo["pairs"] == 120 * setlist.CANDIDATES
    assert setlist.pending(g, crate) == {"records": 0, "pairs": 0}
    asked.clear()
    setlist.build(crate)
    assert asked == []


def test_a_corrected_tempo_is_measured_again_both_ways(monkeypatch, tmp_path):
    """The audio is the same, so the pairs and blends judged at the wrong tempo stayed in use."""
    from dataclasses import replace
    from utils.audio import set_script
    live = _library(12, bpm=138.0)
    asked = _measured_world(monkeypatch, tmp_path, live)
    monkeypatch.setattr(setlist, "make_sets", lambda *a, **k: [])
    monkeypatch.setattr(setlist.os.path, "exists", lambda p: True)
    monkeypatch.setattr(set_script, "script_path", lambda: tmp_path / "scripts.json")
    crate = list(live.values())
    setlist.build(crate)
    wrong, other, third = [r.path for r in crate[:3]]
    plan = {"64": {"kind": "blend"}}
    set_script.save({"version": set_script.VERSION, "built": 0,
                     "pairs": {wrong: {other: plan}, other: {wrong: plan, third: plan}}})
    asked.clear()
    crate[0] = replace(crate[0], bpm=140.0)
    assert setlist.needs_build(setlist.load(), crate) and setlist.pending(setlist.load(), crate)["records"] == 1
    g = setlist.build(crate)
    assert dict(asked)[wrong] and all(partners == [wrong] for a, partners in asked if a != wrong)
    assert g["records"][wrong]["bpm"] == 140.0
    assert set_script.load()["pairs"] == {other: {third: plan}}
    asked.clear()
    setlist.build(crate)
    assert asked == []


def test_a_finished_mix_among_the_records_is_never_a_partner(monkeypatch, tmp_path):
    live = _library(12, bpm=138.0)
    mix = "/m/Trance3.mp3"
    asked = _measured_world(monkeypatch, tmp_path, live, lambda p: 3600.0 if p == mix else 400.0)
    monkeypatch.setattr(setlist, "make_sets", lambda *a, **k: [])
    setlist.save({**setlist.load(), "method": setlist.METHOD, "checked": {"/m/Trance0.mp3": [mix]},
                  "records": {p: {"sig": f"v2:{p}", "drive": 0.5} for p in live},
                  "edges": {"/m/Trance0.mp3": {mix: {"beats": 64}}, mix: {"/m/Trance0.mp3": {"beats": 64}}}})
    g = setlist.build(list(live.values()))
    assert mix not in g["edges"] and not any(mix in nb for nb in g["edges"].values())
    assert asked and all(mix != a and mix not in c for a, c in asked)
    monkeypatch.setattr(setlist.os.path, "exists", lambda p: True)
    assert setlist.pending(g, list(live.values()))["pairs"] == 0


def test_a_build_that_is_stopped_keeps_what_it_measured(monkeypatch, tmp_path):
    live = _library(6, bpm=138.0)
    _measured_world(monkeypatch, tmp_path, live)
    done = setlist._measure_row

    def stopped(row, seen=[]):
        seen.append(row)
        if len(seen) == 3:
            raise SystemExit(143)
        return done(row)
    monkeypatch.setattr(setlist, "_measure_row", stopped)
    with pytest.raises(SystemExit):
        setlist.build(list(live.values()))
    assert len(setlist.load()["checked"]) == 2


@pytest.mark.parametrize("stop", ["measuring", "profiles", "time"])
def test_a_build_that_stopped_anywhere_is_gone_on_with(monkeypatch, tmp_path, stop):
    """Its records were in the graph from the first save, so the next look at the library found it current
    and only filled in plans for the sets it had."""
    live = _library(6, bpm=138.0)
    crate = list(live.values())
    asked = _measured_world(monkeypatch, tmp_path, live)
    monkeypatch.setattr(setlist, "make_sets", lambda *a, **k: [])
    monkeypatch.setattr(setlist.os.path, "exists", lambda p: True)
    row = setlist._measure_row
    setlist.save({**setlist.load(), "method": setlist.METHOD, "sets_method": setlist.SET_METHOD,
                  "sets": [[r.path for r in crate[:3]]]})

    def stopped(*a):
        if stop == "profiles" or len(asked) == 2:
            raise SystemExit(143)
        return row(*a)
    with monkeypatch.context() as m:
        m.setattr(setlist, "build_profiles" if stop == "profiles" else "_measure_row", stopped if stop != "time" else row)
        if stop == "time":
            assert setlist.build(crate, budget_s=1e-9)
        else:
            with pytest.raises(SystemExit):
                setlist.build(crate)
    g = setlist.load()
    if stop == "time":
        g.pop("walking")                            # the walk that followed on what there was
        setlist.save(g)
    assert setlist.needs_build(g, crate) and (setlist.pending(g, crate)["pairs"] > 0) == (stop != "profiles")
    g = setlist.build(crate)
    assert g["walking"] and "measuring" not in g and setlist.pending(g, crate) == {"records": 0, "pairs": 0}
    g.pop("walking")
    assert not setlist.needs_build(g, crate)


def test_a_record_that_could_not_be_read_is_not_one_that_mixes_with_nothing(monkeypatch):
    broken = {"b"}

    def side(rec):
        if rec in broken:
            raise OSError("cannot allocate memory")
        return SimpleNamespace(rec=rec, ok=rec != "c")
    monkeypatch.setattr(setlist, "_Side", side)
    monkeypatch.setattr(library, "audio_signature", lambda p, refresh=False: p)
    monkeypatch.setattr(setlist, "_W_LIVE", {p: p for p in "abcd"})
    monkeypatch.setattr(setlist, "_W_IDENTITIES", {p: p for p in "abcd"})
    monkeypatch.setattr(setlist, "_W_SIDES", {})
    monkeypatch.setattr(setlist, "measure", lambda a, b: {"beats": 64})
    assert setlist._measure_row(("a", ["b", "c", "d"])) == ("a", {"d": {"beats": 64}}, ["c", "d"])
    assert setlist._measure_row(("b", ["c", "d"])) == ("b", {}, [])
    assert setlist._measure_row(("c", ["a", "d"])) == ("c", {}, ["a", "d"])


def test_a_bigger_library_is_walked_into_more_sets():
    assert setlist.max_sets(range(100)) == setlist.max_sets(range(500)) == setlist.MIN_SETS
    assert setlist.MIN_SETS < setlist.max_sets(range(1000)) < setlist.MAX_SETS
    assert setlist.max_sets(range(9000)) == setlist.MAX_SETS


def test_one_run_of_the_tool_holds_the_build_to_its_end(monkeypatch, tmp_path):
    """The lock covered only the measuring: a second run began while the first was planning blends,
    and each wrote its plans over the other's."""
    monkeypatch.setattr(setlist, "_lock_path", lambda: tmp_path / "graph.lock")
    monkeypatch.setattr(setlist, "_held", None)
    assert setlist.hold_build() and setlist.hold_build()
    setlist._take_lock().close()                        # its own steps still take it
    held = setlist._held
    monkeypatch.setattr(setlist, "_held", None)         # as another process sees it
    assert setlist.building() and not setlist.hold_build()
    held.close()
    assert not setlist.building()


def test_a_build_holds_before_each_piece_while_a_set_plays(monkeypatch):
    from utils.audio import set_script, voice_busy
    order = []
    monkeypatch.setattr(setlist, "before_piece", lambda: order.append("hold"))
    monkeypatch.setattr(setlist, "_side", lambda path: path)
    monkeypatch.setattr(setlist, "measure", lambda a, b: order.append(b))
    setlist._measure_row(("a", ["b", "c"]))
    assert order == ["hold", "b", "hold", "c"]
    monkeypatch.setattr(setlist, "_Side", lambda rec: order.append("side") or SimpleNamespace(ok=False))
    monkeypatch.setitem(set_script._W, "live", {"a": 1, "b": 2})
    order.clear()
    set_script._plan_row(("a", "b", 0, 0, 64))
    assert order == ["hold", "side", "side"]
    playing, slept = iter([True, True, False]), []
    monkeypatch.setattr(voice_busy, "set_decoding", lambda: next(playing))
    monkeypatch.setattr(voice_busy, "_looked", -100.0)
    monkeypatch.setattr(voice_busy.time, "sleep", slept.append)
    voice_busy.hold_for_music()
    voice_busy.hold_for_music()                         # looked a moment ago: /proc is not read for every pair
    assert slept == [5.0, 5.0]


@pytest.fixture
def launching(monkeypatch, tmp_path):
    """`build_in_background` with a child that waits to be let go."""
    import subprocess
    import tempfile
    import threading
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(setlist, "_take_lock", lambda: open(tmp_path / "lock", "w"))
    started, let_go = [], threading.Event()

    class Child:
        returncode = 0

        def __init__(self, cmd, **k):
            started.append(cmd)

        def communicate(self):
            assert let_go.wait(5)
            return "done", None
    monkeypatch.setattr(subprocess, "Popen", Child)
    yield SimpleNamespace(started=started, let_go=let_go, tmp=tmp_path / "tmp")
    let_go.set()
    for t in threading.enumerate():
        if t.name == "kaia-records-sets":
            t.join(5)
    assert not setlist._building.is_set() and list((tmp_path / "tmp").iterdir()) == []


def test_two_builds_asked_for_at_once_start_one(launching):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    together = threading.Barrier(6)

    def ask(_):
        together.wait(5)
        return setlist.build_in_background([])
    with ThreadPoolExecutor(6) as pool:
        assert sorted(pool.map(ask, range(6))) == [False] * 5 + [True]


@pytest.mark.parametrize("breaks", ["file", "rows", "thread"])
def test_a_build_that_cannot_start_can_be_started_again(launching, monkeypatch, breaks):
    import tempfile
    import threading
    broken = {"file": (tempfile, "mkstemp"), "rows": (json, "dump"), "thread": (threading.Thread, "start")}[breaks]
    with monkeypatch.context() as m:
        def fail(*a, **k):
            raise OSError("no room")
        m.setattr(*broken, fail)
        assert setlist.build_in_background([]) is False
    assert not setlist._building.is_set() and list(launching.tmp.iterdir()) == []
    assert setlist.build_in_background([], sets_only=True) is True
    launching.let_go.set()
