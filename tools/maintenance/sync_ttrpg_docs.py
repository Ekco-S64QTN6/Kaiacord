#!/usr/bin/env python3
"""Rebuild Kaia's copies of the Aethelgard documents from `docs/ttrpg/`.

She answers players from `knowledge_base/books/`, which git ignores, so the
copies there do not change when the documents do. This writes each one again:
the copy's own frontmatter is kept, the sections only a developer reads are left
out, and a reindex is requested when something changed.

    venv/bin/python3 tools/maintenance/sync_ttrpg_docs.py           # what is stale
    venv/bin/python3 tools/maintenance/sync_ttrpg_docs.py --check   # exit 1 if any
    venv/bin/python3 tools/maintenance/sync_ttrpg_docs.py --apply
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

#: document in docs/ttrpg -> (copy in knowledge_base/books, its title if there is
#: no copy yet, the `## ` sections left out, by how they start)
COPIES = {
    "aethelgard_system.md": (
        "Book - Aethelgard TTRPG System Specification.md",
        "Aethelgard System Reference & Player Manual",
        ("System Architecture", "Multi-file Persistence", "Balance targets", "Narration System"),
    ),
    "aethelgard_lore_bible.md": (
        "Book - Aethelgard Lore Bible.md",
        "Aethelgard Lore Bible",
        ("TABLE OF CONTENTS", "APPENDIX A"),
    ),
}


def without_sections(text: str, starts: tuple[str, ...]) -> str:
    """`text` less every `## ` section whose heading starts with one of `starts`."""
    kept, skipping, fenced = [], False, False
    for line in text.split("\n"):
        if line.startswith("```"):
            fenced = not fenced
        if line.startswith("## ") and not fenced:
            skipping = line[3:].strip().startswith(starts)
        if not skipping:
            kept.append(line)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(kept))
    return re.sub(r"\n---\n(?:\s*---\n)+", "\n---\n", body)


def render(source: Path, copy: Path, title: str, starts: tuple[str, ...]) -> str:
    """The copy as it should read. Raises `yaml.YAMLError` on broken frontmatter."""
    from utils.core.frontmatter import dump_frontmatter, parse_frontmatter

    meta: dict = {}
    if copy.exists():
        meta, _ = parse_frontmatter(copy.read_text(encoding="utf-8"))
    if not meta:
        meta = {"title": title, "document_type": "reference"}
    return dump_frontmatter(meta) + without_sections(source.read_text(encoding="utf-8"), starts)


def stale(docs: Path, books: Path) -> list[tuple[Path, str]]:
    """Each copy that differs from its document, with the text it should have."""
    out = []
    for name, (copy_name, title, starts) in COPIES.items():
        copy = books / copy_name
        wanted = render(docs / name, copy, title, starts)
        if not copy.exists() or copy.read_text(encoding="utf-8") != wanted:
            out.append((copy, wanted))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the copies (default: report only)")
    parser.add_argument("--check", action="store_true", help="exit 1 if a copy is stale")
    args = parser.parse_args()

    found = stale(ROOT / "docs" / "ttrpg", ROOT / "knowledge_base" / "books")
    if not found:
        print("Both copies match docs/ttrpg/.")
        return 0
    for copy, wanted in found:
        print(f"{'writing' if args.apply else 'stale'}: {copy.name} ({len(wanted):,} characters)")
    if not args.apply:
        print("Nothing written. Use --apply.")
        return 1 if args.check else 0

    from utils.core.atomic_write import write_atomic
    from utils.core.rag_utils import request_reindex
    for copy, wanted in found:
        write_atomic(copy, wanted)
    if not request_reindex():
        print("The reindex could not be requested: she keeps the old text until the next sweep.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
