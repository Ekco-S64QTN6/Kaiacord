# Her avatar

The animated Kaia in KAIA//RX (`!scanner dash`) and the DJ booth (`!music booth`) is one engine,
`assets/kaia-avatar/`, served to both pages under `/kaia/`.

**The engine is shared with four other projects:** `KaiaBooth`, `KaiaRX`, `Kaia` (the security agent) and
`Kaiagotchi`. The copies are kept identical, byte for byte. Change it once, copy it to every one of them,
and put anything that belongs to one page in that page.

## What it is

There is no 3D model and no video. It is a flat face rig over one portrait, drawn in WebGL2.

| Part | What it does |
|:--|:--|
| `portraits/<face>/kaia_codec.webp` | The picture: head and neck, background removed |
| `portraits/<face>/kaia_rig.json` | Where her eyes, lids, brows, lips, nose, chin and cheeks are in it |
| `js/kaia-renderer.js`, `kaia-shaders.js` | The drawing: the face is bent around those points, then bloom, data rain, scanlines and the green codec look |
| `js/kaia-animator.js` | The movement: moods, breath, blinks, glances, speech, reactions |
| `js/kaia-codec.js` | Mounts it in a page and passes calls on |

- **Six faces:** `k28`, `k59`, `k60`, `t1`, `t2`, `t3`. Every dashboard shows `t2`, the owner's choice.
  `?face=<name>` on the page's address shows another, and `?face=random` goes through all six before any
  comes round again.
- **Moods blend.** A mood is a set of numbers and every number follows its target on a damped spring, so
  any mood can turn into any other without a jump.
- **Speech has no sound.** `speak(text)` works out lip shapes from the letters, timed in seconds, so it
  looks the same at any frame rate.
- **Blinks close a real lid** over the eye, and her gaze stays inside the socket.
- New portraits are made in `Kaiagotchi` with `tools/kaia_portrait/` (its README has the steps).

## Using it in a page

```js
const codec = await KaiaCodec.mount(element, { assets: "/kaia/portraits", portrait: "t2", maxFps: 30 });
```

| Call | What it does |
|:--|:--|
| `KaiaAnimator.registerMood(name, preset)` | Add a page's own state: only what differs from neutral |
| `codec.setMood(name)` | Move to a state |
| `codec.speak(text)` | Move her lips over a line; the page shows the words itself |
| `codec.react("capture" \| "discovery" \| "alert")` | A short reaction |
| `codec.setLink(ok)` | Show the connection to the page's server as good or lost |
| `codec.animator.lookAt(x, y, holdS)` | Look at a point; call it each frame while it applies |
| `codec.animator.setOffsets({…})` | Small changes on top of the mood, such as a smile |
| `codec.animator.setBehavior({…})` | Pulse, breath and how often her eyes move |

- **KAIA//RX** has a state for each thing the receiver does (idle, no dongle, starting, scanning, rising,
  listening, tuned, live). Her eyes follow the needle, and she reads out the page's own line.
- **The booth** has two, `BoothSet` and `BoothIdle`. Her mood readings move the smile, brows and glow, her
  pulse is the tempo on air, and she looks toward the deck a blend is bringing in.

## Rules

- **Without WebGL2 she is a still picture.** With WebGL drawn in software the booth holds her at 6 frames a
  second, because at 30 she takes the processor from every other canvas.
- **Never measure the page every frame.** The canvas is sized from a `ResizeObserver` only.
- **The file route is closed by default:** `utils/infrastructure/system/kaia_avatar.py` checks each part of
  the path and the file type, and serves nothing outside `assets/kaia-avatar/`.
- `test_kaia_avatar_motion.py` and `test_kaia_avatar_portraits.py` run the real files under Node.
- To look at a change without the bot or a dongle: `venv/bin/python3 tools/maintenance/rx_preview.py`.
