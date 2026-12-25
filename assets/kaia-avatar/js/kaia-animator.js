/**
 * KAIA // ANIMATOR
 *
 * Turns Kaiagotchi moods and events into the per-frame parameter set that
 * KaiaRenderer draws. Every expression is a point in one continuous parameter
 * space; each parameter chases its target through a critically damped spring,
 * so a transition between ANY two moods is smooth by construction.
 *
 * Layers summed each frame:
 *   mood preset (springs) + idle life (breath, heartbeat, blinks, saccades, sway)
 *   + speech (timed lip shapes) + reactions (capture, discovery, alert)
 *   + link and reaction effects
 */

// Spring stiffness per parameter group (rad/s). Higher = snappier.
const OMEGA = { face: 5.5, head: 2.6, color: 2.2, gaze: 20, talk: 30, fx: 6 };

const PARAMS = {
  browRaise: 'face', browInner: 'face', browAsym: 'face',
  lid: 'face', lidAsym: 'face', wide: 'face', squint: 'face',
  smile: 'face', smileAsym: 'face', mouthOpen: 'face',
  gazeX: 'gaze', gazeY: 'gaze',
  roll: 'head', yaw: 'head', pitch: 'head', zoom: 'head',
  glow: 'color', flowSpeed: 'color', flowDir: 'color', brightness: 'color',
  tintR: 'color', tintG: 'color', tintB: 'color',
  glyph: 'color', conduit: 'color', bloom: 'color', dither: 'color', tears: 'color',
  reticle: 'fx', reticleScale: 'fx', reticleDouble: 'fx',
  glitch: 'fx', grain: 'fx', aberration: 'fx',
};

const GREEN = [0.32, 1.0, 0.5];
const NEUTRAL = {
  browRaise: 0, browInner: 0, browAsym: 0, lid: 0.06, lidAsym: 0, wide: 0, squint: 0,
  smile: 0, smileAsym: 0, mouthOpen: 0, gazeX: 0, gazeY: 0,
  roll: 0, yaw: 0, pitch: 0, zoom: 1,
  glow: 1, flowSpeed: 1, flowDir: 1, brightness: 1,
  tintR: GREEN[0], tintG: GREEN[1], tintB: GREEN[2],
  glyph: 0.42, conduit: 0.7, bloom: 0.55, dither: 0.35, tears: 0,
  reticle: 0.35, reticleScale: 1, reticleDouble: 0,
  glitch: 0, grain: 0.06, aberration: 0,
  // behaviour knobs (not springs)
  breathRate: 0.24, breathAmp: 1, pulseRate: 1.0, blinkMin: 2.4, blinkMax: 5.5, blinkSpeed: 1,
  energy: 1, saccade: 1, microGlitch: 0, flicker: 0, strobe: 0,
  kick: null,  // spring velocity impulses applied on entering the mood, e.g. { pitch: -0.6 }
};

const tint = (r, g, b) => ({ tintR: r, tintG: g, tintB: b });

/** Mood presets: deltas over NEUTRAL. Keys match kaiagotchi.core.automata.AgentMood. */
const MOODS = {
  neutral: {},
  awake: { browRaise: 0.35, wide: 0.35, glow: 1.15, flowSpeed: 1.3, glyph: 0.7, reticle: 0.6 },
  happy: {
    smile: 1.0, squint: 0.55, browRaise: 0.3, roll: 0.035, pitch: -0.1,
    glow: 1.4, flowSpeed: 2.6, flowDir: 1, conduit: 0.85, bloom: 0.8, glyph: 0.45,
    breathAmp: 1.1, pulseRate: 1.3, energy: 1.2,
  },
  curious: {
    wide: 0.85, browRaise: 0.7, browAsym: 0.22, lid: 0, roll: -0.05, yaw: 0.25, pitch: 0.12, zoom: 1.045,
    mouthOpen: 0.08, glow: 1.2, flowSpeed: 2.0, reticle: 0.85, reticleScale: 1.5,
    blinkMin: 3.5, blinkMax: 7, saccade: 1.6, energy: 1.3,
  },
  bored: {
    lid: 0.42, gazeX: 0.6, gazeY: 0.22, browAsym: 0.18, smile: -0.12, smileAsym: -0.15, roll: -0.04,
    glow: 0.35, flowSpeed: 0.4, conduit: 0.3, glyph: 0.6, reticle: 0.2,
    breathRate: 0.18, blinkMin: 3, blinkMax: 6, blinkSpeed: 0.55, saccade: 0.4, energy: 0.6,
  },
  sad: {
    browInner: 0.9, browRaise: -0.1, lid: 0.3, gazeY: 0.55, gazeX: -0.12, smile: -0.5, pitch: 0.55, roll: 0.03,
    glow: 0.55, flowSpeed: 0.7, flowDir: -1, tears: 1, conduit: 0.3, brightness: 0.88, reticle: 0.2,
    breathRate: 0.17, breathAmp: 1.25, pulseRate: 0.8, blinkSpeed: 0.75, saccade: 0.5, energy: 0.5,
    ...tint(0.3, 0.86, 0.95),
  },
  frustrated: {
    browInner: -0.75, lid: 0.18, squint: 0.2, smile: -0.35, smileAsym: 0.12, pitch: 0.1,
    glow: 0.95, flowSpeed: 1.4, grain: 0.09, microGlitch: 1, breathRate: 0.32, pulseRate: 1.35,
    saccade: 1.4, ...tint(0.66, 1.0, 0.4),
  },
  sleepy: {
    lid: 0.64, browRaise: -0.05, gazeY: 0.25, pitch: 0.35, roll: 0.07, mouthOpen: 0.05,
    glow: 0.2, flowSpeed: 0.3, brightness: 0.72, conduit: 0.18, glyph: 0.4, dither: 0.5, reticle: 0.1,
    breathRate: 0.12, breathAmp: 1.5, pulseRate: 0.5,
    blinkMin: 3.5, blinkMax: 7, blinkSpeed: 0.4, saccade: 0.25, energy: 0.35,
  },
  confident: {
    smile: 0.35, smileAsym: 0.4, lid: 0.16, browAsym: 0.15, pitch: -0.18, roll: -0.03,
    glow: 1.6, flowSpeed: 1.6, conduit: 1.4, bloom: 1.0, reticle: 0.95, reticleDouble: 1, reticleScale: 0.95,
    saccade: 0.45, energy: 0.9,
  },
  broken: {
    wide: 0.55, browInner: 0.55, mouthOpen: 0.22, gazeX: 0.2,
    glitch: 0.5, grain: 0.16, aberration: 1, glyph: 0.85, dither: 0.6, conduit: 1.0,
    glow: 0.8, flowSpeed: 3.2, brightness: 0.92, saccade: 2.2, energy: 1.6, flicker: 1,
    ...tint(0.6, 0.95, 0.66),
  },
  angry: {
    browInner: -1.0, browRaise: -0.3, lid: 0.24, squint: 0.35, smile: -0.55, pitch: 0.18,
    glow: 1.5, flowSpeed: 2.5, conduit: 0.9, bloom: 0.8, glitch: 0.03, grain: 0.08,
    breathRate: 0.34, breathAmp: 1.2, pulseRate: 1.6, saccade: 0.5, energy: 1.3,
    ...tint(0.95, 0.55, 0.36),
  },
  debug: {
    wide: 0.3, glow: 2.0, flowSpeed: 4.2, glyph: 1.0, conduit: 1.2, dither: 0.5,
    glitch: 0.12, reticle: 0.9, reticleScale: 1.25, saccade: 2.5, energy: 1.5, ...tint(0.55, 1.0, 0.6),
  },
};

const REACTIONS = {
  // Passive handshake capture: conduit surge + confident flash + double lock.
  capture: { dur: 3.4, smile: 0.55, smileAsym: 0.25, wide: 0.35, browRaise: 0.35, glow: 1.2, flowSpeed: 2.5,
    conduitFlash: 2.2, reticleDouble: 1, reticle: 0.6, bloom: 0.6, sweep: true, signal: 0.18 },
  discovery: { dur: 1.4, wide: 0.3, browRaise: 0.25, glow: 0.35, reticleScale: 0.3, reticle: 0.3 },
  alert: { dur: 1.6, wide: 0.6, browInner: -0.3, glow: 0.4, glitch: 0.12 },
};

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const rand = (a, b) => a + Math.random() * (b - a);

/** Exact critically damped spring step (stable for any dt). */
function springStep(s, w, dt) {
  const x0 = s.x - s.t;
  const e = Math.exp(-w * dt);
  const k = s.v + w * x0;
  s.x = s.t + (x0 + k * dt) * e;
  s.v = (s.v - w * k * dt) * e;
}

/** Lub-dub heartbeat envelope, phase in [0,1). */
function heartbeat(ph) {
  return Math.exp(-Math.pow(ph * 14, 2)) + 0.55 * Math.exp(-Math.pow((ph - 0.17) * 14, 2));
}

// Text-only speech. Targets are [jaw, rounding, spread, lip contact, seconds].
// Keep consonants short, give closures and vowels time, and group common pairs.
// The audio-driven hosts can still supply their own mouthOpen offsets.
const LIP_SHAPES = {
  a: [0.62, 0, 0.12, 0, 0.090], e: [0.34, 0, 0.65, 0, 0.078],
  i: [0.26, 0, 0.73, 0, 0.070], o: [0.48, 0.72, 0, 0, 0.092],
  u: [0.28, 0.94, 0, 0, 0.081], w: [0.17, 0.92, 0, 0, 0.056],
  sh: [0.17, 0.48, 0, 0, 0.066], r: [0.23, 0.36, 0, 0, 0.040],
  s: [0.11, 0, 0.41, 0, 0.050], f: [0.07, 0, 0.24, 0, 0.058],
  m: [0, 0, 0, 1, 0.083], other: [0.17, 0, 0.08, 0, 0.037],
  rest: [0, 0, 0, 0, 0.044], comma: [0, 0, 0, 0, 0.148], end: [0, 0, 0, 0, 0.245],
};
function lipTrack(line) {
  const units = line.toLowerCase().match(/oo|ee|ow|ou|sh|ch|th|[.!?]+|[,;:]+|\s+|./gu) || [];
  return units.map((ch) => {
    if (/^[mbp]$/.test(ch)) return LIP_SHAPES.m;
    if (/^(oo|u)$/.test(ch)) return LIP_SHAPES.u;
    if (/^(ow|ou|o)$/.test(ch)) return LIP_SHAPES.o;
    if (/^(ee|i|y)$/.test(ch)) return LIP_SHAPES.i;
    if (ch === 'ch' || ch === 'sh') return LIP_SHAPES.sh;
    if (/^[szx]$/.test(ch)) return LIP_SHAPES.s;
    if (/^[fv]$/.test(ch)) return LIP_SHAPES.f;
    if (/[.!?\n]/.test(ch)) return LIP_SHAPES.end;
    if (/[,;:]/.test(ch)) return LIP_SHAPES.comma;
    if (/\s/.test(ch)) return LIP_SHAPES.rest;
    return LIP_SHAPES[ch] || LIP_SHAPES.other;
  });
}

// One short voluntary gesture at a time. Each muscle has its own attack,
// hold and release, in seconds, independent of frame rate or the mood springs.
const GESTURES = { twitch: 0.88, wink: 1.24, yawn: 3.65, nod: 1.14 };
function gesturePose(kind, t) {
  const ease = (a, b) => {
    const u = clamp((t-a)/(b-a), 0, 1);
    return u*u*(3-2*u);
  };
  const pulse = (a, b, c, d) => ease(a,b) * (1-ease(c,d));
  if (kind === 'twitch') {
    const nose = pulse(0,.12,.16,.34) + .72*pulse(.32,.43,.49,.70);
    const cheek = pulse(.03,.19,.44,.88);
    return { twitch: nose, squint: .35*cheek, lidR: .26*cheek, lidL: .12*cheek,
      browInner: -.25*cheek, smileAsym: -.15*cheek, pitch: -.06*nose };
  }
  if (kind === 'wink') {
    const eye = pulse(.09,.24,.46,.72), grin = pulse(0,.34,.58,1.24);
    return { lidR: eye, squint: .19*grin, browAsym: .30*grin, smile: .33*grin,
      smileAsym: -.26*grin, roll: -.037*grin, pitch: .08*eye };
  }
  if (kind === 'yawn') {
    const inhale = pulse(0,.68,1.84,2.98), jaw = pulse(.22,1.43,1.87,2.94);
    const squeeze = pulse(.46,1.25,2.08,3.22), exhale = pulse(2.16,2.93,3.03,3.65);
    return { open: .91*jaw, round: .77*inhale, lidR: squeeze, lidL: squeeze,
      squint: .34*squeeze, browInner: .31*inhale, browRaise: .22*inhale,
      pitch: -.35*inhale + .17*exhale, breath: .86*inhale, smile: .15*exhale };
  }
  const dip = pulse(.08,.39,.43,.95), lift = pulse(.50,.81,.86,1.14);
  return { pitch: .31*dip - .09*lift, lidR: .33*dip, lidL: .33*dip,
    smile: .21*pulse(.12,.53,.70,1.14) };
}

class KaiaAnimator {
  constructor() {
    this.springs = {};
    for (const k of Object.keys(PARAMS)) this.springs[k] = { x: NEUTRAL[k], v: 0, t: NEUTRAL[k] };
    this.preset = { ...NEUTRAL };
    this.mood = 'neutral';
    this.offsets = {};                             // setOffsets(): continuous nudges on top of the mood
    this.still = false;

    this.time = 0;
    this.breathPhase = 0;
    this.beatPhase = 0;
    this.flowPhase = 0;
    this.rainPhase = 0;
    this.conduitPhase = 0;

    this.blink = { next: rand(1, 3), start: -1, double: false };
    this.sacc = { next: 0.5, x: 0, y: 0 };
    this.mouth = { x: 0, v: 0, t: 0 };
    this.look = null;                              // lookAt(): a gaze target that overrides the mood's
    this.lookYaw = { x: 0, v: 0, t: 0 };           // ...and turns the head a little toward it
    this.round = { x: 0, v: 0, t: 0 };
    this.spread = { x: 0, v: 0, t: 0 };
    this.contact = { x: 0, v: 0, t: 0 };
    this.speech = { done: true, duration: 0 };
    this.lastBlink = -Infinity;
    this.reactions = [];
    this.gesture = null;
    this.sweep = -1;
    this.signal = 0;
    this.linkOk = true;
    this.open = 1;
    this.opening = false;
  }

  static get moods() { return Object.keys(MOODS); }

  /**
   * Register (or replace) a mood/state preset so a host project can map its own
   * states onto the shared engine, e.g. a security dashboard's 'LockdownMode'.
   * `preset` holds deltas over the neutral pose (same keys as MOODS entries).
   */
  static registerMood(name, preset) {
    MOODS[String(name).toLowerCase()] = { ...preset };
  }

  /** Codec "call open": window expands from a line while static resolves. */
  boot() {
    this.open = 0;
    this.opening = true;
    this.signal = 1;
    this.sweep = 0;
  }

  setMood(name) {
    const key = String(name || 'neutral').toLowerCase();
    const preset = MOODS[key] ? key : 'neutral';
    if (preset === this.mood) return;
    this.mood = preset;
    this.preset = { ...NEUTRAL, ...MOODS[preset] };
    this._retarget();
    // Avoid a burst of blinks and static when events arrive together.
    if (this.time - this.lastBlink > 1.8 && this.blink.start < 0) this._scheduleBlink(0.055);
    this.springs.pitch.v += 0.12;
    if (this.preset.kick) {
      for (const [k, v] of Object.entries(this.preset.kick)) if (this.springs[k]) this.springs[k].v += v;
    }
  }

  _retarget() {
    for (const k of Object.keys(PARAMS)) this.springs[k].t = this.preset[k] + (this.offsets[k] || 0);
  }

  /**
   * Continuous expression nudges added to the current mood's targets, e.g. a
   * smile that follows a valence reading. Replaces the previous offsets; the
   * springs carry the change smoothly. Keys are the PARAMS names.
   */
  setOffsets(offsets) {
    this.offsets = { ...(offsets || {}) };
    this._retarget();
  }

  /** Change behaviour knobs (pulseRate, breathRate, saccade, ...) without a mood transition. */
  setBehavior(knobs) {
    for (const [k, v] of Object.entries(knobs || {})) if (!(k in PARAMS) && typeof v === 'number') this.preset[k] = v;
  }

  speak(text) {
    this.relaxGesture();
    const track = lipTrack(String(text || '').slice(0, 140));
    const duration = track.reduce((sum, shape) => sum + shape[4], 0);
    this.speech = { track, duration, i: 0, acc: 0, done: !track.length };
  }

  relaxGesture() {
    const g = this.gesture;
    if (g && g.stop == null) g.stop = this.time;
  }

  react(kind) {
    if (Object.hasOwn(GESTURES, kind)) {
      if (!this.linkOk || !this.speech.done || this.gesture) return;
      this.gesture = { kind, start: this.time };
      // Don't let an incidental blink swallow the wink.
      if (kind === 'wink') this.blink.next = Math.max(this.blink.next, this.time + 1);
      return;
    }
    const R = REACTIONS[kind];
    if (!R) return;
    this.reactions.push({ ...R, t: 0 });
    if (R.sweep) this.sweep = 0;
    if (R.signal) this.signal = Math.max(this.signal, R.signal);
    if (kind === 'discovery') {
      this.sacc.x = rand(-0.5, 0.5);
      this.sacc.y = rand(-0.2, 0.1);
      this.sacc.next = this.time + 0.9;
    }
  }

  /**
   * Direct her gaze at something on screen, e.g. a sweep moving across a dial.
   * x, y in gaze units (-1 left/up .. 1 right/down; ~±0.6 reads naturally).
   * Call it every frame while it applies; it lapses `holdS` after the last call.
   */
  lookAt(x, y = 0, holdS = 0.5) {
    this.look = { x: clamp(x, -1, 1), y: clamp(y, -1, 1), until: this.time + holdS };
  }

  setLink(ok) {
    if (ok && !this.linkOk) this.signal = 0.6;
    if (!ok && this.linkOk) this.speak('');
    this.linkOk = ok;
  }

  _scheduleBlink(delay) { this.blink.next = this.time + delay; }

  _blinkAmount() {
    const b = this.blink;
    if (b.start < 0) return 0;
    const sp = clamp(this.preset.blinkSpeed, 0.25, 2);
    const close = 0.092 / sp, hold = 0.044 / sp, open = 0.172 / sp;
    const t = this.time - b.start;
    if (t <= 0) return 0; // the gap before the second blink
    const ease = x => x * x * (3 - 2 * x);
    if (t < close) return ease(t / close);
    if (t < close + hold) return 1;
    if (t < close + hold + open) return 1 - ease((t - close - hold) / open);
    if (b.double) {
      b.double = false;
      b.start = this.time + 0.095;
      return 0;
    }
    b.start = -1;
    return 0;
  }

  _speechStep(dt) {
    const s = this.speech;
    // Integrate up to each boundary. A long frame can cross several shapes.
    while (dt > 0) {
      const shape = s.done ? LIP_SHAPES.rest : s.track[s.i];
      const h = s.done ? dt : Math.min(dt, shape[4] - s.acc);
      [this.mouth.t, this.round.t, this.spread.t, this.contact.t] = shape;
      springStep(this.mouth, shape[3] ? 58 : OMEGA.talk, h);
      springStep(this.round, 30, h);
      springStep(this.spread, 32, h);
      springStep(this.contact, 54, h);
      dt -= h;
      if (s.done) break;
      s.acc += h;
      if (s.acc >= shape[4] - 1e-9) {
        s.acc = 0;
        s.done = ++s.i >= s.track.length;
      }
    }
  }

  settle() {
    for (const s of Object.values(this.springs)) { s.x = s.t; s.v = 0; }
    this.open = 1;
    this.signal = 0;
    this.sweep = -1;
  }

  update(dtRaw) {
    if (this.still) return this._stillFrame();
    const dt = clamp(dtRaw, 0, 0.20);
    this.time += dt;
    const P = this.preset;

    for (const [k, grp] of Object.entries(PARAMS)) springStep(this.springs[k], OMEGA[grp], dt);
    const S = (k) => this.springs[k].x;

    // reactions (fast attack, smooth release)
    const add = {};
    this.reactions = this.reactions.filter((r) => {
      r.t += dt;
      const env = Math.max(0, Math.min(1, r.t / 0.2) * (1 - Math.max(0, (r.t - r.dur * 0.35) / (r.dur * 0.65))));
      for (const [k, v] of Object.entries(r)) if (typeof v === 'number' && k !== 'dur' && k !== 't') add[k] = (add[k] || 0) + v * env;
      return r.t < r.dur;
    });
    if (this.gesture) {
      const {kind, start, stop} = this.gesture;
      const t = this.time - start;
      const weight = stop == null ? 1 : Math.max(0, 1-(this.time-stop)/.15);
      if (t >= GESTURES[kind] || !weight) this.gesture = null;
      else {
        for (const [key, value] of Object.entries(gesturePose(kind, t))) {
          add[key] = (add[key] || 0) + value * weight;
        }
      }
    }
    const A = (k) => add[k] || 0;

    // breathing + heartbeat (60 BPM neutral, 30 BPM sleepy)
    this.breathPhase += dt * Math.PI * 2 * P.breathRate;
    const breath = (Math.sin(this.breathPhase) + 0.22 * Math.sin(this.breathPhase * 2 - 0.6)) * P.breathAmp;
    this.beatPhase = (this.beatPhase + dt * P.pulseRate) % 1;
    const beat = heartbeat(this.beatPhase);

    // slow organic sway scaled by energy
    const tt = this.time, e = P.energy;
    const swayYaw = (Math.sin(tt * 0.31) * 0.6 + Math.sin(tt * 0.73 + 1.3) * 0.4) * 0.09 * e;
    const swayRoll = (Math.sin(tt * 0.23 + 2.1) * 0.6 + Math.sin(tt * 0.57) * 0.4) * 0.018 * e;
    const swayPitch = Math.sin(tt * 0.19 + 0.7) * 0.07 * e;

    // saccades
    if (this.time >= this.sacc.next) {
      const glance = Math.random() < 0.18 * P.saccade;
      const r = (glance ? 0.37 : 0.09) * clamp(P.saccade, 0, 1);
      this.sacc.x = rand(-r, r);
      this.sacc.y = rand(-r * 0.5, r * 0.5);
      this.sacc.next = this.time + (glance ? rand(0.6, 1.4) : rand(0.5, 2.6) / Math.max(0.3, P.saccade));
    }
    const look = this.look && this.time < this.look.until ? this.look : null;
    const saccW = look ? 0.3 : 1;                  // fixations stay small while she watches something
    this.springs.gazeX.t = (look ? look.x : P.gazeX + (this.offsets.gazeX || 0)) + this.sacc.x * saccW;
    this.springs.gazeY.t = (look ? look.y : P.gazeY + (this.offsets.gazeY || 0)) + this.sacc.y * saccW;
    this.lookYaw.t = look ? look.x * 0.18 : 0;
    springStep(this.lookYaw, OMEGA.head, dt);

    // blinks
    if (this.blink.start < 0 && this.time >= this.blink.next) {
      this.lastBlink = this.blink.start = this.time;
      this.blink.double = Math.random() < 0.14;
      this.blink.next = this.time + rand(P.blinkMin, P.blinkMax);
    }
    const blink = this._blinkAmount();

    this._speechStep(dt);
    const contact = clamp(this.contact.x, 0, 1);

    // codec open, signal, glyph sweep
    if (this.opening) {
      this.open = Math.min(1, this.open + dt * 2.2);
      if (this.open >= 1) this.opening = false;
    }
    if (!this.linkOk) this.signal = Math.max(this.signal, 0.32 + 0.1 * Math.sin(tt * 7));
    else this.signal = Math.max(0, this.signal - dt * (this.opening ? 0.6 : 1.6));
    let sweepPos = -1, sweepStrength = 0;
    if (this.sweep >= 0) {
      this.sweep += dt / 0.75;
      sweepPos = -0.1 + 1.25 * this.sweep;
      sweepStrength = 1 - Math.max(0, this.sweep - 0.8) * 5;
      if (this.sweep >= 1) this.sweep = -1;
    }

    const flowSpeed = S('flowSpeed') + A('flowSpeed');
    this.flowPhase += dt * 6 * flowSpeed;
    this.rainPhase += dt * (0.6 + 0.25 * flowSpeed);
    this.conduitPhase += dt * (0.8 + 0.6 * flowSpeed);

    // micro-glitches (frustrated) and conduit flicker (broken)
    const micro = P.microGlitch && Math.random() < 0.035 ? rand(0.1, 0.3) : 0;
    const spike = S('glitch') > 0.3 && Math.random() < 0.04 ? rand(0.2, 0.6) : 0;
    const flicker = P.flicker ? (Math.random() < 0.25 ? rand(-0.6, 1.8) : 0) : 0;
    const strobe = P.strobe ? 1 - P.strobe * (Math.sin(tt * Math.PI * 2 * 3.2) > 0.2 ? 0 : 0.55) : 1;

    const gy = clamp(S('gazeY'), -1, 1);
    const baseLid = clamp(S('lid') + gy * 0.17 - A('wide') * 0.1 + S('squint') * 0.12, 0, 1);
    const lid = baseLid + (1 - baseLid) * blink;
    const asym = S('lidAsym') * (1 - blink);

    return {
      time: this.time,
      browRaise: S('browRaise') + A('browRaise'),
      browInner: S('browInner') + A('browInner'),
      browAsym: S('browAsym') + A('browAsym'),
      twitch: A('twitch'),
      lidR: clamp(lid + asym + (1 - lid - asym) * A('lidR'), 0, 1),
      lidL: clamp(lid - asym + (1 - lid + asym) * A('lidL'), 0, 1),
      wide: S('wide') + A('wide'),
      squint: S('squint') + A('squint'),
      smile: S('smile') + A('smile'),
      smileAsym: S('smileAsym') + A('smileAsym'),
      mouthOpen: clamp(S('mouthOpen') + Math.max(this.mouth.x, A('open')), 0, 1) * (1 - contact),
      round: Math.max(this.round.x, A('round')), spread: this.spread.x, contact,
      gazeX: clamp(S('gazeX'), -1, 1),
      gazeY: gy,
      roll: S('roll') + swayRoll + A('roll'),
      yaw: S('yaw') + swayYaw + this.lookYaw.x,
      pitch: S('pitch') + swayPitch + A('pitch'),
      zoom: S('zoom'),
      breath: breath + A('breath'),
      glow: Math.max(0, (S('glow') + A('glow')) * (0.88 + 0.12 * beat)),
      flowPhase: this.flowPhase,
      flowDir: S('flowDir'),
      tears: S('tears'),
      glyph: clamp(S('glyph') + (this.linkOk ? 0 : 0.3), 0, 1),
      sweepPos,
      sweepStrength,
      reticle: S('reticle') + A('reticle'),
      reticleScale: S('reticleScale') + A('reticleScale'),
      reticleDouble: clamp(S('reticleDouble') + A('reticleDouble'), 0, 1),
      pulse: beat,
      conduit: Math.max(0, S('conduit') * (0.85 + 0.15 * beat) + flicker * S('conduit')),
      conduitPhase: this.conduitPhase,
      conduitFlash: A('conduitFlash'),
      bloom: S('bloom') + A('bloom'),
      glitch: clamp(S('glitch') + A('glitch') + spike + micro, 0, 1),
      signal: this.signal,
      aberration: S('aberration'),
      dither: S('dither'),
      brightness: S('brightness') * strobe,
      open: this.open,
      rainPhase: this.rainPhase,
      grain: S('grain'),
      tintR: S('tintR'), tintG: S('tintG'), tintB: S('tintB'),
    };
  }

  /** Deterministic pose for the current mood: no idle motion or blinks. */
  _stillFrame() {
    this.settle();
    const S = (k) => this.springs[k].x;
    const lid = this.forceLid ?? clamp(S('lid') + S('gazeY') * 0.17 + S('squint') * 0.12, 0, 1);
    return {
      time: 1.0, browRaise: S('browRaise'), browInner: S('browInner'), browAsym: S('browAsym'),
      lidR: clamp(lid + S('lidAsym'), 0, 1), lidL: clamp(lid - S('lidAsym'), 0, 1),
      wide: S('wide'), squint: S('squint'), smile: S('smile'), smileAsym: S('smileAsym'),
      round: 0, spread: 0, contact: 0,
      twitch: 0,
      mouthOpen: clamp(S('mouthOpen') + (this.forceOpen || 0), 0, 1), gazeX: S('gazeX'), gazeY: S('gazeY'),
      roll: S('roll') + (this.forcePose ? this.forcePose[0] : 0),
      yaw: S('yaw') + (this.forcePose ? this.forcePose[1] : 0),
      pitch: S('pitch') + (this.forcePose ? this.forcePose[2] : 0),
      zoom: S('zoom'), breath: 0,
      glow: S('glow'), flowPhase: 3.0, flowDir: S('flowDir'), tears: S('tears'),
      glyph: S('glyph'), sweepPos: -1, sweepStrength: 0,
      reticle: S('reticle'), reticleScale: S('reticleScale'), reticleDouble: S('reticleDouble'), pulse: 0.5,
      conduit: S('conduit'), conduitPhase: 2.0, conduitFlash: 0, bloom: S('bloom'),
      glitch: S('glitch'), signal: 0, aberration: S('aberration'), dither: S('dither'),
      brightness: S('brightness'), open: 1, rainPhase: 20, grain: S('grain'),
      tintR: S('tintR'), tintG: S('tintG'), tintB: S('tintB'),
    };
  }
}

window.KaiaAnimator = KaiaAnimator;
