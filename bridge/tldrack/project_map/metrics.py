"""What the operator's own reading in a trial comes to: how long each case took, and what they said of it.

ONLY WHAT A PRESS SAYS. `record_exposure` keeps one reading of one record: the view it was read in, the seconds it took, how many sources
were opened, and after how many seconds there was a choice with a reason. `rate_result` keeps what the operator said of a record, and
whether the check that it proposed changed a choice. Nothing is timed, guessed or filled in here. What nobody said is null, and a record
that nobody rated has no row: neither is a zero.

A SAMPLED READING is the one that the order of the batch asked for (`trial.py`): that case, in that view, for the first time in the
trial. Any other is kept beside it and is a visit, never a second measure, for who has read a case knows how it ends. Which of the two it
is, is worked out here and is never in a request.

A LATER RATING STANDS FOR THE ONE BEFORE, and both null takes it back. Each keeps its row, so a press that is sent twice is found, and an
old one that comes again late changes nothing.

CONSENT IS A TRIAL THAT IS ON, and it is asked for inside the write. `begun` is the trial that the page saw: what was read in one that is
over is never counted in the next. The file holds the consent too, and removes every row when it is withdrawn (rack_db.py V44).

FULL IS A REFUSAL. A project keeps ROWS_MAX of each, and none goes to make room.

WHO READS THEM. Nobody but the operator's comparison of this one project. They are no event of the map, so no revision moves and no other
reply changes. Scoring, training, an export, the snapshot, the rack's metrics and a brief never ask for them: `test_map_metrics.py`
holds that in the bridge, by who imports this module and who names its tables, and the root's `tests/test_map_trial_readers.py` in every
other project.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from tldrack.project_map.access import NO_REF
from tldrack.project_map.ops import MapCall
from tldrack.project_map.store import MapRefused, writing
from tldrack.project_map.trial import NO_TRIAL, Pilot, pilot_in

RATINGS = ("useful", "already_answered", "too_vague", "missed")
ROWS_MAX = 1000
OTHER_TRIAL = "that was read in a trial that is over"
OTHER_PRESS = "that press said something else before"


@dataclass(frozen=True)
class Reading:
    """One reading of a record. `place` counts the readings of it in this trial, from 1."""

    record: str
    place: int
    view: str
    sampled: bool
    seconds: int
    opens: int
    chosen_after: int | None
    at: int


@dataclass(frozen=True)
class Rating:
    """What was said last of a record. `changed`: whether the check that it proposed changed a choice."""

    record: str
    rating: str | None
    changed: bool | None
    at: int


def record_exposure(call: MapCall, asked: Mapping[str, Any]) -> tuple[Reading, bool]:
    """Keep one reading, and say whether it was kept before."""
    record = asked["case"]
    _is_here(call, record)
    store, project = call.rack.store, call.project.id
    said = {name: asked[name] for name in ("view", "seconds", "opens", "chosen_after")}
    with writing(store.db) as conn:
        pilot = trial_that_is_on(conn, project, asked["begun"])
        before = conn.execute(
            "SELECT * FROM map_trial_readings WHERE project = ? AND press = ?", (project, asked["press"])
        ).fetchone()
        if before is not None:
            if {"record": record, **said} != {name: before[name] for name in ("record", *said)}:
                raise MapRefused("press_conflict", OTHER_PRESS)
            return _reading(before), True
        place = _next_place(conn, "map_trial_readings", project, record)
        sampled = place == 1 and _assigned(pilot, record) == said["view"]
        reading = Reading(record, place, sampled=sampled, at=int(store.clock()), **said)
        conn.execute(
            "INSERT INTO map_trial_readings (project, press, record, place, view, sampled, seconds, opens, chosen_after, at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                project,
                asked["press"],
                record,
                place,
                reading.view,
                int(sampled),
                reading.seconds,
                reading.opens,
                reading.chosen_after,
                reading.at,
            ),
        )
    return reading, False


def rate_result(call: MapCall, asked: Mapping[str, Any]) -> bool:
    """Keep what the operator says of a record, and say whether it was kept before."""
    record = asked["record"]
    _is_here(call, record)
    store, project = call.rack.store, call.project.id
    said = (record, asked["rating"], asked["changed"])
    with writing(store.db) as conn:
        trial_that_is_on(conn, project, asked["begun"])
        before = conn.execute(
            "SELECT * FROM map_trial_ratings WHERE project = ? AND press = ?", (project, asked["press"])
        ).fetchone()
        if before is not None:
            if said != (before["record"], before["rating"], _yes_or_no(before["changed"])):
                raise MapRefused("press_conflict", OTHER_PRESS)
            return True
        conn.execute(
            "INSERT INTO map_trial_ratings (project, press, record, place, rating, changed, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                project,
                asked["press"],
                record,
                _next_place(conn, "map_trial_ratings", project, record),
                asked["rating"],
                asked["changed"],
                int(store.clock()),
            ),
        )
    return False


# ── What is kept ──────────────────────────────────────────────────────────────────────────────────────────────────


def readings_in(conn: sqlite3.Connection, project: str) -> list[Reading]:
    """Every reading of this trial, those of one record together and in their order."""
    rows = conn.execute("SELECT * FROM map_trial_readings WHERE project = ? ORDER BY record, place", (project,)).fetchall()
    return [_reading(row) for row in rows]


def ratings_in(conn: sqlite3.Connection, project: str) -> list[Rating]:
    """What stands of each record that was rated. One that was taken back is not there."""
    rows = conn.execute(
        "SELECT record, rating, changed, at, MAX(place) FROM map_trial_ratings WHERE project = ? GROUP BY record ORDER BY record",
        (project,),
    ).fetchall()
    found = [Rating(row["record"], row["rating"], _yes_or_no(row["changed"]), row["at"]) for row in rows]
    return [each for each in found if each.rating is not None or each.changed is not None]


# ── Inside ────────────────────────────────────────────────────────────────────────────────────────────────────────


def trial_that_is_on(conn: sqlite3.Connection, project: str, begun: int) -> Pilot:
    """The trial that a page saw, while it is still on."""
    pilot = pilot_in(conn, project)
    if pilot is None:
        raise MapRefused("off", NO_TRIAL)
    if pilot.begun != begun:
        raise MapRefused("off", OTHER_TRIAL)
    return pilot


def _is_here(call: MapCall, record: str) -> None:
    if record not in call.rack.store.read_as_of(call.project.id).items([record]):
        raise MapRefused("unknown_ref", NO_REF)


def _assigned(pilot: Pilot, record: str) -> str | None:
    """The view that the batch has this case read in, or None: it is no case of it."""
    order = pilot.batch["reading"] if pilot.batch is not None else []
    return next((each["view"] for each in order if each["case"] == record), None)


def _next_place(conn: sqlite3.Connection, table: str, project: str, record: str) -> int:
    """Where the next row of a record goes, once there is room for one."""
    kept, place = conn.execute(
        f"SELECT COUNT(*), COALESCE(MAX(CASE WHEN record = ? THEN place END), 0) + 1 FROM {table} WHERE project = ?",
        (record, project),
    ).fetchone()
    if kept >= ROWS_MAX:
        raise MapRefused("full", f"a trial keeps {ROWS_MAX} of these, the most it may")
    return int(place)


def _reading(row: sqlite3.Row) -> Reading:
    return Reading(
        row["record"],
        row["place"],
        row["view"],
        bool(row["sampled"]),
        row["seconds"],
        row["opens"],
        row["chosen_after"],
        row["at"],
    )


def _yes_or_no(value: int | None) -> bool | None:
    return None if value is None else bool(value)
