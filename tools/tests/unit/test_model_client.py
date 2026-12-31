"""The bot never asks a model to think aloud, whichever model it is."""
import json
import re
from pathlib import Path

import httpx
import pytest

from utils.infrastructure.gpu.model_client import ModelClient

ROOT = Path(__file__).resolve().parents[3]


def _client(sent: list) -> ModelClient:
    def answer(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"model": "m", "message": {"role": "assistant", "content": "hey"},
                                         "response": "hey", "done": True})
    return ModelClient(transport=httpx.MockTransport(answer))


@pytest.mark.asyncio
async def test_every_call_asks_for_the_answer_alone():
    sent: list = []
    client = _client(sent)
    reply = await client.chat(model="m", messages=[{"role": "user", "content": "hi"}], options={"num_ctx": 8}, keep_alive=-1)
    await client.generate(model="m", prompt=".", keep_alive=-1)
    assert reply["message"]["content"] == "hey"
    assert [(path, body["think"]) for path, body in sent] == [("/api/chat", False), ("/api/generate", False)]
    # What the runner is chosen by goes out as it came in, or the model would be loaded again.
    assert sent[0][1]["options"] == {"num_ctx": 8} and sent[0][1]["keep_alive"] == -1


@pytest.mark.asyncio
async def test_a_call_that_wants_it_can_still_ask():
    sent: list = []
    await _client(sent).chat(model="m", messages=[{"role": "user", "content": "hi"}], think=True)
    assert sent[0][1]["think"] is True


def test_the_bot_is_built_on_it():
    source = (ROOT / "Kaiacord.py").read_text(encoding="utf-8")
    assert re.search(r"^ctx\.ollama_client = ModelClient\(", source, re.M)
