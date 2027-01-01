"""The pull requests that queued fix jobs wait for, and what GitHub says became of each.

A REVIEWER READS A PULL REQUEST BEFORE IT LANDS, so the defect it finds is in that branch and not on the default one. A job starts
from the default branch: at once it would find nothing to fix, and "the pull request that fixed it" would be the one that brings the
bug. So the job waits, and runs as any other does once the pull request is on the default branch. `FindingProblems.pulls` owns which
problems these are: one report from anywhere else, and the job waits for nothing.

WHAT EACH ANSWER MEANS for a job whose problem was seen in these pull requests (`waits`), the first that holds:

1. One has landed: the job starts.
2. One is open: `pull_open`.
3. GitHub did not answer this time about one: the job waits, and says what it said before, or `pull_unknown` when that was nothing. An
   unknown is never told as open or closed.
4. One was merged into another branch: `pull_elsewhere`. When that branch is squashed or rebased, GitHub never says that it landed.
5. Every one was closed and never merged: `pull_closed`. The job waits still, because a closed one can be opened again, and only the
   operator can say that the problem is no bug.
6. The rest could never be asked about (no `gh`, no login, not for this login): the job starts, and its brief names the pull request.

WHAT WAS ONCE ANSWERED STANDS until GitHub answers otherwise. A login that ran out, another account or a `gh` that is being upgraded
says nothing new of a pull request that was open, and a start cannot be taken back. So an unknown is only looked at where no answer
ever came, and it never lets a job go that is held for its pull request by now: a bridge before this one had the answer. `pull_unknown`
is no answer, and holds nothing in that way.

START NOW is the operator's way out of every wait here. The store leaves such a job out (`FixStore.outlook`).

`gh` IS SLOW, and one answer can take two calls. So it is asked here, on a thread of its own, and the engine only reads what was
answered: no start waits for it. An answer that changed wakes the engine. Every link that is due goes into one read, which has the
bounds of `landed.py`.

THE PACE is `landed.py` `next_pause`, as for a job that finishes by itself. It never gives up here: a pull request can be open for
weeks, and one that waits costs GitHub about 100 looks a day at most. What was answered is in memory. A new bridge asks again, and
until it knows the job stays held as the file has it.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field

from tldrack.fixes.landed import CLOSED, ELSEWHERE, LANDED, OPEN, Answer, next_pause
from tldrack.fixes.wire import FIX_PULL_HOLDS
from tldrack.session_engine import SessionEngine

#: Held, and GitHub never said where the pull request stands. Every other word of FIX_PULL_HOLDS is an answer.
_NEVER_SAID = "pull_unknown"
#: The reasons of an unknown that another try can change. Every other one is of the link, the machine or the login.
_TRY_AGAIN = ("too_slow", "later", "failed")

Ask = Callable[[Collection[str]], Mapping[str, Answer]]


@dataclass
class _Pull:
    """What was last answered of a pull request, since when it is the same, and when it is asked about again. `known`: the last answer
    that says where it stands."""

    answer: Answer | None = None
    known: Answer | None = None
    since: float = 0.0
    again_at: float = float("-inf")


@dataclass
class PullWaits(SessionEngine):
    """`ask`: `LandedFixes.answers`. `moved`: an answer is another one than before."""

    NAME = "fixes, their pull requests"

    ask: Ask
    moved: Callable[[], None]
    on: Callable[[], bool]
    log: Callable[[str], None]
    _pulls: dict[str, _Pull] = field(default_factory=dict, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)  # guards _pulls

    def _log(self, line: str) -> None:
        self.log(line)

    # ── The engine's side: it waits for nothing ──

    def only(self, links: Iterable[str]) -> None:
        """Wait for these pull requests and for no other. A new one is asked about at once."""
        with self._lock:
            before, self._pulls = self._pulls, {link: self._pulls.get(link) or _Pull() for link in links}
            new = self._pulls.keys() - before.keys()
        self._open = bool(self._pulls)
        if new:
            self.wake()

    def waits(self, links: Collection[str], before: str | None) -> str | None:
        """Why a job whose problem was only seen in these waits for them, as a word of FIX_PULL_HOLDS, or None: it can start. `before`:
        why it is held by now."""
        with self._lock:
            pulls = [self._pulls.get(link, _Pull()) for link in links]
        answers = [pull.known or pull.answer for pull in pulls]
        if LANDED in answers:
            return None
        if OPEN in answers:
            return "pull_open"
        was = before if before in FIX_PULL_HOLDS and before != _NEVER_SAID else None
        if any(answer is None or answer.reason in _TRY_AGAIN for answer in answers):
            return was or _NEVER_SAID
        if ELSEWHERE in answers:
            return "pull_elsewhere"
        if all(answer == CLOSED for answer in answers):
            return "pull_closed"
        return was

    # ── This thread's ──

    def advance(self) -> None:
        """Ask about every pull request that is due."""
        with self._pass:
            if self._stopped.is_set() or not self.on():
                return
            now = self.monotonic()
            with self._lock:
                due = [link for link, pull in self._pulls.items() if now >= pull.again_at]
            moved = bool(due) and self._note(self.ask(due))
        if moved:
            self.moved()

    def _note(self, said: Mapping[str, Answer]) -> bool:
        """Keep these answers, and say whether one is new. A pull request that no job waits for any more is left out."""
        moved, now = False, self.monotonic()
        with self._lock:
            for link, answer in said.items():
                pull = self._pulls.get(link)
                if pull is None:
                    continue
                if pull.answer != answer:
                    pull.answer, pull.since, moved = answer, now, True
                if answer.state != "unknown":
                    pull.known = answer
                pull.again_at = float("inf") if answer == LANDED else now + next_pause(now - pull.since)
        return moved
