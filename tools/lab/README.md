# Her own small computer

Kaia can have a Raspberry Pi of her own: once a night, after her dreams, she sits down at it, does a few things
and leaves herself a note. `utils/core/kaia_lab.py` is the night; this folder is the Pi's side.

> **Status, 23 December 2026: written, not running.** The Pis are ordered and have not arrived. It has been tried
> only against a stand-in with the real model, never on a real board, and `lab.enabled` is off. Her nights can be read
> on the HER PI tab of KAIA // OPS once there are any. What comes after
> it runs is in the [roadmap](../../docs/ROADMAP.md#her-own-computer-the-pi-cluster).

| File | What it is |
|:--|:--|
| `lab_run.py` | The only program her key can start. Takes one request, does one thing, answers, logs it |
| `setup_node.sh` | Makes the account on the Pi: her key, her limits, no network |

## What keeps it safe

- **It is a separate machine,** and her account on it has no password, no admin rights and no network.
- **The level lives on the Pi,** in a file she can't write: 0 is looking, 1 is making (files in one folder, and her
  own Python programs, each with a time, memory and output limit). There is no shell at either level.
- **Nobody's words reach it.** The prompts hold her persona, her own notes and files, the menu, the Pi's answers and
  which sets and stations her week had. Never add a conversation, a name or a knowledge-base passage: whoever could
  put text there could type through her.
- **The Pi holds nothing of value:** no token, no log, no copy of her memory.

## Setting one up

On the desktop, make a key for her alone and copy this folder over (`node4` is the Pi):

```bash
ssh-keygen -t ed25519 -N '' -C kaia-lab -f ~/.ssh/kaia_lab
scp -r tools/lab node4:
```

On the Pi, with the contents of `~/.ssh/kaia_lab.pub` from the desktop. The last number is the level: at 1 she
can make things, at 0 she can only look, and every night would be the same:

```bash
cd lab && sudo ./setup_node.sh "ssh-ed25519 AAAA... kaia-lab" 1
sudo reboot
```

Back on the desktop, this should answer with what she may do:

```bash
echo '{"do": "menu"}' | ssh -i ~/.ssh/kaia_lab -o IdentitiesOnly=yes kaia@10.0.0.14
```

Then set `lab.enabled: true` and `lab.host` in `config/kaia.yaml` and restart her.

## Afterwards

| To | Do |
|:--|:--|
| Read a night | `memory/lab/sessions.jsonl`: each choice, each answer, her note |
| Read the Pi's own record | `sudo journalctl -t kaia-lab` on the Pi |
| Change her level | `echo 0 \| sudo tee /etc/kaia-lab/level` on the Pi (0 looking, 1 making) |
| Stop it | `lab.enabled: false`, or unplug the Pi: she notices nobody's home and gets on with the night |
| Start over | Empty `/home/kaia` on the Pi, or write the card again |
