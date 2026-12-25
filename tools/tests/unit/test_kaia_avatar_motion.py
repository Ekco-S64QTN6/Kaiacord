"""Exercise the shared animator at the widget's and the dashboards' frame rates."""
import shutil
import subprocess
from pathlib import Path

import pytest

ANIMATOR = Path(__file__).resolve().parents[3] / "assets/kaia-avatar/js/kaia-animator.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node is required for the web codec")


def run_js(code):
    setup = """
        const assert = require('node:assert/strict');
        global.window = global;
        require(process.argv[1]);
        const a = new KaiaAnimator();
    """
    done = subprocess.run(["node", "-e", setup + code, str(ANIMATOR)], capture_output=True, text=True, timeout=10)
    assert done.returncode == 0, done.stderr


def test_speech_at_different_frame_rates_crosses_the_same_shapes():
    run_js("""
        function sample(fps) {
          const actor = new KaiaAnimator();
          actor.speak("Move. Blue moon, speak softly.");
          const frames = [];
          for (let i = 1; i <= fps * 3; ++i) {
            const s = actor.update(1/fps);
            if (i % (fps/6) === 0) frames.push(s.mouthOpen, s.round, s.spread, s.contact);
          }
          assert.ok(actor.speech.done);
          assert.ok(frames.slice(-4).every(x => x < .001));
          return frames;
        }
        const baseline = sample(60);
        for (const fps of [6, 24, 30, 120]) {
          sample(fps).forEach((v, i) => assert.ok(Math.abs(v - baseline[i]) < .00001));
        }
    """)


def test_last_sound_survives_and_the_lips_close_on_plosives():
    run_js("""
        a.speak("a");
        assert.ok(a.update(.08).mouthOpen > .35);
        a.speak("oo");
        assert.ok(a.update(.08).round > .5);
        a.speak("ee");
        assert.ok(a.update(.08).spread > .42);
        a.speak("p");
        const s = a.update(.08);
        assert.ok(s.contact > .9 && s.mouthOpen < .01);
        a.speak("hello");
        a.setLink(false);
        assert.ok(a.speech.done);
    """)


def test_double_blink_has_a_real_gap_and_closes_both_eyes():
    run_js("""
        a.setOffsets({lidAsym:.12});
        a.settle();
        a.blink = {start:0, next:10, double:true};
        const shut = a.update(.105);
        assert.equal(shut.lidR, 1);
        assert.equal(shut.lidL, 1);
        a.update(.2);
        a.update(.005);
        assert.ok(a.update(.01).lidR < .2);
        assert.equal(a.update(.19).lidL, 1);
    """)


def test_rapid_mood_changes_do_not_restart_static_and_blinks():
    run_js("""
        a.setMood('happy');
        a.update(.1);
        a.blink.double = false;
        for (let i=0; i<24; ++i) {
          a.setMood(i%2 ? 'curious' : 'confident');
          const s = a.update(1/30);
          assert.ok(Object.values(s).every(Number.isFinite));
          assert.equal(s.sweepStrength, 0);
        }
        assert.ok(a.blink.start < 0);
        a.setOffsets({gazeX:.7});
        a.sacc = {x:0, y:0, next:10};
        for (let i=0; i<12; ++i) a.update(1/30);
        assert.ok(a.update(.03).gazeX > .68);
    """)


def test_gestures_are_frame_rate_independent_and_return_to_idle():
    run_js("""
        for (const fps of [6, 30, 60]) {
          for (const kind of ['twitch','wink','nod','yawn']) {
            const actor = new KaiaAnimator();
            actor.blink.next = 8;
            actor.react(kind);
            const frames = Array.from({length:fps*4}, () => actor.update(1/fps));
            assert.ok(frames.every(s => Object.values(s).every(Number.isFinite)));
            const at = n => frames[Math.round(n*fps)-1];
            if (kind === 'twitch') {
              assert.ok(at(1/6).twitch > .95 && at(1/3).twitch < .1 && at(.5).twitch > .65);
            } else if (kind === 'wink') {
              assert.equal(at(1/3).lidR, 1);
              assert.ok(at(1/3).lidL < .2 && at(1/3).smile > .25);
            } else if (kind === 'nod') {
              assert.ok(at(1/3).pitch > .24 && at(5/6).pitch < .03);
            } else {
              const top = at(1.5);
              assert.equal(top.lidR, 1);
              assert.equal(top.lidL, 1);
              assert.ok(top.mouthOpen > .85 && top.round > .7 && top.pitch < -.2);
            }
            assert.equal(actor.gesture, null);
            for (const k of ['twitch','mouthOpen','round','smileAsym']) assert.equal(at(4)[k], 0);
          }
        }
    """)


def test_speech_and_link_loss_take_priority_over_a_gesture():
    run_js("""
        a.react('yawn');
        for(let i=0;i<15;++i) a.update(.1);
        a.speak('please wait');
        const early = a.update(.016);
        assert.ok(early.mouthOpen > .2 && early.mouthOpen < .91);
        a.update(.15);
        assert.equal(a.gesture, null);
        a.react('yawn');
        assert.equal(a.gesture, null);
        a.setLink(false);
        a.react('wink');
        assert.equal(a.gesture, null);
    """)
