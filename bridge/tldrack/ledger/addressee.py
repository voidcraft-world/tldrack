"""Who a judged turn's closing message was FOR: the operator, or another agent.

Laya asks of every finished turn whether it needs the operator. Many turns on this machine were
never written for the operator at all: a LEAD's worker answers its lead, a coordinator's lane answers
the coordinator, a session a teammate messaged answers that teammate. Graded on the REVIEW deck, such a
turn asks the operator to judge a hand-off between two agents (on the first pass over this ledger,
2026-11-30, about a quarter of the linked verdicts). This module is THE rule, so the deck, RECENT and
anything that trains on the operator's grades read it the same way.

── THE RULE ───────────────────────────────────────────────────────────────────
A turn's addressee is decided by the nearest turn at or before it that a PROMPT opened (origin
`human`, `command`, `relay` or `peer`; a turn a finished task, a hook or a child woke inherits from it):

- `human` / `command`: the operator typed it, so the answer is the operator's (`operator`).
- `peer`: another session sent it (SendMessage and its kin, `claude_fold.PEER_TAGS`): `agent`.
- `relay` (relay.py: typed into this pane by another agent or by the rack): `agent`. A lead's
  `<lead-message` to its worker, one session's `<session-message` to another, a coordinator's `send-keys`,
  and the rack's `<rack-wake` to a LEAD alike: a LEAD woken by "S2 ready" is working its run's loop with its workers, and what it needs from the
  operator reaches them as a decision in the inbox, not as a turn end.

A fix job is the exception. The rack types its `<rack-fix/>` prompt on the operator's behalf, and the
operator reviews the result. The prompt stays machine-authored (`relay` or `peer`), but the reply and
any turns it wakes belong in the operator's review. Reading the marker here covers already linked verdicts.

The operator typing into a worker's or a LEAD's pane makes that turn, and the ones it wakes, `operator`
again: the rule follows the prompt, not the session's role. A conversation no prompt ever opened has no
addressee (None): nothing to exclude it on.

── THE LEAD'S OWN WAIT ────────────────────────────────────────────────────────
A LEAD's harness also hears its run through `lead wait`, a background command that ends with the run's next
event. The task notification reporting it wakes the LEAD exactly as a typed `<rack-wake` would, so the fold
files that turn as `relay` and not `task` (claude_fold.py `woken_by`: by the tool-use id the notification names,
never by the command's description). Read as `task` it inherited the operator's last prompt: one question
typed into a LEAD made every later wake of its run a turn to grade, each a fresh status report under the same
prompt. A turn another background command of the LEAD wakes (a test run) is still `task`, and now inherits
from the wait before it. Only a re-folded transcript changes: one that has not moved since keeps its rows.

── WHERE IT IS READ ───────────────────────────────────────────────────────────
`addressees(conn)` answers every linked verdict at once; `AddresseeIndex` caches that per ledger
write for the `laya` plugin, which drops `agent` turns from the deck and RECENT (the context hook:
tldrack/plugin_context.py). A verdict the ledger has not linked yet (an ingest runs every 15 minutes)
is unknown here, so the index also names the sessions a LEAD ran as workers: the plugin's fallback
for that window, by the verdict's `subject`.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from tldrack.ledger.relay import prompt_body
from tldrack.ledger.store import DB_NAME, connect

OPERATOR = "operator"
AGENT = "agent"
#: Turn origins a prompt opened; every other origin inherits the nearest one of these before it.
PROMPT_ORIGINS = ("human", "command", "relay", "peer")


def addressee_of(origin: str | None) -> str | None:
    """The addressee of a turn a prompt of `origin` opened (module docstring). Pure."""
    if origin in ("human", "command"):
        return OPERATOR
    if origin in ("peer", "relay"):
        return AGENT
    return None


def _fix_turns(conn: sqlite3.Connection, file_id: int) -> set[int]:
    """Fix prompts in this file. A relayed prompt keeps its original message role in the ledger."""
    marker = "<rack-fix/>"
    rows = conn.execute(
        "SELECT turn_idx, substr(text, 1, 200) FROM messages WHERE file_id = ? AND role IN ('human', 'peer') "
        "AND instr(substr(text, 1, 200), ?) > 0",
        (file_id, marker),
    )
    return {idx for idx, head in rows if prompt_body(head).startswith(marker)}


def addressees(conn: sqlite3.Connection) -> dict[str, str]:
    """`{decision_id: operator | agent}` for every linked verdict that has an addressee (module docstring)."""
    links = conn.execute(
        "SELECT l.decision_id, l.file_id, m.turn_idx FROM laya_links l "
        "JOIN messages m ON m.file_id = l.file_id AND m.seq = l.seq "
        "WHERE l.method != 'none' AND m.turn_idx IS NOT NULL"
    ).fetchall()
    marks = ", ".join("?" for _ in PROMPT_ORIGINS)
    openers: dict[int, list[tuple[int, str | None]]] = {}
    out: dict[str, str] = {}
    for decision_id, file_id, idx in links:
        if file_id not in openers:
            rows = conn.execute(
                f"SELECT idx, origin FROM turns WHERE file_id = ? AND origin IN ({marks}) ORDER BY idx",
                (file_id, *PROMPT_ORIGINS),
            ).fetchall()
            fixes = _fix_turns(conn, file_id) if any(origin in ("relay", "peer") for _, origin in rows) else set()
            openers[file_id] = [(at, OPERATOR if at in fixes else addressee_of(origin)) for at, origin in rows]
        found = next((who for at, who in reversed(openers[file_id]) if at <= idx), None)
        if found is not None:
            out[decision_id] = found
    return out


@dataclass(frozen=True)
class Addressees:
    """What the `laya` plugin reads (plugin_context.py `turn_addressees`). `stamp` changes whenever any
    answer can: a cache key, never a time to show."""

    stamp: tuple
    agent: frozenset[str]
    operator: frozenset[str]
    workers: frozenset[str]

    def of(self, decision_id: str, subject: object = None) -> str | None:
        """A verdict's addressee: the ledger's when it linked the verdict, else `agent` for a LEAD
        worker's session (the window before the next ingest links it), else unknown."""
        if decision_id in self.agent:
            return AGENT
        if decision_id in self.operator:
            return OPERATOR
        return AGENT if isinstance(subject, str) and subject in self.workers else None


def worker_sessions(db_path: Path) -> frozenset[str]:
    """Every session a LEAD step ever ran as its worker, read-only: never creates or migrates the file. Empty when
    there is no rack database yet. It is here and not in `lead/runs.py`, which needs the bridge's core: laya-lab reads
    this module in a venv without it (lab/tests/test_bridge_imports.py)."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return frozenset()
    try:
        rows = conn.execute("SELECT DISTINCT worker_session FROM lead_steps WHERE worker_session IS NOT NULL").fetchall()
    except sqlite3.Error:
        return frozenset()
    finally:
        conn.close()
    return frozenset(row[0] for row in rows if isinstance(row[0], str) and row[0])


class AddresseeIndex:
    """`addressees` over one ledger, re-read only when the database or the worker list changed. Thread-safe;
    never raises: a ledger that is off, empty or busy answers None and the plugin filters nothing."""

    def __init__(self, root: Callable[[], Path | None], workers: Callable[[], Iterable[str]] | None = None) -> None:
        self._root = root
        self._workers = workers
        self._lock = threading.Lock()
        self._held: tuple[tuple, dict[str, str]] | None = None
        self._answer: Addressees | None = None

    def __call__(self) -> Addressees | None:
        root = self._root()
        if root is None:
            return None
        db = root / DB_NAME
        try:
            stat = db.stat()
        except OSError:
            return None
        # An ingest writes through the WAL, so the main file alone can stand still while links change. An empty WAL
        # (a reader just opened one) is no write.
        try:
            wal = db.with_name(DB_NAME + "-wal").stat()
            wal_stamp = (wal.st_mtime_ns, wal.st_size) if wal.st_size else None
        except OSError:
            wal_stamp = None
        ledger_stamp = (str(db), stat.st_mtime_ns, stat.st_size, wal_stamp)
        try:
            workers = frozenset(self._workers() if self._workers is not None else ())
        except Exception:  # noqa: BLE001 — the fallback is optional; the ledger's answer still stands
            workers = frozenset()
        stamp = (ledger_stamp, tuple(sorted(workers)))
        with self._lock:
            if self._held is None or self._held[0] != ledger_stamp:
                try:
                    conn = connect(root, readonly=True)
                    try:
                        found = addressees(conn)
                    finally:
                        conn.close()
                except (OSError, sqlite3.Error):
                    return None
                self._held = (ledger_stamp, found)
                self._answer = None
            if self._answer is None or self._answer.stamp != stamp:
                found = self._held[1]
                self._answer = Addressees(
                    stamp=stamp,
                    agent=frozenset(d for d, who in found.items() if who == AGENT),
                    operator=frozenset(d for d, who in found.items() if who == OPERATOR),
                    workers=workers,
                )
            return self._answer
