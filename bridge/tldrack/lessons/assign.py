"""What a change step is given, chosen once: inside the transaction that claims its first spawn, so before its worker exists.

THE ARM. A step that no lesson fits is `no_match`, stored so that the share of steps with a match is known. Of every three
steps that one does fit, in one repository, one is `held_out`: it stores the lessons it would have had, and its brief says
nothing of them. Which of the three is drawn at random, with even odds, and the draw needs nothing but the arms already
stored, so a restart keeps the count. The first step that ever matches is in the first three: the comparison loses none.

THE FIRST CHOICE STAYS. A respawn and a follow-up are not asked about (`lead/runs.py` `FirstSpawn`), and the store keeps the
first row whatever comes (`store.py` `assign`). A step whose first spawn was before lessons were on has no row.

NOTHING IS STORED for a report step, for a run with no repository key, and while the switch is off.

A FAULT HERE COSTS THE ROW, NEVER THE WORKER. Owned by `lead/runs.py` `FirstSpawn` — see the note there. The step is counted
instead, and the LESSONS section shows how many. Choosing holds the write lock of the whole rack, so it has CHOOSE_SECONDS,
looked at between two lessons: past that it is a fault like any other.

THE LEAD MUST NOT LEARN OF IT. A lead that knew a step's arm could write its brief or its tells to suit, and the two arms would
differ by more than the lessons. So nothing of this is in `lead status`, an event, a wake, a tell, `/lead/state` or a reply
to a lead's verb. What stays open: `lead peek` shows a worker's screen, where its brief may be, and a lead's shell can read
`/lessons` and rack.sqlite as any program of the operator can. Neither is hidden, and neither is pointed out to it.
"""

from __future__ import annotations

import random
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any

from tldrack.lessons import match
from tldrack.lessons.store import Chosen, ChosenLesson, LessonStore
from tldrack.lessons.wire import LESSON_REPOSITORY_RE

#: Of this many matching steps of one repository, one is held out.
HELD_OUT_OF = 3
#: The longest a spawn waits for its step's lessons.
CHOOSE_SECONDS = 1.0


class StepLessons:
    """The `FirstSpawn` of lessons (`lead/runs.py`)."""

    def __init__(
        self,
        store: LessonStore,
        *,
        on: Callable[[], bool],
        chance: Callable[[], float] = random.random,
        elapsed: Callable[[], float] = time.monotonic,
    ) -> None:
        """`on` is the operator's switch, asked at every spawn. `chance` draws from 0 up to 1, 1 left out."""
        self._store = store
        self._on = on
        self._chance = chance
        self._elapsed = elapsed

    def chosen(self, conn: sqlite3.Connection, run: Mapping[str, Any], step: Mapping[str, Any]) -> None:
        repository = run["repo"] or ""
        if not self._on() or step["kind"] != "change" or not LESSON_REPOSITORY_RE.fullmatch(repository):
            return
        lessons = self._in_time(self._store.given_now(conn, repository))
        picked = match.pick(lessons, match.step_facts(step, repository))
        self._store.assign(
            conn,
            Chosen(
                run=run["id"],
                step=step["step_id"],
                title=step["title"],
                repository=repository,
                arm=self._arm(conn, repository) if picked else "no_match",
                lessons=[ChosenLesson(id=lesson["id"], match=match.matched(fit)) for lesson, fit in picked],
            ),
        )

    def missed(self, conn: sqlite3.Connection) -> None:
        self._store.note_unassigned(conn)

    def _arm(self, conn: sqlite3.Connection, repository: str) -> str:
        """The one place of the three that is held out is as likely to be each of those still open."""
        drawn = self._store.arms_since(conn, repository, HELD_OUT_OF)
        still_open = HELD_OUT_OF - len(drawn)
        return "held_out" if "held_out" not in drawn and self._chance() * still_open < 1 else "given"

    def _in_time(self, lessons: Iterable[match.ScopedLesson]) -> Iterator[match.ScopedLesson]:
        end = self._elapsed() + CHOOSE_SECONDS
        for lesson in lessons:
            if self._elapsed() > end:
                raise TimeoutError("choosing a step's lessons took too long")
            yield lesson
