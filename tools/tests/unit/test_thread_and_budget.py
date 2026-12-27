"""What of a thread and of a document reaches the prompt, and what is said about it."""
import re

import pytest

from utils.core.context_optimizer import ContextOptimizer
from utils.core.message_processor import unwrap_thread

ROOT, PARENT = "Ada: the glasshouse at the garden is closing", "Bea: they said the same in june"


@pytest.mark.parametrize("text, root, parent, message", [
    (f"[ORIGINAL_POST]\n{ROOT}\n\n[REPLYING_TO]\n{PARENT}\n\n[USER_MESSAGE]\nreally?", ROOT, PARENT, "really?"),
    (f"[ORIGINAL_POST]\n{ROOT}\n\n[USER_MESSAGE]\nreally?", ROOT, None, "really?"),
    (f"[REPLYING_TO]\n{PARENT}\n\n[USER_MESSAGE]\nreally?", None, PARENT, "really?"),
    ("really?", None, None, "really?"),
])
def test_each_part_of_a_thread_ends_where_the_next_begins(text, root, parent, message):
    """A thread's first post with no parent after it ran on into the message itself."""
    assert unwrap_thread(text) == (root, parent, message)


def test_the_post_a_thread_began_with_reaches_the_prompt_once(build_messages):
    """It was fetched, parsed, and then only compared with the parent."""
    def prompt(**given):
        return build_messages("really?", **given)[-1]["content"]
    both = prompt(parent_context=PARENT, root_context=ROOT)
    assert ROOT in both and PARENT in both
    assert ROOT in prompt(root_context=ROOT)
    assert prompt(parent_context=PARENT, root_context=PARENT).count(PARENT) == 1


def _pages(n, words=300, name="Transcript - Long Talk.md", **more):
    return [{"content": f"page{i} " + "word " * words, "metadata": dict(
        {"source_type": "general_knowledge", "file_path": f"/kb/documents/{name}", "retrieval_method": "summarization"}, **more)}
        for i in range(n)]


def _fit(nodes, strategy="SUMMARIZATION", tokens=12000):
    fitter = ContextOptimizer()
    fitter.max_tokens = fitter.summarization_tokens = tokens
    return fitter.optimize_context("general", "persona", nodes, [], strategy, "summarize it")


def test_a_long_document_keeps_its_name_its_tags_and_its_end():
    """Cut inside its tags, a passage lost the opening one, and the last page went first."""
    out = _fit(_pages(60))["rag"]
    assert out.count("<recorded_knowledge ") == out.count("</recorded_knowledge>") > 2
    assert "page0 " in out and "page59 " in out and "page58 " not in out
    pages = [int(p) for p in re.findall(r"page(\d+) ", out)]
    assert pages == sorted(pages)


def test_the_sources_are_those_that_fitted():
    """A document the budget left out was still credited, and checked, as behind the reply."""
    out = _fit(_pages(60) + _pages(1, name="Left Out.md"), strategy=None)
    assert out["sources"] == {"/kb/documents/Transcript - Long Talk.md"} and "Left Out" not in out["rag"]


def test_part_of_a_document_says_so():
    from utils.core.kaia_rag_query import _whole_document
    path = "/kb/documents/Transcript - Long Talk.md"
    nodes = _whole_document([(f"page{i}", {"file_path": path, "source_type": "general_knowledge"}) for i in range(144)], set(), path)
    assert nodes[0]["label"].startswith("16 of 144 parts") and nodes[-1]["metadata"]["part"] == 144
    assert "Long Talk.md, part 144 of 144" in _fit(nodes)["rag"]


def test_a_cut_text_keeps_its_order_and_its_limit():
    fitter = ContextOptimizer()
    text = "\n".join(["### heading"] + [f"line {i} " + "word " * 20 for i in range(100)])
    late = fitter.trim_to_tokens(text, 500)
    early = fitter.trim_to_tokens(text, 500, from_start=True)
    assert late.startswith("### heading") and "line 99 " in late and "line 0 " not in late
    assert "line 0 " in early and "line 99 " not in early
    for cut in (late, early, fitter.trim_to_tokens("### " + "word " * 1000, 256), fitter.trim_to_tokens("x" * 10000, 256)):
        assert 0 < fitter._estimate_tokens(cut) <= 500
    assert fitter._estimate_tokens(fitter.trim_to_tokens("### " + "word " * 1000, 256)) <= 256
    assert fitter._estimate_tokens("x" * 10000) >= 1000, "a wall of letters is not one token"
