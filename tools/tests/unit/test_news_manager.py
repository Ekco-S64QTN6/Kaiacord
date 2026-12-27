"""NewsManager parses the filed briefs into plain-text items per category."""
from pathlib import Path

import pytest

from utils.news.kaia_news import NewsManager

NEWS = Path(__file__).resolve().parents[3] / "knowledge_base" / "news"


@pytest.fixture(scope="module")
def manager():
    if not any(NEWS.glob("**/news_brief_*.md")):
        pytest.skip("no news briefs filed in this checkout")
    nm = NewsManager(base_path=str(NEWS))
    nm.refresh()
    return nm


def test_briefs_parse_into_items(manager):
    assert sum(len(v) for v in manager.news_cache.values()) > 0


def test_items_are_text_not_stringified_dicts(manager):
    for cat, items in manager.news_cache.items():
        for item in items:
            text = item.get("text")
            assert isinstance(text, str), (cat, type(text))
            assert not text.startswith("{"), (cat, text[:60])


def test_a_bare_source_name_is_not_an_item(manager):
    sources = {"Reuters", "The Record", "BleepingComputer", "Financial Times", "404 Media"}
    for cat, items in manager.news_cache.items():
        assert not [i["text"] for i in items if i["text"] in sources], cat


def test_get_news_returns_items_for_a_populated_category(manager):
    cat = next(c for c, v in manager.news_cache.items() if v)
    assert manager.get_news(cat, limit=5)


def test_sync_get_news_does_not_call_refresh_under_the_cache_lock(tmp_path, monkeypatch):
    """The refresh owns the non-reentrant lock; get_news must not pre-acquire it."""
    manager = NewsManager(base_path=str(tmp_path))
    (tmp_path / "news_brief_20261105.md").write_text(
        "## SUMMARY\n- A sufficiently long test news item.\n",
        encoding="utf-8",
    )
    original_refresh = manager.refresh

    def guarded_refresh():
        assert not manager._lock.locked(), (
            "get_news entered refresh while already holding the cache lock"
        )
        original_refresh()

    monkeypatch.setattr(manager, "refresh", guarded_refresh)

    assert manager.get_news()



def test_generated_tech_digest_parses_as_one_story_per_headline(tmp_path, monkeypatch):
    """The scraper's digest format must match NewsManager's story parser."""
    from tools.maintenance.scrape_tech_news import TechNewsScraper

    scraper = TechNewsScraper.__new__(TechNewsScraper)
    scraper.today = "2026-11-05"
    monkeypatch.setattr(
        scraper, "generate_executive_summary",
        lambda _body: "Two technical developments were reported.",
    )
    markdown, count = scraper.generate_digest_markdown([
        {
            "title": "A new model release",
            "source": "Hacker News",
            "url": "https://example.test/model",
            "summary": "The project published a new model and technical report.",
        },
        {
            "title": "A cloud platform update",
            "source": "Ars Technica",
            "url": "https://example.test/cloud",
            "summary": "The provider announced a platform infrastructure change.",
        },
        {
            "title": "A new model release",
            "source": "Duplicate",
            "url": "https://example.test/duplicate",
            "summary": "This duplicate must not become a separate story.",
        },
    ])
    assert count == 2

    digest = tmp_path / "tech_updates" / "tech_digest_20261105.md"
    digest.parent.mkdir(parents=True)
    digest.write_text(markdown, encoding="utf-8")

    manager = NewsManager(base_path=str(tmp_path))
    manager.refresh()
    items = manager.get_news("technology", limit=10)
    texts = [item["text"] for item in items]

    assert len(texts) == 2
    assert "A new model release" in texts[0]
    assert "new model and technical report" in texts[0]
    assert "Hacker News" in texts[0]
    assert "https://example.test/model" in texts[0]
    assert "A cloud platform update" in texts[1]
    assert not any(text.startswith("Source:") for text in texts)
    assert not any(text.startswith("Reference:") for text in texts)



@pytest.mark.asyncio
async def test_news_scheduler_reports_partial_when_grounded_brief_fails_but_tech_succeeds(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from utils.core import background_tasks

    manager = background_tasks.CoreTaskManager.__new__(background_tasks.CoreTaskManager)
    manager.ctx = SimpleNamespace(rag=None, news_manager=SimpleNamespace(refresh=lambda: None))
    manager._communicate_or_kill = AsyncMock(side_effect=[
        (b"Feed not read: BBC News", b"Traceback: brief failed"),
        (b"Saved 18 technical stories", b""),
    ])

    processes = [
        SimpleNamespace(returncode=1),  # The daily brief failed.
        SimpleNamespace(returncode=0),  # Independent tech digest succeeded.
    ]

    async def fake_create_subprocess_exec(*_args, **_kwargs):
        return processes.pop(0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    successes, warnings, errors, debug = [], [], [], []
    monkeypatch.setattr(background_tasks, "log_success", successes.append)
    monkeypatch.setattr(background_tasks, "log_warning", warnings.append)
    monkeypatch.setattr(background_tasks, "log_error", errors.append)
    monkeypatch.setattr(background_tasks, "log_debug", debug.append)

    await manager.run_news_update()

    assert any("News refresh partially completed" in line for line in warnings)
    assert not any("Integrated news refresh completed" in line for line in successes)
    assert any("Feed not read" in line for line in debug)
    assert errors == ["Daily news brief not written: Traceback: brief failed"]
    assert any("daily brief unavailable" in line for line in warnings)
    assert any("Daily tech news aggregator completed successfully" in line for line in successes)


@pytest.mark.parametrize("gap", ["", "\n"])
def test_the_frontmatter_is_read_whether_or_not_a_blank_line_follows_it(tmp_path, gap):
    """With one, the block was cut a dash short, did not parse, and was taken for
    part of the page: a report filed under news/ was then read as the news."""
    from utils.news.kaia_news import NewsManager
    (tmp_path / "a_report.md").write_text(
        "---\ntitle: 'A report'\nkeywords:\n- radio\ndocument_type: report\n---\n" + gap
        + "# A report\n\n## Technology\n- the committee met twice in the spring\n")
    manager = NewsManager(str(tmp_path))
    manager.refresh()
    assert not manager.news_cache


def test_a_day_with_no_feeds_is_not_a_digest_filed(tmp_path, monkeypatch):
    """It printed that it found nothing and exited 0, which the bot logged as the
    day's digest being current."""
    from tools.maintenance.scrape_tech_news import TechNewsScraper
    scraper = TechNewsScraper()
    scraper.output_dir = tmp_path
    monkeypatch.setattr(scraper, "fetch_hacker_news", lambda: [])
    monkeypatch.setattr(scraper, "fetch_rss_feeds", lambda: [])
    assert scraper.run() is False and not list(tmp_path.iterdir())
    monkeypatch.setattr(scraper, "fetch_rss_feeds", lambda: [{"title": "A kernel release"}])
    monkeypatch.setattr(scraper, "generate_digest_markdown", lambda items: ("# digest\n", len(items)))
    assert scraper.run() is True and list(tmp_path.iterdir())


def test_only_a_dated_edition_is_news_and_its_latest_date_counts(tmp_path):
    """Notes on a framework, kept beside the news and dated the day they were read, filled
    all six places of "!news technology" with September."""
    story = "- A sufficiently long story about a thing that happened.\n"
    (tmp_path / "history").mkdir()
    (tmp_path / "history" / "framework.md").write_text("---\ndocument_type: reference\n---\n## TECHNOLOGY\n- Notes on a framework, long ago.\n")
    (tmp_path / "history" / "loose_notes.md").write_text("## TECHNOLOGY\n- Undated notes on something else.\n")
    (tmp_path / "tech_digest_20261220.md").write_text("## TECHNOLOGY\n" + story + "- Only in the older of the two editions.\n")
    (tmp_path / "tech_digest_20261226.md").write_text("## TECHNOLOGY\n" + story)
    manager = NewsManager(base_path=str(tmp_path))
    items = manager.get_news("technology", limit=6)
    assert [(i["date"], "older" in i["text"]) for i in items] == [("2026-12-26", False), ("2026-12-20", True)]
    assert items[0]["source"].endswith("20261226.md")
