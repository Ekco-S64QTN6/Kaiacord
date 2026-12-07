"""What she's been into lately: her last two weeks of sets, art and reading against before."""
import json
import time

import pytest

from utils.core import kaia_day, kaia_lately, kaia_reading, kaia_tastes

DAY = 86400
NOW = 1_796_600_000.0


def _set(ts, *records):
    return {"type": "creation", "kind": "music", "title": "a records set", "ts": ts,
            "detail": {"kind": "records", "minutes": 10.0, "records": list(records)}}


def _art(ts, title="drift"):
    return {"type": "creation", "kind": "art", "title": title, "ts": ts, "detail": {}}


@pytest.fixture
def record(tmp_path, monkeypatch):
    """Her growth log, written row by row; she is reading nothing unless told."""
    log = tmp_path / "growth_log.jsonl"
    rows = []

    def write(*new):
        rows.extend(new)
        log.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    monkeypatch.setattr(kaia_day, "_path", lambda: str(log))
    monkeypatch.setattr(kaia_reading, "reading_now", lambda: None)
    return write


def _autumn(write, days=60, now=NOW):
    """Two months before the window: Röyksopp most nights, one Portals record,
    and a piece of art most days."""
    start = now - 14 * DAY - days * DAY
    for d in range(days):
        write(_set(start + d * DAY, "Röyksopp — Eple", "Justice — D.A.N.C.E.",
                   *(["Portals — Tides"] if d == 3 else [])),
              _art(start + d * DAY + 3600))


def test_an_artist_she_plays_more_than_she_used_to_is_noticed(record):
    _autumn(record)
    for d in range(1, 13):
        record(_set(NOW - d * DAY, "Röyksopp — Eple", "Justice — D.A.N.C.E.",
                    *(["Portals — Tides"] if d % 3 == 0 else []),
                    *(["Nine Inch Nails — Closer"] if d % 4 == 0 else [])))
    seen = kaia_lately.lately(NOW)
    assert seen["artists"] == [("Portals", 4, False), ("Nine Inch Nails", 3, True)]
    lines = kaia_lately.lines(NOW)
    assert "you've been playing Portals more than you used to" in lines
    assert "you've started playing Nine Inch Nails, who you'd never played before" in lines
    assert not any("Röyksopp" in l or "Justice" in l for l in lines)       # always played, not lately


def test_making_less_than_usual_is_noticed_and_her_usual_pace_is_not(record):
    _autumn(record)
    for d in range(1, 13):
        record(_set(NOW - d * DAY, "Röyksopp — Eple"))
    record(_art(NOW - 2 * DAY), _art(NOW - 9 * DAY))
    lines = kaia_lately.lines(NOW)
    assert "you've made 2 pieces of art in the last two weeks, fewer than usual for you" in lines
    assert not any("set" in l for l in lines)                             # 12 sets in a fortnight is her usual


def test_with_too_little_before_there_is_no_lately(record):
    _autumn(record, days=10)
    record(_set(NOW - DAY, "Nine Inch Nails — Closer", "Nine Inch Nails — Hurt", "Nine Inch Nails — Wish"))
    assert kaia_lately.lately(NOW) == {} and kaia_lately.lines(NOW) == []


def test_a_record_named_without_its_artist_is_no_artist(record):
    _autumn(record)
    record(*[_set(NOW - d * DAY, "Running Up That Hill (Paul Kold Edit)") for d in range(1, 6)])
    assert kaia_lately.lately(NOW)["artists"] == []


def test_the_book_she_is_in_and_what_she_looked_up_are_part_of_lately(record, monkeypatch):
    _autumn(record)
    monkeypatch.setattr(kaia_reading, "reading_now", lambda: "Johnny Mnemonic by William Gibson")
    kaia_day.record("book", "finished reading Neuromancer by William Gibson",
                    detail={"book": "Neuromancer by William Gibson", "finished": True}, now=NOW - 5 * DAY)
    kaia_day.record("curiosity", 'went looking into "why the sky is blue" and read Optics', now=NOW - DAY)
    lines = kaia_lately.lines(NOW)
    assert lines[-3:] == ["you finished reading Neuromancer by William Gibson",
                          "you've been reading Johnny Mnemonic by William Gibson a little each night",
                          'you went looking into "why the sky is blue" and read Optics']


def test_her_monologue_notices_each_change_once_a_fortnight(record, monkeypatch, tmp_path):
    from utils.core import kaia_surroundings
    from utils.core.kaia_monologue import InnerMonologue
    _autumn(record)
    record(*[_set(NOW - d * DAY, "Portals — Tides", "Röyksopp — Eple") for d in range(1, 5)])
    monkeypatch.setattr(kaia_day, "highlights", lambda *a, **k: [])
    monkeypatch.setattr(kaia_surroundings, "ahead", lambda now: [])
    monkeypatch.setattr(kaia_surroundings, "weather", lambda now: None)
    monkeypatch.setattr(InnerMonologue, "LOG_PATH", tmp_path / "monologue.jsonl")
    monkeypatch.setattr(InnerMonologue, "_thought_about", lambda self: set())

    key, fact = InnerMonologue()._own_life_pick(NOW)
    assert fact == "Something you've noticed about yourself lately: you've been playing Portals more than you used to."
    done = {key}
    while (noticed := kaia_lately.thought(NOW, done)):                   # then the next change, and so on
        assert noticed[0] not in done
        done.add(noticed[0])
    assert len(done) == len(kaia_lately.lines(NOW)) == 3                # each once, then nothing


def test_asked_what_she_is_into_she_hears_what_changed(record, monkeypatch, tmp_path):
    now = time.time()                    # the note reads her record as of now
    _autumn(record, now=now)
    record(*[_set(now - d * DAY, "Portals — Tides") for d in range(1, 5)])
    monkeypatch.setattr(kaia_tastes, "telemetry_path", lambda p: kaia_day._path())
    monkeypatch.setattr(kaia_tastes, "KB", tmp_path / "kb")
    monkeypatch.setattr(kaia_tastes, "_cache", (0.0, None))
    assert kaia_tastes.asks_for_taste("what have you been into lately?")
    note = kaia_tastes.note_for("what have you been into lately?")
    assert "- Lately (your last two weeks, against before): you've been playing Portals more than you used to" in note
    assert "Artists on the records you've played most: Röyksopp (60), Justice (60), Portals (5)." in note
    assert "Your last set: you played Tides by Portals for 10 minutes." in note
