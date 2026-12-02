#!/usr/bin/env python3
"""Writes the day's news brief from public feeds (`utils/news/feeds.py`) into knowledge_base/news/daily/."""
import re
import sys
import datetime
import textwrap
from pathlib import Path
from typing import Optional
import ollama

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from utils.core.atomic_write import write_atomic  # noqa: E402
from utils.news import feeds  # noqa: E402

#: A day has about 50. Fewer than this is feeds that did not answer, and filing it
#: stops the afternoon refresh writing a real one.
MIN_STORIES = 8
#: A whole brief fits; a cut one leaves the summary to guess at the later sections.
SUMMARY_SOURCE_CHARS = 16_000


def with_frontmatter(brief: str, date: str) -> str:
    """The brief with its frontmatter, written at creation: its executive
    summary as the summary and its section names as keywords. Filed bare, it
    sat in the index unsummarised until the nightly enrichment reached it."""
    if brief.lstrip().startswith("---"):
        return brief
    from utils.core.frontmatter import dump_frontmatter
    summary = ""
    m = re.search(r"^## EXECUTIVE_SUMMARY\s*\n(.+?)(?=\n## |\Z)", brief, re.S | re.M)
    if m:
        summary = textwrap.shorten(m.group(1), 400, placeholder="…")
    sections = [x.replace("_", " ").lower() for x in re.findall(r"^## ([A-Z_]+)\s*$", brief, re.M)
                if x != "EXECUTIVE_SUMMARY"]
    front = dump_frontmatter({"title": f"News Brief - {date}", "category": "news",
                              "document_type": "reference", "summary": summary,
                              "keywords": ["news brief", date] + sections[:8]})
    return front + brief.lstrip()


def story_count(brief: str) -> int:
    """Real news items in a brief: bullets that are neither a quote nor "No
    verified developments"."""
    n, in_body = 0, False
    for line in brief.splitlines():
        line = line.strip()
        in_body = in_body or line.startswith("## ")     # frontmatter keywords are "- " lines too
        if in_body and line.startswith("- ") and not line[2:].upper().startswith("QUOTE:") \
                and "no verified developments" not in line.lower():
            n += 1
    return n


class NewsUnavailable(Exception):
    """No brief could be written; the message is one line saying why."""


class KaiaNewsUpdater:
    def __init__(self):
        self.knowledge_dir = Path("./knowledge_base/news/daily")
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)
        self.today = datetime.datetime.now().strftime("%Y-%m-%d")

        # Resolve chat model dynamically from configuration
        try:
            from utils.infrastructure.system.yaml_config import config
            self.chat_model = config.chat_model
        except Exception:
            self.chat_model = "gemma3:12b"

    def generate_daily_brief(self) -> str:
        """Today's brief from the feeds. Raises NewsUnavailable when there is not a day's worth."""
        items, unread = feeds.gather()
        for problem in unread:
            print(f"[DEBUG] Feed not read: {problem}")
        now = datetime.datetime.now(datetime.timezone.utc)
        brief = feeds.write_brief(feeds.choose(items, now), self.today)
        found = story_count(brief)
        print(f"[DEBUG] {found} stories from {len(feeds.FEEDS) - len(unread)} of {len(feeds.FEEDS)} feeds")
        if found < MIN_STORIES:
            # The network is the usual reason: the bot asks once more 15 minutes on.
            print("[NEWS_RETRYABLE_EXHAUSTED] the feeds may answer on a later attempt.")
            raise NewsUnavailable(
                f"only {found} stories from the news feeds (at least {MIN_STORIES} expected); "
                f"{len(unread)} of {len(feeds.FEEDS)} feeds could not be read"
                + (f", the first: {unread[0]}" if unread else ""))
        return brief

    def save_to_knowledge_base(self, brief: str, target_date: str = None):
        """Save the brief to Kaia's knowledge base"""
        date_to_use = target_date or self.today
        # Create daily file
        filename = f"news_brief_{date_to_use.replace('-', '')}.md"
        filepath = self.knowledge_dir / filename

        write_atomic(filepath, with_frontmatter(brief, date_to_use))
        
        print(f"[DEBUG] Saved daily brief to: {filepath}")
        
        # Also create a summary for immediate ingestion
        self.create_summary_for_rag(brief, date_to_use)
    
    def create_summary_for_rag(self, full_brief: str, target_date: str = None):
        """Create a condensed version optimized for RAG retrieval"""
        date_to_use = target_date or self.today
        
        # Use Ollama to create a summary
        summary_prompt = f"""
        Create a high-density, ultra-concise news summary.
        Format as short bullet points grouped by category.
        
        SOURCE BRIEF:
        {full_brief[:SUMMARY_SOURCE_CHARS]}
        
        CATEGORIES:
        - ## Technology: AI, LLM releases, hardware, cloud, infrastructure
        - ## Security: CVEs, zero-days, breaches, ransomware
        - ## Hacker Culture: Leaks, hacktivism, community news
        - ## Geopolitics: International relations, world events, policy
        - ## Science & Health: Space, research, breakthroughs
        
        CRITICAL RULES:
        1. MAXIMUM 10-12 bullets TOTAL for the entire document.
        2. NO "No news provided" items. If a category has no info, SKIP it entirely.
        3. Keep each bullet to ONE SHORT sentence.
        4. TOTAL character count must be under 1400 characters.
        5. Use "## CategoryName" for headers.
        6. NO blank lines between bullets.
        """
        
        try:
            # Get consistent GPU options to prevent Ollama from reloading/duplicating models
            try:
                from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager
                gpu_manager = OllamaGPUManager(self.chat_model)
                options = gpu_manager.get_gpu_options(for_chat=True)
            except Exception:
                options = {}

            response = ollama.chat(
                model=self.chat_model,
                messages=[
                    {'role': 'system', 'content': 'You extract concise technical bullet points from news briefs.'},
                    {'role': 'user', 'content': summary_prompt}
                ],
                options=options,
                keep_alive=-1,
            )
            
            summary = response['message']['content']
            
            # Save summary
            summary_file = self.knowledge_dir / f"news_summary_{date_to_use.replace('-', '')}.md"
            write_atomic(summary_file, summary)
            
            print(f"[DEBUG] Created quick reference: {summary_file}")
            
        except Exception as e:
            print(f"⚠️ Could not create summary: {e}")
            # Save raw brief as summary
            summary_file = self.knowledge_dir / f"news_summary_{date_to_use.replace('-', '')}.md"
            bullet_lines = [line for line in full_brief.split('\n') if line.strip().startswith('- ')]
            write_atomic(summary_file, f"# QUICK REFERENCE: {date_to_use}\n\n" + '\n'.join(bullet_lines[:10]))
    
    def clean_old_briefs(self, keep_days: int = 14):
        """Archive news briefs older than specified days instead of deleting"""
        news_files = list(self.knowledge_dir.glob("news_*.md"))
        
        # Create archive directory
        archive_dir = self.knowledge_dir.parent / "archive"
        archive_dir.mkdir(parents=True, exist_ok=True)
        
        cutoff_date = datetime.datetime.now() - datetime.timedelta(days=keep_days)
        
        archived = 0
        for file in news_files:
            # Try to extract date from filename
            try:
                if 'brief' in file.name or 'summary' in file.name:
                    # File format: news_brief_20260121.md or news_summary_20260121.md
                    date_str = file.stem.split('_')[-1]
                    file_date = datetime.datetime.strptime(date_str, "%Y%m%d")
                    
                    if file_date < cutoff_date:
                        # Move to archive instead of delete
                        archive_path = archive_dir / file.name
                        file.rename(archive_path)
                        archived += 1
            except Exception:
                continue
        
        if archived > 0:
            print(f"[DEBUG] Archived {archived} old news files to {archive_dir}")

    def get_latest_existing_brief(self) -> tuple[Optional[str], Optional[str]]:
        """Find the most recent news brief in daily or archive folders"""
        # Check daily dir first
        briefs = list(self.knowledge_dir.glob("news_brief_*.md"))
        
        # Then check archive
        archive_dir = self.knowledge_dir.parent / "archive"
        if archive_dir.exists():
            briefs.extend(list(archive_dir.glob("news_brief_*.md")))
            
        if not briefs:
            return None, None
            
        # Sort by filename (contains date)
        briefs.sort(key=lambda x: x.name, reverse=True)
        latest_file = briefs[0]
        
        try:
            with open(latest_file, 'r', encoding='utf-8') as f:
                content = f.read()
            # Extract date from filename news_brief_YYYYMMDD.md
            date_str = latest_file.stem.split('_')[-1]
            return content, date_str
        except Exception as e:
            print(f"⚠️ Failed to read latest brief {latest_file}: {e}")
            return None, None


    
    def run(self):
        """Write today's brief if there is not one yet."""
        # Check if today's news already exists (prevent duplicate regeneration)
        today_filename = f"news_brief_{self.today.replace('-', '')}.md"
        today_filepath = self.knowledge_dir / today_filename
        
        if today_filepath.exists():
            print(f"[DEBUG] Today's news ({self.today}) already exists. Skipping generation.")
            # Still clean old files to maintain retention
            self.clean_old_briefs()
            return
        
        print(f"\n📰 Generating daily news brief for {self.today}...")
        
        try:
            # Generate brief
            brief = self.generate_daily_brief()
            print("[DEBUG] Brief generated successfully")
            
            # Save to knowledge base
            self.save_to_knowledge_base(brief)
            
            # Verify file was actually saved
            if today_filepath.exists():
                print(f"[DEBUG] Verified: {today_filepath} exists")
            else:
                print(f"⚠️ WARNING: File {today_filepath} was not saved!")
            
            # Clean old files
            self.clean_old_briefs()
            
            # Optional: Trigger RAG reindex
            self.trigger_reindex()
            
            print(f"\n✅ Daily update complete for {self.today}")
            
        except Exception as e:
            error_str = str(e)
            print(f"❌ Error generating daily brief: {error_str}")

            # No brief today. Cloning yesterday's under today's date made the
            # same news retrievable twice and presented it as current; every
            # reader already falls back to the most recent real brief.
            raise
    
    def trigger_reindex(self):
        """Ask the running bot to pick up the new brief on its next maintenance tick."""
        from utils.core.rag_utils import request_reindex
        if request_reindex():
            print("[DEBUG] Reindex requested")

if __name__ == "__main__":
    try:
        KaiaNewsUpdater().run()
    except NewsUnavailable as e:
        print(e, file=sys.stderr)
        sys.exit(1)
