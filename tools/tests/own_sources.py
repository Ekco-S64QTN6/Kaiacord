"""The Python files that are ours, for tests that read all of them.

`finetune/` also holds whole other programs: a virtual environment and a llama.cpp
checkout for each model family it trains, and the downloaded models. They are never
walked into: a virtual environment alone is tens of thousands of files.
"""
import os
from pathlib import Path
from typing import Iterator

#: A folder whose name starts with one of these is somebody else's code, or no code.
NOT_OURS = ("venv", ".venv", "llama.cpp", "base-models", "site-packages", "__pycache__")


def python_files(top: Path) -> Iterator[Path]:
    """Every `.py` below `top` that is ours, in a fixed order."""
    for folder, subfolders, names in os.walk(top):
        subfolders[:] = sorted(s for s in subfolders if not s.startswith(NOT_OURS))
        for name in sorted(names):
            if name.endswith(".py"):
                yield Path(folder) / name
