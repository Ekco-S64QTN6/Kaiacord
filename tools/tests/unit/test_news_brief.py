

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


def test_grounding_retries_503_with_capped_exponential_backoff(monkeypatch):
    """A brief 503 must get a useful recovery window without dropping grounding."""
    import importlib.util
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location(
        "_ukn_retry", "tools/maintenance/update_kaia_news.py"
    )
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)

    class TemporaryUnavailable(Exception):
        pass

    class FlakyModels:
        def __init__(self):
            self.attempts = 0

        def generate_content(self, **kwargs):
            self.attempts += 1
            assert kwargs["config"].tools  # Google Search grounding remains mandatory.
            if self.attempts < 5:
                raise TemporaryUnavailable("503 UNAVAILABLE: model is busy")
            return SimpleNamespace(text=(
                "# NEWS_BRIEF: 2026-11-03\n\n"
                "## EXECUTIVE_SUMMARY\nA verified report was published.\n\n"
                "## GENERAL_NEWS\n" + "- A verified report was published today. - *AP*\n" * 9
            ))

    models = FlakyModels()
    updater = ukn.KaiaNewsUpdater.__new__(ukn.KaiaNewsUpdater)
    updater.client = SimpleNamespace(models=models)
    updater.model_name = "gemini-2.5-flash"
    updater.today = "2026-11-03"
    sleeps = []

    monkeypatch.setattr(ukn, "ServerError", TemporaryUnavailable)
    monkeypatch.setattr(ukn.random, "uniform", lambda _low, high: high)
    monkeypatch.setattr(ukn.time, "sleep", sleeps.append)

    brief = updater.generate_daily_brief()

    assert "A verified report was published today" in brief
    assert models.attempts == 5
    assert sleeps == [10, 20, 40, 60]
    assert [ukn.grounding_retry_delay(n) for n in range(1, 7)] == [
        10, 20, 40, 60, 60, 60
    ]


def test_grounding_retry_delay_uses_full_jitter(monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_ukn_jitter", "tools/maintenance/update_kaia_news.py"
    )
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)

    bounds = []
    def midpoint(low, high):
        bounds.append((low, high))
        return (low + high) / 2

    monkeypatch.setattr(ukn.random, "uniform", midpoint)
    assert [ukn.grounding_retry_delay(n) for n in range(1, 7)] == [
        5, 10, 20, 30, 30, 30
    ]
    assert bounds == [
        (0.0, 10.0), (0.0, 20.0), (0.0, 40.0),
        (0.0, 60.0), (0.0, 60.0), (0.0, 60.0),
    ]


def test_permanent_api_error_is_not_retried(monkeypatch, capsys):
    import importlib.util
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location(
        "_ukn_permanent", "tools/maintenance/update_kaia_news.py"
    )
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)

    class PermanentAPIError(Exception):
        code = 400

    class FailingModels:
        attempts = 0
        def generate_content(self, **_kwargs):
            self.attempts += 1
            raise PermanentAPIError("invalid request")

    models = FailingModels()
    updater = ukn.KaiaNewsUpdater.__new__(ukn.KaiaNewsUpdater)
    updater.client = SimpleNamespace(models=models)
    updater.model_name = "gemini-2.5-flash"
    updater.today = "2026-11-05"
    sleeps = []

    monkeypatch.setattr(ukn, "APIError", PermanentAPIError)
    monkeypatch.setattr(ukn.time, "sleep", sleeps.append)

    import pytest
    with pytest.raises(Exception, match="after 1 attempt"):
        updater.generate_daily_brief()

    assert models.attempts == 1
    assert sleeps == []
    assert "[NEWS_RETRYABLE_EXHAUSTED]" not in capsys.readouterr().out



def test_empty_grounded_response_records_candidate_diagnostics_without_content():
    import importlib.util
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location(
        "_ukn_empty", "tools/maintenance/update_kaia_news.py"
    )
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)

    response = SimpleNamespace(
        candidates=[SimpleNamespace(
            finish_reason="STOP",
            finish_message="Model returned no user-visible text.",
            content=SimpleNamespace(parts=[
                SimpleNamespace(text=None, function_call=None, inline_data=None)
            ]),
        )],
        prompt_feedback=SimpleNamespace(block_reason=None),
        usage_metadata=SimpleNamespace(prompt_token_count=900, candidates_token_count=0),
        model_version="gemini-2.5-flash-test",
        response_id="resp-123",
    )
    details = ukn._empty_response_diagnostics(response)
    assert "finish_reason" in details and "STOP" in details
    assert "finish_message" in details and "no user-visible text" in details
    assert "part_count" in details and "has_text" in details
    assert "output_tokens=0" in details
    assert "model_version=gemini-2.5-flash-test" in details
    assert "resp-123" in details
    assert "private prompt" not in details



def test_candidate_text_parts_are_joined_as_real_lines():
    import importlib.util
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location(
        "_ukn_parts", "tools/maintenance/update_kaia_news.py"
    )
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)

    response = SimpleNamespace(
        text=None,
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[
            SimpleNamespace(text="First verified story."),
            SimpleNamespace(text="Second verified story."),
        ]))],
    )
    assert ukn._extract_response_text(response) == (
        "First verified story.\nSecond verified story."
    )


def test_exhausted_transient_grounding_failure_emits_followup_marker(monkeypatch, capsys):
    import importlib.util
    from types import SimpleNamespace
    import pytest

    spec = importlib.util.spec_from_file_location(
        "_ukn_followup_signal", "tools/maintenance/update_kaia_news.py"
    )
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)

    class TemporaryUnavailable(Exception):
        pass

    class BusyModels:
        def generate_content(self, **_kwargs):
            raise TemporaryUnavailable("503 UNAVAILABLE")

    updater = ukn.KaiaNewsUpdater.__new__(ukn.KaiaNewsUpdater)
    updater.client = SimpleNamespace(models=BusyModels())
    updater.model_name = "gemini-2.5-flash"
    updater.today = "2026-11-05"

    monkeypatch.setattr(ukn, "ServerError", TemporaryUnavailable)
    monkeypatch.setattr(ukn, "GROUNDING_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(ukn.random, "uniform", lambda _low, _high: 0)
    monkeypatch.setattr(ukn.time, "sleep", lambda _seconds: None)

    with pytest.raises(Exception, match="after 2 attempts"):
        updater.generate_daily_brief()

    assert "[NEWS_RETRYABLE_EXHAUSTED]" in capsys.readouterr().out


def test_the_client_asks_for_the_api_version_that_serves_search_grounding(monkeypatch, tmp_path):
    """google-genai 3.x defaults the Gemini API to v1, which answers the search tool with
    400 INVALID_ARGUMENT: no brief was filed from 29 Nov until the client named v1beta."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_ukn_api_version", "tools/maintenance/update_kaia_news.py"
    )
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)

    monkeypatch.delenv("GOOGLE_GENAI_API_VERSION", raising=False)
    monkeypatch.chdir(tmp_path)
    updater = ukn.KaiaNewsUpdater("test-key-not-real")

    assert updater.client._api_client._http_options.api_version == "v1beta"


def _news_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_ukn_quota", "tools/maintenance/update_kaia_news.py")
    ukn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukn)
    return ukn


def _quota_error(ukn, quota_id, delay="31s"):
    return ukn.APIError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota_id}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}})


def _updater(ukn, generate):
    from types import SimpleNamespace
    updater = ukn.KaiaNewsUpdater.__new__(ukn.KaiaNewsUpdater)
    updater.client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    updater.model_name = "gemini-2.5-flash"
    updater.today = "2026-12-02"
    return updater


def test_a_spent_daily_quota_is_asked_once_and_named(monkeypatch, capsys):
    import pytest
    ukn = _news_tool()
    calls = []

    def generate(**_kw):
        calls.append(1)
        raise _quota_error(ukn, "GenerateRequestsPerDayPerProjectPerModel-FreeTier")

    monkeypatch.setattr(ukn.time, "sleep", lambda _s: None)
    with pytest.raises(Exception, match="after 1 attempt"):
        _updater(ukn, generate).generate_daily_brief()
    out = capsys.readouterr().out
    assert len(calls) == 1 and "GenerateRequestsPerDay" in out
    assert "[NEWS_RETRYABLE_EXHAUSTED]" not in out


def test_a_per_minute_quota_waits_as_long_as_it_asks(monkeypatch):
    from types import SimpleNamespace
    ukn = _news_tool()
    brief = "# NEWS_BRIEF\n\n## GENERAL_NEWS\n" + "- A story.\n" * 20
    answers = [_quota_error(ukn, "GenerateRequestsPerMinutePerProject"), SimpleNamespace(text=brief)]

    def generate(**_kw):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    sleeps = []
    monkeypatch.setattr(ukn.random, "uniform", lambda _l, _h: 0)
    monkeypatch.setattr(ukn.time, "sleep", sleeps.append)
    assert _updater(ukn, generate).generate_daily_brief().startswith("# NEWS_BRIEF")
    assert sleeps == [31.0]


def test_a_brief_of_one_story_is_not_filed_as_the_day(monkeypatch):
    import pytest
    from types import SimpleNamespace
    ukn = _news_tool()
    thin = "# NEWS_BRIEF\n\n## BUSINESS\n- One outage, still going.\n- Jobs: No verified developments today.\n"
    monkeypatch.setattr(ukn, "GROUNDING_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(ukn.random, "uniform", lambda _l, _h: 0)
    monkeypatch.setattr(ukn.time, "sleep", lambda _s: None)
    with pytest.raises(Exception, match="1 verified stories"):
        _updater(ukn, lambda **_kw: SimpleNamespace(text=thin)).generate_daily_brief()


def test_the_filed_summary_ends_on_a_whole_word():
    import yaml
    ukn = _news_tool()
    brief = "# NEWS_BRIEF\n\n## EXECUTIVE_SUMMARY\n" + "verified developments continue " * 30 + "\n\n## GENERAL_NEWS\n- x\n"
    front = yaml.safe_load(ukn.with_frontmatter(brief, "2026-12-02").split("---")[1])
    assert len(front["summary"]) <= 400
    assert front["summary"].rstrip("…").split()[-1] in {"verified", "developments", "continue"}


def test_a_refusal_that_names_no_quota_is_asked_once_and_explained(monkeypatch, capsys):
    """What a model with no search allowance answers: a 429 with only a help link."""
    import pytest
    ukn = _news_tool()
    calls = []

    def generate(**kw):
        calls.append(kw["model"])
        raise ukn.APIError(429, {"error": {
            "code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your current quota.",
            "details": [{"@type": "type.googleapis.com/google.rpc.Help", "links": [{"url": "https://x"}]}]}})

    monkeypatch.setattr(ukn.time, "sleep", lambda _s: None)
    with pytest.raises(ukn.NewsUnavailable, match="refused gemini-2.5-flash .*naming no quota.*after 1 attempt"):
        _updater(ukn, generate).generate_daily_brief()
    assert len(calls) == 1
    assert "[NEWS_RETRYABLE_EXHAUSTED]" not in capsys.readouterr().out


def test_the_updater_reports_a_missing_brief_in_one_line(tmp_path):
    """Run as the bot runs it, with a client that refuses: one line on stderr, no traceback."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    stub = tmp_path / "run.py"
    stub.write_text(
        "import runpy, sys\n"
        "from google import genai\n"
        "class Models:\n"
        "    def generate_content(self, **kw):\n"
        "        from google.genai.errors import APIError\n"
        "        raise APIError(429, {'error': {'code': 429, 'status': 'RESOURCE_EXHAUSTED', 'message': 'm',\n"
        "                                       'details': []}})\n"
        "class Client:\n"
        "    def __init__(self, **kw): self.models = Models()\n"
        "genai.Client = Client\n"
        f"sys.path.insert(0, {str(root)!r})\n"
        f"runpy.run_path({str(root / 'tools/maintenance/update_kaia_news.py')!r}, run_name='__main__')\n")
    env = {**os.environ, "GEMINI_API_KEY": "not-a-key", "KAIACORD_LOG_FILE": os.devnull}
    done = subprocess.run([sys.executable, str(stub)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1
    lines = [ln for ln in done.stderr.splitlines() if ln.strip() and "Warning" not in ln]
    assert "naming no quota" in lines[-1] and "Traceback" not in done.stderr, done.stderr
