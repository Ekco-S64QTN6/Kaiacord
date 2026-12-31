"""Asked about somebody's life, she is shown what that person told her about it."""
import asyncio
import threading
import types

import pytest
from llama_index.core.schema import TextNode

from tools.tests.her_model import her_model
from utils.core import told_note as t
from utils.core.kaia_rag_query import RAGQueryMixin, RetrievalResults
from utils.core.kaia_rag_retriever import SimpleBM25Retriever
from utils.core.message_processor import MessageProcessor

PAGE = """[2026-10-20 08:40:01] Cara: the traffic was awful again
[2026-10-20 08:46:18] Cara: Jerk chicken is probably my favorite food.
[2026-10-20 08:46:40] Kaia: your favorite food is whatever is closest, admit it
[2026-10-20 08:47:02] Cara: whats your favorite food?
[2026-10-20 08:47:20] Cara: kaia whats my favorite food again
[2026-10-20 08:48:00] Cara: my favorite food blog https://example.com/food
[2026-10-21 09:00:00] Cara: two lines
about one thing"""
RARE = {"favorite": 4.0, "food": 3.0, "chicken": 6.0, "sister": 5.0}


def _pick(asked, *pages):
    return t.pick(pages or (PAGE,), asked, lambda s: s.lower().replace("?", "").replace(".", "").split(),
                  lambda w: RARE.get(w, 1.0))


def test_the_line_that_answers_is_the_persons_own_statement():
    """Not her guess at it, not their question to her, not a link."""
    assert _pick("what's my favorite food?") == [("Jerk chicken is probably my favorite food.", "october")]


def test_nothing_near_the_question_is_nothing_quoted():
    assert _pick("what does my sister do for work?") == []
    assert _pick("what did i tell you?") == [], "every word of it only asks"


def test_of_two_answers_the_latest_is_read_last():
    """She sold the car in November and was told of the one she drove in September."""
    old = "[2026-09-14 20:02:00] Cara: i drive the civic to work every day now"
    new = "[2026-11-18 20:00:00] Cara: sold the civic on tuesday. i drive a red pickup truck now"
    tokens = SimpleBM25Retriever([])._tokenize
    for pages in ([old, new], [new, old]):
        got = t.pick(pages, "what do i drive these days?", tokens, lambda w: 1.0)
        assert [month for _, month in got] == ["september", "november"], "days is not what was asked about"
    assert "the last one is how it is now" in t.note({"about": "", "lines": got})
    assert "the last one" not in t.note({"about": "", "lines": got[:1]})


def test_no_line_found_does_not_say_she_was_never_told():
    """"dog" finds no "greyhound", which was in the passage right in front of her."""
    nothing = t.note({"about": "", "lines": []})
    assert "in the conversation history you have here" in nothing and "if it isn't there" in nothing


def test_only_a_question_after_a_fact_is_answered_from_what_was_said():
    """"who is cara?" with a note saying to admit she does not remember was worse than none."""
    words = SimpleBM25Retriever([])._tokenize
    for fact in ("what's my favorite food?", "do you remember where i live?", "what bike did my dad drive?"):
        assert t.subject(fact, words), fact
    for other in ("who is she?", "what do you think of her new truck?", "what would you cook for my sister?",
                  "what's your take on my dog?", "what do i want?", "what has he been up to lately?"):
        assert not t.subject(other, words), other


def test_another_form_of_the_word_is_the_same_word():
    """"which city do i dream of moving to?" passed over "i have a dream to move to NYC"."""
    tokens = SimpleBM25Retriever([])._tokenize
    page = "[2026-08-05 00:04:00] Cara: I have a dream to move to NYC"
    assert t.pick([page], "which city do i dream of moving to?", tokens, lambda w: 1.0)[0][0].endswith("NYC")
    assert {t._stem(w) for w in ("live", "lives", "living", "lived")} == {"liv"}
    assert t._stem("used") == "used" and t._stem("is") == "is", "nothing is cut to a scrap"


def test_a_long_line_is_cut_to_the_part_that_answers():
    line = "well " * 80 + "my sister is a nurse [really] \"honest\" " + "and so on " * 60
    (words, _), = _pick("what does my sister do?", f"[2026-08-15 17:20:54] Cara: {line}")
    assert "my sister is a nurse" in words and len(words) <= t.MAX_CHARS + 2
    assert words.startswith("…") and words.endswith("…")
    assert not set('"[]') & set(words), "it goes inside a quotation inside a bracketed note"


def test_the_note_says_whose_life_it_is_and_what_they_said():
    said = [("Jerk chicken is probably my favorite food.", "october")]
    own = t.note({"about": "", "lines": said})
    assert "Jerk chicken is probably your favorite food. (october)" in own and "their life, not yours" in own
    assert own.endswith("in a line, and stop there.]"), "what followed the fact was made up"
    of_cara = t.note({"about": "Cara", "lines": said})
    assert "Cara's life" in of_cara and 'Cara saying: "Jerk chicken is probably my favorite food."' in of_cara
    nothing = t.note({"about": "", "lines": []})
    assert "don't remember" in nothing and '"' not in nothing
    assert t.note({"about": "Cara", "lines": []}) == "", "somebody else may have told her"
    assert t.note(None) == "" and RetrievalResults().told is None


def test_their_line_is_put_as_she_would_say_it():
    """"my uncle worked at lockheed" came back as her own uncle."""
    for said, put in (("i used to pester my uncle", "you used to pester your uncle"),
                      ("I'm sure I was five, it's mine", "you're sure you were five, it's yours"),
                      ("a friend gave me it and I\u2019ve kept it myself", "a friend gave you it and you've kept it yourself"),
                      ("in Miami I'd swim", "in Miami you'd swim")):
        assert t.said_to_them(said) == put


def test_the_search_hands_over_the_lines_it_found():
    nodes = [TextNode(text=PAGE, metadata={"user_id": "7"}),
             TextNode(text="[2026-09-01 10:00:00] Cara: rain on the harbour wall", metadata={"user_id": "7"})]
    nodes += [TextNode(text=f"[2026-09-02 10:00:00] Other: the weather, note {n}", metadata={"user_id": "8"}) for n in range(9)]

    class Search(RAGQueryMixin):
        _known_user_names = {"Cara_7": {"cara"}}
        _names_now = {"7": "Cara"}

        def __init__(self):
            self._data_lock = threading.RLock()

    rag, index = Search(), SimpleBM25Retriever(nodes)
    asyncio.run(index.initialize_async())
    own = rag._told(index, "kaia what's my favorite food?", {"7"}, nodes[:2], True)
    assert own["about"] == "" and own["lines"][0][0] == "Jerk chicken is probably my favorite food."
    asked_of = rag._told(index, "what's cara's favorite food?", {"7"}, nodes[:2], False)
    assert asked_of["about"] == "Cara" and asked_of["lines"] == own["lines"]
    assert rag._told(index, "who is cara?", {"7"}, nodes[:2], False) is None
    assert rag._told(None, "what's my favorite food?", {"7"}, nodes[:2], True) is None


# ── the wiring: the note beside the message, and the lower temperature ───────

class _Stop(BaseException):
    pass


def _stage(told):
    """The messages the model would be given, and the turn, for a search that found `told`."""
    p = MessageProcessor.__new__(MessageProcessor)
    p.ollama_client, p.config = her_model()
    p.bot_state = types.SimpleNamespace(channel_memory={}, replies_being_written=0)
    p.context_optimizer = types.SimpleNamespace(optimize_context=lambda **k: {})
    asked = "where did my uncle work?"
    p._construct_messages = lambda ctx, opt: [{"role": "system", "content": "persona"},
                                              {"role": "user", "content": f"Cara: {asked}"}]
    seen = {}

    async def call(ctx, messages):
        seen["messages"] = messages
        raise _Stop

    p._call_ollama_with_retries = call
    nodes = RetrievalResults()
    nodes.told = told
    msg = types.SimpleNamespace(attachments=[], embeds=[], reference=None, content=asked,
                                channel=types.SimpleNamespace(), platform="discord")
    ctx = types.SimpleNamespace(message=msg, own_words=asked, channel_id=1, category="GENERAL", system_prompt="",
                                context_nodes=[], raw_nodes=nodes, intent=None, sanitized_content=asked, author_id=1,
                                author_name="Cara", replies_to_her=False, pointed_at=None, parent_context=None)
    with pytest.raises(_Stop):
        asyncio.run(p._generate_response_stage(ctx))
    return seen["messages"], ctx


def test_the_generation_stage_puts_what_they_told_her_beside_the_question():
    messages, ctx = _stage({"about": "", "lines": [("my uncle worked at lockheed", "september")]})
    assert "your uncle worked at lockheed (september)" in messages[-1]["content"] and ctx.from_told is True
    assert "lockheed" not in messages[0]["content"]


def test_a_search_that_was_after_no_fact_changes_nothing():
    for told in (None, {"about": "Cara", "lines": []}):
        messages, ctx = _stage(told)
        assert messages[-1]["content"] == "Cara: where did my uncle work?" and not hasattr(ctx, "from_told")


@pytest.mark.parametrize("from_told, expected", [(True, 0.35), (False, 0.7)])
def test_what_she_was_told_is_sampled_as_a_record(from_told, expected, monkeypatch):
    """Cooler, and with no penalty on the words quoted to her ("cherenkov" came back "chernkov")."""
    from utils.infrastructure.gpu import gpu_manager
    sent = {}

    class Client:
        async def chat(self, **kw):
            sent.update(kw["options"])
            raise _Stop

    async def guard(model_name, coro, task_id=None, priority=None):
        return await coro()

    monkeypatch.setattr(gpu_manager, "OllamaGPUManager",
                        lambda model: types.SimpleNamespace(get_gpu_options=lambda **kw: {}))
    monkeypatch.setattr(gpu_manager, "gpu_memory_manager", types.SimpleNamespace(run_with_gpu_guard=guard))
    p = MessageProcessor.__new__(MessageProcessor)
    p.ollama_client = Client()
    p.config = types.SimpleNamespace(
        chat_model="chat", replies_model="replies", max_context_tokens=4096, generation_max_retry_attempts=1,
        generation_rag_temperature=0.35, generation_base_temperature=0.7, generation_temperature_scaling=0.15,
        chat_generation_timeout=5, get=lambda key, default=None: default)
    ctx = types.SimpleNamespace(message=types.SimpleNamespace(platform="discord"), channel_id=1, raw_nodes=[],
                                intent=None, from_told=from_told)
    with pytest.raises(_Stop):
        asyncio.run(p._call_ollama_with_retries(ctx, [{"role": "user", "content": "hi"}]))
    assert sent["temperature"] == expected and ctx.is_grounded is False
    assert ("repeat_penalty" in sent) is not from_told


def test_a_bad_timestamp_cannot_discard_the_whole_search():
    page = "[2026-13-01 08:46:18] Cara: my favorite food is beetroot\n" + PAGE
    assert _pick("what's my favorite food?", page) == [("Jerk chicken is probably my favorite food.", "october")]


def test_one_persons_words_are_never_attributed_to_two_people():
    rag = RAGQueryMixin()
    rag._names_now = {"7": "Cara", "8": "Dana"}
    rag._known_user_names = {"Cara_7": {"cara"}, "Dana_8": {"dana"}}
    nodes = [TextNode(text=PAGE, metadata={"user_id": "7"})]
    nodes += [TextNode(text=f"quiet weather {n}", metadata={"user_id": "8"}) for n in range(8)]
    index = SimpleBM25Retriever(nodes)
    asyncio.run(index.initialize_async())
    assert rag._told(index, "what are cara and dana's favorite foods?", {"7", "8"}, nodes, False) is None


_PLAIN = r"[a-z']+"


@pytest.mark.parametrize("said, asked, told", [
    ('My brother said "I won the tournament."', "what did i tell you about my brother?",
     "your brother said \u201cI won the tournament.\u201d"),
    ("My favorite fruit is pear. What about you?", "what is my favorite fruit?", "your favorite fruit is pear."),
    ("My favorite fruit is pear. https://example.com/pears", "what is my favorite fruit?", "your favorite fruit is pear."),
    ("My favorite fruit is pear. Sam's favorite fruit is plum.", "what is my favorite fruit?",
     "your favorite fruit is pear. Sam's favorite fruit is plum."),
    ('My brother told me "she said \'I won\' and left"', "what about my brother?",
     "your brother told you \u201cshe said 'I won' and left\u201d"),
])
def test_what_they_quoted_keeps_its_speaker_and_a_question_after_it_hides_nothing(said, asked, told):
    """The brother's "I won" was told back as the asker having won, and a line with a
    question or a link after it as never having been said."""
    import re
    picked = t.pick([f"[2026-10-02 10:00:00] Ada: {said}"], asked, lambda w: re.findall(_PLAIN, w.lower()), lambda w: 1.0)
    assert [t.said_to_them(words) for words, _month in picked] == [told]


def test_a_thing_said_again_holds_from_the_last_time():
    """Alma, June, Alma: read in the other order, the last answer was June."""
    pages = [f"[2026-{month}-02 10:00:00] Cara: my sister is called {name}." for month, name in
             (("08", "alma"), ("09", "june"), ("10", "alma"))]
    wanted = [("my sister is called june.", "september"), ("my sister is called alma.", "october")]
    assert _pick("what's my sister called", *pages) == wanted == _pick("what's my sister called", *pages[::-1])


def test_the_newest_of_equal_answers_is_not_the_one_left_out():
    pages = [f"[2026-0{month}-02 10:00:00] Cara: my favorite food is dish{month}." for month in range(1, 5)]
    for order in (pages, pages[::-1]):
        assert [m for _, m in _pick("what's my favorite food", *order)] == ["february", "march", "april"]
