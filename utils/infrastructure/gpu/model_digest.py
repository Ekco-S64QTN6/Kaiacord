"""Which build of a model a name stands for now.

A fine-tuned model is replaced under its own name (`ollama cp`), so the name alone does
not say which one wrote a reply.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Tuple

from utils.infrastructure.logging.swallowed import swallowed

#: A model is replaced by hand, a few times a month.
KEEP_S = 600.0
ASK_S = 3.0
_known: Dict[str, Tuple[float, str]] = {}


async def digest_of(client: Any, model: str) -> str:
    """The first twelve characters of the digest behind `model`, or "" when it can't be told."""
    kept = _known.get(model)
    if kept and time.monotonic() - kept[0] < KEEP_S:
        return kept[1]
    found = ""
    try:
        full = model if ":" in model else f"{model}:latest"
        listed = await asyncio.wait_for(client.list(), timeout=ASK_S)
        found = next((str(m["digest"]).removeprefix("sha256:")[:12] for m in listed["models"] if m["model"] == full), "")
    except Exception as _lost:
        swallowed(_lost)
    _known[model] = (time.monotonic(), found)
    return found
