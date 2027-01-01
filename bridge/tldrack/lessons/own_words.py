"""Whether a session repeats a lesson that its own step was given, in something that others will read.

A card or an idea of the project map goes to other workers, and to the lead. One that repeats a lesson hands it to a step that was held
back from it, and the comparison of `assign.py` is worth less. A brief asks its worker not to quote one. This is the check of that, asked
before such a write is kept.

WHAT COUNTS. The lesson's id, or RUN words in a row of it as the brief shows it: its cue, then the lesson. A lesson that is shorter counts
as a whole. Its cue alone never does then: a cue of two words is in many honest cards. Case, punctuation and line breaks say nothing, and
everything that the write says is read as one text, so a lesson that is cut over two fields is found too.

A NAME IN A LESSON IS ONE WORD: a path, a link, `a_name_like_this`. A card about the same file names that file, and repeats nothing.

WHICH LESSONS. Those of the assignment, in the words of the rev that was given: one that was retired or changed since is still what the
worker read. The step is found by the session's lineage, also once it is closed: its worker still knows the lesson. A step that was held
out was given nothing, so it is not checked, and a refusal cannot tell it that there was something.

WHAT A REFUSAL SAYS is the caller's, and it names no lesson. `CannotTell` has nothing of the fault, and nothing here logs one: a lesson
that cannot be read is of a step that was given it.

WHAT IT CANNOT CATCH: the same advice in other words.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager
from typing import Any

from tldrack.lead.brief import seen_text
from tldrack.lessons.store import LessonStore
from tldrack.lessons.wire import Known

#: So many words in a row are a quote.
RUN = 6

_WORD = re.compile(r"[^\W_]+")
#: What is joined inside by more than a hyphen or an apostrophe: a path, a link, an identifier.
_NAME = re.compile(r"\S*\w[/\\_.:]+\w\S*")


class CannotTell(Exception):
    """The lessons could not be read, so nobody knows whether the text repeats one. It is not kept then."""


def repeats_a_lesson(
    read: Callable[[], AbstractContextManager[sqlite3.Connection]], session: str, lineage: str, said: Mapping[str, Any]
) -> bool:
    """Whether `said`, a request of this session, repeats a lesson that its step was given. `read` opens rack.sqlite."""
    try:
        with read() as conn:
            given = LessonStore.given_to(conn, session, lineage)
        if not given:
            return False
        text = _line(_words(" ".join(_texts(said))))
        return any(_line(run) in text for lesson in given for run in _telling(lesson))
    except Exception:  # noqa: BLE001 — whatever went wrong, the text was not checked (module note)
        raise CannotTell from None


def _telling(lesson: Known) -> Iterator[list[str]]:
    """Every row of words that gives `lesson` away."""
    yield _words(lesson["id"])[-1:]  # without the L: whatever stands between the two
    yield from _runs(f"{lesson['cue']} {lesson['lesson']}")
    yield from _runs(lesson["lesson"])  # the whole of a short one


def _runs(text: str) -> Iterator[list[str]]:
    units = [unit for part in seen_text(text).split() for unit in _units(part)]
    for start in range(max(1, len(units) - RUN + 1)):
        if run := [word for unit in units[start : start + RUN] for word in unit]:
            yield run


def _units(part: str) -> list[list[str]]:
    words = _words(part)
    if _NAME.fullmatch(part):
        return [words] if words else []
    return [[word] for word in words]


def _words(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFKC", seen_text(text)).casefold())


def _line(words: Iterable[str]) -> str:
    """Words as one text in which only whole ones are found."""
    return f" {' '.join(words)} "


def _texts(value: object) -> Iterator[str]:
    """Every text in a request, in its order."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for each in value.values():
            yield from _texts(each)
    elif isinstance(value, list):
        for each in value:
            yield from _texts(each)
