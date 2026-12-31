"""Where the operator left a project: the last thing that they opened on purpose, and how far they reviewed it.

TWO POINTS, AND NEITHER MOVES THE OTHER. `focus` is one source or record, at the revision that was looked at and seen from the time
that was chosen. `reviewed` is a revision of the project: everything up to it was marked as reviewed. What comes in late takes a
later revision, whenever it happened, so it is never taken for reviewed.

ONLY A MOVE CHANGES A POINT, and only the operator moves one (`return_routes.py`). Nothing that reads the project, adds to it, ends
a run or draws a page calls this.

THEY ARE NO EVENTS OF THE PROJECT. An event is never removed, takes the next revision and is what every reader sees. Where somebody
looked is theirs alone, is replaced by the next look, and has to be gone when they say so. So it has a table of its own
(rack_db.py V41), with ids and numbers in it, and no word of what was looked at.

WHAT A POINT KEEPS is what it held before the last move, and no more. `undo` changes the two over, so a second one takes the first
back. `clear` is a move to nothing, that can be undone. `forget` empties both, and cannot.

A REVISION OF ITS OWN counts the moves of a point, and a move names the one that it read. Of two tabs the second is `stale_rev`, and
so is a request that was sent late. It outlives `forget`, so what was sent before that never fits again. The same move twice is one.

WHAT IS NO LONGER THE PROJECT'S IS DISCARDED, not shown (`still_open`): the next look at the point removes it from the row and says
that it is `lost`. That is no move, so the revision stays: nobody has to read again because of it.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, cast

from tldrack.findings import compact_json
from tldrack.project_map.run_index import RunIndex
from tldrack.project_map.store import MapRefused, MapStore, MapView, writing
from tldrack.project_map.wire import SourceRef, node_kind

#: The kinds of source that a LEAD run holds. Whose they are, the run says.
_OF_A_RUN = ("run", "step", "report", "merge", "decision")

#: What a point holds, as the wire has it, with `at`: when it was moved there.
Held = Mapping[str, Any]


@dataclass(frozen=True)
class ReturnPoint:
    """One point of one project (module note). `before` is what `undo` brings back, and None is nothing when `can_undo`."""

    rev: int = 0
    held: Held | None = None
    before: Held | None = None
    can_undo: bool = False
    lost: bool = False


class ReturnPoints:
    """The points of each project in rack.sqlite. Whether a project may be read is asked before this is."""

    def __init__(self, store: MapStore) -> None:
        self.db = store.db

    def of(self, project: str, point: str) -> ReturnPoint:
        with self.db.read() as conn:
            return _point(conn, project, point)

    def move(self, project: str, point: str, held: Held, *, if_rev: int, forward: str | None = None) -> tuple[ReturnPoint, bool]:
        """Put a point there. Each of these answers the point as it is now, and whether it was so before. `forward` names a number
        in what is held that no move lowers."""

        def moved(now: ReturnPoint) -> ReturnPoint | None:
            if now.held is not None and _place(now.held) == _place(held):
                return None
            _at_rev(point, now, if_rev)
            if forward is not None and now.held is not None and held[forward] < now.held[forward]:
                raise MapRefused("bad_transition", "more than that was marked as reviewed: only an undo takes it back")
            return ReturnPoint(held=held, before=now.held, can_undo=True)

        return self._change(project, point, moved)

    def undo(self, project: str, point: str, *, if_rev: int) -> tuple[ReturnPoint, bool]:
        def undone(now: ReturnPoint) -> ReturnPoint:
            _at_rev(point, now, if_rev)
            if not now.can_undo:
                raise MapRefused("bad_transition", "there is nothing to undo")
            return ReturnPoint(held=now.before, before=now.held, can_undo=True)

        return self._change(project, point, undone)

    def clear(self, project: str, point: str, *, if_rev: int) -> tuple[ReturnPoint, bool]:
        def cleared(now: ReturnPoint) -> ReturnPoint | None:
            if now.held is None and not now.lost:
                return None
            _at_rev(point, now, if_rev)
            if now.held is None:  # it was lost, and that has been read
                return replace(now, lost=False)
            return ReturnPoint(before=now.held, can_undo=True)

        return self._change(project, point, cleared)

    def forget(self, project: str, point: str, *, if_rev: int) -> tuple[ReturnPoint, bool]:
        def forgotten(now: ReturnPoint) -> ReturnPoint | None:
            if now == ReturnPoint(rev=now.rev):
                return None
            _at_rev(point, now, if_rev)
            return ReturnPoint()

        return self._change(project, point, forgotten)

    def discard(self, project: str, point: str, gone: Held) -> None:
        """Remove `gone` from the point, wherever it still holds that. A point that was moved meanwhile stays."""
        with writing(self.db) as conn:
            now = _point(conn, project, point)
            left = now
            if left.held == gone:
                left = replace(left, held=None, lost=True)
            if left.before == gone:
                left = replace(left, before=None, can_undo=False)
            if left != now:
                _keep(conn, project, point, left)

    def _change(self, project: str, point: str, change: Callable[[ReturnPoint], ReturnPoint | None]) -> tuple[ReturnPoint, bool]:
        with writing(self.db) as conn:
            now = _point(conn, project, point)
            changed = change(now)
            if changed is None:
                return now, True
            changed = replace(changed, rev=now.rev + 1)
            _keep(conn, project, point, changed)
            return changed, False


def still_open(view: MapView, index: RunIndex, ref: str) -> bool:
    """Whether the project still has what a point names. The store keeps what it once read, so a source of a run also has to be of a
    run that is the project's now, and a result or a decision has to rest on one that is. An idea is whoever's said it."""
    held = view.items([ref]).get(ref)
    if held is None:
        return False
    if node_kind(ref) == "idea":
        return True
    named = (
        [held]
        if node_kind(ref) == "source"
        else view.items([each for each in _evidence(held) if node_kind(each) == "source"]).values()
    )
    of_runs = [each["id"] for each in named if cast(SourceRef, each)["locator"]["kind"] in _OF_A_RUN]
    return not of_runs or any(index.run_of(view.project["id"], each) is not None for each in of_runs)


def _evidence(record: Mapping[str, Any]) -> list[str]:
    return cast("list[str]", record["evidence"])


def _place(held: Held) -> Held:
    """What a point holds, whenever it was moved there."""
    return {name: value for name, value in held.items() if name != "at"}


def as_current(point: str, now: ReturnPoint) -> dict[str, Any]:
    """A point as a refusal has it: enough to ask again, and nothing of what it holds."""
    return {"kind": "return_point", "point": point, "rev": now.rev, "can_undo": now.can_undo}


def _at_rev(point: str, now: ReturnPoint, if_rev: int) -> None:
    if now.rev != if_rev:
        raise MapRefused("stale_rev", "this point was moved since that revision", as_current(point, now))


def _point(conn: sqlite3.Connection, project: str, point: str) -> ReturnPoint:
    row = conn.execute("SELECT * FROM map_return_points WHERE project = ? AND point = ?", (project, point)).fetchone()
    if row is None:
        return ReturnPoint()
    held, before = (json.loads(row[name]) if row[name] is not None else None for name in ("held", "before"))
    return ReturnPoint(row["rev"], held, before, bool(row["can_undo"]), bool(row["lost"]))


def _keep(conn: sqlite3.Connection, project: str, point: str, now: ReturnPoint) -> None:
    held, before = (compact_json(each) if each is not None else None for each in (now.held, now.before))
    conn.execute(
        "INSERT INTO map_return_points (project, point, rev, held, before, can_undo, lost) VALUES (?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (project, point) DO UPDATE SET rev = excluded.rev, held = excluded.held, before = excluded.before,"
        " can_undo = excluded.can_undo, lost = excluded.lost",
        (project, point, now.rev, held, before, int(now.can_undo), int(now.lost)),
    )
