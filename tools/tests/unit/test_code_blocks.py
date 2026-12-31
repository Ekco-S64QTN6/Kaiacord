"""Code she writes reaches Discord as code."""
import pytest

from utils.core import code_blocks
from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P

CODE = "```python\ndef f(x):\n    if x:\n        return 1\n    return 0\n```"


def test_code_survives_the_pipeline_byte_for_byte():
    reply = f"The loop never exits because the counter never moves.\n\n{CODE}\n\nThat should do it."
    out, reason = P.process_attempt(content=reply, attempt=1, query="why does my loop hang")
    assert reason is None and CODE in out
    assert out.startswith("the loop never exits")          # prose still filtered


def test_a_reply_that_is_only_code_is_kept():
    out, reason = P.process_attempt(content=CODE, attempt=1, query="write me a function")
    assert reason is None and out == CODE


def test_a_fence_around_prose_is_still_removed():
    out, _ = P.process_attempt(content="```\nhonestly the book is better than the film.\n```",
                               attempt=1, query="book or film?")
    assert "```" not in out and "book is better" in out


def test_prose_is_not_mistaken_for_code():
    assert not code_blocks.looks_like_code("for the record, if you want my take, it's fine.\nno rush.")
    assert code_blocks.looks_like_code("$ sudo pacman -Syu\n$ reboot")


def test_a_block_whose_placeholder_was_dropped_is_appended():
    text, blocks = code_blocks.stash(f"intro.\n\n{CODE}")
    assert code_blocks.restore("intro.", blocks).endswith(CODE)


def test_a_long_code_reply_splits_into_closed_blocks():
    from utils.infrastructure.system.messaging import _close_split_fences, _split_text_into_safe_chunks
    text = "intro\n\n```python\n" + "\n".join(f"    x{i} = {i}" for i in range(300)) + "\n```\nbye"
    parts = _close_split_fences(_split_text_into_safe_chunks(text, 1966))
    assert len(parts) > 1 and all(p.count("```") % 2 == 0 for p in parts)
    assert parts[1].startswith("```python\n    x")      # reopened, indentation kept
    assert max(map(len, parts)) <= 1990


@pytest.mark.parametrize("block", [
    "```sql\nSELECT CURRENT_TIMESTAMP AS created_at\nFROM Tasks\n```",
    "```sql\nSELECT CURRENT_USER\n```",
    "```bash\npython -m pytest Tests/Case.py\n```",
    "```bash\nls -l\npwd\n```",
])
def test_a_named_language_is_code_from_the_draft_to_the_message(block):
    """`CURRENT_TIMESTAMP` was read as her own clock tag and cut to the end of the line, a
    path was lowercased, and a two-line example lost its fence on the way out."""
    cleaned, _why = P.process_attempt(content=f"Try this:\n\n{block}\n\nthat's all.", attempt=1, query="how?")
    assert block in cleaned
    assert not code_blocks.boxed_prose(block)
    assert code_blocks.boxed_prose("```\nhey, just a thought about the night.\n```")
    assert code_blocks.boxed_prose("```text\nhey, just a thought about the night.\n```")


def test_code_the_reply_ran_out_inside_is_kept_and_closed():
    """The filters took it for prose: the indentation went, and whole lines with it."""
    cut = "```python\ndef f(x):\n    if x:\n        return 1\n    return"
    out, reason = P.process_attempt(content=f"here is the start of it.\n\n{cut}", attempt=1, query="write me a function")
    assert reason is None and out.endswith(cut + "\n```")
    prose = "```\nhonestly the book is better than the film, and i"
    out, _ = P.process_attempt(content=prose, attempt=1, query="book or film?")
    assert "book is better" in out and "```" not in out
