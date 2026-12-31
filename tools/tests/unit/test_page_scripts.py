"""What the pages' own scripts do, run in Node: the log view, the booth's headphones, the radio
monitor. Each function is taken out of its page as it is served and given a small world to run in."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[3] / "assets"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")


def _function(page: str, name: str) -> str:
    """A top-level function, from its name to the brace on a line of its own."""
    text = (ASSETS / page).read_text(encoding="utf-8")
    found = re.search(rf"^(?:async )?function {name}\(.*?^}}", text, re.M | re.S)
    assert found, f"{name} is not in {page}"
    return found.group(0)


def _node(script: str) -> dict:
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=20)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


# ── KAIA // OPS: following the log ───────────────────────────────────

LOG_WORLD = """
const el = { style: {}, textContent: "" }, $ = () => el, Fmt = { n: String };
const lineHTML = (l) => "|" + l[0];
const view = { html: "", scrollTop: 0, scrollHeight: 0, clientHeight: 0, childElementCount: 0, firstElementChild: null,
  set innerHTML(v) { this.html = v; }, insertAdjacentHTML(at, v) { this.html = at === "beforeend" ? this.html + v : v + this.html; } };
const server = { gen: "a", from: 1, to: 1, calls: 0 };
const get = async (url) => {
  server.calls++;
  const p = new URLSearchParams(url.split("?")[1]), limit = +p.get("limit"), after = +p.get("after");
  const all = []; for (let i = Math.max(server.from, after + 1); i <= server.to; i++) all.push([i, 0, "INFO", "x"]);
  const lines = after ? all.slice(0, limit) : all.slice(-limit), more = after > 0 && all.length > limit;
  return { lines, more, seq: more ? lines[lines.length - 1][0] : server.to, newest: server.to, generation: server.gen, kept_from: server.from };
};
const shown = () => view.html.split("|").filter(Boolean).map(Number);
const run = (from, to) => { const a = []; for (let i = from; i <= to; i++) a.push(i); return JSON.stringify(a); };
"""


def _log_view(scenario: str) -> dict:
    return _node(LOG_WORLD + _function("admin/app.js", "loadLogs") + "\n" + _function("admin/app.js", "fetchLogs")
                 + "\nconst x = { view, follow: true, newest: 0 };\n(async () => {" + scenario + "})();")


def test_the_log_view_shows_every_line_of_a_burst_once():
    out = _log_view("""
      await loadLogs(x, true); server.to = 1801; await loadLogs(x, false); await loadLogs(x, false);
      console.log(JSON.stringify({ ok: JSON.stringify(shown()) === run(1, 1801), newest: x.newest }));""")
    assert out == {"ok": True, "newest": 1801}


@pytest.mark.parametrize("lines_now", [2, 4000])
def test_the_log_view_starts_again_when_the_lines_are_numbered_anew(lines_now):
    """After a rotation it waited for a line number the new file did not reach for hours."""
    out = _log_view(f"""
      server.to = 602; await loadLogs(x, true); server.gen = "b"; server.to = {lines_now}; await loadLogs(x, false);
      console.log(JSON.stringify({{ last: shown().pop(), first: shown()[0], newest: x.newest }}));""")
    assert out == {"last": lines_now, "first": max(1, lines_now - 1499), "newest": lines_now}


def test_two_polls_at_once_show_nothing_twice():
    out = _log_view("""
      await loadLogs(x, true); server.to = 40;
      await Promise.all([loadLogs(x, false), loadLogs(x, false), loadLogs(x, false)]);
      console.log(JSON.stringify({ ok: JSON.stringify(shown()) === run(1, 40) }));""")
    assert out == {"ok": True}


# ── The booth: which deck the headphones hear ────────────────────────

BOOTH_WORLD = """
let clock = 0; const performance = { now: () => clock };
let cueHeld = {}, phonesOn = { 1: true }, phonesPending = false, phonesForcePending = false;
const S = { decks: { 1: { id: "a" }, 2: { id: "b" } } };
let phonesRequested = { slot: undefined, id: null, ratio: null, semitones: null, gain: null };
const phonesRetry = { slot: undefined, tries: 0, at: 0 };
const sent = [], said = []; let answer = null;
const post = async (path, body) => { sent.push([clock, body.slot]); return answer; };
const toast = (t) => said.push(t), phonesStop = () => {}, phonesStart = () => {};
const pass = async (ms) => { for (const end = clock + ms; clock < end; clock += 100) { syncPhones(); await new Promise(setImmediate); } };
"""


def _booth(scenario: str) -> dict:
    return _node(BOOTH_WORLD + _function("dj/index.html", "syncPhones") + "\n(async () => {" + scenario + "})();")


def test_a_headphone_selection_that_failed_is_asked_for_again():
    """It was remembered as made: the headphones stayed silent until another deck was picked."""
    out = _booth("""
      await pass(8000); const tries = sent.length; answer = { ok: true }; await pass(20000);
      const done = sent.length; await pass(20000);
      console.log(JSON.stringify({ tries, done, after: sent.length, said: said.length, slots: [...new Set(sent.map(s => s[1]))] }));""")
    assert 3 <= out["tries"] <= 5 and out["done"] == out["tries"] + 1 == out["after"]
    assert out["said"] == 1 and out["slots"] == [1]


def test_another_deck_does_not_wait_for_the_one_that_failed():
    out = _booth("""
      await pass(8000); const before = sent.length; answer = { ok: true }; phonesOn = { 2: true }; await pass(200);
      phonesOn = {}; await pass(200); await pass(5000);
      console.log(JSON.stringify({ then: sent.slice(before).map(s => s[1]) }));""")
    assert out == {"then": [2, None]}


# ── KAIA//RX: only samples are played ────────────────────────────────

RX_WORLD = """
const played = [];
const ctx = { sampleRate: 12000, currentTime: 0,
  createBuffer: (c, n) => { const d = new Float32Array(n); return { getChannelData: () => d, duration: n / 12000, d }; },
  createBufferSource: () => ({ connect() {}, start() { played.push(this.buffer.d.length); }, set buffer(b) { this._b = b; }, get buffer() { return this._b; } }) };
const me = { ctx, gain: {}, ctl: { signal: null }, at: 0, last: 0, phase: 0 };
"""


def _monitor(reply: str) -> dict:
    return _node(RX_WORLD + f"globalThis.fetch = async () => ({reply});\n" + _function("rx/index.html", "playStream") + """
      (async () => { let failed = false; try { await playStream(me, () => true); } catch (e) { failed = true; }
        console.log(JSON.stringify({ failed, samples: played.reduce((a, b) => a + b, 0), streams: me.streams || 0 })); })();""")


@pytest.mark.parametrize("reply", [
    'new Response("the receiver is busy, try again", { status: 503, headers: { "Content-Type": "text/plain" } })',
    'new Response("<html>signed out</html>", { headers: { "Content-Type": "text/html" } })',
    'new Response(null, { headers: { "Content-Type": "application/octet-stream" } })',
])
def test_the_radio_monitor_plays_no_error_page(reply):
    """The words of an error page, read as samples, are a burst of noise."""
    assert _monitor(reply) == {"failed": True, "samples": 0, "streams": 0}


def test_the_radio_monitor_plays_samples_split_anywhere():
    reply = """new Response(new ReadableStream({ start(c) {
      const b = new Uint8Array(new Int16Array(300).fill(1000).buffer);
      c.enqueue(b.slice(0, 201)); c.enqueue(b.slice(201)); c.close(); } }), { headers: { "Content-Type": "application/octet-stream" } })"""
    out = _monitor(reply)
    assert not out["failed"] and out["streams"] == 1 and out["samples"] == 300
