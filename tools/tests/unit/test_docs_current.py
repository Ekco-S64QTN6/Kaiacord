"""Documentation claims that can be checked against the code.

Most doc rot is unfalsifiable prose, but some of it is not: a command table, a
model list, a folder layout and a link are all things the repository can verify
about itself. Every assertion here corresponds to something that was actually
found stale on 2026-09-19 — `gemma2:2b` was still in three install guides a
month after the model was removed, and `!music` had never been documented.
"""
import re
from pathlib import Path

import pytest

DOCS = [p for p in Path("docs").rglob("*.md") if "reports" not in p.parts]
TRACKED = DOCS + [Path("README.md"), Path("CLAUDE.md")]


def test_every_command_in_the_registry_is_documented():
    """`registry.py` is the single source of truth for `!` commands, and says so.
    `!music` shipped without ever reaching the command guide."""
    from utils.commands.registry import COMMANDS

    doc = Path("docs/02-user-guide/commands.md").read_text(encoding="utf-8")
    missing = [c.name for c in COMMANDS if f"!{c.name.lstrip('!')}" not in doc]
    assert not missing, f"undocumented commands: {missing}"


def test_no_document_tells_anyone_to_pull_a_model_we_do_not_use():
    """Three install guides said `ollama pull gemma2:2b` for a month after the
    model was removed — a 1.6 GB download for something nothing loads."""
    offenders = []
    for p in TRACKED:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if "ollama pull" in line and "gemma2" in line:
                offenders.append(f"{p}: {line.strip()}")
    assert not offenders, offenders


def test_the_embedding_model_is_pulled_by_its_library_tag_and_copied_to_the_local_name():
    """`nomic-embed-text-cpu` is not in Ollama's library, so pulling it fails. The
    tag that exists is pulled and copied to the name the bot asks for."""
    offenders = []
    for p in TRACKED:
        text = p.read_text(encoding="utf-8", errors="replace")
        if "ollama pull nomic-embed-text-cpu" in text:
            offenders.append(f"{p}: pulls a tag that does not exist")
        if ("ollama pull nomic-embed-text\n" in text or "ollama pull nomic-embed-text " in text) \
                and "ollama cp nomic-embed-text nomic-embed-text-cpu" not in text:
            offenders.append(f"{p}: pulls the model without the copy the bot looks for")
    assert not offenders, offenders


def test_the_consumables_table_matches_the_registry():
    """Prices and healing drifted from the registry for months: Phoenix Down was
    listed at 80g and sold at 500g."""
    from utils.ttrpg.equipment_registry import CONSUMABLES

    by_name = {c["name"]: c for c in CONSUMABLES.values()}
    doc = Path("docs/ttrpg/aethelgard_system.md").read_text(encoding="utf-8")
    table = doc.split("## Consumables\n\n", 1)[1].split("\n\n", 1)[0]
    rows = [[cell.strip().replace("*", "") for cell in line.strip("|").split("|")]
            for line in table.splitlines() if line.startswith("|")][2:]
    assert len(rows) >= 10
    wrong = []
    for name, hp, price, tier in rows:
        item = by_name[re.sub(r" \(.*\)", "", name)]
        shown = (re.sub(r"\D", "", hp) or "0", re.sub(r"\D", "", price), tier)
        real = (str(item.get("hp_restore", 0)), str(item["value"]), str(item["tier"]))
        if shown != real:
            wrong.append(f"{name}: {shown} in the manual, {real} in the registry")
    assert not wrong, wrong


def test_relative_links_in_tracked_docs_resolve():
    broken = []
    for p in TRACKED:
        for m in re.finditer(r"\[[^\]]+\]\(([^)#][^)]*)\)",
                             p.read_text(encoding="utf-8", errors="replace")):
            target = m.group(1).split("#")[0]
            if not target or target.startswith(("http", "mailto")):
                continue
            if not (p.parent / target).exists():
                broken.append(f"{p} -> {target}")
    assert not broken, broken


def test_nothing_tracked_links_into_the_git_ignored_reports_tree():
    """`docs/reports/` holds user transcripts and runtime telemetry and is
    git-ignored, so a link into it resolves on the deployment machine and 404s
    for everyone else. CLAUDE.md §15 says so; two links were added anyway."""
    offenders = []
    for p in TRACKED:
        for m in re.finditer(r"\[[^\]]+\]\(([^)]*reports/[^)]*)\)",
                             p.read_text(encoding="utf-8", errors="replace")):
            offenders.append(f"{p} -> {m.group(1)}")
    assert not offenders, offenders


@pytest.mark.parametrize("folder", [
    "corrupt_files", "deep_dive_reports", "blogs", "system_logs",
])
def test_docs_do_not_reference_folders_that_were_merged_away(folder):
    """The knowledge_base top level was flattened from sixteen folders to twelve
    in September 2026. A doc naming a folder that no longer exists sends the
    reader somewhere empty."""
    offenders = []
    for p in DOCS:
        text = p.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if f"knowledge_base/{folder}" in line:
                offenders.append(f"{p}: {line.strip()[:90]}")
    assert not offenders, offenders


def test_in_page_anchors_resolve_and_fenced_code_is_not_a_heading(capsys):
    from tools.maintenance import check_md_anchors as anchors

    assert anchors.anchors_of("# A\n```bash\n# no\n```\n## B\n~~~\n```\n# no\n~~~\n# C") == {
        "A": "a", "B": "b", "C": "c"}
    broken = [str(p) for p in TRACKED if anchors.check(p)]
    assert not broken, capsys.readouterr().out


def test_claude_md_stays_inside_its_own_limit():
    """It is read whole at the start of every session, and it had grown past the
    size it sets itself with nothing to say so."""
    text = Path("CLAUDE.md").read_text(encoding="utf-8")
    limit = int(re.search(r"([\d,]+) characters \(`test_docs_current\.py` checks\)", text).group(1).replace(",", ""))
    assert len(text) <= limit, f"CLAUDE.md is {len(text):,} characters of {limit:,}: move detail to the docs"
    missing = [f for f in re.findall(r"`((?:utils|tools|docs|config|knowledge_base|finetune|scripts)/[\w./-]+\.(?:py|md|yaml|sh))`", text)
               if not f.startswith("docs/reports/") and not Path(f).exists()]      # that folder is git-ignored
    assert not missing, f"CLAUDE.md names files that do not exist: {missing}"
