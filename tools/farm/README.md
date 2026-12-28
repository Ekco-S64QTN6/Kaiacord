# The sheep farm

Electric Sheep was many computers each drawing a few frames of a shared dream. `!art loop` and `!art morph` can
work the same way: other machines draw frames beside the desktop. `utils/core/kaia_farm.py` is the desktop's
side; this folder is a node's.

> **Status, 27 December 2026: one node ready, not running.** Node 1 is set up and passed `check.py` with a real
> sheep. No whole loop has been drawn with it yet, and `art.farm.hosts` is empty, which is off.

| File | What it is |
|:--|:--|
| `farm_run.py` | The only program the farm's key can start: a piece of a sequence in, one frame out |
| `setup_node.sh` | Makes a Pi a node: Debian's flam3, the account and its key |
| `check.py` | Run on the desktop: does each node answer, does it draw the same picture, how long does it take? |

## How it shares the work

- The desktop hands each node one frame at a time and draws from the other end itself. When none is left to
  hand out, it also draws the ones still out, and the first to arrive is used. A slow, broken or unplugged node
  costs nothing but its own frames, and is named in the log.
- A node gets the four steps of the sequence around its frame (66 kB) and sends back a picture (about 600 kB).
- Debian 13 has flam3 3.1.1, the version the desktop runs, so nothing is built on a Pi.
- It runs at the lowest priority on the node, so another job there comes first.

## Setting up a node

Nodes 1 to 3 of the cluster. Node 4 is [Kaia's own](../lab/README.md) and stays out of it: that account has no
network, and the farm would take its processor at night.

On the desktop, make one key for the farm and copy this folder over:

```bash
ssh-keygen -t ed25519 -N '' -C kaia-farm -f ~/.ssh/kaia_farm
scp -r tools/farm node1:
```

On the Pi, with the contents of `~/.ssh/kaia_farm.pub` from the desktop:

```bash
cd farm && sudo ./setup_node.sh "ssh-ed25519 AAAA... kaia-farm"
```

Back on the desktop, with the node's address:

```bash
venv/bin/python3 tools/farm/check.py 10.0.0.11
```

When it says "the same picture", put the address in `config/kaia.yaml` and restart her:

```yaml
art:
  farm:
    hosts: ["10.0.0.11"]
```

The last line of the check is the answer to what the farm is good for. A Pi 3B takes 11 seconds for a frame of a
loop (640 pixels, quality 120) and the desktop half a second, so a loop on request gains little: 47 seconds instead of
49 with one node. A long, fine one drawn overnight is its real job.

## Afterwards

| To | Do |
|:--|:--|
| See who drew what | `grep '\[farm\]' logs/kaiacord.log`; `drawn_by` in the piece's file in `memory/art/` |
| Read a node's own record | `sudo journalctl -t kaia-farm` on the Pi |
| Stop it | `hosts: []`, or unplug the Pi |
