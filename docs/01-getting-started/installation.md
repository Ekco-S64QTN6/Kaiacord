# Installation

The full setup for Kaiacord, including the optional hardware. For the shortest path to a first
launch, see [Quick start](quick-start.md).

## Prerequisites

### Required

- **Operating system:** Linux (Ubuntu 20.04+, Debian 11+, Arch or similar).
- **Python:** 3.12, in the project's venv. `Kaiacord.py` re-launches itself in it.
- **GPU:** NVIDIA with 12 GB of VRAM (RTX 3060 or better). `gemma3:12b` takes about 9.5 GiB at
  the default 16,384-token context, and the desktop needs its share of the rest; an 8 GB card
  cannot hold it.
- **Disk:** about 10 GB for the models, plus about 3 GB for the radio assets.
- **RAM:** 16 GB or more (32 GB recommended).
- **Discord:** a bot token from the [developer portal](https://discord.com/developers/applications).

### Optional

- **An SSD** for faster model loading.
- **ffmpeg and pactl** for `!music` and live radio in voice.
  `tools/maintenance/fetch_music_assets.py` and `fetch_radio_assets.py` fetch Strudel, kiwiclient
  and faster-whisper.
- **An RTL-SDR dongle** and the `rtl-sdr` package (librtlsdr, `rtl_fm`) for the local `!scanner`.
  Name your local repeaters and nets under `radio.local` in `kaia.yaml`.

---

## Step 1: System Dependencies

### Ubuntu/Debian
```bash
sudo apt update
sudo apt install python3 python3-pip python3-venv git
```

### Arch Linux
```bash
sudo pacman -S python python-pip git
```

---

## Step 2: Install Ollama

Ollama serves every model the bot uses.

```bash
# Download and install
curl -fsSL https://ollama.com/install.sh | sh

# Verify installation
ollama --version

# Start Ollama service
sudo systemctl start ollama
sudo systemctl enable ollama  # Auto-start on boot
```

---

## Step 3: Clone Repository

```bash
git clone https://github.com/Ekco-S64QTN6/Kaiacord.git
cd Kaiacord
```

---

## Step 4: Python Environment

```bash
# Create virtual environment
python3 -m venv venv

# Activate virtual environment
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt -c requirements.lock
```

`discord.py` 2.7 and `davey` are required, not optional: Discord refuses any voice connection
without its DAVE end-to-end encryption, which older discord.py lacks. `davey` stays below 0.2:
with discord.py 2.7.1, 0.2 joins and plays but nobody hears it. `PyNaCl` is installed explicitly
at 1.6.2 or newer. Do not add discord.py's `[voice]` extra: its metadata caps PyNaCl below 1.6, so
the voice dependencies are listed separately in `requirements.txt`.

---

## Step 5: Pull AI Models

**About 9 GB to download.**

```bash
# Chat, narration and vision (~9.5 GiB of VRAM once loaded)
ollama pull gemma3:12b

# Embedding model (runs on CPU), under the name the bot asks for
ollama pull nomic-embed-text
ollama cp nomic-embed-text nomic-embed-text-cpu
```

`nomic-embed-text-cpu` is a local name, not a tag in Ollama's library: pulling it directly fails.

These two are all the bot needs. Her persona fine-tune, `kaia-lora`, is Gemma 4 12B trained on
your own logs ([Fine-tuning](../03-architecture/fine-tuning.md)); it writes her replies only when
`models.replies` names it, and without it she runs on `gemma3:12b` alone.

---

## Step 6: Configuration

### Secrets (`.env`)

```bash
cp .env.example .env
# set DISCORD_TOKEN; everything else is optional
```

`NASA_API_KEY` lifts `!nasa` and `!earth` off NASA's shared demo key. Bluesky, X and Twitch each
need their credentials **and** their `enabled` flag in `config/kaia.yaml`. Twitch also needs one
sign-in: `venv/bin/python3 tools/maintenance/twitch_login.py` (see
[Social](../02-user-guide/social-media.md)).

### Settings (`config/kaia.yaml`)

`config/kaia.yaml` holds only the settings you change; everything else comes from
`config/default_config.yaml`, where every option is documented. Do not copy the whole default
file. [Configuration](../02-user-guide/configuration.md) covers the common settings.

---

## Step 7: Verify Installation

```bash
venv/bin/python3 tools/maintenance/health_check.py
```

It prints one line per check (the venv and packages, the GPU, Ollama and each model, the Discord
token, the knowledge base, directory permissions) with ✅ or ❌, then any warnings and errors. Fix
every ❌ before the first run.

---

## Step 8: First Run

```bash
venv/bin/python3 Kaiacord.py            # with the terminal dashboard
venv/bin/python3 Kaiacord.py --no-gui   # headless
```

The first boot loads `gemma3:12b` onto the GPU, comes online, then indexes the knowledge base in
the background. The first full index of a large corpus takes a while on the CPU.

---

## Step 9: Test in Discord

In your Discord server, say `kaia` or `status`: she answers with a short, casual word about her
day. `!help` lists the commands.

---

## Troubleshooting Installation

### Ollama Not Found
```bash
# Check if Ollama is running
ollama list

# If not, start the service
sudo systemctl start ollama
```

### GPU Not Detected
```bash
# Check NVIDIA driver
nvidia-smi

# If not installed, install NVIDIA drivers
sudo ubuntu-drivers autoinstall  # Ubuntu
sudo pacman -S nvidia nvidia-utils  # Arch
```

### Module Import Errors
```bash
# Run with the venv's interpreter, not the system one
venv/bin/python3 tools/maintenance/health_check.py

# Reinstall dependencies into the venv
venv/bin/pip install -r requirements.txt -c requirements.lock --force-reinstall
```

A package installed with the system `pip` lands outside the venv and fixes nothing; a
`No module named …` deep inside a subsystem usually means the wrong interpreter.

### Models Not Loading
```bash
# Verify models are pulled
ollama list

# Re-pull if needed
ollama pull gemma3:12b
```

---

## Next Steps

1. **[Quick Start Guide](quick-start.md)**
2. **Configuration** ([../config/kaia.yaml](../../config/kaia.yaml))
3. **Command Reference** ([../02-user-guide/commands.md](../02-user-guide/commands.md))

---

## Running as a service

The bot runs best as a **user** service: `!music` drives a headed Chromium and a PipeWire sink,
which need the desktop session, and a user unit gets both. Create
`~/.config/systemd/user/kaiacord.service`:

```ini
[Unit]
Description=Kaia (Kaiacord)
After=graphical-session.target pipewire.service

[Service]
Type=simple
WorkingDirectory=%h/Kaiacord
Environment=KAIA_DASHBOARD=simple
Environment=PYTHONUNBUFFERED=1
Environment=VIRTUAL_ENV=%h/Kaiacord/venv
# The venv's bin first on PATH, for the programs she starts as well as for her.
ExecStart=/bin/bash -c 'export PATH="$${VIRTUAL_ENV}/bin:$${PATH}"; exec "$${VIRTUAL_ENV}/bin/python3" Kaiacord.py'
# SIGTERM to her process only: she stops her own children and saves her state.
KillMode=mixed
KillSignal=SIGTERM
TimeoutStopSec=90
Restart=no

[Install]
WantedBy=graphical-session.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now kaiacord
systemctl --user status kaiacord
journalctl --user -u kaiacord -f        # the service's output; the bot's own log is logs/kaiacord.log
```

`KAIA_DASHBOARD=simple` replaces the curses dashboard, which needs a terminal. Docker is not
supported: the bot needs direct access to the GPU through Ollama.

---

## Uninstallation

```bash
# Stop the bot (Ctrl+C in its terminal, or the service)
systemctl --user disable --now kaiacord

# Remove repository
cd ..
rm -rf Kaiacord

# Remove Ollama (optional)
sudo systemctl stop ollama
sudo systemctl disable ollama
sudo rm /usr/local/bin/ollama
```

---

Next: [Quick start](quick-start.md).
