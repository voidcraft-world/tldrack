"""Closes the session of a reflection once its answer was taken: nothing is left to do in it, for its agent or for the operator.
What it answered is on the findings page, and a draft waits there.

WHEN, AND WHAT KEEPS ONE OPEN: owned by session_engine.py `DoneSessions` — see the note there. What is a reflection's own:

- Only a taken answer counts, also one that says there is no lesson. An attempt that was cancelled or cut short keeps its
  session, which may have more to show than the reason on the page.
- Laya's word that its last turn needs the operator does not keep it (`main.py` `stamped_sessions`): that turn can only point
  to the draft. A question that it asks does.

IT IS IN MEMORY. A bridge that restarts within the minute leaves the session to the operator, because nobody can tell then what
was typed in it since.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from tldrack.session_engine import Done, DoneSessions, LiveSession, SessionEngine


@dataclass
class ReflectionCloser(SessionEngine):
    NAME = "reflections"

    done: DoneSessions
    log: Callable[[str], None]
    clock: Callable[[], float] = time.time
    #: When the answer of each session was taken, by its lineage, until its session is decided.
    _answered: dict[str, float] = field(default_factory=dict, init=False, repr=False)

    def answered(self, lineage: str) -> None:
        """The answer of the session with this lineage was taken. Safe on any thread, and it waits for nothing."""
        self._answered[lineage] = self.clock()
        self.wake()

    def advance(self) -> None:
        with self._pass:
            if self._stopped.is_set():
                return
            answered = dict(self._answered)
            left = self.done.look({lineage: Done(at, _works) for lineage, at in answered.items()})
            for lineage in answered.keys() - left:
                del self._answered[lineage]
            self._open = bool(self._answered)  # an answer after the read wakes the thread, which reads again

    def _log(self, line: str) -> None:
        self.log(line)


def _works(session: LiveSession) -> bool:
    """One whose state is unknown counts as working. One whose agent has exited is only a pane."""
    return not session.ended and session.state != "free"
