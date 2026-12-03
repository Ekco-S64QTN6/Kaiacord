"""Kaia's copies of the Aethelgard documents follow `docs/ttrpg/`."""
import pytest

from tools.maintenance import sync_ttrpg_docs as sync
from utils.core.frontmatter import parse_frontmatter


@pytest.fixture
def tree(tmp_path):
    docs, books = tmp_path / "docs", tmp_path / "books"
    docs.mkdir(), books.mkdir()
    (docs / "aethelgard_system.md").write_text(
        "# Manual\n\n## System Architecture\n\n```\n## not a heading\n```\n\nfiles\n\n---\n\n## The World\n\nplayers\n")
    (docs / "aethelgard_lore_bible.md").write_text("# Lore\n\n## 1. THE WORLD\n\nold\n")
    return docs, books


def written(docs, books):
    for copy, wanted in sync.stale(docs, books):
        copy.write_text(wanted)


def test_a_copy_keeps_its_frontmatter_and_loses_the_developer_sections(tree):
    docs, books = tree
    copy = books / "Book - Aethelgard TTRPG System Specification.md"
    copy.write_text("---\ntitle: Hers\nkeywords:\n- rpg\n---\nhut costs 50k\n")
    written(docs, books)
    meta, body = parse_frontmatter(copy.read_text())
    assert meta == {"title": "Hers", "keywords": ["rpg"]}
    assert "players" in body and "# Manual" in body
    assert "files" not in body and "50k" not in body
    assert "not a heading" not in body      # a fence inside a dropped section ends nothing


def test_nothing_is_stale_after_a_rebuild_and_a_changed_document_is(tree):
    docs, books = tree
    written(docs, books)
    assert sync.stale(docs, books) == []
    (docs / "aethelgard_lore_bible.md").write_text("# Lore\n\n## 1. THE WORLD\n\nnew\n")
    assert [c.name for c, _ in sync.stale(docs, books)] == ["Book - Aethelgard Lore Bible.md"]


def test_every_section_it_drops_is_a_section_the_document_has():
    for name, (_, _, starts) in sync.COPIES.items():
        headings = [line[3:].strip() for line in (sync.ROOT / "docs" / "ttrpg" / name).read_text().split("\n")
                    if line.startswith("## ")]
        for start in starts:
            assert any(h.startswith(start) for h in headings), (name, start)


def test_a_report_writes_nothing(tree, monkeypatch, capsys):
    docs, books = tree
    monkeypatch.setattr(sync, "stale", lambda *_: [(books / "x.md", "text")])
    monkeypatch.setattr("sys.argv", ["sync_ttrpg_docs.py", "--check"])
    assert sync.main() == 1
    assert not (books / "x.md").exists()
    assert "Nothing written" in capsys.readouterr().out
