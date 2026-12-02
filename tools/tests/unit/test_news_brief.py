

def test_a_brief_with_no_stories_is_a_failed_generation():
    """26 Sept's brief: every section 'No verified developments', logged as generated successfully."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_ukn", "tools/maintenance/update_kaia_news.py")
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)
    empty = ("---\nkeywords:\n- news brief\n- no developments\n---\n# NEWS_BRIEF: 2026-09-26\n\n"
             "## EXECUTIVE_SUMMARY\nThe news landscape remains quiet.\n\n"
             "## GENERAL_NEWS\n- No verified developments today.\n\n## US_POLITICS\n- No verified developments today.\n")
    assert ukn.story_count(empty) == 0
    assert ukn.story_count(empty + "\n## SECURITY_INCIDENTS\n- A real breach.\n- QUOTE: \"x\" - Someone\n") == 1


def _news_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_ukn_feeds", "tools/maintenance/update_kaia_news.py")
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)
    return ukn


def test_the_filed_summary_ends_on_a_whole_word():
    import yaml
    ukn = _news_tool()
    brief = "# NEWS_BRIEF\n\n## EXECUTIVE_SUMMARY\n" + "verified developments continue " * 30 + "\n\n## GENERAL_NEWS\n- x\n"
    front = yaml.safe_load(ukn.with_frontmatter(brief, "2026-12-02").split("---")[1])
    assert len(front["summary"]) <= 400
    assert front["summary"].rstrip("…").split()[-1] in {"verified", "developments", "continue"}


def test_a_day_the_feeds_did_not_answer_is_not_filed_and_is_tried_again(monkeypatch, tmp_path, capsys):
    import pytest
    ukn = _news_tool()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ukn.feeds, "gather", lambda: ([], ["BBC News (GENERAL_NEWS): URLError: timed out"]))
    with pytest.raises(ukn.NewsUnavailable, match="only 0 stories .*BBC News"):
        ukn.KaiaNewsUpdater().run()
    assert "[NEWS_RETRYABLE_EXHAUSTED]" in capsys.readouterr().out
    assert not list((tmp_path / "knowledge_base/news/daily").glob("news_brief_*"))


def test_the_updater_reports_a_missing_brief_in_one_line(tmp_path):
    """Run as the bot runs it, with feeds that refuse: one line on stderr, no traceback, no key needed."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    stub = tmp_path / "run.py"
    stub.write_text(
        "import runpy, sys\n"
        f"sys.path.insert(0, {str(root)!r})\n"
        "from utils.news import feeds\n"
        "feeds.gather = lambda: ([], ['BBC News (GENERAL_NEWS): URLError: refused'])\n"
        f"runpy.run_path({str(root / 'tools/maintenance/update_kaia_news.py')!r}, run_name='__main__')\n")
    env = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
    env["KAIACORD_LOG_FILE"] = os.devnull
    done = subprocess.run([sys.executable, str(stub)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1
    lines = [ln for ln in done.stderr.splitlines() if ln.strip() and "Warning" not in ln]
    assert "news feeds" in lines[-1] and "Traceback" not in done.stderr, done.stderr
