"""The grammar of the rack's search box: what a query asks for, and where a text says it.

The page reads the same grammar in `ui/src/agent-rack/rack-search.ts` (`query_terms`), and both are held to
`schemas/tests/fixtures/search-vectors.json`. A query is TERMS, and a session must meet every one:

- A word is a term: a case-folded substring.
- `"merge the plan"` is one term, a PHRASE: those words in that order in one message, or in the title.
- White space inside a phrase stands for any white space, so a phrase is also found where the message breaks the
  line between two of its words. White space at a phrase's ends means nothing.
- A quote not closed yet runs to the end, so the list narrows as the phrase is typed. An empty one asks for nothing.
- Curly double quotes, which a phone types, are straight ones.
- A quote opens a phrase only where a term can start. Inside a word it is a character: `5"`, `say"hi`. An
  apostrophe always is. The next quote closes the phrase, so a phrase cannot hold one.

So a term with a space in it is a phrase, and one without is a word, quoted or not: nothing else tells them apart.
"""

from __future__ import annotations

import re
from functools import lru_cache

_STRAIGHT = str.maketrans(dict.fromkeys("\u201c\u201d\u201e\u201f", '"'))
_TERM = re.compile(r'"([^"]*)(?:"|\Z)|(\S+)')
#: `\s` of a `str` pattern, for text that is UTF-8.
_SPACE_UTF8 = b"(?:" + b"|".join(re.escape(c.encode()) for c in map(chr, range(0x3001)) if c.isspace()) + b")+"


def query_terms(text: str) -> list[str]:
    """The distinct terms of a query, in the order they were typed."""
    found = _TERM.findall(text.translate(_STRAIGHT).lower())
    terms = (" ".join((phrase or word).split()) for phrase, word in found)
    return list(dict.fromkeys(term for term in terms if term))


def is_phrase(term: str) -> bool:
    return " " in term


@lru_cache(maxsize=64)
def _phrase(term: str) -> re.Pattern[str]:
    return re.compile(r"\s+".join(map(re.escape, term.split(" "))))


@lru_cache(maxsize=64)
def _phrase_utf8(term: str) -> tuple[bytes, re.Pattern[bytes]]:
    """The phrase's longest word, which a text must hold before the slower pattern is worth running, and the pattern."""
    words = [encoded(word) for word in term.split(" ")]
    return max(words, key=len), re.compile(_SPACE_UTF8.join(map(re.escape, words)))


def encoded(text: str) -> bytes:
    """UTF-8. A transcript may hold half a surrogate pair, which must not fail a search."""
    return text.encode("utf-8", "surrogatepass")


def find_term(lowered: str, term: str) -> int:
    """Where the lowercased text first says the term, or -1."""
    if not is_phrase(term):
        return lowered.find(term)
    found = _phrase(term).search(lowered)
    return found.start() if found else -1


def find_term_utf8(block, term: str, start: int, end: int) -> int:
    """`find_term` in `block[start:end]`, bytes or mapped memory holding lowercased UTF-8. A byte offset, or -1."""
    if not is_phrase(term):
        return block.find(encoded(term), start, end)
    longest, pattern = _phrase_utf8(term)
    if block.find(longest, start, end) < 0:
        return -1
    found = pattern.search(block, start, end)
    return found.start() if found else -1
