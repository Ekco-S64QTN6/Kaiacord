#!/usr/bin/env python3
import os
import re
import sys
import json
import datetime
import time
import random
import textwrap
from pathlib import Path
from typing import Optional, List, Dict, Any
import ollama
from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import APIError, ServerError

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from utils.core.atomic_write import write_atomic  # noqa: E402

load_dotenv(dotenv_path=Path(__file__).parent.parent.parent / '.env')

GROUNDING_MAX_ATTEMPTS = 5
GROUNDING_RETRY_BASE_SECONDS = 10
GROUNDING_RETRY_MAX_SECONDS = 60
#: Search grounding on the free tier exists for the 2.5 Flash-Lite model only:
#: gemini-2.5-flash is served by a 3.x model since 1 December 2026, and no 3.x
#: model may search without billing (a 429 that names no quota).
GROUNDED_MODEL = "gemini-2.5-flash-lite"
#: A grounded day has 16 stories or more (median 41). Fewer than this is a search
#: that came back empty, and filing it stops the afternoon refresh writing a real one.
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


def _extract_response_text(response) -> str:
    """Read text from the response convenience property or candidate text parts."""
    text = (getattr(response, "text", None) or "").strip()
    if text:
        return text
    candidates = getattr(response, "candidates", None) or []
    part_text = [
        str(getattr(part, "text", "") or "").strip()
        for candidate in candidates
        for part in (getattr(getattr(candidate, "content", None), "parts", None) or [])
        if getattr(part, "text", None)
    ]
    return "\n".join(text for text in part_text if text).strip()


def _empty_response_diagnostics(response) -> str:
    """Summarize an empty Gemini candidate without logging prompt or response content."""
    candidates = getattr(response, "candidates", None) or []
    candidate_summaries = []
    for candidate in candidates:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        part_types = []
        for part in parts:
            part_types.append({
                "type": type(part).__name__,
                "has_text": bool(getattr(part, "text", None)),
                "has_function_call": getattr(part, "function_call", None) is not None,
                "has_inline_data": getattr(part, "inline_data", None) is not None,
            })
        candidate_summaries.append({
            "finish_reason": str(getattr(candidate, "finish_reason", None)),
            "finish_message": getattr(candidate, "finish_message", None),
            "part_count": len(parts),
            "parts": part_types,
        })
    feedback = getattr(response, "prompt_feedback", None)
    usage = getattr(response, "usage_metadata", None)
    return (
        f"candidates={candidate_summaries}; "
        f"prompt_block_reason={getattr(feedback, 'block_reason', None)}; "
        f"prompt_tokens={getattr(usage, 'prompt_token_count', None)}; "
        f"output_tokens={getattr(usage, 'candidates_token_count', None)}; "
        f"model_version={getattr(response, 'model_version', None)}; "
        f"response_id={getattr(response, 'response_id', None)}"
    )


class RetryableGroundingResponseError(RuntimeError):
    """A grounded response that is incomplete and safe to request again."""


class NewsUnavailable(Exception):
    """No brief could be written; the message is one line saying why."""


def quota_details(error: Exception) -> tuple[list[str], float | None]:
    """The quota ids a 429 names and the wait it asks for, in seconds."""
    body = getattr(error, "details", None)
    body = body.get("error", body) if isinstance(body, dict) else {}
    ids: list[str] = []
    delay = None
    for d in body.get("details") or []:
        if not isinstance(d, dict):
            continue
        for v in d.get("violations") or []:
            name = v.get("quotaId") or v.get("quotaMetric") if isinstance(v, dict) else None
            if name:
                ids.append(str(name))
        m = re.fullmatch(r"([\d.]+)s", str(d.get("retryDelay") or ""))
        if m:
            delay = float(m.group(1))
    return ids, delay


def refused_without_a_quota(error: Exception) -> bool:
    """A 429 naming no quota and no wait: this key has no allowance at all for the
    model or its search tool, as opposed to one it has used up."""
    return (isinstance(error, APIError) and getattr(error, "code", None) == 429
            and quota_details(error) == ([], None))


def failure_reason(error: Exception, model: str) -> str:
    """One line for the log: what refused, and which limit if it named one."""
    if isinstance(error, APIError):
        said = f"{getattr(error, 'code', '?')} {getattr(error, 'status', '') or ''}".strip()
        quotas, _ = quota_details(error)
        if quotas:
            return f"Gemini refused {model} ({said}): quota {', '.join(quotas)}"
        if refused_without_a_quota(error):
            return (f"Gemini refused {model} ({said}) naming no quota: "
                    "this key may not use that model or Google Search with it")
        return f"Gemini refused {model} ({said}): {str(getattr(error, 'message', '') or '')[:160]}"
    return f"{type(error).__name__}: {str(error)[:200]}"


def _is_retryable_grounding_error(error: Exception) -> bool:
    """Retry transient provider/network failures, not permanent API/config errors.
    A daily quota is spent until it resets, and a refusal that names no quota is an
    allowance of none: asking again in a minute cannot help either."""
    if any("perday" in q.lower() for q in quota_details(error)[0]) or refused_without_a_quota(error):
        return False
    if isinstance(error, (RetryableGroundingResponseError, TimeoutError, ConnectionError, ServerError)):
        return True
    if isinstance(error, APIError):
        status = getattr(error, "code", None)
        if status is None:
            status = getattr(error, "status_code", None)
        try:
            status = int(status)
        except (TypeError, ValueError):
            return False
        return status in {408, 425, 429, 500, 502, 503, 504}
    return False


def grounding_retry_delay(attempt: int) -> float:
    """Full-jitter exponential backoff; attempt numbers are 1-based."""
    if attempt < 1:
        raise ValueError("attempt must be at least 1")
    cap = min(
        GROUNDING_RETRY_BASE_SECONDS * (2 ** (attempt - 1)),
        GROUNDING_RETRY_MAX_SECONDS,
    )
    return random.uniform(0.0, float(cap))


class KaiaNewsUpdater:
    def __init__(self, gemini_api_key: str):
        """Initialize with Gemini API key"""
        # Google Search grounding is served on v1beta only; google-genai 3.x
        # defaults the Gemini API to v1, which refuses the search tool.
        self.client = genai.Client(
            api_key=gemini_api_key,
            http_options=types.HttpOptions(api_version="v1beta"),
        )
        self.model_name = GROUNDED_MODEL
        self.knowledge_dir = Path("./knowledge_base/news/daily")
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)
        self.today = datetime.datetime.now().strftime("%Y-%m-%d")
        
        # Resolve chat model dynamically from configuration
        try:
            import sys
            sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
            from utils.infrastructure.system.yaml_config import config
            self.chat_model = config.chat_model
        except Exception:
            self.chat_model = "gemma3:12b"
        
    def generate_daily_brief(self, target_date: str = None) -> str:
        """Generate news brief using Gemini with Google Search grounding for accuracy"""
        date_to_use = target_date or self.today
        
        prompt = f"""You are a news aggregator. Search for and compile REAL news stories published in the 24 hours up to {date_to_use}.

CRITICAL: You MUST use Google Search to find actual news. Do NOT invent or hallucinate any stories.
Only include news items that you can verify from your search results.

TARGET SOURCES FOR TECHNOLOGY & SECURITY:
- Ars Technica (arstechnica.com)
- BleepingComputer (bleepingcomputer.com)
- The Verge (theverge.com)
- Wired (wired.com)
- Hacker News (news.ycombinator.com)
- Slashdot (slashdot.org)
- TechCrunch (techcrunch.com)

Compile the news into this structure:

# NEWS_BRIEF: {date_to_use}

## EXECUTIVE_SUMMARY
[3-4 sentences: A professional overview of today's top stories, including major geopolitical developments and important technical trends.]

## GENERAL_NEWS
- World Events: Major breaking news items - *Source*
- International: Significant global developments - *Source*
- Domestic: Important national news, policy changes - *Source*
- QUOTE: [Include a notable quote specifically from today's coverage of general news] - Name, Title

## US_POLITICS
- White House: Presidential actions, announcements - *Source*
- Congress: Major legislation, votes - *Source*
- Elections: Campaign news, polls - *Source*
- QUOTE: [Include a notable quote specifically from today's coverage of US politics] - Name, Title

## GLOBAL_GEOPOLITICS
- International Relations: Diplomacy, treaties - *Source*
- Conflicts: Ongoing situations, peace negotiations - *Source*
- Trade: Trade deals, tariffs, sanctions - *Source*
- QUOTE: [Include a notable quote specifically from today's coverage of global affairs] - Name, Title

## CULTURE_AND_ENTERTAINMENT
- Entertainment: Movie/TV releases, awards - *Source*
- Sports: Major games, championships - *Source*
- Trends: Viral stories, pop culture - *Source*
- QUOTE: [Include a notable quote specifically from today's coverage of culture/entertainment] - Name, Title

## SCIENCE_AND_HEALTH
- Medical: Health news, breakthroughs - *Source*
- Space: NASA, SpaceX, astronomy - *Source*
- Environment: Climate news, natural disasters - *Source*
- QUOTE: [Include a notable quote specifically from today's coverage of science/health] - Name, Title

## BUSINESS_AND_ECONOMY
- Markets: Stock market, crypto movements - *Source*
- Companies: Major corporate news - *Source*
- Jobs: Employment trends - *Source*
- QUOTE: [Include a notable quote specifically from today's coverage of business/economy] - Name, Title

## TECHNOLOGY_AND_INFRASTRUCTURE
- AI: New developments, regulations, LLM releases - *Source*
- Infrastructure: Major cloud outages (AWS/Azure/GCP), ISP failures - *Source*
- Hardware: Chip manufacturing, consumer electronics launches - *Source*
- QUOTE: [Include a notable quote specifically from today's coverage of tech/AI] - Name, Title

## SECURITY_INCIDENTS
- Vulnerabilities: Critical CVEs, zero-day exploits - *Source*
- Data Breaches: Major corporate leaks, exposed databases - *Source*
- Ransomware: Active extortion campaigns, new threat actors - *Source*
- QUOTE: [Include a notable quote specifically from today's coverage of security] - Name, Title

## HACKER_CULTURE
- Hacktivism: Group manifestos, major breaches for social causes - *Source*
- Community: DEFCON/BlackHat updates, new hacking tools - *Source*
- Cyberwarfare: State-sponsored operations, offensive signal metrics - *Source*
- QUOTE: [Include a notable quote specifically from today's coverage of hacker culture] - Name, Title

---
**Generated**: {datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%SZ')}

RULES:
1. ONLY include news you found via search - NO invented stories.
2. Each bullet should be one complete, verified fact.
3. **SOURCE ATTRIBUTION**: Every single news bullet MUST end with `- *Source Name*` representing where the info was found.
4. **CATEGORY QUOTES**: Every section (except EXECUTIVE_SUMMARY) must include a "QUOTE:" bullet at the end. The quote MUST be taken exactly from today's news coverage. **CRITICAL: If you cannot find an exact, verifiable quote in your search results for a category, omit the QUOTE bullet entirely. DO NOT invent one.**
5. **NO HALLUCINATIONS**: Do not invent exact dollar amounts, casualty counts, dates, or specific names (like CEOs, politicians, hackers, or virus names) unless they appear explicitly in your search results.
6. **NO FILLER**: If a section has no verified news from your search, write exactly: `No verified developments today.` Do not invent filler or plausible scenarios.
7. BROADEN SCOPE: Attempt to populate all categories by searching thoroughly.
8. Do NOT include a 'SOURCES' or 'REFERENCES' section at the end of the brief.
"""
        
        # generativeai SDK: grounding via GoogleSearch tool with robust retries
        max_attempts = GROUNDING_MAX_ATTEMPTS
        last_exception = None
        attempts_made = 0

        for attempt in range(1, max_attempts + 1):
            attempts_made = attempt
            try:
                print(f"[DEBUG] Model generation attempt {attempt}/{max_attempts}...")
                response = self.client.models.generate_content(
                    model=self.model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        tools=[{"google_search": {}}],
                        temperature=0.0,
                        # Off by default on Flash-Lite, where 2.5 Flash had it on.
                        thinking_config=types.ThinkingConfig(thinking_budget=-1),
                    )
                )

                # Some SDK responses expose candidate text only through parts.
                brief = _extract_response_text(response)
                if not brief:
                    raise RetryableGroundingResponseError(
                        "Empty grounded response (" + _empty_response_diagnostics(response) + ")"
                    )

                if (found := story_count(brief)) < MIN_STORIES:
                    # Do not file an empty result as proof that no news exists.
                    raise RetryableGroundingResponseError(
                        f"The grounded brief has {found} verified stories (at least {MIN_STORIES} expected)"
                    )
                return brief

            except Exception as e:
                last_exception = e
                quotas, asked_wait = quota_details(e)
                if quotas or asked_wait:
                    # On a line of its own: the error's text is cut before its details.
                    print(f"[DEBUG] Gemini quota: {', '.join(quotas) or 'unnamed'}; "
                          f"asked to wait {asked_wait if asked_wait is not None else '?'} s")
                if not _is_retryable_grounding_error(e):
                    print(
                        f"❌ Non-retryable news generation error on attempt {attempt}: "
                        f"{type(e).__name__}: {e}"
                    )
                    break

                print(
                    f"⚠️ Transient grounded-news attempt {attempt}/{max_attempts} failed: "
                    f"{type(e).__name__}: {e}"
                )
                if attempt < max_attempts:
                    sleep_time = grounding_retry_delay(attempt)
                    if asked_wait and asked_wait <= GROUNDING_RETRY_MAX_SECONDS:
                        sleep_time = max(sleep_time, asked_wait)
                    print(f"Retrying in {sleep_time:.1f} seconds (full jitter)...")
                    time.sleep(sleep_time)

        if _is_retryable_grounding_error(last_exception):
            # Machine-readable signal for the bot's one delayed follow-up.
            # Permanent API/configuration failures must never schedule it.
            print("[NEWS_RETRYABLE_EXHAUSTED] grounded generation may recover on a later attempt.")

        # Never an ungrounded brief instead: it would be invented news.
        tries = f"{attempts_made} attempt" + ("s" if attempts_made != 1 else "")
        raise NewsUnavailable(f"{failure_reason(last_exception, self.model_name)} (after {tries})")
    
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


    
    def backfill_week(self):
        """Check for and generate news for the last 7 days if missing"""
        print("🔍 Checking for missing news briefs in the last 7 days...")
        
        for i in range(7, 0, -1):
            date_obj = datetime.datetime.now() - datetime.timedelta(days=i)
            date_str = date_obj.strftime("%Y-%m-%d")
            filename = f"news_brief_{date_str.replace('-', '')}.md"
            filepath = self.knowledge_dir / filename
            
            if not filepath.exists():
                print(f"📅 Backfilling news for {date_str}...")
                try:
                    brief = self.generate_daily_brief(date_str)
                    self.save_to_knowledge_base(brief, date_str)
                except Exception as e:
                    print(f"❌ Failed to backfill {date_str}: {e}")
            else:
                print(f"[DEBUG] News for {date_str} already exists.")

    def run(self, skip_backfill: bool = True):
        """Execute full update process"""
        # Backfill disabled by default to conserve API quota
        # Enable with --backfill flag
        if not skip_backfill:
            self.backfill_week()
        else:
            print("[DEBUG] Skipping backfill to conserve API quota. Use --backfill to enable.")
        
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
    import sys

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("❌ GEMINI_API_KEY environment variable not set")
        print("Set it in .env, or write the brief by hand into "
              "knowledge_base/news/daily/ and run tools/maintenance/ingest_manual_news.py")
        sys.exit(1)

    updater = KaiaNewsUpdater(api_key)
    try:
        updater.run(skip_backfill="--backfill" not in sys.argv)
    except NewsUnavailable as e:
        print(e, file=sys.stderr)
        sys.exit(1)
