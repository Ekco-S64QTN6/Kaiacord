"""ingest_manual_news rewrites the news corpus, so it is a dry run unless told
--apply, and its title normaliser works below frontmatter: prepending the
title above the '---' fence broke every brief update_kaia_news files."""
import importlib.util
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[3] / "tools/maintenance/ingest_manual_news.py"


@pytest.fixture
def tool():
    spec = importlib.util.spec_from_file_location("ingest_manual_news_under_test", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BRIEF = ("---\ntitle: News Brief - 2026-09-26\ncategory: news\n---\n\n"
         "# NEWS_BRIEF: 2026-09-26\n\n## EXECUTIVE_SUMMARY\nThings happened.\n")


def test_a_filed_brief_is_unchanged(tool):
    assert tool.normalize(BRIEF, False, "2026-09-26") == BRIEF


def test_the_title_goes_below_the_frontmatter(tool):
    out = tool.normalize("---\ntitle: x\n---\nTECH_OUTAGES\nstuff\n", False, "2026-09-26")
    assert out.startswith("---\ntitle: x\n---\n# NEWS_BRIEF: 2026-09-26\n")
    assert "## TECH_OUTAGES" in out


def test_a_bare_title_is_replaced_not_duplicated(tool):
    out = tool.normalize("NEWS_BRIEF: 2026-09-26\n\nSECURITY_INCIDENTS\nx\n", False, "2026-09-26")
    assert out.count("NEWS_BRIEF") == 1 and out.startswith("# NEWS_BRIEF: 2026-09-26")


def test_without_apply_nothing_is_touched(tool, tmp_path, monkeypatch):
    daily, weekly = tmp_path / "daily", tmp_path / "weekly"
    daily.mkdir(); weekly.mkdir()
    monkeypatch.setattr(tool, "KNOWLEDGE_DIR_DAILY", daily)
    monkeypatch.setattr(tool, "KNOWLEDGE_DIR_WEEKLY", weekly)
    monkeypatch.chdir(tmp_path)
    src = daily / "manual_news_2026-09-20.md"
    src.write_text("NEWS_BRIEF: 2026-09-20\nWORLD\nx\n")
    tool.ingest_manual_news()
    assert [p.name for p in daily.iterdir()] == [src.name]
    assert src.read_text() == "NEWS_BRIEF: 2026-09-20\nWORLD\nx\n"


@pytest.fixture
def news(tool, tmp_path, monkeypatch):
    """The importer over a news folder of its own; no model and no reindex."""
    base = tmp_path / "knowledge_base" / "news"
    (base / "daily").mkdir(parents=True)
    (base / "weekly").mkdir()
    (tmp_path / "news").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tool, "generate_summary", lambda *a, **k: None, raising=False)
    from utils.core import rag_utils
    monkeypatch.setattr(rag_utils, "request_reindex", lambda: True)
    return base, tmp_path / "news"


def _held(root):
    return {str(p.relative_to(root)): p.read_text() for p in root.rglob("*") if p.is_file()}


ONE, TWO = "NEWS_BRIEF: 2026-09-20\n\nWORLD\nthe first account\n", "NEWS_BRIEF: 2026-09-20\n\nWORLD\nanother account\n"


def test_two_different_briefs_for_one_day_are_both_left(tool, news, tmp_path, capsys):
    """One of them was filed and the other deleted, as if it said the same."""
    _base, inbox = news
    (inbox / "manual_news_2026-09-20.md").write_text(ONE)
    (inbox / "news 20260920.txt").write_text(TWO)
    before = _held(tmp_path)
    assert tool.ingest_manual_news(apply=True) == 1
    assert _held(tmp_path) == before
    assert "say different things" in capsys.readouterr().out


def test_the_same_brief_twice_is_filed_once(tool, news, tmp_path):
    base, inbox = news
    (inbox / "manual_news_2026-09-20.md").write_text(ONE)
    (inbox / "news 20260920.txt").write_text(ONE + "\n")
    assert not tool.ingest_manual_news(apply=True)
    assert list(_held(tmp_path)) == ["knowledge_base/news/daily/news_brief_20260920.md"]


def test_a_filed_brief_is_replaced_only_when_asked_and_kept(tool, news, tmp_path):
    base, inbox = news
    filed = base / "daily" / "news_brief_20260920.md"
    summary = base / "daily" / "news_summary_20260920.md"
    filed.write_text(tool.normalize(ONE, False, "2026-09-20"))
    summary.write_text("what the first one came to")
    (inbox / "manual_news_2026-09-20.md").write_text(TWO)
    assert tool.ingest_manual_news(apply=True) == 1 and "first account" in filed.read_text()
    assert not tool.ingest_manual_news(apply=True, replace=True)
    assert "another account" in filed.read_text()
    kept = " ".join((base / "_replaced" / p.name).read_text() for p in (base / "_replaced").iterdir())
    assert "first account" in kept and "what the first one came to" in kept
    assert not summary.exists() or "first one" not in summary.read_text()
