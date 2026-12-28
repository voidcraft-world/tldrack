"""What the rack's two engines share: the thread that looks, a session that never came, and a session that is closed only while
it is still the one that was looked at. `playbooks/engine.py` starts the steps of a run, `fixes/engine.py` the fix jobs; each
owns what it starts and when.

A SESSION THAT IS NOT THERE YET. A start is on disk with a lineage before tmux is asked, so a bridge that was killed in between
leaves one that nobody can tell about: a tmux call that is still under way can make the session a moment later. It is given up
only once it was missing for START_GRACE_SECONDS of this bridge's own looking (`_never_came`).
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
            woken = self._wake.wait(TICK_SECONDS)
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
