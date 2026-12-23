# Art (`!art`)

`!art` posts Electric Sheep: real flock genomes, rendered on the CPU by
[flam3](https://github.com/scottdraves/flam3). The commands are in the
[user guide](../02-user-guide/commands.md#-art-art); this page is how it works.

| File | What it does |
|:--|:--|
| `utils/core/kaia_art_intent.py` | What she decides before anything is drawn |
| `utils/core/kaia_sheep.py` | The flock, choosing a sheep, rendering stills, loops and morphs |
| `utils/core/kaia_flock.py` | Her own sheep, breeding, mutation, the votes |
| `utils/core/kaia_art.py` | The Mandelbrot set, and the NumPy renderer used when flam3 or the flock is missing |
| `utils/core/kaia_farm.py` | Frames of a loop or a morph shared out to other machines (off until there are any) |
| `utils/commands/art_handler.py` | The command, the post and its reactions |
| `tools/maintenance/fetch_art_flock.py` | Builds flam3, downloads genomes, checks them |

## From a prompt to a piece

1. **She decides.** `decide()` turns the words, her mood or an attached picture into an `ArtIntent`: a
   palette, symmetry, shapes, a complexity and a title. Her part is one short model call that picks from
   fixed menus and answers in JSON. Python drops anything that is not on a menu, a word list fills what
   she left open, and her mood fills the rest. With no words at all she starts from what has been on her
   mind.
2. **A sheep is chosen.** Complexity picks by the number of transforms, a palette by the hue of the
   genome, and votes weigh what is left. With a chance of `art.breed_chance` she crosses two instead.
3. **It is repainted** if a picture was attached: the piece takes that picture's colours.
4. **It is rendered**: a still, or with `loop` one full rotation as a short video.
5. **She looks at it** and says what she sees. The piece goes into her day's record, as a set does.

An empty intent must draw what the seed always drew, so `--seed N` gives the same piece again.

## Her own flock

Electric Sheep is a genetic algorithm with people as its judges, and so is hers.

- **Breed** crosses two genomes, **mutate** changes one, **morph** turns one sheep into another.
- A child must pass a small, strict test render first: enough of the picture drawn, not blown out, not a
  pale fog, its colour kept. Up to four tries, then she says it did not work.
- Every child that passes is kept as `kaia.<n>` in `memory/art/kaia_flock/`, with its parents, its depth and
  the Electric Sheep it descends from.
- 👍 and 👎 under a post count once per person for the sheep in it (`memory/art/votes.json`). A liked sheep
  is picked and bred more. At two votes down on balance (`CULL_AT`) it is never used again.

## Licences

flam3 (GPL) is built and run as a separate program. The genomes are CC BY-NC 3.0: they stay in
`memory/art/flock/`, which git ignores, and **every post keeps its credit line**, a bred sheep's naming the
Electric Sheep it came from.

## Setup

```bash
venv/bin/python3 tools/maintenance/fetch_art_flock.py --build-flam3 --count 300 --gate
```

Size and quality are the `art:` block of `config/default_config.yaml`. A still takes some ten to
twenty-five seconds on ten cores and a loop about half a minute. The GPU is not used. Raspberry Pis can draw
frames of a loop as well: [the sheep farm](../../tools/farm/README.md), written and waiting for the hardware.
