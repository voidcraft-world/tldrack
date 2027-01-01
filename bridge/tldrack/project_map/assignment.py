"""Which worker briefs the trial of the map compares, and on which side each step is: the ordinary brief, or the same with a short
excerpt of the map. A step gets its side once, inside the transaction that claims its first spawn, so before its worker exists.

ONLY WHERE THE OPERATOR SAID SO. `compare_briefs` switches the comparison on in one project whose trial is on (`trial.py`), and nothing
else does. `stop_comparing` ends the draws and keeps what was drawn. To withdraw the trial removes all of it (rack_db.py holds both).

THE SIDE. A change step whose files the map has something to say of is drawn 1:1, within its project: of every two such steps, in the
order that they were claimed, one gets `brief` and the other `excerpt`, by an even chance. The draw needs nothing but the sides already
stored, so a restart keeps the count. It is a draw of its own: whether the same step was given a lesson (`lessons/assign.py`) is neither
read here nor known. Both sides store the same thing, the evidence that the excerpt is to be made of.

TWO THINGS ARE COUNTED BESIDE THEM and are no side. `no_match`: the map was asked and has nothing on those files, as in a project that
nobody opened. `failed`: the map could not be asked, was too slow, or moved on before the claim. Neither takes a place in a pair.

NOTHING IS STORED for a report step, a run with no repository or with one that no project has, a project that is off, and while the
map or the comparison is off. A respawn and a follow-up are not asked about (`lead/runs.py` `FirstSpawn`), so the first answer stays.

THE MAP IS ASKED BEFORE THE CLAIM. A read takes a fraction of a second, and seconds on a cold disk, and the claim holds the write lock
of the whole rack. So `prepare` has a thread look, before that lock is taken, and the spawn waits WAIT_SECONDS for it at the most. The
project is read once for all files of a step (`near.py` `load_near`), or the steps with many files would be those that fail. Under the
lock `chosen` only checks that the answer is still of this brief, of this revision of the project and not older than FRESH_SECONDS.
One that is not is a fault like any other: nothing is looked up there, and nothing old is used.

A FAULT HERE COSTS THE SIDE, NEVER THE WORKER. Owned by `lead/runs.py` `FirstSpawn` — see the note there.

WHAT IS KEPT of the evidence is the step's path, and the kind and the ids of what `near.py` found for it. No words: whoever makes the
excerpt asks the map again, so a source that was taken back since says nothing. A step that is being worked on is no evidence, so an
`active` row is left out.

NOBODY IS TOLD. A lead or a worker that knew the side could work to suit, and then the comparison measures that. So no status, event,
wake, tell, reply, snapshot or log says anything of a side, and the log says only what kind of fault a lookup had.
"""

from __future__ import annotations

import json
import random
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, TypedDict

from tldrack.findings import compact_json
from tldrack.lessons.match import step_facts
from tldrack.project_map import near, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.ops import MapCall, MapRack
from tldrack.project_map.store import MapRefused, MapStore, project_of_record_in, writing
from tldrack.project_map.trial import NO_TRIAL, expect_begun, pilot_in

#: The two sides.
SIDES = ("brief", "excerpt")
ARMS = (*SIDES, "no_match", "failed")
#: The longest that a first spawn waits for the map.
WAIT_SECONDS = 6.0
#: The oldest answer that still counts. The revision does not say that a saved report was changed or removed.
FRESH_SECONDS = 60.0
#: Files of a step that are looked up, and rows that are kept of them all.
PATHS_MAX = 8
EVIDENCE_MAX = 8
#: Answers held for claims that are still to come.
PREPARED_MAX = 32

#: The lookup is the bridge's own. It passes no check of who asks, and `near.py` shows what a worker may see whoever that is.
_BRIDGE = Caller(not_operator="the bridge asks for a brief")


class Evidence(TypedDict):
    path: str
    kind: str
    ref: str
    source: str


@dataclass(frozen=True)
class Assigned:
    """What is stored of a step. `rev` is the project's revision that was asked, or None when nothing was."""

    project: str
    arm: str
    rev: int | None
    evidence: list[Evidence]
    at: int


@dataclass(frozen=True)
class _Prepared:
    project: str
    brief: str
    rev: int
    began: float
    evidence: list[Evidence]


# ── The operator's word ───────────────────────────────────────────────────────────────────────────────────────────


def compare_briefs(store: MapStore, project: str, *, begun: int | None = None) -> None:
    """Compare the briefs of this project's steps from now on. WHO MAY ASK is not here: a route proves the operator."""
    store.known(project)
    with writing(store.db) as conn:
        expect_begun(conn, project, begun)
        if pilot_in(conn, project) is None:
            raise MapRefused("off", NO_TRIAL)
        conn.execute(
            "INSERT INTO map_brief_comparisons (project, since) VALUES (?, ?) ON CONFLICT (project) DO UPDATE SET stopped_at = NULL",
            (project, int(store.clock())),
        )


def stop_comparing(store: MapStore, project: str, *, begun: int | None = None) -> None:
    """Draw no more steps, also in a project that is off or that moved. What was drawn stays until the trial is withdrawn."""
    store.known(project)
    with writing(store.db) as conn:
        expect_begun(conn, project, begun)
        conn.execute(
            "UPDATE map_brief_comparisons SET stopped_at = ? WHERE project = ? AND stopped_at IS NULL",
            (int(store.clock()), project),
        )


def comparing_in(conn: sqlite3.Connection, project: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM map_brief_comparisons WHERE project = ? AND stopped_at IS NULL", (project,)).fetchone()
        is not None
    )


def assigned_in(conn: sqlite3.Connection, run_id: str, step_id: str) -> Assigned | None:
    """What a step was given at its first spawn, or None when it is in no comparison."""
    row = conn.execute("SELECT * FROM map_brief_assignments WHERE run_id = ? AND step_id = ?", (run_id, step_id)).fetchone()
    return Assigned(row["project"], row["arm"], row["rev"], json.loads(row["evidence"]), row["at"]) if row is not None else None


def counts_in(conn: sqlite3.Connection, project: str) -> Mapping[str, int]:
    """How many steps of a project are on each side, had no match, and failed."""
    rows = conn.execute("SELECT arm, COUNT(*) FROM map_brief_assignments WHERE project = ? GROUP BY arm", (project,))
    return MappingProxyType({**dict.fromkeys(ARMS, 0), **{arm: count for arm, count in rows}})


# ── A step ────────────────────────────────────────────────────────────────────────────────────────────────────────


class MapAssignment:
    """The `FirstSpawn` of the map (`lead/runs.py`), and what has to happen before it."""

    def __init__(
        self,
        rack: MapRack,
        *,
        log: Callable[[str], None],
        chance: Callable[[], float] = random.random,
        elapsed: Callable[[], float] = time.monotonic,
        wait: float = WAIT_SECONDS,
    ) -> None:
        """`chance` draws from 0 up to 1, 1 left out."""
        self._rack = rack
        self._log = log
        self._chance = chance
        self._elapsed = elapsed
        self._wait = wait
        self._lock = threading.Lock()
        self._prepared: dict[tuple[str, str], _Prepared] = {}

    def prepare(self, run: Mapping[str, Any], step: Mapping[str, Any]) -> None:
        """Ask the map about a step that is about to be claimed, outside of any transaction."""
        key = run["id"], step["step_id"]
        with self._lock:
            self._prepared.pop(key, None)
        with self._rack.store.db.read() as conn:
            project = self._compared(conn, run, step)
        if project is not None:
            look = threading.Thread(target=self._look, args=(key, project, step), name="map-brief-lookup", daemon=True)
            look.start()
            look.join(self._wait)

    def chosen(self, conn: sqlite3.Connection, run: Mapping[str, Any], step: Mapping[str, Any]) -> None:
        project = self._compared(conn, run, step)
        if project is None:
            return
        with self._lock:
            found = self._prepared.get((run["id"], step["step_id"]))
        if found is None or not self._is_fresh(conn, found, project, step):
            raise LookupError("the map has no answer for this step as it is now")
        arm = self._side(conn, project) if found.evidence else "no_match"
        self._keep(conn, project, run, step, arm, found.rev, found.evidence)

    def missed(self, conn: sqlite3.Connection, run: Mapping[str, Any], step: Mapping[str, Any]) -> None:
        project = self._compared(conn, run, step)
        if project is not None:
            self._keep(conn, project, run, step, "failed", None, [])

    def _compared(self, conn: sqlite3.Connection, run: Mapping[str, Any], step: Mapping[str, Any]) -> str | None:
        """The project whose comparison this step belongs to, or None."""
        if step["kind"] != "change" or not run["repo"] or not self._rack.on():
            return None
        project = project_of_record_in(conn, run["repo"], int(run["created_at"]))
        on = conn.execute(
            "SELECT 1 FROM map_brief_comparisons c JOIN map_projects p ON p.id = c.project"
            " WHERE c.project = ? AND c.stopped_at IS NULL AND p.enabled",
            (project,),
        ).fetchone()
        return project if on is not None else None

    def _look(self, key: tuple[str, str], project: str, step: Mapping[str, Any]) -> None:
        try:
            began, store = self._elapsed(), self._rack.store
            call = MapCall(self._rack, _BRIDGE, store.opened(project))
            # Whatever moves the project after this revision makes the answer stale.
            loaded = near.load_near(call)
            found = _Prepared(project, step["brief"], loaded.rev, began, _evidence(loaded, step))
            call.check_on()
        except Exception as fault:  # noqa: BLE001 — a thread has nobody to raise to, and the claim counts the step
            self._log(f"  map: a brief could not be compared: {type(fault).__name__}")
            return
        with self._lock:
            self._prepared[key] = found
            while len(self._prepared) > PREPARED_MAX:
                del self._prepared[next(iter(self._prepared))]

    def _is_fresh(self, conn: sqlite3.Connection, found: _Prepared, project: str, step: Mapping[str, Any]) -> bool:
        rev = conn.execute("SELECT COALESCE(MAX(rev), 0) FROM map_events WHERE project = ?", (project,)).fetchone()[0]
        asked = found.project, found.brief, found.rev
        return asked == (project, step["brief"], rev) and self._elapsed() - found.began <= FRESH_SECONDS

    def _side(self, conn: sqlite3.Connection, project: str) -> str:
        """An even chance for the first of a pair, and the other side for the second."""
        drawn = [
            row["arm"]
            for row in conn.execute(
                "SELECT arm FROM map_brief_assignments WHERE project = ? AND arm IN (?, ?) ORDER BY seq", (project, *SIDES)
            )
        ]
        if len(drawn) % 2:
            return SIDES[1 - SIDES.index(drawn[-1])]
        return SIDES[self._chance() >= 0.5]

    def _keep(
        self,
        conn: sqlite3.Connection,
        project: str,
        run: Mapping[str, Any],
        step: Mapping[str, Any],
        arm: str,
        rev: int | None,
        evidence: list[Evidence],
    ) -> None:
        conn.execute(
            "INSERT INTO map_brief_assignments (project, run_id, step_id, arm, rev, evidence, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (project, run["id"], step["step_id"], arm, rev, compact_json(evidence), int(self._rack.store.clock())),
        )


def _evidence(loaded: near.Loaded, step: Mapping[str, Any]) -> list[Evidence]:
    """What the map says near the files that a step names, what is exactly of one of them first."""
    exact: dict[tuple[str, str], Evidence] = {}
    hints: dict[tuple[str, str], Evidence] = {}
    for path in _paths(step):
        for row in near.match_near(loaded, path):
            if row["kind"] != "active":
                kept = exact if row["why"].endswith("exact path") else hints
                kept.setdefault(
                    (row["kind"], row["ref"]), Evidence(path=path, kind=row["kind"], ref=row["ref"], source=row["source"])
                )
    return [*exact.values(), *(hint for key, hint in hints.items() if key not in exact)][:EVIDENCE_MAX]


def _paths(step: Mapping[str, Any]) -> list[str]:
    """The files that a step names, as the lookup takes them."""
    return [path for path in step_facts(step, None).paths if len(path) <= wire.MAP_PATH_MAX and wire.MAP_PATH_RE.fullmatch(path)][
        :PATHS_MAX
    ]
