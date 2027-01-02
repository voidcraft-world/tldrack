"""What the rack's engines share: the thread that looks, a session that never came, a session that is closed only while it is
still the one that was looked at, and one that is closed once its work is done. `playbooks/engine.py` starts the steps of a run,
`fixes/engine.py` the fix jobs; each owns what it starts and when. `auto_reviews.py` starts reviews, which are no sessions, and
`lessons/closer.py` starts nothing: it closes reflections.

A SESSION THAT IS NOT THERE YET. A start is on disk with a lineage before tmux is asked, so a bridge that was killed in between
leaves one that nobody can tell about: a tmux call that is still under way can make the session a moment later. It is given up
only once it was missing for START_GRACE_SECONDS of this bridge's own looking (`_never_came`).

A SESSION WHOSE WORK IS DONE GIVES ITS PLACE BACK (`DoneSessions`), so that the rack does not fill with sessions that have
nothing left to do. ↺ on the rack reopens it. It is closed only when all of this holds, for CLOSE_AFTER_SECONDS and again right
before:

- It is not at work, by the rule of whoever knows that its work is done.
- No turn began in it since. A later prompt is somebody going on with it, and a reopened session is newer than its work: both
  are the operator's from then on, and this never looks at them again.
- Nobody wants it (`LiveSession.kept`): `main.py` `stamped_sessions` says who can.
- It holds nothing that would be lost or missed (`holds`). Each look asks, not the last one alone.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import KW_ONLY, dataclass, field
from typing import Any, NamedTuple

#: How often work that is open is looked at when nothing woke the engine.
TICK_SECONDS = 15.0
#: Longer than the bridge waits for tmux to make a session (main.py `SPAWN_TIMEOUT_SECONDS`).
START_GRACE_SECONDS = 30.0
#: So long a session whose work is done has been idle when it is closed: time for a last question, or for a look.
CLOSE_AFTER_SECONDS = 60.0


class LiveSession(NamedTuple):
    """A session that is there, by the lineage it wears. `state` is the rack's word for it, `prompted` that a turn is known to
    have run in it, `ended` that its job is over while its pane is still held open. `began` is when its newest turn did, or
    the session itself when that is later. `kept` says that somebody still wants it: who, is `main.py` `stamped_sessions`'."""

    name: str
    state: str
    prompted: bool = False
    ended: bool = False
    began: float = 0.0
    kept: bool = False
    tasks: tuple[int, int] | None = None


Sessions = Callable[[], Mapping[str, LiveSession] | None]
#: Close the session of this name, as `POST /kill-session` does and with its answer, if the other says yes when asked right before.
Close = Callable[[str, Callable[[], bool]], tuple[int, Mapping[str, Any]]]


def close_while(
    sessions: Sessions, close: Close, lineage: str, name: str, idle: Callable[[LiveSession], bool]
) -> tuple[int, Mapping[str, Any]]:
    """Close a session that was found idle, looked at again right before: its name can be another session's by then, and a turn
    can have begun."""

    def still() -> bool:
        now = (sessions() or {}).get(lineage)
        return now is not None and now.name == name and idle(now)

    return close(name, still)


class Done(NamedTuple):
    """Work that is over: when, by the wall clock, and whether its session is at work all the same."""

    ended_at: float
    works: Callable[[LiveSession], bool]

    def over(self, session: LiveSession) -> bool:
        return not (session.kept or self.went_on(session) or self.works(session))

    def went_on(self, session: LiveSession) -> bool:
        return session.began > self.ended_at + 1  # a store's clock has whole seconds


@dataclass
class DoneSessions:
    """See A SESSION WHOSE WORK IS DONE GIVES ITS PLACE BACK."""

    sessions: Sessions
    close: Close
    holds: Callable[[str], bool]
    monotonic: Callable[[], float] = time.monotonic
    #: Since when each session could be closed, by lineage, and those that are decided for good.
    _idle: dict[str, float] = field(default_factory=dict, init=False, repr=False)
    _let_go: set[str] = field(default_factory=set, init=False, repr=False)

    def look(self, done: Mapping[str, Done]) -> set[str]:
        """Close what can be closed of this work, by the lineage of its session. The answer is what is to be looked at again."""
        waiting = {lineage: work for lineage, work in done.items() if lineage not in self._let_go}
        self._idle = {lineage: since for lineage, since in self._idle.items() if lineage in waiting}
        live = self.sessions() if waiting else None
        if live is None:
            return set(waiting)
        for lineage, work in waiting.items():
            session = live.get(lineage)
            if session is None or work.went_on(session):
                self._let_go.add(lineage)
            elif not work.over(session) or self.holds(session.name):
                self._idle.pop(lineage, None)
            elif self.monotonic() - self._idle.setdefault(lineage, self.monotonic()) >= CLOSE_AFTER_SECONDS:
                self._idle.pop(lineage)  # one that is not closed now is asked again after as long
                if close_while(self.sessions, self.close, lineage, session.name, work.over)[0] < 400:
                    self._let_go.add(lineage)
        return waiting.keys() - self._let_go


@dataclass
class SessionEngine:
    """A thread that runs `advance` once at its start, at each `wake()`, and every TICK_SECONDS while there is work."""

    _: KW_ONLY
    monotonic: Callable[[], float] = time.monotonic
    _pass: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _wake: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _stopped: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _thread: threading.Thread | None = field(default=None, init=False, repr=False)
    #: Whether there was work at the last look. True until the first one.
    _open: bool = field(default=True, init=False)
    #: When the session of each start that nobody can tell about was first found missing, by lineage.
    _missing: dict[str, float] = field(default_factory=dict, init=False, repr=False)

    # ── An engine's own ──

    #: Its thread's name, and what its log lines start with.
    NAME = "sessions"

    def advance(self) -> None:
        """One pass: start what can start now."""

    def _look_after(self) -> float:
        """How long until the next look while there is work and nobody wakes it."""
        return TICK_SECONDS

    def _log(self, line: str) -> None:
        """Say this line in the bridge's log."""

    # ── When it looks ──

    def start(self) -> None:
        if self._thread is None:
            self._wake.set()  # the first look is now
            self._thread = threading.Thread(target=self._loop, name=self.NAME, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """No session is started after this but one that is being started now."""
        self._stopped.set()
        self._wake.set()

    def wake(self) -> None:
        """Look now: there is something new to start. Safe on any thread, and it waits for nothing."""
        self._open = True
        self._wake.set()

    def session_moved(self) -> None:
        """A session ended, or its turn did. With no work open that is nothing to the engine."""
        if self._open:
            self._wake.set()

    def _loop(self) -> None:
        while not self._stopped.is_set():
            woken = self._wake.wait(self._look_after())
            self._wake.clear()
            if not (woken or self._open):
                continue
            try:
                self.advance()
            except Exception as err:  # noqa: BLE001 — one bad pass must not end the ones after it
                self._log(f"{self.NAME}: a pass failed ({type(err).__name__})")

    # ── A session that is not there yet ──

    def _await_only(self, lineages: Collection[str]) -> None:
        """Forget every lineage but these."""
        self._missing = {lineage: at for lineage, at in self._missing.items() if lineage in lineages}

    def _never_came(self, lineage: str) -> bool:
        """Its session is missing. For so long that it can no longer appear?"""
        return self.monotonic() - self._missing.setdefault(lineage, self.monotonic()) >= START_GRACE_SECONDS
