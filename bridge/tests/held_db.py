"""The rack's database for a test that opens it thousands of times.

RackDb opens a connection per operation, and a new connection's first statement reads the whole schema: about
0.6 ms, most of what an operation on a small file costs (measured 2026-12-23). A test that ticks a watcher through a
night does tens of thousands. `HeldRackDb` keeps the connections its own thread has finished with and hands them out
again.

What a test can see stays the same. A connection in use is never handed out twice, so a read inside a write still
runs on a connection of its own and does not see the uncommitted rows; every operation runs RackDb's own `read` and
`write`; any other thread opens and closes as in production. A test about opening the file uses RackDb itself.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

from tldrack.rack_db import RackDb

_made: list[HeldRackDb] = []


class _Lent:
    """A connection whose `close` gives it back. Everything else is the connection's own."""

    def __init__(self, conn: sqlite3.Connection, idle: list[sqlite3.Connection]) -> None:
        self._conn, self._idle = conn, idle

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def close(self) -> None:
        if self._conn.in_transaction:  # nothing half done is lent again
            self._conn.close()
        else:
            self._idle.append(self._conn)


class HeldRackDb(RackDb):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self._idle: list[sqlite3.Connection] = []
        self._owner = threading.get_ident()
        _made.append(self)

    def _open(self) -> Any:
        if threading.get_ident() != self._owner:
            return super()._open()
        return _Lent(self._idle.pop() if self._idle else super()._open(), self._idle)


def release() -> None:
    """Close what a test's databases kept: conftest.py calls it after every test."""
    while _made:
        idle = _made.pop()._idle
        while idle:
            idle.pop().close()
