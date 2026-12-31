"""Keep code she writes out of the prose filters.

The post-generation pipeline is built for prose: it strips ``` fences (gemma
sometimes wraps a whole reply in one), lowercases, collapses whitespace and
drops sentences by pattern. Run over code, that flattens indentation and
deletes lines. `stash` swaps each fenced block whose body looks like code for
a one-word placeholder paragraph before the filters run, and `restore` puts
the block back afterwards, byte for byte. A block the reply ran out inside is
closed. A fence around prose is left in
place for the filters to strip, as before.
"""
import re
from typing import List, Tuple

_FENCE = re.compile(r"```([\w+#.-]*)[ \t]*\n(.*?)\n?```", re.S)
#: A fence that was opened and never closed: the reply ran out inside it.
_OPEN_FENCE = re.compile(r"(?:\A|(?<=\n))[ \t]*```([\w+#.-]*)[ \t]*\n((?:(?!```).)*)\Z", re.S)
_PLACEHOLDER = "kaiacodeblock{}"
_FOUND = re.compile(r"kaiacodeblock(\d+)")

# A line reads as code if it is indented, carries code punctuation, calls
# something, or opens with a keyword prose doesn't start a line with.
_CODE_LINE = re.compile(
    r"^(?:[ \t]{2,}\S"
    r"|.*[;{}=<>\[\]]"
    r"|.*\w\(.*\)"
    r"|\s*(?:def|class|import|from|return|function|const|let|var|#include|SELECT|sudo|pip|apt|git|cd|ls)\b"
    r"|\s*[$#>] )")


#: A fence that names one of these holds code, however it reads: "pwd" and
#: "python -m pytest Tests/Case.py" carry no punctuation to tell them by.
_LANGUAGES = frozenset("""bash sh shell zsh fish console powershell ps1 bat cmd python py python3 javascript js jsx
    typescript ts tsx json yaml yml toml ini sql html css xml c cpp c++ h hpp cs csharp c# java kotlin go rust rs ruby rb
    php perl lua r swift scala haskell hs lisp clojure elixir erlang dart asm makefile make cmake dockerfile docker
    diff patch regex vim nginx graphql strudel tidal""".split())


def looks_like_code(body: str, language: str = "") -> bool:
    """The fence names a language, or at least half of its non-blank lines read as code."""
    if language.lower() in _LANGUAGES and body.strip():
        return True
    lines = [l for l in body.splitlines() if l.strip()]
    return bool(lines) and sum(bool(_CODE_LINE.match(l)) for l in lines) * 2 >= len(lines)


def stash(text: str) -> Tuple[str, List[str]]:
    """(text with code blocks replaced by placeholders, the blocks)."""
    blocks: List[str] = []

    def _swap(m):
        if not looks_like_code(m.group(2), m.group(1)):
            return m.group(0)
        block = m.group(0)
        blocks.append(block if block.rstrip().endswith("```") else block.strip("\n") + "\n```")
        return f"\n\n{_PLACEHOLDER.format(len(blocks) - 1)}\n\n"

    if "```" not in text:
        return text, blocks
    text = _FENCE.sub(_swap, text)
    if text.count("```") % 2:              # a fence around prose is left as a pair
        text = _OPEN_FENCE.sub(_swap, text)
    return text, blocks


def boxed_prose(text: str) -> bool:
    """The whole text is one fence, and what is in it is not code."""
    m = _FENCE.fullmatch(text)
    if m and "```" not in m.group(2):
        return not looks_like_code(m.group(2), m.group(1))
    return text.startswith("```") and text.endswith("```") and len(text) > 6 and not looks_like_code(text[3:-3])


def restore(text: str, blocks: List[str]) -> str:
    """Put the blocks back. One whose placeholder a filter removed goes at the end."""
    if not blocks:
        return text
    placed = set()

    def _back(m):
        i = int(m.group(1))
        if i >= len(blocks):
            return m.group(0)
        placed.add(i)
        return blocks[i]

    text = _FOUND.sub(_back, text)
    missing = [b for i, b in enumerate(blocks) if i not in placed]
    return "\n\n".join([text.strip(), *missing]).strip() if missing else text.strip()


_INLINE = re.compile(r"(?<!`)`[^`\n]+`(?!`)")
_INLINE_PLACEHOLDER = "kaiainlinecode{}"
_INLINE_FOUND = re.compile(r"kaiainlinecode(\d+)")


def stash_inline(text: str) -> Tuple[str, List[str]]:
    """(text with each `inline code` span replaced by a one-word placeholder, the spans).

    The prose filters strip a lone `*`, collapse spaces and lowercase; inside a
    code span that turns `a * b` into `a b`."""
    spans: List[str] = []

    def _swap(m):
        spans.append(m.group(0))
        return _INLINE_PLACEHOLDER.format(len(spans) - 1)

    return (_INLINE.sub(_swap, text) if "`" in text else text), spans


def restore_inline(text: str, spans: List[str]) -> str:
    """Put the spans back. One whose sentence a filter removed stays removed."""
    if not spans:
        return text
    return _INLINE_FOUND.sub(lambda m: spans[int(m.group(1))] if int(m.group(1)) < len(spans) else m.group(0), text)
