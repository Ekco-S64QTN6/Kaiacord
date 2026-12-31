# News

Kaia files a daily news brief from public feeds, so she knows what is going on and `!news` has
something to show. The brief itself involves no model and no API key.

## The daily brief

`tools/maintenance/update_kaia_news.py` reads the feeds in `utils/news/feeds.py` (BBC, NPR, The New
York Times, The Guardian, Al Jazeera, Ars Technica, The Verge, TechCrunch, Phoronix,
BleepingComputer, The Record, 404 Media and others). It keeps the last 28 hours and files up to six
stories in each of nine sections, from general news and politics to security incidents and hacker
culture.

- **Grounded by construction.** Every bullet is a publisher's own headline and the opening
  sentences of its own summary, with the publisher named. Nothing in the brief is generated, so
  there is nothing to invent. A story several publishers carry leads its section; a story appears
  once; reviews, live blogs, deals and podcasts are left out.
- **Failures are not quiet days.** A feed that does not answer is skipped and named in the debug
  log. Fewer than 8 stories (a normal day has about 50) means the network is down: nothing is
  filed, and the running bot tries once more 15 minutes later, at most once per local date. An
  older brief is never relabelled as current.
- **Files.** The brief goes to `knowledge_base/news/daily/news_brief_YYYYMMDD.md`. A condensed
  quick reference, `news_summary_YYYYMMDD.md`, is written beside it by `gemma3:12b`; it is
  deliberately **not** indexed, since it would retrieve each day's news twice, once undated.
- **Searchable within minutes.** The tool requests a refresh (`rag_utils.request_reindex`).
- **Only when the turn is about news.** News reaches a conversation only when the message is about
  news. A turn asking what is *current* is also offered the newest briefs on its topic. Briefs are
  dated by their file name, not the file's modification time.
- **Archived after 14 days** to `knowledge_base/news/archive/`.

## When it runs

The running bot refreshes the news every 12 hours, as a subprocess, and at startup too when
`startup.news_update` is on (off by default). A day that already has a brief is left alone. Without
the bot, run it by hand or from cron:

```bash
venv/bin/python3 tools/maintenance/update_kaia_news.py
0 9 * * * cd /path/to/Kaiacord && venv/bin/python3 tools/maintenance/update_kaia_news.py
```

Feeds hold about a day, so a missed day cannot be filled in later; a brief from elsewhere can be
filed instead (below).

The scheduler logs **integrated refresh completed** only when the daily brief, the separate
technology scraper and the index refresh all succeed. Otherwise it logs a partial-refresh warning
naming what failed. A successful tech scrape never turns a failed brief into an overall success.

## `!news`

`!news` shows the latest filed brief in an embed, with numbered headlines; if today's brief
failed, the embed gives the older brief's date rather than presenting it as current. `!news 3`
opens story 3 with its background from earlier briefs. `!news <category>` shows one category:
`general`, `technology`, `security`, `hacker`, `politics`, `business`, `science` or `culture`.

`tools/maintenance/scrape_tech_news.py` writes `knowledge_base/news/tech_updates/tech_digest_YYYYMMDD.md`
right after the brief, in a run of its own, each headline stored as a single item with its source, so
`!news technology` stays useful on a day the brief could not be written. When none of its feeds
answers it writes nothing and exits with an error, which the refresh reports as a missing digest.

## Filing a brief by hand

1. Save the brief as `.md`, `.txt` or `.json` in the top-level `news/` folder,
   `knowledge_base/news/daily/` or `knowledge_base/news/weekly/`.
2. Put the date in its name, for example `NEWS_BRIEF: 2026-02-01.md` or
   `WEEKLY_NEWS_BRIEF: 2026-01-26 to 2026-02-01.md`.
3. Run `venv/bin/python3 tools/maintenance/ingest_manual_news.py` to see what it would do, and
   again with `--apply` to do it.

The tool renames and moves the file (`news_brief_YYYYMMDD.md` for a daily brief,
`weekly_summary_YYYYMMDD.md` for a weekly one), turns category names into `## ` headings, writes
the quick-reference summary for a daily brief with `gemma3:12b`, and requests a reindex.

Two briefs that say different things for one day are both left where they are, and the tool names
them. `--apply --replace` puts a new brief in place of the one already filed; the old one is kept in
`knowledge_base/news/_replaced/`, which is not indexed.
