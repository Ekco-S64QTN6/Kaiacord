#!/usr/bin/env python3
"""Write memory/kaia_self_model.md now, outside the bot.

The same sources, prompt and cleaning as the nightly refresh and `!selfmodel`
(utils/core/self_model.py). While the bot is running, use `!selfmodel`: it queues
behind her own generations, and this does not.

    venv/bin/python3 tools/development/generate_self_model.py
    venv/bin/python3 tools/development/generate_self_model.py --dry-run
"""
import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUTPUT = ROOT / "memory" / "kaia_self_model.md"
PERSONA = ROOT / "knowledge_base" / "kaia_persona.md"


async def generate(days: int = 60, dry_run: bool = False) -> bool:
    import ollama
    from utils.core import self_model
    from utils.core.atomic_write import write_atomic
    from utils.infrastructure.gpu.gpu_manager import chat_options, voice_sampling
    from utils.infrastructure.system.yaml_config import config

    if not PERSONA.exists():
        print(f"persona not found: {PERSONA}", file=sys.stderr)
        return False
    logs = self_model.gather_logs(ROOT / "knowledge_base" / "user_logs", days=days)
    dreams = self_model.gather_dreams(ROOT / "knowledge_base" / "kaia_dreams")
    stream = self_model.gather_stream(ROOT / "memory" / "identity_stream.md")
    if not (logs or dreams or stream):
        print("no logs, dreams or identity stream to write from", file=sys.stderr)
        return False
    prompt = self_model.build_prompt(PERSONA.read_text(encoding="utf-8").strip(), logs, dreams, stream)
    print(f"{len(prompt):,} characters of prompt; asking {config.chat_model}...", flush=True)

    response = await asyncio.wait_for(ollama.AsyncClient().chat(
        model=config.chat_model,
        messages=[{"role": "system", "content": self_model.SYSTEM}, {"role": "user", "content": prompt}],
        options=chat_options(temperature=0.8, num_predict=800, **voice_sampling()),
        keep_alive=-1,
    ), timeout=300)
    text = self_model.clean(response["message"]["content"])
    if len(text) < 100:
        print(f"draft too short ({len(text)} characters): {text}", file=sys.stderr)
        return False
    if dry_run:
        print(text)
        return True
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(OUTPUT, f"<!-- Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')} -->\n{text}")
    print(f"wrote {OUTPUT} ({len(text):,} characters)")
    return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Generate Kaia's self-model from her own conversations and dreams.")
    ap.add_argument("--dry-run", action="store_true", help="print the draft, save nothing")
    ap.add_argument("--days", type=int, default=60, help="days of interaction logs to read (default 60)")
    args = ap.parse_args()
    try:
        ok = asyncio.run(generate(days=args.days, dry_run=args.dry_run))
    except KeyboardInterrupt:
        ok = False
    except Exception as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        ok = False
    sys.exit(0 if ok else 1)
