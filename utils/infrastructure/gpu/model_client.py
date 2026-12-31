"""The bot's connection to Ollama.

A model that can think does so unless it is told not to, and Gemma 4 is one: every
line would wait for pages nobody reads, and a short `num_predict` would be spent before
the first word of the answer. Nothing in the bot reads a model's thinking, so it is
switched off here, once, for every call. A model that can't think takes the same
request as it always did.
"""
from __future__ import annotations

from typing import Any

import ollama


class ModelClient(ollama.AsyncClient):
    """`ollama.AsyncClient` that asks for the answer alone, unless a call says otherwise."""

    async def chat(self, *args: Any, think: Any = False, **kwargs: Any) -> Any:
        return await super().chat(*args, think=think, **kwargs)

    async def generate(self, *args: Any, think: Any = False, **kwargs: Any) -> Any:
        return await super().generate(*args, think=think, **kwargs)
