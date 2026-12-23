"""How the model's load at start-up ended is told apart, and no request outlives it."""
import asyncio

import pytest

from utils.infrastructure.gpu import startup_load as sl
from utils.infrastructure.gpu.startup_load import Ended, StartupLoad

MODEL = "gemma3:12b"
GB = 10 ** 9


def row(vram, size=8 * GB, name=MODEL):
    return {"model": name, "size": size, "size_vram": vram}


class Client:
    """An Ollama that lists what `ps` says at each look, and answers a load after
    `takes` seconds of the fake clock (None: never) or raises."""

    def __init__(self, looks, takes=0.0, fails=None, unload_fails=None):
        self.looks, self.takes, self.fails, self.unload_fails = list(looks), takes, fails, unload_fails
        self.now, self.loads, self.stopped, self.unloads = 0.0, 0, 0, 0

    async def sleep(self, seconds):
        self.now += seconds
        for _ in range(3):
            await asyncio.sleep(0)

    async def ps(self):
        look = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
        if isinstance(look, Exception):
            raise look
        return {"models": look}

    async def generate(self, model, prompt=None, options=None, keep_alive=None):
        if keep_alive == 0:
            self.unloads += 1
            if self.unload_fails:
                raise self.unload_fails
            return {}
        assert options["num_predict"] == 1 and options["num_ctx"] == 16384 and keep_alive == -1
        self.loads += 1
        due = None if self.takes is None else self.now + self.takes
        try:
            while due is None or self.now < due:
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            self.stopped += 1
            raise
        if self.fails:
            raise self.fails
        return {"response": "."}


def load(client, wait_s=180.0):
    tasks = {}

    async def go():
        got = await StartupLoad(client, MODEL, {"num_ctx": 16384, "num_predict": 900}, wait_s=wait_s,
                                register=tasks.__setitem__, sleep=client.sleep, clock=lambda: client.now).run()
        if got.ended is not Ended.ON_GPU:
            assert all(t.done() for t in tasks.values())       # nothing goes on loading behind a finished start-up
        for t in tasks.values():
            t.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        return got
    return asyncio.run(go())


def test_on_the_gpu_once_it_is_listed_there():
    client = Client([[], [], [row(8 * GB)]], takes=5)
    got = load(client)
    assert got.ended is Ended.ON_GPU and got.share == 1.0 and got.seconds == 6.0 and client.loads == 1


def test_a_model_split_between_the_two_says_how_much():
    assert load(Client([[row(6 * GB)]])).share == 0.75


def test_another_model_on_the_gpu_is_not_this_one():
    got = load(Client([[row(3 * GB, name="gemma3:4b")]]))
    assert got.ended is Ended.UNKNOWN


def test_system_memory_is_unloaded_and_tried_once_more():
    client = Client([[row(0)], [], [row(8 * GB)]])
    got = load(client)
    assert got.ended is Ended.ON_GPU and client.loads == 2 and client.unloads == 1


def test_system_memory_twice_is_the_cpu():
    client = Client([[row(0)], [], [row(0)]])
    assert load(client).ended is Ended.ON_CPU and client.loads == 2


def test_an_unload_that_fails_is_said_and_not_retried_over():
    client = Client([[row(0)]], unload_fails=ConnectionError("refused"))
    got = load(client)
    assert got.ended is Ended.STUCK and "refused" in got.why and client.loads == 1


def test_an_unload_that_leaves_it_there_is_said_too():
    got = load(Client([[row(0)]]))
    assert got.ended is Ended.STUCK and "still loaded" in got.why


def test_a_request_that_fails_is_not_loaded_and_says_why():
    got = load(Client([[]], fails=RuntimeError("model not found")))
    assert got.ended is Ended.NOT_LOADED and "model not found" in got.why


def test_still_loading_at_the_limit_is_stopped():
    client = Client([[]], takes=None)
    got = load(client, wait_s=40)
    assert got.ended is Ended.NOT_LOADED and "still loading" in got.why and client.stopped == 1


def test_no_answer_from_ps_is_unknown_not_the_cpu():
    client = Client([ConnectionError("no route")])
    got = load(client)
    assert got.ended is Ended.UNKNOWN and "no route" in got.why and client.unloads == 0


def test_no_answer_from_ps_and_none_from_the_load():
    client = Client([ConnectionError("no route")], takes=None)
    got = load(client, wait_s=40)
    assert got.ended is Ended.UNKNOWN and client.stopped == 1


def test_a_shutdown_stops_the_load_and_is_passed_on():
    client = Client([[]], takes=None)

    async def go():
        run = asyncio.create_task(StartupLoad(client, MODEL, {"num_ctx": 16384}, wait_s=10 ** 9, register=lambda *_: None,
                                              sleep=client.sleep, clock=lambda: client.now).run())
        await asyncio.sleep(0.01)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
    asyncio.run(go())
    assert client.stopped == 1


def test_every_ending_says_something_of_its_own(monkeypatch):
    said = []
    for name in ("log_success", "log_warning", "log_error"):
        monkeypatch.setattr(sl, name, lambda text, _n=name: said.append((_n, text)))
    for ended in Ended:
        sl.report(MODEL, sl.Load(ended, "a reason", 1.0, 6.0))
    sl.report(MODEL, sl.Load(Ended.ON_GPU, share=0.6))
    assert len({text for _, text in said}) == len(Ended) + 1
    assert [level for level, _ in said].count("log_success") == 1
    assert all("a reason" in text for _, text in said if "didn't load" in text or "Can't tell" in text or "wasn't tried" in text)


def test_a_failed_load_is_asked_for_again_later(monkeypatch):
    from utils.infrastructure.monitoring.async_task_registry import AsyncTaskRegistry
    client = Client([[]], fails=RuntimeError("busy"))
    monkeypatch.setattr(sl, "POLL_S", 0.0)
    monkeypatch.setattr(sl, "AGAIN_S", 0.0)
    registry = AsyncTaskRegistry()

    async def go():
        got = await sl.load_at_startup(client, MODEL, {"num_ctx": 16384}, wait_s=5, registry=registry)
        assert got.ended is Ended.NOT_LOADED
        client.fails, client.looks = None, [[row(8 * GB)]]
        [again] = [t for n, t in registry.get_all_tasks().items() if n.startswith("prewarm_recovery")]
        return await asyncio.wait_for(again, 5)
    assert asyncio.run(go()).ended is Ended.ON_GPU and client.loads == 2
