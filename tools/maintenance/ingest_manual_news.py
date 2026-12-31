#!/usr/bin/env python3
"""
Manual News Ingestion for Kaia
Converts manual news briefs into Kaia's standard format.
- Searches in ./news/, ./knowledge_base/news/daily/, and ./knowledge_base/news/weekly/
- Renames daily formats to 'news_brief_YYYYMMDD.md'
- Renames weekly formats to 'weekly_summary_YYYYMMDD.md'
- Normalizes headers to '## CATEGORY_NAME' for NewsManager compatibility
- Generates summaries using Ollama (gemma3:12b)
- Triggers RAG reindex

Dry run by default: prints what it would change. --apply writes, renames,
deletes and summarises. A brief that differs from the one already filed for its
day is left alone unless --replace is given, which keeps the old one.
"""

import argparse
import os
import re
import datetime
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import ollama

from utils.core.atomic_write import write_atomic
from utils.core.frontmatter import parse_frontmatter

KNOWLEDGE_DIR_DAILY = Path("./knowledge_base/news/daily")
KNOWLEDGE_DIR_WEEKLY = Path("./knowledge_base/news/weekly")

#: Briefs that were replaced; a folder that opens with an underscore is not indexed.
REPLACED_DIR = Path("./knowledge_base/news/_replaced")

_HEADER_RE = re.compile(r'^([A-Z][A-Z0-9_ ]{3,30})$')


def normalize(content, is_weekly, target_date):
    """The brief with its title line and '## CATEGORY' headers in place.
    Frontmatter is kept at the top and the body below it is normalised."""
    front = ""
    if content.startswith("---"):
        try:
            data, body = parse_frontmatter(content)
        except Exception:
            data, body = {}, content
        if data:
            front, content = content[:len(content) - len(body)], body

    lines = content.split('\n')
    normalized_lines = []
    title_pattern = "# NEWS_BRIEF:" if not is_weekly else "# WEEKLY NEWS SUMMARY:"
    if not content.strip().startswith(title_pattern):
        normalized_lines.append(f"{title_pattern} {target_date}")
        normalized_lines.append("")
        # A title written without the '#' is replaced, not kept beneath the new one.
        if content.strip().startswith("WEEKLY_NEWS_BRIEF:") or content.strip().startswith("NEWS_BRIEF:"):
            lines = content.strip().split('\n')[1:]

    for line in lines:
        stripped = line.strip()
        if _HEADER_RE.match(stripped) and not stripped.startswith('#'):
            normalized_lines.append(f"## {stripped}")
        else:
            normalized_lines.append(line.rstrip())
    return front + '\n'.join(normalized_lines)


def _read_brief(file, is_weekly, target_date):
    """What a brief says, normalised, or None (said) when it cannot be read."""
    try:
        text = file.read_text(encoding="utf-8")
        if file.suffix.lower() == ".json":
            data = json.loads(text)
            if isinstance(data, dict):
                header_text = "WEEKLY NEWS SUMMARY" if is_weekly else "NEWS_BRIEF"
                text = f"# {header_text}: {target_date}\n\n" + "".join(
                    f"## {key.upper()}\n{val}\n\n" for key, val in data.items())
            else:
                text = str(data)
    except (OSError, ValueError) as e:
        print(f"❌ Failed to read {file.name}: {type(e).__name__}: {e}")
        return None
    return normalize(text, is_weekly, target_date)


def _find_briefs():
    """{destination: [(file, what it says)]}, the destination's own file among them."""
    search_dirs = [KNOWLEDGE_DIR_DAILY, KNOWLEDGE_DIR_WEEKLY, Path("./news"), Path("./knowledge_base/news")]
    patterns = ("*NEWS_BRIEF: *.md", "news_brief_*.md", "weekly_summary_*.md", "news_*.json", "manual_news_*.md", "*.txt")
    files = dict.fromkeys(f.absolute() for d in search_dirs if d.exists() for p in patterns for f in sorted(d.glob(p)))
    found = {}
    for file in files:
        is_weekly = "WEEKLY" in file.name.upper()
        # Matches YYYY-MM-DD, YYYY.MM.DD, YYYY_MM_DD, and YYYYMMDD
        date_match = re.search(r'(\d{4})[-_\.]?(\d{2})[-_\.]?(\d{2})', file.name)
        if not date_match:
            print(f"⚠️ Could not extract date from filename: {file.name}")
            continue
        year, month, day = date_match.groups()
        content = _read_brief(file, is_weekly, f"{year}-{month}-{day}")
        if content is None:
            continue
        dest = (KNOWLEDGE_DIR_WEEKLY / f"weekly_summary_{year}{month}{day}.md" if is_weekly
                else KNOWLEDGE_DIR_DAILY / f"news_brief_{year}{month}{day}.md")
        found.setdefault(dest.absolute(), []).append((file, content))
    return found


def _set_aside(path):
    """Keep a file about to be replaced, where nothing indexes it."""
    kept = REPLACED_DIR / f"{path.stem}.{datetime.datetime.now():%Y%m%d_%H%M%S}{path.suffix}"
    kept.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(kept, path.read_text(encoding="utf-8"))
    path.unlink()
    return kept


def ingest_manual_news(apply=False, replace=False):
    """File each day's brief. Two that say different things for one day are both left
    where they are and named: which of them is the day's is not for a tool to say."""
    KNOWLEDGE_DIR_DAILY.mkdir(parents=True, exist_ok=True)
    KNOWLEDGE_DIR_WEEKLY.mkdir(parents=True, exist_ok=True)

    ingested_count = conflicts = 0
    for dest, found in _find_briefs().items():
        filed = next(((f, c) for f, c in found if f == dest), None)
        incoming = [(f, c) for f, c in found if f != dest]
        versions = {c.strip() for _, c in incoming}
        differs = bool(filed) and bool(versions - {filed[1].strip()})
        if len(versions) > 1 or (differs and not replace):
            conflicts += 1
            print(f"⚠️ {dest.name}: {len(found)} briefs say different things, so none was touched:")
            for f, _ in found:
                print(f"     {f}")
            print("   Keep one of them" + ("." if len(versions) > 1 else
                  ", or run again with --replace to put the new one in and keep the old one in "
                  f"{REPLACED_DIR}."))
            continue

        content = incoming[0][1] if incoming else filed[1]
        if not filed or filed[0].read_text(encoding="utf-8").strip() != content.strip():
            ingested_count += 1
            print(f"{'📄' if apply else 'would ingest'} {', '.join(f.name for f, _ in found)} -> {dest.name}")
            if apply:
                if differs:
                    print(f"   the earlier brief is kept as {_set_aside(dest)}")
                    summary = dest.with_name(dest.name.replace("news_brief_", "news_summary_"))
                    if summary != dest and summary.exists():         # it sums up the other one
                        _set_aside(summary)
                write_atomic(dest, content)                          # it lands in the indexed corpus
        for file, _ in incoming:
            if apply:
                file.unlink()
                print(f"✓ Filed as {dest.name}: {file.name}")
            else:
                print(f"would remove {file.name} once it is filed as {dest.name}")

    # 2. Check for missing summaries (ONLY for Daily for now, as Weekly IS a summary)
    summarized_count = 0
    all_briefs = list(KNOWLEDGE_DIR_DAILY.glob("news_brief_[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9].md"))
    for brief_path in all_briefs:
        clean_date = brief_path.stem.split('_')[-1]
        target_date = f"{clean_date[:4]}-{clean_date[4:6]}-{clean_date[6:]}"
        summary_filename = f"news_summary_{clean_date}.md"
        summary_path = KNOWLEDGE_DIR_DAILY / summary_filename
        
        if summary_path.exists():
            continue
            
        # Only summarize if the news is from the last 7 days to avoid GPU churn on old restored files
        cutoff_date = datetime.datetime.now() - datetime.timedelta(days=7)
        try:
            current_date = datetime.datetime.strptime(clean_date, "%Y%m%d")
            if current_date < cutoff_date:
                # Still count as "manual" but skip intense GPU work
                print(f"⏭️ Skipping summary for old brief: {brief_path.name} (Cutoff: {cutoff_date.strftime('%Y%m%d')})")
                continue
        except Exception:
            pass

        summarized_count += 1
        if not apply:
            print(f"would summarise {brief_path.name} -> {summary_filename}")
            continue
        print(f"🧠 Generating summary for: {brief_path.name}")
        try:
            with open(brief_path, 'r', encoding='utf-8') as f:
                full_brief = f.read()
            generate_summary(full_brief, target_date, summary_path)
        except Exception as e:
            print(f"❌ Failed to process {brief_path.name}: {e}")
            
    if not apply:
        print(f"\nDry run: {ingested_count} to ingest, {summarized_count} to summarise, "
              f"{conflicts} to choose between. Re-run with --apply.")
        return conflicts

    # Trigger reindex if work was done
    if ingested_count > 0 or summarized_count > 0:
        from utils.core.rag_utils import request_reindex
        request_reindex()
        print(f"\n✅ Ingested {ingested_count} files and generated {summarized_count} summaries. RAG reindex triggered.")
    return conflicts


def generate_summary(full_brief, target_date, summary_path):
    summary_prompt = f"""
    Create a BALANCED news summary with 1-2 bullet points from each category below that the brief covers.
    Format as concise bullet points grouped by category.
    
    SOURCE BRIEF:
    {full_brief[:16000]}
    
    CATEGORIES (1-2 items from each; skip one the brief has nothing for):
    - **General/World**: Major breaking world news
    - **Politics**: US or international political developments
    - **Business/Economy**: Markets, companies, economic news
    - **Culture/Entertainment**: Movies, sports, celebrity, trends
    - **Science/Health**: Medical, space, research, environment
    - **Technology**: AI, consumer tech, industry news
    - **Security**: Only if major (breaches, CVEs for !news hacker)
    
    CRITICAL RULES:
    1. Keep each bullet to ONE sentence. Total: at most 14 bullets.
    2. Use only what the brief says. DO NOT invent items, numbers or statistics.
    3. NO blank lines between bullets or categories.
    4. Start each category header on its own line immediately followed by its bullets.
    """
    
    # Resolve chat model dynamically from configuration
    chat_model = "gemma3:12b"
    try:
        import sys
        sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
        from utils.infrastructure.system.yaml_config import config
        chat_model = config.chat_model
    except Exception:
        pass

    try:
        # Get consistent GPU options to prevent Ollama from reloading/duplicating models
        try:
            from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager
            gpu_manager = OllamaGPUManager(chat_model)
            options = gpu_manager.get_gpu_options(for_chat=True)
        except Exception:
            options = {}

        response = ollama.chat(
            model=chat_model,
            messages=[
                {'role': 'system', 'content': 'You extract concise technical bullet points from news briefs.'},
                {'role': 'user', 'content': summary_prompt}
            ],
            options=options,
            keep_alive=-1,
            think=False,
        )
        
        summary = response['message']['content']
        if not summary.strip():
            raise ValueError("the model returned nothing")
        final_summary = f"# QUICK REFERENCE: {target_date}\n\n{summary}"
        
        # Check if changed
        if summary_path.exists():
            with open(summary_path, 'r', encoding='utf-8') as f:
                if f.read().strip() == final_summary.strip():
                    return

        write_atomic(summary_path, final_summary)
        print(f"Created summary: {summary_path.name}")
        
    except Exception as e:
        print(f"⚠️ Could not create summary: {e}")
        lines = full_brief.split('\n')
        bullet_lines = [line for line in lines if line.strip().startswith('- ')]
        write_atomic(summary_path,
                     f"# QUICK REFERENCE: {target_date}\n\n"
                     + '\n'.join(bullet_lines[:10]))
        print("Created fallback summary from bullets.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    parser.add_argument("--replace", action="store_true",
                        help="put a new brief in place of a different one already filed for its day, and keep the old one")
    args = parser.parse_args()
    sys.exit(1 if ingest_manual_news(apply=args.apply, replace=args.replace) else 0)
