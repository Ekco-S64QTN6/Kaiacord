"""An option in the defaults does something, and an option read is in the defaults.

`features.hallucination_detection: true` and thirty more like it sat in the file
with a comment each, and nothing read them: a switch that turns nothing off."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
DEFAULTS = yaml.safe_load((ROOT / "config" / "default_config.yaml").read_text(encoding="utf-8"))
SOURCES = {p: p.read_text(encoding="utf-8") for base in ("utils", "tools/maintenance", "tools/admin", "scripts")
           for p in (ROOT / base).rglob("*.py")} | {ROOT / "Kaiacord.py": (ROOT / "Kaiacord.py").read_text(encoding="utf-8")}
CODE = "\n".join(SOURCES.values())

#: Read, and deliberately not in the file: a secret from .env.
NOT_DOCUMENTED = {"discord.token"}


def _leaves(node, path=()):
    for key, value in node.items():
        if isinstance(value, dict) and value:
            yield from _leaves(value, path + (str(key),))
        else:
            yield path + (str(key),)


def _is_read(path: tuple) -> bool:
    """Named in full, or its section is fetched somewhere and that file names the rest."""
    if re.search(rf"""["']{re.escape('.'.join(path))}["']""", CODE):
        return True
    for cut in range(len(path) - 1, 0, -1):
        section = re.escape(".".join(path[:cut]))
        if re.search(rf"""["']{section}\.\{{""", CODE):                 # f"section.{key}"
            return True
        fetched = re.compile(rf"""(?:get|get_path|_cfg|_conf|_option)\(\s*["']{section}["']""")
        users = [text for text in SOURCES.values() if fetched.search(text)]
        if users:
            return any(all(re.search(rf"\b{re.escape(part)}\b", text) for part in path[cut:]) for text in users)
    return False


def test_every_option_in_the_defaults_is_read():
    dead = [".".join(path) for path in _leaves(DEFAULTS) if not _is_read(path)]
    assert not dead, f"nothing reads: {dead}"


def _present(name: str) -> bool:
    node = DEFAULTS
    for part in name.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def test_every_option_read_by_name_is_in_the_defaults():
    asked = set(re.findall(r"""\.(?:get|get_path)\(\s*["']([a-z0-9_]+(?:\.[a-z0-9_]+)+)["']""", CODE))
    ours = {name for name in asked - NOT_DOCUMENTED if name.split(".")[0] in DEFAULTS}
    missing = sorted(name for name in ours if not _present(name))
    assert len(ours) > 100 and not missing, f"read and not documented: {missing}"
