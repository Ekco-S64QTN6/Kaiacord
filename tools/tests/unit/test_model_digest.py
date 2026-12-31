"""A reply's record says which build of the model wrote it, though the name stays the same."""
import asyncio

import pytest

from utils.infrastructure.gpu import model_digest as md


class Client:
    def __init__(self, digest="sha256:" + "ab12" * 16):
        self.asked, self.digest = 0, digest

    async def list(self):
        self.asked += 1
        return {"models": [{"model": "voice:candidate", "digest": "f" * 64}, {"model": "voice:latest", "digest": self.digest}]}


@pytest.fixture(autouse=True)
def nothing_known(monkeypatch):
    monkeypatch.setattr(md, "_known", {})


def test_a_bare_name_is_the_latest_build_and_is_asked_for_once():
    client = Client()
    assert [asyncio.run(md.digest_of(client, m)) for m in ("voice", "voice")] == ["ab12ab12ab12"] * 2
    assert client.asked == 1
    assert asyncio.run(md.digest_of(client, "voice:candidate")) == "f" * 12


def test_a_model_put_in_its_place_is_seen(monkeypatch):
    client, clock = Client(), [100.0]
    monkeypatch.setattr(md.time, "monotonic", lambda: clock[0])
    asyncio.run(md.digest_of(client, "voice"))
    client.digest, clock[0] = "cd34" * 16, 100.0 + md.KEEP_S + 1
    assert asyncio.run(md.digest_of(client, "voice")) == "cd34cd34cd34"


def test_one_that_is_not_there_has_none():
    assert asyncio.run(md.digest_of(Client(), "nobody")) == ""


@pytest.mark.parametrize("family, size, said", [
    ("gemma4", "11.9B", "Gemma 4 12B"), ("gemma3", "12.2B", "Gemma 3 12B"), ("llama", "8.0B", "Llama 8B"), ("", "", "")])
def test_a_fine_tune_is_named_after_what_it_was_made_from(monkeypatch, family, size, said):
    monkeypatch.setattr(md, "_makes", {})

    class Shown:
        async def show(self, model):
            return {"details": {"family": family, "parameter_size": size}}

    assert asyncio.run(md.make_of(Shown(), "voice")) == said
