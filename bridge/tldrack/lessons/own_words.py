"""Whether a session repeats a lesson that its own step was given, in something that others will read.

A card or an idea of the project map goes to other workers, and to the lead. One that repeats a lesson hands it to a step that was held
back from it, and the comparison of `assign.py` is worth less. A brief asks its worker not to quote one. This is the check of that, asked
before such a write is kept.

WHAT COUNTS. The lesson's id, or RUN words in a row of the lesson. One that is shorter counts as a whole. Case, punctuation and line breaks
say nothing. All fields are read as one text, in the order that the caller gives them, so a lesson that is cut over two is found too.

THE CUE NEVER COUNTS, alone or together with the lesson. It says when the lesson holds, so it often describes the task itself, and an
honest card does too. Only a worker that was given a lesson would be refused for it, and that would tilt the comparison.

A CHARACTER THAT IS NOT PRINTED is read in two ways: as nothing, as the brief shows a lesson (`seen_text`), and as a space, as the map
draws a line in the next brief (`spaced`). Read in one way only, it could stand where the other puts the words back together.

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
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager

from tldrack.lead.brief import seen_text
from tldrack.lessons.evidence import spaced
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
    read: Callable[[], AbstractContextManager[sqlite3.Connection]], session: str, lineage: str, said: Iterable[str]
) -> bool:
    """Whether `said`, the texts of this session in the order they are read, repeats a lesson that its step was given. `read` opens
    rack.sqlite."""
    try:
        with read() as conn:
            given = LessonStore.given_to(conn, session, lineage)
        if not given:
            return False
        text = " ".join(said)
        return any(_repeats(lesson, text) for lesson in given)
    except Exception:  # noqa: BLE001 — whatever went wrong, the text was not checked (module note)
        raise CannotTell from None


def repeats_any(known: Callable[[], Iterable[Known]], text: str) -> bool:
    """The same of `text` that goes to any worker: whether it repeats one of these lessons, whoever was given it."""
    try:
        return any(_repeats(lesson, text) for lesson in known())
    except Exception:  # noqa: BLE001 — as above
        raise CannotTell from None


def copies_words(text: str, private: Iterable[str], public: Iterable[str]) -> bool:
    """Whether `text` has RUN words in a row of one of `private`, in the same reading as a lesson's, that none of `public` has. A shorter
    text is no quote here: a title of two words is anybody's."""
    ways, told = (_line(_words(text)), _line(_words(spaced(text)))), [_line(_words(each)) for each in public]
    runs = {_line(run) for each in private for run in _runs(each) if len(run) >= RUN}
    return any(run in way for run in runs if not any(run in each for each in told) for way in ways)


def _repeats(lesson: Known, text: str) -> bool:
    told = [_words(lesson["id"])[-1:], *_runs(lesson["lesson"])]  # the id without its L: whatever stands between the two
    return any(_line(run) in way for way in (_line(_words(text)), _line(_words(spaced(text)))) for run in told)


def _runs(text: str) -> Iterator[list[str]]:
    """Every row of words that counts, or the whole of a short text."""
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
