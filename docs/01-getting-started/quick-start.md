# Quick Start Guide

Get Kaia up and running in 5 minutes.

## Prerequisites Check

Before starting, ensure you have:
- ✅ Linux system
- ✅ Python 3.12
- ✅ NVIDIA GPU with 12 GB of VRAM
- ✅ Discord bot token
- ✅ About 10 GB free disk space for the models

**Don't have these?** → [Full Installation Guide](installation.md)

---

## 1-Minute Setup

```bash
# Clone
git clone https://github.com/Ekco-S64QTN6/Kaiacord.git && cd Kaiacord

# Install Python deps
python3 -m venv venv
venv/bin/pip install -r requirements.txt -c requirements.lock

# Pull AI models (this takes time!)
ollama pull gemma3:12b
ollama pull nomic-embed-text
ollama cp nomic-embed-text nomic-embed-text-cpu

# Configure: set DISCORD_TOKEN
cp .env.example .env

# Launch!
venv/bin/python3 Kaiacord.py
```

---

## Verify It Works

### Test 1: Health Check
```bash
venv/bin/python3 tools/maintenance/health_check.py
```

Expected: All ✅ green checks

### Test 2: Discord Interaction
In Discord:
```
kaia
```

Expected: a short, casual greeting asking what's up.

### Test 3: Chat
```
@kaia what's Python?
```

Expected: Concise, lowercase response about Python

---

## Common First-Run Issues

### Issue: "Ollama not found"
```bash
# Install Ollama
curl -fsSL https://ollama.com/install.sh | sh

# Start service
sudo systemctl start ollama
```

### Issue: "GPU not detected"
```bash
# Check GPU
nvidia-smi

# If missing, install drivers
sudo ubuntu-drivers autoinstall  # Ubuntu
sudo pacman -S nvidia nvidia-utils  # Arch
```

### Issue: "Discord token invalid"
1. Go to [Discord Developer Portal](https://discord.com/developers/applications)
2. Create application → Bot → Copy token
3. Update `.env` with **full token**

### Issue: "Shard ID None is requesting privileged intents"
Kaia needs access to message content and server members to function correctly.
1. Go to [Discord Developer Portal](https://discord.com/developers/applications)
2. Select your application → Go to the **Bot** tab
3. Scroll down to **Privileged Gateway Intents**
4. Toggle ON **Server Members Intent** and **Message Content Intent** (Presence is not used)
5. Save changes and restart the bot

---

## Next Steps

### Learn the Basics
- **[Command Reference](../02-user-guide/commands.md)** — All available commands
- **[Dashboard Guide](../02-user-guide/dashboard.md)** — Understanding the curses UI

### Try Features
- **Art**: `!art` for an Electric Sheep fractal flame
- **RPG**: `!rpg` to play the Aethelgard TTRPG
- **News**: `!news technology`
- **Social**: Set up [Bluesky & X](../02-user-guide/social-media.md) cross-posting

### Customize
- **Persona**: Edit `knowledge_base/kaia_persona.md`
- **Knowledge Base**: Add books with `tools/maintenance/ebook_to_kb_md.py`, or hand her a page with `!download <url>` ([how](../02-user-guide/configuration.md#adding-books-and-documents))
- **Settings**: Edit `config/kaia.yaml`

---

## Cheatsheet

| Command | Action |
|:--------|:-------|
| `@kaia [question]` | Ask anything |
| `!scores` | Gamified memory analytics & affinity leaderboards |
| `!art` | An Electric Sheep fractal flame |
| `!rpg` | Open the TTRPG HUD |
| `!news [category]` | Get news briefs |
