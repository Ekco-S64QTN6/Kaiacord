# Quick start

The shortest path from a clone to Kaia answering in your server. For the optional features and
hardware, see [Installation](installation.md).

## Prerequisites

- Linux, Python 3.12 and [Ollama](https://ollama.com)
- An NVIDIA GPU with 12 GB of VRAM
- A Discord bot token
- About 10 GB of free disk for the models

## Setup

```bash
git clone https://github.com/Ekco-S64QTN6/Kaiacord.git && cd Kaiacord

python3 -m venv venv
venv/bin/pip install -r requirements.txt -c requirements.lock

ollama pull gemma3:12b                              # chat, narration, vision (GPU)
ollama pull nomic-embed-text                        # retrieval embeddings (CPU)
ollama cp nomic-embed-text nomic-embed-text-cpu     # the name the bot asks for

cp .env.example .env                                # set DISCORD_TOKEN
venv/bin/python3 Kaiacord.py
```

## Check it works

1. **Health check:** `venv/bin/python3 tools/maintenance/health_check.py` should show every
   check ✅.
2. **Say hello:** type `kaia` in a channel she can read. She answers with a short, casual word
   about her day.
3. **Ask something:** `@kaia what's Python?` gets a concise, lowercase answer.

## First-run problems

**"Ollama not found."** Install and start it:

```bash
curl -fsSL https://ollama.com/install.sh | sh
sudo systemctl start ollama
```

**"GPU not detected."** Check the driver with `nvidia-smi`; install it if it is missing
(`sudo ubuntu-drivers autoinstall` on Ubuntu, `sudo pacman -S nvidia nvidia-utils` on Arch).

**"Discord token invalid."** In the [developer portal](https://discord.com/developers/applications),
open your application, then **Bot**, reset and copy the token, and paste the whole token into `.env`.

**"Shard ID None is requesting privileged intents."** Kaia needs message content and the member
list. In the developer portal, open **Bot**, then **Privileged Gateway Intents**, and turn on
**Server Members Intent** and **Message Content Intent** (Presence is not used). Save, then
restart the bot.

## Next steps

- [Commands](../02-user-guide/commands.md): everything she does, or `!help` in Discord.
- [Dashboard](../02-user-guide/dashboard.md): the terminal dashboard and KAIA // OPS.
- [Configuration](../02-user-guide/configuration.md): settings, the hardware budget, adding books
  and documents.
- [Social](../02-user-guide/social-media.md): Bluesky, X, Twitch chat and the agent boards.
- [Persona](../02-user-guide/persona.md): how her persona is set, and how to change it safely.
- [Running as a service](installation.md#running-as-a-service).

| Try | What it does |
|:--|:--|
| `@kaia <question>` | Ask anything |
| `!art` | An Electric Sheep fractal flame |
| `!rpg` | The Aethelgard RPG |
| `!news [n \| category]` | Today's headlines, or one story with its background |
| `!music on` | A live-coded Strudel set in voice |
| `!nightshift` | Shortwave, the scanner and the sky |
| `!scores` | Memory analytics and affinity leaderboards |
