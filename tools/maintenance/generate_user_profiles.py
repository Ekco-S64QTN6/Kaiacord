#!/usr/bin/env python3
"""
Generate / regenerate user profile summaries from interaction logs.
Usage:
    python tools/maintenance/generate_user_profiles.py
    python tools/maintenance/generate_user_profiles.py --user Ekco_177011971818782721
    python tools/maintenance/generate_user_profiles.py --dry-run
"""
import asyncio
import argparse
import re
import os
import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from utils.infrastructure.logging.unified_logging import replace_all_logging
from utils.core.atomic_write import write_atomic

LOG_DIR = Path("knowledge_base/user_logs")

# Resolve chat model dynamically from configuration
try:
    from utils.infrastructure.system.yaml_config import config
    MODEL = config.chat_model
except Exception:
    MODEL = "gemma3:12b"

PROMPT_TEMPLATE = """You are Kaia's memory synthesis engine. Analyze these interaction logs and write my internal, first-person memories of this user.

USER: {username}
LOGS:
{log_content}

Write my memories under these headings (use ## for each):
## Interests & Topics
(What interests me about this user or what topics do we discuss?)
## Communication Style
(How do they communicate with me? Tone, quirks, or patterns I've noticed.)
## Notable Opinions or Beliefs
(What does this user believe or advocate for based on our discussions?)
## Relationship with Me
(How do I feel about this user? As warm, or as mixed, as what we've actually said to each other shows — no more guarded than the logs give me reason to be.)
## QUICK REFERENCE
(A 2-3 sentence internal summary I can use at a glance to remember who they are)

Write entirely from my perspective (first-person singular: "I", "me", "my"). Refer to the user as "{username}". {pronouns}
GROUNDING RULES:
- Do NOT attribute my own persona traits, background, or possessions (such as my vintage-modded robotic cat Pixel, my 20-gallon planted tank, or my workspace) to the user. Pixel is MY robotic cat, not the user's.
- Real users have their own pets (e.g., Ekco has a real tuxedo cat named Lucky; Starkind has real cats named Nala and Marley).

Output ONLY the profile markdown. No preamble, no commentary."""


def display_name(folder: str) -> str:
    """The name a person goes by, from their log folder: "Tenno_Henka_9197…" is
    Tenno Henka. The folder name itself, id and all, was what the profile called
    them — and so, in turn, what she could call them."""
    m = re.match(r"^(.+?)_(\d+)$", folder)
    return (m.group(1) if m else folder).replace("_", " ")


async def generate_profile(user_dir: Path, dry_run: bool = False) -> bool:
    import ollama as _ollama
    username = user_dir.name

    # Gather interaction logs (newest first, cap at ~8000 chars)
    log_files = sorted(user_dir.glob("interactions_*.md"), reverse=True)
    combined = []
    total = 0
    for lf in log_files:
        try:
            text = lf.read_text(encoding="utf-8", errors="replace")
            combined.append(text)
            total += len(text)
            if total >= 8000:
                break
        except Exception:
            continue

    if not combined:
        print(f"  SKIP {username} — no interaction logs found")
        return False

    log_content = "\n\n".join(combined)[:8000]
    from utils.core import pronouns
    prompt = PROMPT_TEMPLATE.format(username=display_name(username), log_content=log_content,
                                    pronouns=pronouns.line([display_name(username)]))

    print(f"  Generating profile for {username}...")
    if dry_run:
        print(f"    [DRY RUN] Would call {MODEL} with {len(prompt)} char prompt")
        return True

    try:
        # Get consistent GPU options to prevent Ollama from reloading/duplicating models
        # The bot's own runner options (num_ctx included): anything else makes
        # Ollama reload the model at another context size.
        from utils.infrastructure.gpu.gpu_manager import chat_options
        options = chat_options(temperature=0.3, num_predict=800)

        client = _ollama.AsyncClient()
        # Through the guard like every other call to the model: the bot runs this
        # from the dream, and outside it a chat turn and a profile ran at once.
        from utils.infrastructure.gpu.gpu_manager import gpu_memory_manager, GPUTaskPriority
        response = await gpu_memory_manager.run_with_gpu_guard(
            model_name=MODEL,
            coro=lambda: client.chat(
                model=MODEL,
                messages=[{"role": "user", "content": prompt}],
                options=options,
                keep_alive=-1,
            ),
            task_id=f"profile_{user_dir.name[:24]}",
            priority=GPUTaskPriority.BACKGROUND,
        )
        profile_text = response["message"]["content"].strip()

        # What replaces a person's profile is injected into replies about them:
        # an empty or refusal-shaped reply must not replace a good one.
        why = unusable_profile(profile_text)
        if why:
            print(f"  ✘ {username}: model reply not used ({why}); profile kept")
            return False

        profile_path = user_dir / "user_profile.md"
        header = (
            f"---\ngenerated: {datetime.now().isoformat()}\n"
            f"source: generate_user_profiles.py\n"
            f"---\n\n"
            f"# INTERNAL MEMORY: {display_name(username)}\n\n"
        )
        write_atomic(profile_path, header + profile_text)
        print(f"  ✔ Wrote {profile_path}")
        return True
    except Exception as e:
        # Logged, not only printed: inside the bot stdout reaches nobody, and a
        # write that failed every night for a week went unseen.
        print(f"  ✘ Failed for {username}: {e}")
        try:
            from utils.infrastructure.logging.kaia_logger import log_warning
            log_warning(f"[profiles] {username}: profile not written: {type(e).__name__}: {e}")
        except Exception:
            pass
        return False


def unusable_profile(text: str) -> str:
    """Why a generated profile is not fit to replace the one on disk, or "".

    The prompt asks for five `##` sections of first-person notes; a refusal, an
    apology or a one-line reply has neither the sections nor the length.
    """
    if len(text.split()) < 60:
        return f"only {len(text.split())} words"
    headings = len(re.findall(r"^#{2,3} ", text, re.M))
    if headings < 3:
        return f"{headings} section heading(s)"
    return ""


async def main():
    parser = argparse.ArgumentParser(description="Regenerate user profiles from interaction logs")
    parser.add_argument("--user", help="Only process this user directory name")
    parser.add_argument("--dry-run", action="store_true", help="Preview only, no files written")
    args = parser.parse_args()

    if not LOG_DIR.exists():
        print(f"ERROR: {LOG_DIR} not found. Run from project root.")
        sys.exit(1)

    user_dirs = [d for d in sorted(LOG_DIR.iterdir()) if d.is_dir()]
    if args.user:
        user_dirs = [d for d in user_dirs if args.user.lower() in d.name.lower()]
        if not user_dirs:
            print(f"No user directory matching '{args.user}' found.")
            sys.exit(1)

    print(f"Found {len(user_dirs)} user directories.")
    if args.dry_run:
        print("DRY RUN — no files will be written.\n")

    ok = fail = skip = 0
    for d in user_dirs:
        result = await generate_profile(d, dry_run=args.dry_run)
        if result is True:
            ok += 1
        elif result is False:
            # distinguish skip vs fail by checking log existence
            if any(d.glob("interactions_*.md")):
                fail += 1
            else:
                skip += 1

    print(f"\nDone. ✔ {ok} generated  ✘ {fail} failed  — {skip} skipped (no logs)")

if __name__ == "__main__":
    # Only when run as a script. The live bot imports `generate_profile` from
    # here during the nightly profile refresh, and at import scope this call
    # re-ran inside the running process: it emits the "Unified logging system
    # initialized" marker that §9 tells you to segment the log by, and strips
    # every handler off the root logger while re-hijacking stdout and stderr.
    # Six of twenty-three markers in one log were this, not a boot.
    replace_all_logging()
    asyncio.run(main())
