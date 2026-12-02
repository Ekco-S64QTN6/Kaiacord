# Daily News Updater
The Daily News Updater is an automated system that keeps Kaia informed about current events, specifically focusing on tech, cybersecurity, infrastructure, and culture.

## 1. How it Works
The daily brief is written from public news feeds, in Python, with no API key and no model.

- **Generation**: `tools/maintenance/update_kaia_news.py` reads the feeds in `utils/news/feeds.py` (BBC, NPR, The New York Times, The Guardian, Al Jazeera, Ars Technica, The Verge, TechCrunch, Phoronix, BleepingComputer, The Record, 404 Media and others), keeps the last 28 hours, and files up to six stories in each of nine sections.
- **Grounding**: every bullet is a publisher's own headline and the opening sentences of its own summary, with the publisher named. Nothing in the brief is generated, so there is nothing to invent. A story several publishers carry leads its section; a story appears once; reviews, live blogs, deals and podcasts are left out.
- **Failures**: a feed that does not answer is skipped and named in the debug log. Under 8 stories (a normal day has about 50) is a network that is down rather than a quiet day: nothing is filed, and the running bot tries once more 15 minutes later (at most once per local date). An older brief is never relabelled as current.
- **Ingestion**: The brief is saved to `knowledge_base/news/daily/news_brief_YYYYMMDD.md`.
- **Summarization**: A condensed version is created as `knowledge_base/news/daily/news_summary_YYYYMMDD.md` using the local `gemma3:12b` model. It is the quick reference for `!news` and is deliberately **not** indexed — it would retrieve each day's news twice, once undated.
- **Reindexing**: The script requests a RAG refresh (`rag_utils.request_reindex`), so the brief is searchable within minutes.
- **Retrieval**: news reaches a conversation only when the turn is about news; a turn asking what is *current* is also offered the newest briefs on its topic, and briefs are dated by their filename, not the file's mtime.

## 2. Categories
Kaia supports specific news categories for targeted queries:
- **technology**: AI, software, hardware, and digital infrastructure.
- **politics**: Legislation, elections, and government policy.
- **business**: Markets, economy, and corporate news.
- **security**: Hacks, breaches, vulnerabilities (CVEs), and patches.
- **science**: Research, space, and scientific breakthroughs.
- **culture**: Entertainment, trends, and society.
- **hacker**: APT groups, manifestos, and cyberwarfare.
- **general**: A mix of all the above.

## 3. Usage
```bash
venv/bin/python3 tools/maintenance/update_kaia_news.py
```

A day that already has a brief is left alone. Feeds hold about a day, so a missed day cannot be filled in later;
a brief written by hand can be filed instead (below).

## 4. Manual Ingestion
If you have a news brief from somewhere else, you can ingest it into Kaia's knowledge base using the ingestion tool:

1. Save your manual brief as a `.md`, `.txt`, or `.json` file in the root `news/` folder, `knowledge_base/news/daily/`, or `knowledge_base/news/weekly/`.
2. Name it with a date (e.g., `NEWS_BRIEF: 2026-02-01.md` or `WEEKLY_NEWS_BRIEF: 2026-01-26 to 2026-02-01.md`).
3. Run the ingestion script:
   ```bash
   venv/bin/python3 tools/maintenance/ingest_manual_news.py
   ```
The script will:
- Rename and move the file to the proper format (`news_brief_YYYYMMDD.md` for daily, `weekly_summary_YYYYMMDD.md` for weekly).
- Normalize headers (adding `## ` to category names) for RAG optimization and NewsManager compatibility.
- Generate a condensed summary (for daily briefs) using the local `gemma3:12b` model.
- Trigger a RAG reindex.

## 5. Automation
The running bot refreshes the news itself every 12 hours, as a subprocess (and at startup too
when `startup.news_update` is on; it is off by default). Without the bot, a cron line does the same:
```bash
0 9 * * * cd /path/to/Kaiacord && venv/bin/python3 tools/maintenance/update_kaia_news.py
```

## 6. Maintenance
The script automatically archives news briefs and summaries older than **14 days** to `knowledge_base/news/archive/` to keep the knowledge base focused.

## 7. `!news`
`!news` answers in the standard embed box: the latest successfully filed global brief, with
numbered headlines. If today's brief failed, the embed labels the older brief's
date rather than presenting it as current. `!news 3` opens story 3 with its background from
earlier briefs. `!news security` (or any category above) shows one category feed.

The independent tech scraper writes `tech_updates/tech_digest_YYYYMMDD.md`; its headlines are
stored as single news items with their source and details, so `!news technology` remains useful
even when the daily brief could not be written. The two are separate: a
successful tech scrape does not mean the daily brief succeeded.

The scheduler emits its **integrated refresh completed** success log only when the
daily-brief updater exits successfully, the independent technology aggregator
succeeds, and the RAG refresh completes successfully (when a RAG instance is configured).
Otherwise it emits a partial-refresh warning naming the unavailable feed or queued RAG retry.
A successful tech scrape never upgrades a failed daily brief into an overall success.

## 8. Dependencies
- **ollama**: for the condensed summary with gemma3:12b
