"""Her identity journal is read into every reply as her own history: what it says
she did must come from what she did."""
import asyncio
import json
import time
from types import SimpleNamespace

from utils.core import kaia_day


def _prompt_for(tmp_path, monkeypatch, told=(), events=None, drafts=None):
    """The prompt the journal's writer sends, or None, and the entry it files."""
    from utils.core.kaia_dream import DreamEngine
    from utils.infrastructure.gpu import gpu_manager

    monkeypatch.chdir(tmp_path)
    sent = []
    events = [] if events is None else events
    log = tmp_path / "entries.jsonl"
    log.write_text("".join(json.dumps({"type": "identity_shift", "content": "…", "about": k}) + "\n" for k in told))

    class Client:
        async def chat(self, model, messages, options, keep_alive):
            sent.append(messages[-1]["content"])
            return {"message": {"content": (drafts and drafts.pop(0)) or "i care less about the frameworks than what they are for."}}

    class Manager:
        def __init__(self, model):
            pass

        def get_gpu_options(self, for_chat=True):
            return {}

    async def guard(model_name, coro, task_id=None, priority=None):
        return await coro()

    async def reflections():
        return "the reflections of the last nights."

    async def logged(event):
        events.append(event)

    monkeypatch.setattr(gpu_manager, "OllamaGPUManager", Manager)
    monkeypatch.setattr(gpu_manager, "gpu_memory_manager", SimpleNamespace(run_with_gpu_guard=guard))
    engine = DreamEngine.__new__(DreamEngine)
    engine.chat_model = "m"
    engine.ollama_client = Client()
    engine._load_continuity = reflections
    engine._growth_log_path = lambda: log
    engine._log_growth_event_async = logged
    asyncio.run(engine._update_identity_stream("persona"))
    assert len(set(sent)) <= 1
    return sent[0] if sent else None


def test_the_journal_is_given_what_she_did(tmp_path, monkeypatch):
    now = time.time()
    kaia_day.record("book", "read on in Neuromancer by William Gibson, about 40% through", now=now - 3600)
    kaia_day.record("radio", "recorded E11 on 14410 kHz", now=now - 7200)
    kaia_day.record("radio", "recorded S06 on 5320 kHz", now=now - 5 * 86400)       # before the two days
    prompt = _prompt_for(tmp_path, monkeypatch)
    assert ("WHAT YOU DID IN THE LAST TWO DAYS (all of it; nothing else happened):\n"
            "- read on in Neuromancer by William Gibson, about 40% through\n"
            "- recorded E11 on 14410 kHz\n") in prompt
    assert "S06" not in prompt
    assert (tmp_path / "memory" / "identity_stream.md").read_text().endswith(
        "i care less about the frameworks than what they are for.")


def test_a_night_with_nothing_on_record_has_no_entry(tmp_path, monkeypatch):
    kaia_day.record("dream", "dreamed on old conversations", now=time.time() - 600)
    assert _prompt_for(tmp_path, monkeypatch) is None
    assert not (tmp_path / "memory" / "identity_stream.md").exists()


def test_an_entry_is_about_one_thing_she_did_and_is_kept_with_it(tmp_path, monkeypatch):
    now, events = time.time(), []
    kaia_day.record("art", 'made a piece called "echo"', now=now - 7200)
    kaia_day.record("book", "read on in Neuromancer by William Gibson, about 40% through", now=now - 3600)
    prompt = _prompt_for(tmp_path, monkeypatch, told=[f"book:{int(now - 90000)}"], events=events)
    about = prompt.split("TONIGHT'S ENTRY IS ABOUT THIS:")[1].split("\n")[0]
    assert 'made a piece called "echo"' in about and "Neuromancer" not in about      # the book was last
    assert [e["about"] for e in events] == [f"art:{int(now - 7200)}"]


def test_the_journal_goes_round_what_she_does(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    now = time.time()
    for n, (kind, line) in enumerate([("set", "played nine records"), ("art", 'made a piece called "echo"'),
                                      ("vote", "had a piece voted up"), ("book", "read on in Neuromancer"),
                                      ("look", "looked around the room"), ("set", "played four records")]):
        kaia_day.record(kind, line, now=now - 9000 + n * 600)
    told = []
    while (e := kaia_day.for_the_journal(told, now=now)) is not None:
        told.append(e.key)
    assert [k.split(":")[0] for k in told] == ["set", "book", "art", "set"]
    assert len(set(told)) == 4


def test_a_busy_night_shows_every_kind_and_says_it_is_a_selection(tmp_path, monkeypatch):
    from utils.core.kaia_dream import identity_record_block
    monkeypatch.chdir(tmp_path)
    now = time.time()
    kaia_day.record("art", 'made a piece called "echo"', now=now - 30 * 3600)
    for i in range(12):                                   # a night at the mixer
        kaia_day.record("set", f"played {i + 2} records for {i + 5} minutes", now=now - 20 * 3600 + i * 600)
    kaia_day.record("book", "read on in Neuromancer by William Gibson, about 19% through",
                    detail={"book": "Neuromancer by William Gibson"}, now=now - 3 * 3600)
    kaia_day.record("book", "read on in Neuromancer by William Gibson, about 37% through",
                    detail={"book": "Neuromancer by William Gibson"}, now=now - 3 * 3600 + 60)
    for i in range(6):
        kaia_day.record("dream", "dreamed on old conversations", now=now - 2 * 3600 + i)
    block = identity_record_block(now)
    # Cut on the newest eight, the dreams and the book filled it: no sets, no
    # piece, and "nothing else happened".
    assert 'made a piece called "echo"' in block
    assert block.count("played ") == 3
    assert "about 37% through" in block and "about 19%" not in block
    assert block.count("dreamed on old conversations") == 1
    assert "the main things, and 9 more of the same kinds; nothing of any other kind happened" in block
    assert "all of it" not in block


def test_whoever_listened_was_not_in_the_room(tmp_path, monkeypatch):
    then = time.time() - 3600
    kaia_day.record("set", "played nine records. Ekco listened", people=["Ekco"], now=then)
    assert "you did not see them or what they were doing" in _prompt_for(tmp_path, monkeypatch)
    kaia_day.record("art", 'made a piece called "echo"', now=then + 60)
    alone = _prompt_for(tmp_path, monkeypatch, told=[f"set:{int(then)}"])
    assert "over Discord" not in alone


def test_an_entry_that_opens_on_its_being_funny_is_written_again(tmp_path, monkeypatch):
    kaia_day.record("art", 'made a piece called "echo"', now=time.time() - 3600)
    stream = tmp_path / "memory" / "identity_stream.md"
    _prompt_for(tmp_path, monkeypatch, drafts=["it's funny how it came out.", "echo came out thinner than i meant."])
    assert stream.read_text().endswith("echo came out thinner than i meant.")
    stream.unlink()
    _prompt_for(tmp_path, monkeypatch, drafts=["it's funny how it came out."] * 9)     # the last one stands
    assert stream.read_text().endswith("it's funny how it came out.")
