"""KAIA // OPS: the log parser, the readers and the server, on synthetic files.

Nothing here reads the real log or memory/: every test points the readers at
a temporary tree.
"""
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

from utils.admin import logscan as L
from utils.admin import sources as S


def at(y, mo, d, h, mi=0, s=0):
    return datetime(y, mo, d, h, mi, s).timestamp()


# ── dating lines ─────────────────────────────────────────────────────

def test_lines_are_dated_back_from_the_files_last_write_across_midnights():
    raw = ["[23:58:00] INFO: late", "[00:01:00] INFO: after midnight", "  continuation",
           "[09:00:00] INFO: morning", "[23:30:00] INFO: next night", "[00:10:00] INFO: last"]
    dated = L.date_lines(raw, at(2026, 10, 18, 0, 15))
    assert dated[-1][0] == at(2026, 10, 18, 0, 10)
    assert dated[4][0] == at(2026, 10, 17, 23, 30)
    assert dated[3][0] == at(2026, 10, 17, 9, 0)
    assert dated[1][0] == at(2026, 10, 17, 0, 1)
    assert dated[0][0] == at(2026, 10, 16, 23, 58)
    assert dated[2] == (dated[1][0], "", "  continuation")      # a traceback line keeps its parent's stamp


def test_a_last_line_later_in_the_day_than_the_files_mtime_is_from_yesterday():
    dated = L.date_lines(["[22:00:00] INFO: x"], at(2026, 10, 18, 9, 0))
    assert dated[0][0] == at(2026, 10, 17, 22, 0)


def test_shape_folds_numbers_and_quoted_text_so_repeats_group():
    a = L.shape("Disconnected from voice... Reconnecting in 1.62s for 'Ekco'")
    b = L.shape("Disconnected from voice... Reconnecting in 3s for 'Starkind'")
    assert a == b


# ── extracting events ────────────────────────────────────────────────

LOG = """[04:34:56] INFO: Unified logging system initialized
[04:34:56] INFO: Ensuring all models are flushed from VRAM
[04:40:00] DEBUG: [TOKEN_DEBUG] prompt_eval_count=16960 eval_count=129 num_ctx=32768
[04:40:00] ACTION: TOTAL processing for abys_17079: 20.97s
[04:40:01] DEBUG: Retrieval confidence: 0.79 (12 nodes)
[04:40:02] DEBUG: [chat_e1241608] Finished in 19.35s
[04:40:03] DEBUG: [rpg_combat_summary_0a1b2c3d] Finished in 3.10s
[04:44:22] INFO: Memory Audit: RSS 452.5 MB
[04:59:22] INFO: Memory Audit: RSS 1261.5 MB (malloc_trim gave back 41 MB → 1220 MB)
[05:00:00] SUCCESS: [unprompted] quip posted as 🪡 **Unspooling:** + Bluesky: how the sea keeps secrets
[05:01:00] SUCCESS: [unprompted] proactive posted as (no label): been quiet without you around.
[05:02:00] WARNING: [APOLOGY_GUARD] Trimmed offending clause, kept substance
[05:02:01] WARNING: [VERACITY GUARD] Sanitized 3 ellipsis-affect patterns inline (no retry).
[05:03:00] INFO: [scanner] voice on 460.5750 MHz (business), 63s: Southbound
[05:04:00] INFO: [records] planned: blend into Something
[05:04:01] WARNING: [records] voice thread 120 ms late
[05:05:00] INFO: Fast-path intent: SUMMARIZATION (general)
[05:06:00] ERROR: Failed to acquire data lock for RAG persistence (SHUTDOWN)
Traceback (most recent call last):
  File "x.py", line 1
[05:07:00] WARNING: Slow response: on_message took 61.2s
[06:00:00] INFO: Unified logging system initialized
[06:00:01] INFO: profile refresh continues
[07:00:00] INFO: Shutting down...
"""


def scan_of(text, mtime=None):
    sc = L.Scan()
    L.extract(sc, L.date_lines(text.rstrip("\n").split("\n"), mtime or at(2026, 10, 18, 7, 30)))
    return sc


def test_every_parsed_series_reads_its_line():
    sc = scan_of(LOG)
    assert sc.tokens == [(at(2026, 10, 18, 4, 40), 16960, 129, 32768)]
    assert sc.latency == [(at(2026, 10, 18, 4, 40), "abys_17079", 20.97)]
    assert sc.retrieval == [(at(2026, 10, 18, 4, 40, 1), 0.79, 12)]
    assert [(g[1], g[2]) for g in sc.gpu] == [("chat", 19.35), ("rpg_combat_summary", 3.10)]
    assert [(r[1], r[2]) for r in sc.rss] == [(452.5, 0), (1261.5, 41)]
    assert [(u[1], u[2]) for u in sc.unprompted] == [("quip", "🪡 Unspooling"), ("proactive", "(no label)")]
    assert [g[1] for g in sc.guards] == ["APOLOGY_GUARD", "VERACITY GUARD"]
    assert [(s[1], s[2]) for s in sc.scanner] == [("voice", 460.575)]
    assert [r[1] for r in sc.records] == ["blend"] and [v[1] for v in sc.voice_late] == [120]
    assert [(i[1], i[2]) for i in sc.intents] == [("SUMMARIZATION", "general")]
    assert [s[1] for s in sc.slow] == [61.2]
    assert len(sc.errors) == 1 and sc.errors[0][1] == "ERROR"
    assert len(sc.shutdowns) == 1


def test_a_boot_is_the_marker_followed_by_the_vram_flush_and_a_reinitialised_logger_is_not():
    sc = scan_of(LOG)
    assert [(b[1], b[2]) for b in sc.boots] == [(True, False), (False, False)]


def test_a_segment_with_test_fixtures_is_flagged():
    sc = scan_of("[01:00:00] INFO: Unified logging system initialized\n"
                 "[01:00:00] INFO: Ensuring all models are flushed from VRAM\n"
                 "[01:00:05] DEBUG: response from <MagicMock id='1'>\n")
    assert sc.boots[0][1:] == (True, True)


def test_levels_are_counted_per_hour():
    sc = scan_of(LOG)
    h4 = int(at(2026, 10, 18, 4) // 3600 * 3600)
    assert sc.levels_hour[h4]["DEBUG"] == 4 and sc.levels_hour[h4]["INFO"] == 4


# ── following the live log ───────────────────────────────────────────

def test_the_follower_reads_appended_lines_and_rescans_after_rotation(tmp_path):
    log = tmp_path / "kaiacord.log"
    log.write_text("[10:00:00] INFO: one\n[10:00:01] DEBUG: [TOKEN_DEBUG] prompt_eval_count=10 eval_count=2 num_ctx=32768\n")
    ls = L.LogScanner(tmp_path)
    ls.full_scan()
    assert ls.scan.seq == 2 and len(ls.scan.tokens) == 1
    with open(log, "a") as fh:
        fh.write("[10:00:02] DEBUG: [TOKEN_DEBUG] prompt_eval_count=11 eval_count=3 num_ctx=32768\n[10:00:03] INFO: half")
    assert ls.poll() == 1                      # a line without its newline waits
    assert [t[1] for t in ls.scan.tokens] == [10, 11]
    assert ls.scan.tokens[1][0] - ls.scan.tokens[0][0] == 1
    log.write_text("[11:00:00] INFO: fresh file\n")   # rotated: shorter than what was read
    ls.poll()
    assert ls.scan.seq == 1 and ls.scan.tokens == []


def test_the_follower_carries_the_date_across_midnight(tmp_path):
    log = tmp_path / "kaiacord.log"
    log.write_text("[23:59:58] INFO: before\n")
    os.utime(log, (at(2026, 10, 17, 23, 59, 59),) * 2)
    ls = L.LogScanner(tmp_path)
    ls.full_scan()
    with open(log, "a") as fh:
        fh.write("[00:00:03] DEBUG: [TOKEN_DEBUG] prompt_eval_count=5 eval_count=1 num_ctx=32768\n")
    ls.poll()
    assert ls.scan.tokens[0][0] == at(2026, 10, 18, 0, 0, 3)


# ── readers ──────────────────────────────────────────────────────────

@pytest.fixture
def tree(tmp_path, monkeypatch):
    mem, kb = tmp_path / "memory", tmp_path / "knowledge_base"
    (mem / "records").mkdir(parents=True)
    (mem / "radio").mkdir()
    (mem / "agent_boards").mkdir()
    (kb / "user_logs" / "Ekco_177").mkdir(parents=True)
    monkeypatch.setattr(S, "MEM", mem)
    monkeypatch.setattr(S, "KB", kb)
    return tmp_path


def test_records_reader_takes_the_measured_verdict_from_each_plan(tree):
    rows = [{"ts": 1, "status": "planned", "kind": "blend", "check": "locked: 8/8 bars agree", "source": "hand"},
            {"ts": 2, "status": "planned", "kind": "blend", "check": "NOT locked: 3/8"},
            {"ts": 3, "status": "planned", "kind": "cut", "check": ""},
            {"ts": 4, "status": "done", "kind": "blend"}, {"ts": 5, "status": "called_off", "kind": "cut"}]
    (S.MEM / "records" / "transitions.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    (S.MEM / "records" / "graph.json").write_text(json.dumps({"records": {"a": {"seconds": 120}, "b": {"seconds": 60}},
                                                             "edges": {"a": {"b": {}}}, "sets": [["a", "b"]], "method": 4}))
    out = S.records()
    assert [(p[1], p[3], p[4]) for p in out["planned"]] == [("blend", "hand", "locked"), ("blend", "", "not locked"),
                                                            ("cut", "", "")]
    assert sorted(map(tuple, out["outcomes"])) == [("blend", "done", 1), ("cut", "called_off", 1)]
    assert out["degree"] == [1, 0] and out["with_partner"] == 1 and out["sets"] == [{"n": 2, "minutes": 3}]


def test_the_partner_graph_is_read_as_the_deck_writes_it(tree):
    """Its pairs are written as numbers into a list of paths, and every record was shown without a partner."""
    from utils.audio import setlist
    edge = dict.fromkeys(setlist._EDGE, 1)
    graph = {"records": {"/m/a.mp3": {"seconds": 120}, "/m/b.mp3": {"seconds": 60}}, "edges": {"/m/a.mp3": {"/m/b.mp3": edge}},
             "checked": {}, "sets": [["/m/a.mp3", "/m/b.mp3"]], "method": 4}
    path = S.MEM / "records" / "graph.json"
    path.write_text(json.dumps(setlist._packed(graph)))
    out = S.records()
    assert out["degree"] == [1, 0] and out["with_partner"] == 1 and out["edges"] == 1 and not out["unreadable"]
    path.write_text(json.dumps({**setlist._packed(graph), "paths": []}))
    assert S.records()["unreadable"]


def test_the_library_card_counts_what_the_index_holds(tree):
    for name in ("news/daily/a.md", "news/daily/news_summary_1.md", "_ingress/x.md", "books/Book - A by B.md"):
        (S.KB / name).parent.mkdir(parents=True, exist_ok=True)
        (S.KB / name).write_text("x")
    (S.MEM / "rag_storage").mkdir()
    (S.MEM / "rag_storage" / "file_manifest.json").write_text(json.dumps({
        str(S.KB / "news/daily/a.md"): {"itype": "knowledge"}, str(S.KB / "books/Book - A by B.md"): {"itype": "knowledge"},
        str(S.KB / "user_logs/Ekco_177/x.md"): {"itype": "logs"}}))
    out = S.corpus()
    assert out["manifest_types"] == {"knowledge": 2, "logs": 1}
    assert {k: (v["files"], v["in_index"]) for k, v in out["folders"].items()} == {
        "_ingress": (1, 0), "books": (1, 1), "news": (2, 1), "user_logs": (0, 1)}


def test_the_fishing_records_are_the_records(tree):
    (S.MEM / "ttrpg").mkdir()
    (S.MEM / "ttrpg" / "fishing_records.json").write_text(json.dumps({
        "world_records": {"minnow": {}, "bream": {}}, "species_totals": {"minnow": 9}, "angler_totals": {}}))
    assert S.ttrpg()["fishing_records"] == 2


def test_radio_reader_opens_the_ledger_read_only(tree):
    db = S.MEM / "radio" / "local_ledger.sqlite3"
    con = sqlite3.connect(db)
    con.executescript("""create table channels (freq_hz integer primary key, band text, service text, label text,
        hits integer, voice integer, data integer, hours text);
        create table events (id integer primary key, freq_hz integer, ts real, seconds real, kind text, transcript text);
        insert into events (freq_hz, ts, seconds, kind, transcript) values (460575000, 10, 63, 'voice', 'Southbound');
        insert into events (freq_hz, ts, seconds, kind, transcript) values (144390000, 11, 1, 'data', null);""")
    con.commit()
    con.close()
    before = db.stat().st_mtime_ns
    out = S.radio()
    assert [(e[3], e[4]) for e in out["events"]] == [("voice", 1), ("data", 0)]
    assert db.stat().st_mtime_ns == before


def _night(ts, title, night, steps, finished=False):
    return {"ts": ts, "line": f"worked on {title}", "level": 1, "note": f"note {ts}", "finished": finished,
            "project": {"title": title, "what": "it says a line.", "prints": "a line", "night": night, "files": ["a.py"]},
            "steps": steps}


def test_her_nights_are_read_with_what_came_back_and_the_files_she_left(tree):
    def step(do, ok, out="", why="", text=None):
        return {"why": "to see", "request": {"do": do, "name": "a.py", **({"text": text} if text else {})},
                "answer": {"ok": ok, "out": out, **({"why": why} if why else {})}}
    folder = tree / "memory" / "lab"
    folder.mkdir()
    rows = [_night(1, "tide", 1, [step("write", True, text="print(1)"), step("run", False, "line 1", "it ended with an error")]),
            _night(2, "tide", 2, [step("write", True, text="print(2)"), step("write", False, text="print(3)"),
                                  step("run", True, "2")], finished=True),
            _night(3, "tide", 1, [step("run", True, "again")])]             # the same name, begun anew
    (folder / "sessions.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n{broken\n")
    got = S.lab()
    assert [n["title"] for n in got["nights"]] == ["tide"] * 3
    assert got["nights"][0]["steps"][1] == ["run", "a.py", "to see", False, "it ended with an error\nline 1"]
    first, second = got["made"]
    assert first["files"] == {"a.py": "print(2)"} and first["finished"] and first["nights"] == 2 and first["printed"] == "2"
    assert not second["finished"] and second["files"] == {}


def test_no_nights_yet_is_an_empty_page_and_not_a_fault(tree):
    got = S.lab()
    assert got["nights"] == [] and got["made"] == [] and "error" not in got


def test_board_errors_are_shown_without_their_html(tree):
    (S.MEM / "agent_boards" / "log.jsonl").write_text(json.dumps(
        {"ts": 1, "board": "agent_room", "event": "error",
         "error": "HTTP 500: <html><head><title>500 Server Error</title></head><body><h1>Error</h1></body></html>"}) + "\n")
    detail = S.social()["boards"][0][4]
    assert "<" not in detail and "500 Server Error" in detail


def test_voice_reader_counts_her_shapes_per_day_and_leaves_people_alone(tree):
    log = S.KB / "user_logs" / "Ekco_177" / "interactions_202610.md"
    log.write_text(
        "[2026-10-18 09:00:00] Ekco: a quiet morning. a pattern. a habit. a tendency. a slip.\n\n"
        "[2026-10-18 09:00:10] Kaia: a quiet hum, ekco. a pattern identified. a tendency observed. "
        "a habit acknowledged. a slip noted.\n\nand the rest of it.\n\n"
        "[2026-10-18 09:01:00] Ekco: ok\n\n"
        "[2026-10-18 09:01:10] Kaia: it's just. a signal.\n")
    day = S.voice()["days"][0]
    assert day["day"] == "2026-10-18" and day["replies"] == 2 and day["user_turns"] == 2
    assert day["a_quiet_pct"] == 50.0 and day["litany_pct"] == 50.0 and day["cut_pct"] == 50.0
    assert S.voice()["people_by_day"]["2026-10-18"] == {"Ekco": 2}


def test_a_reader_that_fails_reports_the_error_instead_of_taking_the_page_down(tmp_path):
    c = S.Cache()
    out = c.get("x", lambda: [tmp_path / "nope"], lambda: 1 / 0)
    assert out["error"].startswith("ZeroDivisionError") and "source" in out


def test_the_cache_rereads_only_when_a_source_changes(tmp_path):
    f = tmp_path / "a.json"
    f.write_text("1")
    calls = []
    c = S.Cache()
    read = lambda: (calls.append(1), {"v": f.read_text()})[1]
    assert c.get("a", lambda: [f], read)["v"] == "1"
    c.get("a", lambda: [f], read)
    assert len(calls) == 1
    f.write_text("22")
    assert c.get("a", lambda: [f], read)["v"] == "22" and len(calls) == 2


def test_her_needs_are_shown_as_they_stand_now_and_the_right_way_up(tree):
    """The file was last written four hours ago, right after a long talk."""
    path = S.MEM / "desires.json"
    written = time.time() - 4 * 3600
    path.write_text(json.dumps({"social": 0.0, "intellectual": 0.0, "creative": 0.2, "rest": 0.9,
                                "last_updated": written}))
    before = path.read_text()
    out = S.desires()
    assert out["now"]["social"] == pytest.approx(0.5, abs=0.01)
    assert out["now"]["last_updated"] == written
    assert out["met"]["social"] == pytest.approx(0.5, abs=0.01)
    assert out["met"]["creative"] > out["met"]["social"], "full is content"
    assert out["met"]["rest"] == pytest.approx(1 - (0.9 - 4 / 6), abs=0.01)
    assert path.read_text() == before


def test_no_needs_yet_is_no_gauge_and_not_a_fault(tree):
    assert S.desires() == {"now": {}, "met": {}}


def test_her_mood_is_shown_as_it_stands_now(tree):
    written = time.time() - 6 * 3600
    (S.MEM / "mood_state.json").write_text(json.dumps(
        {"valence": 0.9, "arousal": 1.0, "social_energy": 0.2, "last_updated": written,
         "interaction_count_today": 3, "last_reset_date": "2026-01-01"}))
    now = S.mood()["now"]
    assert now["valence"] == pytest.approx(0.5, abs=0.02) and now["arousal"] == pytest.approx(0.7, abs=0.02)
    assert now["social_energy"] > 0.2
    assert now["last_updated"] == written, "still the time of her last conversation"


# ── the server ───────────────────────────────────────────────────────

@pytest.fixture
def server(tree, monkeypatch):
    from utils.admin import server as srv
    logs = tree / "logs"
    logs.mkdir()
    (logs / "kaiacord.log").write_text(LOG)
    (S.MEM / "mood_history.jsonl").write_text(json.dumps({"ts": 1, "v": 0.2, "a": 0.9, "e": 0.5}) + "\n")
    st = srv.State()
    st.logs = L.LogScanner(logs)
    st.logs.full_scan()
    monkeypatch.setattr(srv, "STATE", st)
    httpd = srv.ThreadingHTTPServer(("127.0.0.1", 0), srv.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", st
    httpd.shutdown()


def fetch(url, method="GET", headers=None):
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_the_server_answers_with_parsed_data_and_its_sources(server):
    base, _ = server
    code, body = fetch(base + "/api/logstats")
    data = json.loads(body)
    assert code == 200 and data["tokens"][0][1] == 16960 and data["source"]
    code, body = fetch(base + "/api/src/mood")
    data = json.loads(body)
    assert data["series"] == [[1, 0.2, 0.9, 0.5]] and "memory/mood_history.jsonl" in " ".join(data["source"])
    assert fetch(base + "/api/src/nothing")[0] == 404


def test_the_log_endpoint_filters_by_level_and_pattern(server):
    base, _ = server
    lines = json.loads(fetch(base + "/api/logs?level=WARNING")[1])["lines"]
    assert lines and all(l[2] in ("WARNING", "ERROR", "CRITICAL") for l in lines)
    lines = json.loads(fetch(base + "/api/logs?q=TOKEN_DEBUG")[1])["lines"]
    assert len(lines) == 1 and "prompt_eval_count" in lines[0][3]
    lines = json.loads(fetch(base + "/api/logs?q=%28unbalanced")[1])["lines"]   # a bad regex is a literal
    assert lines == []


def test_the_server_serves_nothing_outside_its_folders(server):
    base, _ = server
    assert fetch(base + "/static/../../utils/admin/server.py")[0] == 404
    assert fetch(base + "/static/%2e%2e/%2e%2e/.env")[0] == 404
    assert fetch(base + "/art/../../.env.png")[0] == 404
    assert fetch(base + "/art/nothex.png")[0] == 404


def test_a_check_cannot_be_started_from_another_origin(server):
    base, _ = server
    code, body = fetch(base + "/api/run/audit", "POST", {"Origin": "http://evil.example"})
    assert code == 403
    assert json.loads(fetch(base + "/api/run/nope", "POST")[1])["error"] == "no such check"


def test_every_check_is_a_read_only_invocation():
    from utils.admin.server import CHECKS
    for label, cmd in CHECKS.values():
        assert "--apply" not in cmd and "--fix" not in cmd, label


def test_answering_requests_writes_nothing(server, tree):
    """Read-only by default: no file is opened for writing while it serves."""
    base, _ = server
    writes = []
    armed = [True]

    def hook(event, args):
        if not armed[0]:
            return
        if event == "open" and len(args) > 1 and isinstance(args[1], str) and any(c in args[1] for c in "wax+"):
            writes.append(args[0])
        elif event in ("os.remove", "os.rename", "os.replace", "shutil.rmtree"):
            writes.append(args[0])
    sys.addaudithook(hook)
    try:
        for path in ("/api/logstats", "/api/logs", "/api/src/mood", "/api/src/records", "/api/src/radio",
                     "/api/src/social", "/api/src/growth", "/api/src/beliefs", "/api/checks", "/api/live"):
            fetch(base + path)
    finally:
        armed[0] = False
    assert [w for w in writes if str(tree) in str(w)] == []


def test_the_art_listing_is_pieces_and_names_a_sheep(tmp_path, monkeypatch):
    import json
    from utils.admin import sources
    art = tmp_path / "art"
    art.mkdir()
    (art / "votes.json").write_text(json.dumps({"posts": {}}))
    (art / "abc.json").write_text(json.dumps({"type": "sheep", "sheep": ["electricsheep.248.27801"]}))
    monkeypatch.setattr(sources, "MEM", tmp_path)
    pieces = sources.art()["pieces"]
    assert [p["id"] for p in pieces] == ["abc"]
    assert pieces[0]["title"] == "electricsheep.248.27801"


def test_a_check_that_times_out_takes_its_children_with_it(tmp_path):
    """The timed-out check's grandchild holds the output pipe; the run must still end, with both gone."""
    import os
    import subprocess
    import sys
    import time
    from utils.admin import server
    pidfile = tmp_path / "grandchild.pid"
    script = ("import subprocess, sys, time; "
              "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
              f"open({str(pidfile)!r}, 'w').write(str(p.pid)); time.sleep(60)")
    started = time.time()
    try:
        server._run_group([sys.executable, "-c", script], dict(os.environ), 1.5)
        raise AssertionError("the run should have timed out")
    except subprocess.TimeoutExpired:
        pass
    assert time.time() - started < 15
    grandchild = int(pidfile.read_text())
    for _ in range(50):
        try:
            state = open(f"/proc/{grandchild}/stat").read().split()[2]
        except (FileNotFoundError, ProcessLookupError):
            return
        if state == "Z":
            return
        time.sleep(0.1)
    raise AssertionError("the grandchild outlived the timed-out check")


def test_admin_dashboard_keeps_browser_zoom_and_pauses_hidden_live_polling():
    page = Path("assets/admin/index.html").read_text(encoding="utf-8")
    script = Path("assets/admin/app.js").read_text(encoding="utf-8")

    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in page
    assert "user-scalable=no" not in page
    assert 'setInterval(() => { if (!document.hidden) tickLive(); }, 3000);' in script


def test_every_switch_on_the_config_card_is_a_real_option():
    """The dream switch was looked up under a name no file has, and showed blank."""
    flags = S.config_summary()["flags"]
    assert flags and [name for name, value in flags.items() if value is None] == []


# ── Following the log ────────────────────────────────────────────────

def _state_over(tmp_path):
    from utils.admin import server
    state = server.State()
    state.logs = L.LogScanner(tmp_path)
    return state


def _ask(state, **q):
    return state.log_lines({k: [str(v)] for k, v in q.items()})


def _write(path, first, last, mode="a", level="INFO"):
    with open(path, mode) as fh:
        fh.writelines(f"[10:00:00] {level}: line {n}\n" for n in range(first, last + 1))


@pytest.mark.parametrize("filters", [{}, {"level": "INFO"}, {"q": "line"}])
def test_a_burst_longer_than_a_page_is_followed_line_by_line(tmp_path, filters):
    """A page took the newest lines and the next one went on after them: what did not fit
    was never shown, though the log had it."""
    log = tmp_path / "kaiacord.log"
    _write(log, 1, 1)
    state = _state_over(tmp_path)
    state.logs.full_scan()
    _write(log, 2, 1201)
    state.logs.poll()
    seen, after, more = [], 1, True
    while more:
        page = _ask(state, after=after, limit=500, **filters)
        seen += [line[3] for line in page["lines"]]
        after, more = page["seq"], page["more"]
        assert page["lines"] and len(page["lines"]) <= 500
    assert seen == [f"line {n}" for n in range(2, 1202)] and after == 1201
    assert _ask(state, after=after, limit=500, **filters)["lines"] == []
    assert [line[3] for line in _ask(state, limit=3)["lines"]] == ["line 1199", "line 1200", "line 1201"]
    assert [line[3] for line in _ask(state, before=4, limit=2)["lines"]] == ["line 2", "line 3"]


def test_a_page_with_nothing_to_show_still_moves_on(tmp_path):
    log = tmp_path / "kaiacord.log"
    _write(log, 1, 900)
    state = _state_over(tmp_path)
    state.logs.full_scan()
    page = _ask(state, after=1, limit=500, level="ERROR")
    assert page["lines"] == [] and page["seq"] == 900 and not page["more"]


def test_a_rotated_log_says_its_lines_are_numbered_anew(tmp_path):
    log = tmp_path / "kaiacord.log"
    _write(log, 1, 601)
    state = _state_over(tmp_path)
    state.logs.full_scan()
    before = _ask(state, limit=1)["generation"]
    _write(log, 602, 602)
    state.logs.poll()
    assert _ask(state, after=601)["generation"] == before
    log.rename(tmp_path / "kaiacord.log.1")
    _write(log, 1, 1, level="ERROR")
    state.logs.poll()
    assert _ask(state, after=602)["generation"] != before


def test_reading_a_page_while_the_log_grows_is_no_error(tmp_path):
    """The page was read out of the list the follower was adding to: "deque mutated during
    iteration", and the log view answered 500."""
    import threading
    log = tmp_path / "kaiacord.log"
    _write(log, 1, 3000)
    state = _state_over(tmp_path)
    state.logs.full_scan()
    stop, wrong = threading.Event(), []

    def grow():
        n = 3000
        while not stop.is_set():
            _write(log, n + 1, n + 20)
            n += 20
            state.logs.poll()
    writer = threading.Thread(target=grow)
    writer.start()
    try:
        for _ in range(150):
            page = _ask(state, limit=5000)
            numbers = [line[0] for line in page["lines"]]
            if numbers != list(range(page["newest"] - len(numbers) + 1, page["newest"] + 1)):
                wrong.append(page["newest"])
            state.logstats()
    finally:
        stop.set()
        writer.join()
    assert wrong == []


def test_a_line_being_written_during_a_full_scan_is_read_once_and_whole(tmp_path):
    log = tmp_path / "kaiacord.log"
    whole = "[10:00:01] WARNING: café is half written\n".encode()
    cut = whole.index("é".encode()) + 1                  # in the middle of a character
    log.write_bytes(b"[10:00:00] INFO: one\n" + whole[:cut])
    ls = L.LogScanner(tmp_path)
    ls.full_scan()
    assert ls.scan.seq == 1
    with open(log, "ab") as fh:
        fh.write(whole[cut:])
    assert ls.poll() == 1
    assert [(line[2], line[3]) for line in ls.scan.lines] == [("INFO", "one"), ("WARNING", "café is half written")]
