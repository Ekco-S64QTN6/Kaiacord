"""A stranger's page is read in a child with limits, and never on the event loop."""
import asyncio
import threading
import time

import pytest

from utils.core import html_document, html_worker, link_readers


def test_a_long_flat_page_costs_its_length_and_not_its_square():
    page = "<p>a</p>" * 25_000                      # 200 KB: over half a minute when each tag was marked in place
    began = time.monotonic()
    assert link_readers.page_text("https://example.com/a", page).count("\n") == 24_999
    assert time.monotonic() - began < 8


def test_the_child_reads_a_page_and_a_document():
    page = "<html><meta property='og:title' content='Salt light'><nav>menu</nav><main><p>" + "the tide goes out. " * 30 + "</p></main></html>"
    assert html_worker.page_text("https://example.com/a", page).startswith("Salt light\nthe tide goes out.")
    title, body, meta = html_worker.document(
        b'<title>Salt light</title><meta name="author" content="A. Writer"><h1>Salt</h1><p>The tide.</p>',
        "https://example.com/a")
    assert (title, meta) == ("Salt light", {"author": "A. Writer"}) and "The tide." in body


def test_a_page_past_its_limit_is_stopped_and_said_to_be_unread(monkeypatch):
    monkeypatch.setattr(html_worker, "PAGE_MEMORY", 60 * 1024 * 1024)
    assert html_worker.page_text("https://example.com/a", "<p>a</p>" * 100_000) is None


def test_a_line_that_is_one_link_is_told_without_trying_every_pair():
    assert html_document.is_link_line("[Home](/index)") and html_document.is_link_line("[](x)")
    assert not html_document.is_link_line("[Home](/index) and more") and not html_document.is_link_line("[a] (b)")
    hostile = "[" + "](](](" * 40_000
    began = time.monotonic()
    kept = html_document.clean_markdown(f"{hostile}\n" + "a real line of text that is long enough to be kept as it is")
    assert time.monotonic() - began < 1 and "a real line" in kept


def test_a_download_is_cleaned_off_the_event_loop(tmp_path, monkeypatch):
    from utils.commands import download_handler as dl
    from tools.tests.unit.test_command_gate_and_download_limits import _fake_session
    seen = []
    monkeypatch.setattr(dl, "clean_markdown", lambda text: seen.append(threading.current_thread()) or text)
    monkeypatch.setattr(dl, "write_atomic", lambda *a, **k: None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dl, "is_safe_url", lambda u: True)
    monkeypatch.setattr(dl.aiohttp, "ClientSession", _fake_session("text/plain", b"plain words here " * 40))
    asyncio.run(dl._download_and_convert("https://example.com/a.txt", "someone", ""))
    assert seen and seen[0] is not threading.main_thread()


@pytest.mark.parametrize("title", ["雪" * 80, "e\u0301" * 90, "a" * 300])
def test_a_long_title_in_any_script_fits_a_file_name(title):
    from datetime import datetime
    from utils.commands.download_handler import _make_filename
    name = _make_filename(title, datetime(2026, 12, 31))
    assert len((name.removesuffix(".md") + ".meta.json").encode()) + 40 <= 255
