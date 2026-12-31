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
deletes and summarises.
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


def ingest_manual_news(apply=False):
    KNOWLEDGE_DIR_DAILY.mkdir(parents=True, exist_ok=True)
    KNOWLEDGE_DIR_WEEKLY.mkdir(parents=True, exist_ok=True)
    
    # Potential source directories
    search_dirs = [KNOWLEDGE_DIR_DAILY, KNOWLEDGE_DIR_WEEKLY, Path("./news"), Path("./knowledge_base/news")]
    
    manual_files = []
    for sdir in search_dirs:
        if sdir.exists():
            # Matches "NEWS_BRIEF: <date>.md", "WEEKLY_NEWS_BRIEF: ...", and kin.
            manual_files.extend(list(sdir.glob("*NEWS_BRIEF: *.md")))
            manual_files.extend(list(sdir.glob("news_brief_*.md")))
            manual_files.extend(list(sdir.glob("weekly_summary_*.md")))
            manual_files.extend(list(sdir.glob("news_*.json")))
            manual_files.extend(list(sdir.glob("manual_news_*.md")))
            manual_files.extend(list(sdir.glob("*.txt")))
    
    ingested_count = 0

    # 1. Process and Move manual files
    for file in manual_files:
        is_weekly = "WEEKLY" in file.name.upper()
        
        # Try to extract date
        # Matches YYYY-MM-DD, YYYY.MM.DD, YYYY_MM_DD, and YYYYMMDD
        date_match = re.search(r'(\d{4})[-_\.]?(\d{2})[-_\.]?(\d{2})', file.name)
        if not date_match:
            print(f"⚠️ Could not extract date from filename: {file.name}")
            continue
            
        year, month, day = date_match.groups()
        clean_date = f"{year}{month}{day}"
        target_date = f"{year}-{month}-{day}"
        
        if is_weekly:
            dest_filename = f"weekly_summary_{clean_date}.md"
            dest_path = KNOWLEDGE_DIR_WEEKLY / dest_filename
        else:
            dest_filename = f"news_brief_{clean_date}.md"
            dest_path = KNOWLEDGE_DIR_DAILY / dest_filename
        
        
        # Handle JSON conversion if needed
        content = ""
        if file.suffix.lower() == ".json":
            try:
                with open(file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    header_text = "WEEKLY NEWS SUMMARY" if is_weekly else "NEWS_BRIEF"
                    content = f"# {header_text}: {target_date}\n\n"
                    for key, val in data.items():
                        content += f"## {key.upper()}\n{val}\n\n"
                else:
                    content = str(data)
            except Exception as e:
                print(f"❌ Failed to parse JSON {file.name}: {e}")
                continue
        else:
            try:
                with open(file, 'r', encoding='utf-8') as f:
                    content = f.read()
            except Exception as e:
                print(f"❌ Failed to read {file.name}: {e}")
                continue
                
        content = normalize(content, is_weekly, target_date)
        
        # Write back to the proper location ONLY if content changed
        has_changed = True
        if dest_path.exists():
            try:
                with open(dest_path, 'r', encoding='utf-8') as f:
                    old_content = f.read()
                if old_content.strip() == content.strip():
                    has_changed = False
            except Exception:
                pass
        
        if has_changed and not apply:
            ingested_count += 1
            print(f"would ingest {file.name} -> {dest_path}")
        elif not apply:
            if file.absolute() != dest_path.absolute():
                print(f"would remove {file.name} (same content as {dest_filename})")
        elif has_changed:
            ingested_count += 1
            print(f"\n📄 Ingesting: {file.name}")
            # Atomic, per §4 — this lands in the indexed news corpus.
            write_atomic(dest_path, content)
            
            # Delete original if different
            if file.absolute() != dest_path.absolute():
                file.unlink()
                print(f"✓ Moved and normalized as: {dest_filename}")
            else:
                print(f"✓ Normalized in-place: {dest_filename}")
        else:
            # If it's the exact same content, we still delete the temporary 'news_*.json' 
            # or extra files that match the glob to keep it clean.
            if file.absolute() != dest_path.absolute():
                file.unlink()
                print(f"✓ Content identical, cleaned up source: {file.name}")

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
        print(f"\nDry run: {ingested_count} to ingest, {summarized_count} to summarise. Re-run with --apply.")
        return

    # Trigger reindex if work was done
    if ingested_count > 0 or summarized_count > 0:
        from utils.core.rag_utils import request_reindex
        request_reindex()
        print(f"\n✅ Ingested {ingested_count} files and generated {summarized_count} summaries. RAG reindex triggered.")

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
    ingest_manual_news(apply=parser.parse_args().apply)
