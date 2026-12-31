"""Every route into knowledge_base/ has to leave retrievable metadata.

Three paths write into the corpus, and each was leaving something out:

  * Discord chat logging creates every daily file with `summary: ""` and
    `keywords: []` — it has to, the day has not happened yet — and nothing
    filled them in. 51 of 144 were still empty, in the `logs` index, which is
    where her memory of a conversation actually comes from.
  * `!youtube` derives keywords by splitting the title, so "AI Can Reproduce.
    Who Controls Its Children?" yielded Can, Who, Its.
  * `!download` went through `process_ingress`, fixed separately in 67cecbe.
"""
import inspect

import pytest

from tools.maintenance.youtube_to_kb_md import derive_keywords


def test_title_function_words_are_not_keywords():
    kws = derive_keywords("AI Can Reproduce. Who Controls Its Children?",
                          "Gabriel Torch", "body text here")
    for junk in ("Can", "Who", "Its"):
        assert junk not in kws, f"{junk!r} is still treated as a topic"


def test_real_title_terms_survive():
    """The title and channel are genuine topical signals — a name there is a
    topic, which is why they are added unconditionally."""
    kws = derive_keywords("Cory Doctorow on AI", "Novara Media", "body text")
    assert "Doctorow" in kws and "Novara" in kws


def test_sentence_openers_are_still_excluded():
    """The pre-existing guard must survive the expanded stop list."""
    body = "Yeah. Well I think so. Right. Okay. " * 6
    assert not {"Yeah", "Well", "Right", "Okay"} & set(derive_keywords("", "", body))


def test_the_enrichment_task_is_actually_started():
    from utils.core.background_tasks import CoreTaskManager

    start = inspect.getsource(CoreTaskManager.start)
    assert "metadata_enrichment_task.start()" in start, "task defined but never started"


def test_enrichment_is_configurable():
    import yaml

    cfg = yaml.safe_load(open("config/default_config.yaml"))
    kb = cfg.get("knowledge_base", {})
    assert kb.get("auto_enrich") is True
    assert isinstance(kb.get("auto_enrich_limit"), int)


# ── Cut off half way ─────────────────────────────────────────────────

def _ingress_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ingress_under_test", "tools/maintenance/process_ingress.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _staged(ip, tmp_path, monkeypatch, **meta):
    """A preformatted page in the staging folder of a corpus of its own."""
    import json
    kb = tmp_path / "kb"
    ingress = kb / "_ingress"
    ingress.mkdir(parents=True)
    monkeypatch.setattr(ip, "KB", kb)
    log = tmp_path / "fixes.jsonl"
    monkeypatch.setattr("utils.infrastructure.monitoring.telemetry_paths.telemetry_path", lambda p: str(log))
    page = ingress / "Transcript - A Talk.md"
    page.write_text("---\ntitle: A Talk\n---\n\n" + "what was said. " * 60, encoding="utf-8")
    page.with_suffix(".meta.json").write_text(json.dumps(
        {"folder": "transcripts", "title": "A Talk", "preformatted": True, **meta}), encoding="utf-8")
    return kb, page, log


def _filed(kb):
    return sorted(str(p.relative_to(kb)) for p in kb.rglob("*.md") if "_ingress" not in p.parts)


@pytest.mark.parametrize("after", ["the document", "the note that it is written"])
def test_a_filing_cut_off_is_finished_and_not_done_again(tmp_path, monkeypatch, after):
    """Stopped between writing the page and clearing the staged copy, the next pass filed
    the same page a second time under another name."""
    ip = _ingress_tool()
    kb, page, _log = _staged(ip, tmp_path, monkeypatch)
    real, wrote = ip.write_atomic, []

    def until(path, text, *a, **k):
        real(path, text, *a, **k)
        wrote.append(str(path))
        if len(wrote) == (2 if after == "the document" else 3):
            raise KeyboardInterrupt
    monkeypatch.setattr(ip, "write_atomic", until)
    with pytest.raises(KeyboardInterrupt):
        ip.process_one(page, dry_run=False)
    first = _filed(kb)
    assert len(first) == 1 and page.exists()
    monkeypatch.setattr(ip, "write_atomic", real)
    ok, said = ip.process_one(page, dry_run=False)
    assert ok and first[0] in said and _filed(kb) == first
    assert list((kb / "_ingress").iterdir()) == []


def test_the_place_named_in_a_sidecar_has_to_be_in_the_library_and_the_same(tmp_path, monkeypatch):
    ip = _ingress_tool()
    kb, _page, _log = _staged(ip, tmp_path, monkeypatch)
    (kb / "documents").mkdir()
    (kb / "documents" / "x.md").write_text("somebody else's page")
    (tmp_path / "out.md").write_text("out")
    assert ip._filed_as({}) is None
    assert ip._filed_as({"filing": {"dest": "documents/x.md", "sha256": "0"}}) is None
    assert ip._filed_as({"filing": {"dest": "../out.md", "sha256": "0", "written": True}}) is None


def test_corrected_names_that_could_not_be_recorded_keep_the_staged_copy(tmp_path, monkeypatch):
    """The sidecar was deleted whether or not the record of what had been changed was written."""
    import json
    ip = _ingress_tool()
    kb, page, log = _staged(ip, tmp_path, monkeypatch, name_corrections={"house ATT": "House Atreides"})
    log.mkdir()                                   # nothing can be written there
    ok, said = ip.process_one(page, dry_run=False)
    assert ok and "not recorded" in said and page.exists() and page.with_suffix(".meta.json").exists()
    log.rmdir()
    for _ in range(2):
        meta = json.loads(page.with_suffix(".meta.json").read_text()) if page.exists() else None
        if meta:
            assert ip.process_one(page, dry_run=False)[0]
    assert len(_filed(kb)) == 1 and not page.exists()
    [row] = [json.loads(line) for line in log.read_text().splitlines()]
    assert row["corrections"] == {"house ATT": "House Atreides"} and row["file"] == _filed(kb)[0]
    # Taken up again after it was recorded, it is not recorded twice.
    assert ip._record_name_corrections(kb / row["file"], {"name_corrections": row["corrections"]})
    assert len(log.read_text().splitlines()) == 1


@pytest.mark.parametrize("text, body", [
    ("---\ntitle: X\n---\n\nthe page", "the page"),
    ("---\n\nA page that opens with a rule.\n\n---\n\nand goes on", None),
    ("---\nnot closed: at all\nand on it goes", None),
    ("no header\n\n---\n\nat all", None),
])
def test_only_a_header_is_taken_off_a_page(text, body):
    """What stood between two rules at the top of a page was thrown away with them."""
    from utils.core.frontmatter import body_of
    assert body_of(text) == (text if body is None else body)
