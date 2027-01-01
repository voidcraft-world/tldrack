"""What a change step is given, and what its brief shows of it. It is chosen once: inside the transaction that claims the
step's first spawn, so before its worker exists.

THE ARM. A step that no lesson fits is `no_match`, stored so that the share of steps with a match is known. Of every three
steps that one does fit, in one repository, one is `held_out`: it stores the lessons it would have had, and its brief says
nothing of them. Which of the three is drawn at random, with even odds, and the draw needs nothing but the arms already
stored, so a restart keeps the count. The first step that ever matches is in the first three: the comparison loses none.

THE FIRST CHOICE STAYS. A respawn and a follow-up are not asked about (`lead/runs.py` `FirstSpawn`), and the store keeps the
first row whatever comes (`store.py` `assign`). A step whose first spawn was before lessons were on has no row.

NOTHING IS STORED for a report step, for a run with no repository key, and while the switch is off.

A FAULT HERE COSTS THE ROW, NEVER THE WORKER. Owned by `lead/runs.py` `FirstSpawn` — see the note there. The step is counted
instead, and LESSONS shows how many. Choosing holds the write lock of the whole rack, so it has CHOOSE_SECONDS,
looked at between two lessons: past that it is a fault like any other.

THE BRIEF READS WHAT WAS STORED. `shown` never matches again: it is the stored lessons, in the words of the rev the step was
given, but for those retired since. The switch is asked again, so off is off for a worker that already runs. A fault gives the
brief without them (`lead/service.py` `_lessons_for`).

THE LEAD MUST NOT LEARN OF IT. A lead that knew a step's arm could write its brief or its tells to suit, and the two arms would
differ by more than the lessons. So nothing of this is in `lead status`, an event, a wake, a tell, `/lead/state` or a reply
to a lead's verb. `lead brief` has them, which answers the worker's own pane, and `lead lesson` takes that worker's word that
one is wrong, for the operator alone: `lead --help` does not list it. What stays open: `lead peek` shows a worker's screen,
where its brief may be, and a lead's shell can read `/lessons` and rack.sqlite as any program of the operator can. Neither is
hidden, and neither is pointed out to it.
"""

from __future__ import annotations

import random
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any

from tldrack.lessons import match
from tldrack.lessons.store import Chosen, ChosenLesson, LessonStore
from tldrack.lessons.wire import LESSON_REPOSITORY_RE, Known

#: Of this many matching steps of one repository, one is held out.
HELD_OUT_OF = 3
#: The longest a spawn waits for its step's lessons.
CHOOSE_SECONDS = 1.0


class StepLessons:
    """The `FirstSpawn` of lessons (`lead/runs.py`), and what `lead brief` shows of them."""

    def __init__(
        self,
        store: LessonStore,
        *,
        on: Callable[[], bool],
        chance: Callable[[], float] = random.random,
        elapsed: Callable[[], float] = time.monotonic,
    ) -> None:
        """`on` is the operator's switch, asked at every spawn and every brief. `chance` draws from 0 up to 1, 1 left out."""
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

    def missed(self, conn: sqlite3.Connection, _run: Mapping[str, Any], _step: Mapping[str, Any]) -> None:
        self._store.note_unassigned(conn)

    def shown(self, run_id: str, step_id: str) -> list[Known]:
        """The lessons a step's brief shows now. The first time there are any, the store notes that they were read."""
        return self._store.brief(run_id, step_id) if self._on() else []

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
