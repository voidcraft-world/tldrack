"""The playbooks' store: each playbook, its versions, its runs, and what the steps of a run came to. Kept after the
sessions and the bridge that made them are gone.

THE WIRE is `schemas/src/playbooks.ts`, checked by `wire.py`, which also owns the rules between states. The behavior is
pinned by replaying `schemas/tests/fixtures/playbooks-exchange.json` against this store. Requests arrive checked
(`check_action`, `check_verb`, `read_request`). Who asks is the caller's to prove: the operator's secret, a step's pane, the
switch.

ONE TRANSACTION PER WRITE. Each write reads what it depends on and changes it inside one `RackDb.write()`, so of two presses
at one rev, in this process or another, the second sees what the first left. A refusal at any point rolls the whole write
back. The unique indexes and triggers (`rack_db.py` V25, V29, V36 and V38) hold the same promises whatever this file does.

A STEP IS STARTED ONCE. `claim_ready` moves a `ready` step to `starting` and commits, with a lineage made here, BEFORE its
session is started. Only a `ready` step is claimed, and one that is `starting` is `ready` again only through `lost`, which
names that lineage. So a bridge that stops at any moment leaves a step that says which session to look for (`open_runs`).
It never leaves one that could be started beside a session that is already there. This file starts nothing.

A NEXT ROUND IS ONE TRANSACTION, the one of the `done` that asks for it (`_next_round`). What each step of the loop came to goes
to `playbook_rounds`, and the step is `waiting` again, with no session, no result and no lines. Then what waits for nothing is
`ready`, as after any end, so the engine starts a round as it starts any step. There is nothing in between for a bridge that
stops to come back to. The round a loop is in is counted from the rounds that are kept, and how it ended is read off its last
step. A session of an earlier round holds no step: all it says is refused, but for a `done` that is sent again. It is still a
session of the run (`_passed`): its directory is busy while it works, and it is closed like any other.

ONE STEP PER DIRECTORY, except between parallel runs of the same playbook. A step at work holds its directory by real path
(`holds`). A real path is read off the disk, which can take a while, so it is never read under the write lock. The version or
draft it comes from cannot change, and an open run's steps are only added to. A stopped run releases its directories. The engine
includes any of its sessions still at work in `busy_directories`.

WHAT IS NOT STORED. What a step `needs`, what its session is called and what a run offers are worked out for each reply, so a
run is answered as a `StoredRun`, also in a refusal, and the caller adds them (the last from `learned`).

WHAT A RUN TEACHES is written in two ways, each as one version that names the run: `keep`, the operator's pick, and `_teach`, by
itself, in the transaction that ends the run as `done`. A STOP teaches nothing. What may be added: owned by `learned.py`, see
the note there.

A DRAFT IS NO PLAYBOOK. Any rack session may write one, so it is kept in a table that no run, claim or listing of playbooks
reads. It never changes. The operator's `accept` is the only way from there to a playbook, or to a new version of the one it
was written against, provided the saved work still matches its base apart from card positions. The same draft sent again
by its session is the one that is there, so an answer that was lost can be asked for again.

JOIN ADDS A DRAFT'S NEW STEPS TO THE OPEN RUN, and is the only thing that changes what a run was asked. It is the operator's
press, at the draft they saw and with the steps that will wait as they saw them. No step of the run is changed or taken out,
and one that has begun waits for nothing new. The playbook stays as it is, unless they accept the draft with the same press.
What joins, and under which id: `wire.py` `joined`. Which step of the playbook it is, if any, is kept with it (`saved_as`).

A DRAFT GIVES WAY only to one of its own session that names it (`propose`, `replaces`), so what the operator reads is the newest
of what they asked that agent for, and a second proposal takes nothing else off the page.

DELETE TAKES A PLAYBOOK WHOLE, and is the only way anything of one leaves: its versions, its runs with all they recorded and
the drafts of a change to it, in one transaction. A run's rows are what says that a session still works in a directory
(`engine.py`, A DIRECTORY IS BUSY), so a playbook stays while a run of it is open or a session of it is at work. A session
that is idle by then is left alone, and holds no step any more.

FULL IS A REFUSAL, NEVER AN EVICTION. A run counts from its start for the longest results its steps can end with, in every round
that they may have, so an end never asks for room, and nor does a next round: a line counts the same once it is kept.
A run that teaches by itself does, and ends all the same: what had no room stays on offer.

TEXT STAYS ON ITS ROUTE. Nothing here logs, and no refusal quotes what it refused.
"""

from __future__ import annotations

import json
import os.path
import secrets
import sqlite3
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import KW_ONLY, dataclass
from typing import Any, NamedTuple, TypedDict, cast

from tldrack.findings import compact_json, utf8_bytes
from tldrack.playbooks.learned import apply_learned, learned, met
from tldrack.playbooks.wire import (
    PLAYBOOK_CAVEATS_MAX,
    PLAYBOOK_DRAFTS_MAX,
    PLAYBOOK_LINE_MAX,
    PLAYBOOK_MAX_BYTES,
    PLAYBOOK_REFUSALS,
    PLAYBOOK_RUNS_MAX,
    PLAYBOOK_SESSIONS_MAX,
    PLAYBOOK_SETTLED,
    PLAYBOOK_STEP_CHANGES,
    PLAYBOOK_STORE_MAX_BYTES,
    PLAYBOOK_SUB_STEPS_MAX,
    PLAYBOOK_VERSIONS_MAX,
    PLAYBOOK_VERSIONS_PAGE,
    PLAYBOOKS_MAX,
    Added,
    AcceptAction,
    ArchiveAction,
    Before,
    Body,
    BriefLoop,
    CameTo,
    Caveat,
    CaveatVerb,
    Delivery,
    DetailRead,
    FinishVerb,
    DiscardAction,
    DoneAction,
    Draft,
    DraftAuthor,
    DraftRow,
    GroupRun,
    JoinAction,
    KeepAction,
    LastRun,
    Learned,
    LineVerb,
    ListRead,
    Loop,
    LoopNow,
    OpenRunAction,
    Playbook,
    PlaybookGroup,
    PlaybookRow,
    Propose,
    Round,
    RoundStep,
    RunAction,
    RunLoop,
    RunRow,
    RunRowCaveat,
    RunRowStep,
    RunsRead,
    SaveAction,
    SessionRow,
    StepAction,
    SubStep,
    SubVerb,
    Tried,
    UndoAction,
    Verb,
    Version,
    VersionRead,
    changes,
    clear_place,
    folds,
    freed,
    joined,
    loops,
    next_state,
    unready,
)
from tldrack.rack_db import RackDb
from tldrack.wire_checks import NotRequired

#: The most a step's result can take: a line of characters of four bytes each.
RESULT_ROOM_BYTES = 4 * PLAYBOOK_LINE_MAX


def _result_room(steps: Sequence[Mapping[str, Any]]) -> int:
    """For all the steps of a body: one in a loop can end once in each round."""
    rounds = {name: loop["rounds"] for loop in loops(steps) for name in loop["steps"]}
    return sum((RESULT_ROOM_BYTES + (160 if "artifact" in work else 0)) * rounds.get(work["id"], 1) for work in steps)


class PlaybookRefused(Exception):
    """A refused request, which stored nothing: `code` is a key of PLAYBOOK_REFUSALS, `reply()` the body. `more` is what the
    reader needs to decide again: the playbook, the run as a `StoredRun`, or the steps it is about."""

    def __init__(self, code: str, message: str, more: Mapping[str, Any] | None = None) -> None:
        if code not in PLAYBOOK_REFUSALS:
            raise ValueError(f"unknown refusal {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.more = dict(more or {})

    @property
    def status(self) -> int:
        return PLAYBOOK_REFUSALS[self.code]

    def reply(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "error": self.message, **self.more}


# ── A run as it is stored ─────────────────────────────────────────────────────────────────────────────────────────


class StoredStep(TypedDict):
    """The wire's `RunStep` without `needs`, `line` and the session's name. `lineage` is the session of its newest attempt."""

    step: str
    state: str
    rev: int
    attempt: int
    note: str | None
    lineage: str | None
    delivery: NotRequired[Delivery]
    result: str | None
    by: str | None
    started_at: int | None
    ended_at: int | None
    sub_steps: list[SubStep]
    caveats: list[Caveat]


class StoredRun(TypedDict, total=False):
    """The wire's `Run` without `learned`."""

    id: str
    seq: int
    playbook: str
    playbook_rev: int
    request_id: str
    state: str
    note: str | None
    started_at: int
    ended_at: int | None
    rev: int
    body: Body
    steps: list[StoredStep]
    taught: list[Version]
    added: list[Added]
    loops: list[RunLoop]


def _row_step(step: StoredStep, work: Mapping[str, Any]) -> RunRowStep:
    row = RunRowStep(step=step["step"], title=work["title"], state=step["state"], needs=None)
    if work.get("artifact"):
        row["artifact"] = work["artifact"]
    if "delivery" in step:
        row["delivery"] = step["delivery"]
    return row


def run_row(run: StoredRun) -> RunRow:
    """A run as a list has it. Each `needs` is None: for an open run that is the caller's to fill in."""
    row = RunRow(
        id=run["id"],
        seq=run["seq"],
        playbook=run["playbook"],
        playbook_rev=run["playbook_rev"],
        state=run["state"],
        note=run["note"],
        started_at=run["started_at"],
        ended_at=run["ended_at"],
        title=run["body"]["title"],
        steps=[_row_step(step, work) for step, work in zip(run["steps"], run["body"]["steps"], strict=True)],
        caveats=[RunRowCaveat(step=step["step"], **caveat) for step in run["steps"] for caveat in met(run, step["step"])],
    )
    if "request_id" in run:
        row["request_id"] = run["request_id"]
    return row


# ── What a write answers ──────────────────────────────────────────────────────────────────────────────────────────


class Started(NamedTuple):
    """The open run, and whether an earlier press of the same RUN is what started it."""

    run: StoredRun
    replayed: bool


class Claimed(NamedTuple):
    """A step to start a session for, under this lineage, in this directory. That is its real path as it is now: a link can
    point elsewhere since RUN, so whoever starts the session asks `LaunchDirectories.resolve` for this very path first, and
    a directory that is not a saved one gets no session."""

    run: str
    step: str
    attempt: int
    lineage: str
    directory: str


class Arrived(NamedTuple):
    """The step of a lineage as it stands, and whether this call is what moved it."""

    run: str
    step: str
    state: str
    changed: bool


class Made(NamedTuple):
    """Whose version it is. As it stands: a plain save of the operator's."""

    by: str = "operator"
    run: str | None = None
    back_to: int | None = None


# ── Rows ──────────────────────────────────────────────────────────────────────────────────────────────────────────

_HEAD = (
    "SELECT p.seq, p.id, p.rev, p.archived, v.at AS updated_at, v.body,"
    " (SELECT id FROM playbook_runs WHERE playbook = p.seq AND state = 'open' ORDER BY seq DESC LIMIT 1) AS open_run"
    " FROM playbooks p JOIN playbook_revisions v ON v.playbook = p.seq AND v.rev = p.rev"
)
_RUN = "SELECT r.*, p.id AS playbook_id FROM playbook_runs r JOIN playbooks p ON p.seq = r.playbook"
_VERSION = "rev, at, made_by, run, back_to, previous, changes"
#: Everything the store holds, each run at the most its steps' results can take.
_HELD = " + ".join(
    f"(SELECT COALESCE(SUM(bytes), 0) FROM {table})"
    for table in (
        "playbook_revisions",
        "playbook_runs",
        "playbook_sub_steps",
        "playbook_caveats",
        "playbook_rounds",
        "playbook_drafts",
    )
)
#: What a step came to in a round that is over, with the names that a row of `playbook_run_steps` has.
_ROUND = "SELECT p.*, s.step FROM playbook_rounds p JOIN playbook_run_steps s ON s.run = p.run AND s.ord = p.ord"
_DRAFT = "SELECT d.*, p.id AS playbook_id FROM playbook_drafts d LEFT JOIN playbooks p ON p.seq = d.playbook"


class _Held(NamedTuple):
    """A step with the run it is in, both as they were read under the lock."""

    run: sqlite3.Row
    step: sqlite3.Row


class HeldRow(NamedTuple):
    """The step of a session as its row shows it, when that step was `done` (None while it is not), whether its run still
    waits for it, and when this session was started for it. A step that was skipped, or whose run was stopped, is neither done
    nor open. A session of an earlier round has what its step came to in that round."""

    row: SessionRow
    done_at: int | None
    open: bool
    started_at: int | None


class RunSession(NamedTuple):
    """A session that a step had, in this round of its loop or in an earlier one."""

    step: str
    lineage: str
    started_at: int


class DoneStep(NamedTuple):
    """A step that is `done`, by when it began and when it ended."""

    started_at: int | None
    ended_at: int


def _playbook(head: sqlite3.Row) -> Playbook:
    return Playbook(
        id=head["id"],
        rev=head["rev"],
        updated_at=head["updated_at"],
        archived=bool(head["archived"]),
        open_run=head["open_run"],
        body=json.loads(head["body"]),
    )


def _version(row: sqlite3.Row) -> Version:
    return Version(
        rev=row["rev"],
        at=row["at"],
        by=row["made_by"],
        run=row["run"],
        back_to=row["back_to"],
        previous=row["previous"],
        changes=json.loads(row["changes"]),
    )


def _draft_head(row: sqlite3.Row) -> dict[str, Any]:
    """What a draft and its row in a list both say."""
    by = DraftAuthor(lineage=row["lineage"], name=row["name"])
    return {"id": row["id"], "at": row["at"], "by": by, "playbook": row["playbook_id"], "rev": row["rev"]}


def _head(conn: sqlite3.Connection, playbook_id: str) -> sqlite3.Row:
    row = conn.execute(f"{_HEAD} WHERE p.id = ?", (playbook_id,)).fetchone()
    if row is None:
        raise PlaybookRefused("unknown_playbook", "no such playbook")
    return row


def _draft_row(conn: sqlite3.Connection, draft_id: str) -> sqlite3.Row:
    row = conn.execute(f"{_DRAFT} WHERE d.id = ?", (draft_id,)).fetchone()
    if row is None:
        raise PlaybookRefused("unknown_draft", "no such draft")
    return row


def _run(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row:
    row = conn.execute(f"{_RUN} WHERE r.id = ?", (run_id,)).fetchone()
    if row is None:
        raise PlaybookRefused("unknown_run", "no such playbook run")
    return row


def _steps(conn: sqlite3.Connection, run: sqlite3.Row) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM playbook_run_steps WHERE run = ? ORDER BY ord", (run["seq"],)).fetchall()


def _run_rev(run: sqlite3.Row) -> int:
    """1 while it is open, 2 once it is over. Steps that join it move no rev: nobody's press is about a step it did not see."""
    return 1 if run["state"] == "open" else 2


def _sub_steps(conn: sqlite3.Connection, step: sqlite3.Row) -> list[SubStep]:
    rows = conn.execute(
        "SELECT n, text, state FROM playbook_sub_steps WHERE run = ? AND ord = ? ORDER BY n", (step["run"], step["ord"])
    )
    return [SubStep(n=row["n"], text=row["text"], state=row["state"]) for row in rows]


def _caveats(conn: sqlite3.Connection, step: sqlite3.Row) -> list[Caveat]:
    rows = conn.execute(
        "SELECT text, again FROM playbook_caveats WHERE run = ? AND ord = ? ORDER BY n", (step["run"], step["ord"])
    )
    return [Caveat(text=row["text"], again=bool(row["again"])) for row in rows]


def _added(rows: Iterable[sqlite3.Row]) -> list[Added]:
    return [Added(step=row["step"], saved_as=row["saved_as"]) for row in rows if row["added"]]


def _stored_step(conn: sqlite3.Connection, step: sqlite3.Row) -> StoredStep:
    stored = StoredStep(
        step=step["step"],
        state=step["state"],
        rev=step["rev"],
        attempt=step["attempt"],
        note=step["note"],
        lineage=step["lineage"],
        result=step["result"],
        by=step["settled_by"],
        started_at=step["started_at"],
        ended_at=step["ended_at"],
        sub_steps=_sub_steps(conn, step),
        caveats=_caveats(conn, step),
    )
    if step["delivery"]:
        stored["delivery"] = json.loads(step["delivery"])
    return stored


def _round_step(row: sqlite3.Row) -> RoundStep:
    kept = RoundStep(
        step=row["step"],
        state=row["state"],
        result=row["result"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        sub_steps=json.loads(row["sub_steps"]),
        caveats=json.loads(row["caveats"]),
    )
    if row["delivery"]:
        kept["delivery"] = json.loads(row["delivery"])
    return kept


def _loop_end(run: sqlite3.Row, last: sqlite3.Row) -> str | None:
    """How a loop ended, by its last step. None while it can go on."""
    if last["state"] == "done":
        return "spent" if last["spent"] else "green"
    return "stopped" if last["state"] == "skipped" or run["state"] != "open" else None


def _run_loops(conn: sqlite3.Connection, run: sqlite3.Row, body: Body, steps: Sequence[sqlite3.Row]) -> list[RunLoop]:
    """The loops of a run, in the order of its body. A body without one costs no read."""
    of_body = loops(body["steps"])
    if not of_body:
        return []
    kept = conn.execute(f"{_ROUND} WHERE p.run = ? ORDER BY p.round, p.ord", (run["seq"],)).fetchall()
    by_step = {step["step"]: step for step in steps}
    found = []
    for loop in of_body:
        rounds: dict[int, Round] = {}
        for row in kept:
            if row["step"] in loop["steps"]:
                rounds.setdefault(row["round"], Round(round=row["round"], steps=[]))["steps"].append(_round_step(row))
        ended = _loop_end(run, by_step[loop["step"]])
        past = list(rounds.values())
        found.append(RunLoop(step=loop["step"], round=len(past) + 1, rounds=loop["rounds"], ended=ended, past=past))
    return found


def _whole(conn: sqlite3.Connection, run: sqlite3.Row) -> StoredRun:
    taught = conn.execute(f"SELECT {_VERSION} FROM playbook_revisions WHERE run = ? ORDER BY rev DESC", (run["id"],))
    rows = _steps(conn, run)
    added = _added(rows)
    body: Body = json.loads(run["body"])
    whole = StoredRun(
        id=run["id"],
        seq=run["seq"],
        playbook=run["playbook_id"],
        playbook_rev=run["playbook_rev"],
        state=run["state"],
        note=run["note"],
        started_at=run["started_at"],
        ended_at=run["ended_at"],
        rev=_run_rev(run),
        body=body,
        steps=[_stored_step(conn, step) for step in rows],
        taught=[_version(row) for row in taught],
    )
    if "request_id" in run.keys() and run["request_id"]:
        whole["request_id"] = run["request_id"]
    if added:
        whole["added"] = added
    if repeats := _run_loops(conn, run, body, rows):
        whole["loops"] = repeats
    return whole


def _open_runs(conn: sqlite3.Connection) -> list[StoredRun]:
    return [_whole(conn, row) for row in conn.execute(f"{_RUN} WHERE r.state = 'open' ORDER BY r.seq DESC").fetchall()]


def _offers(conn: sqlite3.Connection, run: StoredRun, playbook: Playbook) -> list[Learned]:
    before = conn.execute(
        f"{_RUN} WHERE p.id = ? AND r.state = 'done' AND r.seq < ? ORDER BY r.seq DESC LIMIT 1", (run["playbook"], run["seq"])
    ).fetchone()
    return learned(run, playbook, _whole(conn, before) if before is not None else None)


def _held(conn: sqlite3.Connection, lineage: str | None) -> _Held | None:
    """The step that holds a lineage. A step that was started again holds its newest one only."""
    step = conn.execute("SELECT * FROM playbook_run_steps WHERE lineage = ? ORDER BY run DESC LIMIT 1", (lineage,)).fetchone()
    return _with_run(conn, step)


def _passed(conn: sqlite3.Connection, lineage: str | None) -> _Held | None:
    """What a step came to in the earlier round of its loop that this lineage worked on it."""
    return _with_run(conn, conn.execute(f"{_ROUND} WHERE p.lineage = ?", (lineage,)).fetchone())


def _with_run(conn: sqlite3.Connection, step: sqlite3.Row | None) -> _Held | None:
    return _Held(conn.execute(f"{_RUN} WHERE r.seq = ?", (step["run"],)).fetchone(), step) if step is not None else None


def _brief_loop(body: Body, work: Mapping[str, Any], loop: RunLoop) -> BriefLoop:
    """What the rounds of its loop before this one tell a step."""
    known = set(work["caveats"])
    caveats: dict[str, bool] = {}
    for one in (caveat for past in loop["past"] for step in past["steps"] for caveat in step["caveats"]):
        if one["text"] not in known:
            caveats[one["text"]] = caveats.get(one["text"], False) or one["again"]
    own = [(past["round"], step["result"]) for past in loop["past"][:-1] for step in past["steps"] if step["step"] == work["id"]]
    newest = loop["past"][-1]["steps"] if loop["past"] else []
    return BriefLoop(
        round=loop["round"],
        rounds=loop["rounds"],
        last=loop["step"] == work["id"],
        before=[CameTo(title=_step_of(body, one["step"])["title"], state=one["state"], result=one["result"]) for one in newest],
        tried=[Tried(round=n, result=result) for n, result in own if result is not None],
        met=[Caveat(text=text, again=again) for text, again in caveats.items()],
    )


def _step_of(body: Body, step_id: str) -> dict[str, Any]:
    return next(step for step in body["steps"] if step["id"] == step_id)


def _insert(conn: sqlite3.Connection, table: str, **row: object) -> None:
    conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


def _move(conn: sqlite3.Connection, step: sqlite3.Row, event: str, **more: object) -> None:
    """One change of a step's state, which moves its rev. It holds a directory only while it is at work."""
    to = PLAYBOOK_STEP_CHANGES[event][step["state"]]  # the caller asked before: a KeyError is a fault of this file
    columns = {"state": to, "rev": step["rev"] + 1, **({} if event == "up" else {"holds": None}), **more}
    conn.execute(
        f"UPDATE playbook_run_steps SET {', '.join(f'{name} = ?' for name in columns)} WHERE run = ? AND ord = ?",
        (*columns.values(), step["run"], step["ord"]),
    )


def _stale(playbook: Playbook) -> PlaybookRefused:
    return PlaybookRefused("stale_rev", "the playbook has changed since that rev", {"playbook": playbook})


def _without_positions(body: Body) -> dict[str, Any]:
    return {**body, "steps": [{k: v for k, v in step.items() if k != "position"} for step in body["steps"]]}


def _draft_on_board(conn: sqlite3.Connection, draft: sqlite3.Row, head: sqlite3.Row, body: Body) -> Body:
    """Keep the draft immutable. Carry only the cards the operator moved onto the proposed version."""
    if draft["rev"] == head["rev"]:
        return body
    base = conn.execute(
        "SELECT body FROM playbook_revisions WHERE playbook = ? AND rev = ?", (head["seq"], draft["rev"])
    ).fetchone()
    current = _playbook(head)
    if base is None:
        raise _stale(current)
    before: Body = json.loads(base["body"])
    after = current["body"]
    if _without_positions(before) != _without_positions(after):
        raise _stale(current)
    moved = {
        new["id"]: new["position"]
        for old, new in zip(before["steps"], after["steps"], strict=True)
        if old["position"] != new["position"]
    }
    # An explicit drag in EDIT FIRST takes precedence over the saved layout.
    proposed = {step["id"]: step["position"] for step in json.loads(draft["body"])["steps"]}
    steps = [step.copy() for step in body["steps"]]
    for step in steps:
        key = step["id"]
        if key in moved and step["position"] == proposed.get(key):
            step["position"] = moved[key]
    known = {step["id"] for step in after["steps"]}
    places = [step["position"] for step in steps if step["id"] in known]
    for step in steps:
        if step["id"] not in known:
            step["position"] = clear_place(step["position"], places)
    merged = Body(**{**body, "steps": steps})
    if utf8_bytes(compact_json(merged)) > PLAYBOOK_MAX_BYTES:
        raise PlaybookRefused("full", "the draft with the current card positions is too large")
    return merged


def _changeable(head: sqlite3.Row, rev: int) -> None:
    """Refuse a new version of a playbook that has changed since `rev`, or that is archived."""
    if head["rev"] != rev:
        raise _stale(_playbook(head))
    if head["archived"]:
        raise PlaybookRefused("bad_state", "an archived playbook is not edited: bring it back first")


def usable_directories(body: Body, saved_directories: Iterable[str]) -> set[str]:
    """The directories a body names that are saved ones, by real path. It reads the disk."""
    named = {step["directory"] for step in body["steps"] if step["kind"] == "agent"}
    saved = {os.path.realpath(directory) for directory in saved_directories}
    return {directory for directory in named if os.path.realpath(directory) in saved}


def unsaved_steps(body: Body, usable: Collection[str]) -> list[str]:
    """The agent steps whose directory is none of the `usable` ones."""
    return [step["id"] for step in body["steps"] if step["kind"] == "agent" and step["directory"] not in usable]


def _asks_again(conn: sqlite3.Connection, held: _Held, body: Body, said: Verb) -> bool:
    """Does this `done` ask for another round? Only the last step of a loop may, and only once each step of it is settled: the
    operator can have skipped one before what it follows was."""
    if not said.get("again"):
        return False
    loop = next((one for one in loops(body["steps"]) if one["step"] == held.step["step"]), None)
    if loop is None:
        raise PlaybookRefused("bad_state", "this step ends no loop, so there is no other round: finish it without `--again`")
    inside = [step for step in _steps(conn, held.run) if step["step"] in loop["steps"] and step["step"] != loop["step"]]
    if left := [step["step"] for step in inside if step["state"] not in PLAYBOOK_SETTLED]:
        said_of = f"no other round begins while a step of this loop is not settled ({', '.join(left)})"
        raise PlaybookRefused("bad_state", f"{said_of}: run the same command again once it is", {"steps": left})
    return True


def _new_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(4)}"


def _new_lineage() -> str:
    return str(uuid.uuid4())


# ── The store ─────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PlaybookStore:
    """Playbooks in rack.sqlite. `new_id` gets the prefix of the id, `new_lineage` makes the lineage of a claimed step."""

    db: RackDb
    _: KW_ONLY
    clock: Callable[[], float] = time.time
    new_id: Callable[[str], str] = _new_id
    new_lineage: Callable[[], str] = _new_lineage

    def _now(self) -> int:
        return int(self.clock())

    # ── A playbook and its versions ──

    def save(self, action: SaveAction) -> Playbook:
        """Write a version, or with no `id` make a playbook. A body that is there already writes nothing."""
        with self.db.write() as conn:
            if "id" not in action:
                return self._create(conn, action["body"], Made())
            head = _head(conn, action["id"])
            if head["archived"] or compact_json(action["body"]) != head["body"]:
                _changeable(head, action["if_rev"])
                self._write(conn, head, action["body"], Made())
            return _playbook(_head(conn, action["id"]))

    def archive(self, action: ArchiveAction) -> Playbook:
        with self.db.write() as conn:
            head = self._put_down(conn, action)
            if head["archived"]:
                raise PlaybookRefused("bad_state", "the playbook is archived already")
            conn.execute("UPDATE playbooks SET archived = 1 WHERE seq = ?", (head["seq"],))
            return _playbook(_head(conn, action["id"]))

    def delete(self, action: ArchiveAction, working: Collection[str]) -> None:
        """Remove a playbook and all that belongs to it. `working`: the lineages of the sessions that are at work."""
        with self.db.write() as conn:
            head = self._put_down(conn, action)
            of_playbook = (head["seq"],)
            runs = [(row["seq"],) for row in conn.execute("SELECT seq FROM playbook_runs WHERE playbook = ?", of_playbook)]
            of_runs = "run IN (SELECT seq FROM playbook_runs WHERE playbook = ?)"
            sessions = " UNION ALL ".join(
                f"SELECT lineage FROM {table} WHERE {of_runs}" for table in ("playbook_run_steps", "playbook_rounds")
            )
            if any(row["lineage"] in working for row in conn.execute(sessions, of_playbook * 2)):
                said = "a session of one of its runs is still at work: let it finish, or close it on the rack first"
                raise PlaybookRefused("session_alive", said)
            # What a row belongs to goes before it, and the commit refuses anything that is left: `rack_db.py` V29.
            conn.execute("PRAGMA defer_foreign_keys = ON")
            conn.execute("DELETE FROM playbooks WHERE seq = ?", of_playbook)
            for table in ("playbook_drafts", "playbook_revisions", "playbook_runs"):
                conn.execute(f"DELETE FROM {table} WHERE playbook = ?", of_playbook)
            for table in ("playbook_run_steps", "playbook_sub_steps", "playbook_caveats", "playbook_rounds"):
                conn.executemany(f"DELETE FROM {table} WHERE run = ?", runs)

    def undo(self, action: UndoAction) -> Playbook:
        """Write the body of an earlier version as a new one, and bring an archived playbook back."""
        with self.db.write() as conn:
            head = _head(conn, action["id"])
            back = conn.execute(
                "SELECT body FROM playbook_revisions WHERE playbook = ? AND rev = ?", (head["seq"], action["to"])
            ).fetchone()
            if head["archived"] or back is None or back["body"] != head["body"]:
                if head["rev"] != action["if_rev"]:
                    raise _stale(_playbook(head))
                if back is None:
                    raise PlaybookRefused("unknown_revision", "there is no version at that rev")
                conn.execute("UPDATE playbooks SET archived = 0 WHERE seq = ?", (head["seq"],))
                self._write(conn, head, json.loads(back["body"]), Made(back_to=action["to"]))
            return _playbook(_head(conn, action["id"]))

    def keep(self, action: KeepAction) -> Playbook:
        """Add the lines that the operator picked of what a run offers, all of them or none, as one version."""
        with self.db.write() as conn:
            row = _run(conn, action["run"])
            head = _head(conn, row["playbook_id"])
            playbook = _playbook(head)
            if head["rev"] != action["if_rev"]:
                raise _stale(playbook)
            if row["state"] == "open":
                raise PlaybookRefused("bad_state", "the playbook run is still open: it teaches once it is over")
            if playbook["archived"]:
                raise PlaybookRefused("bad_state", "an archived playbook is not edited: bring it back first")
            offered = {(one["step"], one["kind"], one["text"]) for one in _offers(conn, _whole(conn, row), playbook)}
            if not {(one["step"], one["kind"], one["text"]) for one in action["items"]} <= offered:
                raise PlaybookRefused("not_offered", "the playbook run does not offer one of these lines")
            body, left = apply_learned(playbook["body"], action["items"])
            if left:
                raise PlaybookRefused("full", f"there is no room for {left} of these lines: nothing was stored")
            self._write(conn, head, body, Made(run=action["run"]))
            return _playbook(_head(conn, playbook["id"]))

    # ── A draft, from any session until the operator accepts or discards it ──

    def changeable(self, playbook: str, rev: int) -> None:
        """Refuse a change to a playbook that is not there, has changed since `rev`, or is archived."""
        with self.db.read() as conn:
            _changeable(_head(conn, playbook), rev)

    def propose(self, said: Propose, author: DraftAuthor | None, saved_directories: Iterable[str]) -> str:
        """Keep a draft and give back its id. `author`: the session its pane names, None when that is none of the rack."""
        if author is None:
            raise PlaybookRefused("no_session", "a draft comes from a session of the rack, known by its pane")
        body = said["body"]
        unsaved = unsaved_steps(body, usable_directories(body, saved_directories))
        text = compact_json(body)
        with self.db.write() as conn:
            playbook = None
            if "id" in said:
                head = _head(conn, said["id"])
                _changeable(head, said["if_rev"])
                playbook = head["seq"]
            if unsaved:
                raise PlaybookRefused("unknown_directory", "a step's directory is not a saved one", {"steps": unsaved})
            known = conn.execute(
                "SELECT id FROM playbook_drafts WHERE lineage = ? AND playbook IS ? AND rev = ? AND body = ?",
                (author["lineage"], playbook, said["if_rev"], text),
            ).fetchone()
            if known is not None:
                return known["id"]
            if "replaces" in said:
                old = _draft_row(conn, said["replaces"])
                if (old["lineage"], old["playbook"]) != (author["lineage"], playbook):
                    raise PlaybookRefused("unknown_draft", "a session replaces a draft of its own, of the same playbook")
                conn.execute("DELETE FROM playbook_drafts WHERE seq = ?", (old["seq"],))
            if conn.execute("SELECT COUNT(*) FROM playbook_drafts").fetchone()[0] >= PLAYBOOK_DRAFTS_MAX:
                waiting = f"{PLAYBOOK_DRAFTS_MAX} drafts wait for the operator, the most that may: one has to be accepted or"
                raise PlaybookRefused("full", f"{waiting} discarded first. Nothing was stored")
            draft = self._fresh_id(conn, "DRAFT", "playbook_drafts")
            _insert(
                conn,
                "playbook_drafts",
                id=draft,
                at=self._now(),
                lineage=author["lineage"],
                name=author["name"],
                playbook=playbook,
                rev=said["if_rev"],
                bytes=utf8_bytes(text),
                body=text,
            )
            self._hold_room(conn)
            return draft

    def accept(self, action: AcceptAction) -> Playbook:
        """The operator's `accept`: the draft, or the body they made of it, is a playbook or a version of one, and is gone."""
        with self.db.write() as conn:
            draft = _draft_row(conn, action["draft"])
            body = action["body"] if "body" in action else json.loads(draft["body"])
            head = _head(conn, draft["playbook_id"]) if draft["playbook"] is not None else None
            if head is not None:
                _changeable(head, action["if_rev"])
                body = _draft_on_board(conn, draft, head, body)
            elif action["if_rev"] != 0:
                raise PlaybookRefused("invalid", "action.if_rev is 0 for the draft of a new playbook")
            conn.execute("DELETE FROM playbook_drafts WHERE seq = ?", (draft["seq"],))
            if head is None:
                return self._create(conn, body, Made(by="draft"))
            self._write(conn, head, body, Made(by="draft"))
            return _playbook(_head(conn, head["id"]))

    def join(self, action: JoinAction, saved_directories: Iterable[str]) -> StoredRun:
        """The operator's `join`: the new steps of a draft, or of the body they made of it, are in the open run, and it is gone.
        With `save` it is a version of the playbook too."""
        with self.db.read() as conn:
            body: Body = action["body"] if "body" in action else json.loads(_draft_row(conn, action["draft"])["body"])
        usable = usable_directories(body, saved_directories)
        with self.db.write() as conn:
            draft, run = _draft_row(conn, action["draft"]), self._at_rev(conn, action)
            if draft["playbook"] != run["playbook"]:
                raise PlaybookRefused("bad_state", "that draft is of another playbook than the run")
            head = _head(conn, run["playbook_id"])
            body = _draft_on_board(conn, draft, head, body)
            if run["state"] != "open":
                raise PlaybookRefused("run_over", "the playbook run has ended")
            rows = _steps(conn, run)
            states = {step["step"]: step["state"] for step in rows}
            before: Body = json.loads(run["body"])
            rounds = {loop["step"]: loop["round"] for loop in _run_loops(conn, run, before, rows)}
            made = joined(before, _added(rows), states, json.loads(head["body"]), body, rounds)
            if made is None:
                raise PlaybookRefused("bad_state", "no new step of this draft can join the run")
            if made.waits != action["waits"]:
                raise PlaybookRefused("bad_state", "a step that was to wait for the new ones has begun: look at the run again")
            fresh = made.body["steps"][-len(made.added) :]
            named = Body(**{**body, "steps": fresh})
            if empty := unready(named):
                raise PlaybookRefused("not_runnable", "each new step says what to do", {"steps": empty})
            if unsaved := unsaved_steps(named, usable):
                raise PlaybookRefused("unknown_directory", "a step's directory is not a saved one", {"steps": unsaved})
            text = compact_json(made.body)
            if utf8_bytes(text) > PLAYBOOK_MAX_BYTES:
                raise PlaybookRefused("full", f"a run holds at most {PLAYBOOK_MAX_BYTES} bytes of steps: nothing was stored")
            results = _result_room(made.body["steps"]) - _result_room(before["steps"])
            size = run["bytes"] + utf8_bytes(text) - utf8_bytes(run["body"]) + results
            conn.execute("UPDATE playbook_runs SET body = ?, bytes = ? WHERE seq = ?", (text, size, run["seq"]))
            first = freed(made.body["steps"], {**states, **dict.fromkeys(made.added, "waiting")})
            for place, name in enumerate(made.added, start=len(states)):
                state = "ready" if name in first else "waiting"
                _insert(conn, "playbook_run_steps", run=run["seq"], ord=place, step=name, state=state, added=1)
            conn.execute("DELETE FROM playbook_drafts WHERE seq = ?", (draft["seq"],))
            if action["save"]:
                self._write(conn, head, body, Made(by="draft"))
                # Earlier joins can still become playbook steps until they settle. A result already
                # earned for this run alone stays immutable and out of the playbook's learned values.
                saved = (
                    "UPDATE playbook_run_steps SET saved_as = ? WHERE run = ? AND step = ? "
                    "AND added = 1 AND saved_as IS NULL AND state NOT IN ('done', 'skipped')"
                )
                conn.executemany(saved, [(name, run["seq"], step) for name, step in made.ids.items()])
            self._hold_room(conn)
            return _whole(conn, _run(conn, action["run"]))

    def discard(self, action: DiscardAction) -> None:
        with self.db.write() as conn:
            conn.execute("DELETE FROM playbook_drafts WHERE seq = ?", (_draft_row(conn, action["draft"])["seq"],))

    # ── A run, from RUN to its end ──

    def start_run(self, action: RunAction, saved_directories: Iterable[str]) -> Started:
        """Start a playbook run on a copy of the body: a step that follows nothing is `ready`, the others wait. The same
        press again, while that run is open, gets that run."""
        note, notes = action.get("note"), {one["step"]: one["text"] for one in action.get("notes", [])}
        usable = self._usable(action["id"], action["if_rev"], saved_directories)
        with self.db.write() as conn:
            head = _head(conn, action["id"])
            body: Body = json.loads(head["body"])
            request_id = action.get("request_id")
            existing = head["open_run"]
            if existing and request_id and body.get("parallel"):
                # An older single-run version stays exclusive until it finishes.
                match = conn.execute(
                    "SELECT id FROM playbook_runs WHERE playbook = ? AND state = 'open'"
                    " AND (request_id = ? OR json_extract(body, '$.parallel') IS NOT 1)",
                    (head["seq"], request_id),
                ).fetchone()
                existing = match["id"] if match else None
            if existing is not None:
                run = _whole(conn, _run(conn, existing))
                asked = {step["step"]: step["note"] for step in run["steps"] if step["note"] is not None}
                if request_id != run.get("request_id") or (run["playbook_rev"], run["note"], asked) != (
                    action["if_rev"],
                    note,
                    notes,
                ):
                    raise PlaybookRefused("run_open", "the playbook has an open run", {"run": run})
                return Started(run, replayed=True)
            if head["rev"] != action["if_rev"]:
                raise _stale(_playbook(head))
            if head["archived"]:
                raise PlaybookRefused("bad_state", "an archived playbook does not run: bring it back first")
            steps = body["steps"]
            if not notes.keys() <= {step["id"] for step in steps}:
                raise PlaybookRefused("unknown_step", "a note names a step the playbook does not have")
            empty = unready(body)
            if empty or not steps:
                raise PlaybookRefused("not_runnable", "each step says what to do, and there is at least one", {"steps": empty})
            unsaved = unsaved_steps(body, usable)
            if unsaved:
                raise PlaybookRefused("unknown_directory", "a step's directory is not a saved one", {"steps": unsaved})
            run_id, at = self._fresh_id(conn, "RUN", "playbook_runs"), self._now()
            said = sum(utf8_bytes(text) for text in (head["body"], note or "", *notes.values()))
            _insert(
                conn,
                "playbook_runs",
                id=run_id,
                **({"request_id": request_id} if request_id else {}),
                playbook=head["seq"],
                playbook_rev=head["rev"],
                state="open",
                started_at=at,
                note=note,
                bytes=said + _result_room(steps),
                body=head["body"],
            )
            run_seq = conn.execute("SELECT seq FROM playbook_runs WHERE id = ?", (run_id,)).fetchone()["seq"]
            first = freed(steps, {step["id"]: "waiting" for step in steps})
            for place, step in enumerate(steps):
                # `ready` is where a step with nothing before it begins, not a change it makes: its rev is 1.
                state = "ready" if step["id"] in first else "waiting"
                _insert(
                    conn, "playbook_run_steps", run=run_seq, ord=place, step=step["id"], state=state, note=notes.get(step["id"])
                )
            self._hold_room(conn)
            return Started(_whole(conn, _run(conn, run_id)), replayed=False)

    def claim_ready(
        self, run_id: str, busy_directories: Iterable[str] = (), *, steps: Collection[str] | None = None
    ) -> Claimed | None:
        """Take the first `ready` agent step whose directory nobody works in, and move it to `starting`. None: nothing of this
        run can start now. `steps`: only one of these. Start a session only for what this returns, under its lineage."""
        with self.db.read() as conn:
            body: Body = json.loads(_run(conn, run_id)["body"])
        works_in = {step["id"]: os.path.realpath(step["directory"]) for step in body["steps"] if step["kind"] == "agent"}
        busy = {os.path.realpath(directory) for directory in busy_directories}
        with self.db.write() as conn:
            run = _run(conn, run_id)
            rows = _steps(conn, run)
            if run["state"] != "open" or sum(step["holds"] is not None for step in rows) >= PLAYBOOK_SESSIONS_MAX:
                return None
            # The file allows simultaneous open runs of one playbook only when both opted in.
            busy.update(
                row["holds"]
                for row in conn.execute(
                    "SELECT s.holds FROM playbook_run_steps s JOIN playbook_runs r ON r.seq = s.run"
                    " WHERE s.holds IS NOT NULL AND (r.seq = ? OR r.playbook <> ?)",
                    (run["seq"], run["playbook"]),
                )
            )
            for step in rows:
                directory = works_in.get(step["step"]) if steps is None or step["step"] in steps else None
                if step["state"] != "ready" or directory is None or directory in busy:
                    continue
                lineage, attempt = self.new_lineage(), step["attempt"] + 1
                _move(conn, step, "claim", lineage=lineage, attempt=attempt, holds=directory, started_at=self._now())
                return Claimed(run_id, step["step"], attempt, lineage, directory)
            return None

    def lineages(self) -> set[str]:
        """Every session that holds a step or passed a round of one, by its lineage."""
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT lineage FROM playbook_run_steps WHERE lineage IS NOT NULL "
                "UNION SELECT lineage FROM playbook_rounds WHERE lineage IS NOT NULL"
            )
            return {row["lineage"] for row in rows}

    def up(self, lineage: str) -> Arrived | None:
        """The session of this lineage is there. None: no step holds it."""
        with self.db.write() as conn:
            return self._arrive(conn, lineage, "up")

    def lost(self, lineage: str) -> Arrived | None:
        """The session of this lineage never came, so its step can be claimed again. A step whose session was seen is left as it
        is. Say it only of a session that can no longer appear."""
        with self.db.write() as conn:
            return self._arrive(conn, lineage, "lost")

    def settle(self, action: DoneAction | StepAction) -> StoredRun:
        """The operator's `done` or `skip`. What it freed is `ready`, and with nothing left the run is `done`."""
        with self.db.write() as conn:
            held = self._pressed(conn, action)
            result = cast(DoneAction, action).get("text") if action["action"] == "done" else None
            self._settle(conn, held, action["action"], "operator", result)
            return _whole(conn, _run(conn, action["run"]))

    def retry(self, action: StepAction, live: Collection[str]) -> StoredRun:
        """The operator's `retry`: the step can be claimed again, and keeps what it recorded. `live`: the lineages of the
        sessions that are there."""
        with self.db.write() as conn:
            held = self._pressed(conn, action)
            if held.step["lineage"] in live:
                raise PlaybookRefused("session_alive", "the step's session is still there: finish it there, or close it first")
            _move(conn, held.step, "retry", lineage=None, started_at=None)
            return _whole(conn, _run(conn, action["run"]))

    def stop(self, action: OpenRunAction) -> StoredRun:
        """The operator's `stop`: nothing more is claimed. Each step stays as it is, and its session is left alone."""
        with self.db.write() as conn:
            run = self._at_rev(conn, action)
            if run["state"] != "open":
                raise PlaybookRefused("run_over", "the playbook run is over")
            conn.execute("UPDATE playbook_run_steps SET holds = NULL WHERE run = ? AND holds IS NOT NULL", (run["seq"],))
            self._end(conn, run, "stopped")
            return _whole(conn, _run(conn, action["run"]))

    def sessions_left(self, action: OpenRunAction) -> list[RunSession]:
        """For `close_sessions`: every session that a run which is over had for its steps, by step, the oldest round first. Which
        are there, and idle, is the caller's to ask."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            run = self._at_rev(conn, action)
            if run["state"] == "open":
                raise PlaybookRefused("bad_state", "the playbook run is still open")
            earlier = conn.execute(f"{_ROUND} WHERE p.run = ? ORDER BY p.round", (run["seq"],)).fetchall()
            rows = sorted([*earlier, *_steps(conn, run)], key=lambda step: step["ord"])
            return [RunSession(row["step"], row["lineage"], row["started_at"]) for row in rows if row["lineage"] is not None]

    # ── A step's agent ──

    def _deliver(self, lineage: str | None, said: FinishVerb, deliver: Callable[[str], Delivery] | None) -> Delivery | None:
        # Check ownership before reading any file. Never hold SQLite's writer while copying it.
        # verb rechecks the claim and state under the lock, including a concurrent skip or replay.
        with self.db.read() as conn:
            conn.execute("BEGIN")
            held = _held(conn, lineage)
            if not held or held.run["state"] != "open" or held.step["state"] not in ("starting", "running"):
                return None
            body: Body = json.loads(held.run["body"])
            _asks_again(conn, held, body, said)
            if not _step_of(body, held.step["step"]).get("artifact"):
                raise PlaybookRefused("bad_state", "this step has no planned artifact")
        if deliver is None:
            raise PlaybookRefused("bad_state", "Agent Canvas is required to deliver an artifact")
        return deliver(said["artifact"])

    def verb(self, lineage: str | None, said: Verb, deliver: Callable[[str], Delivery] | None = None) -> dict[str, Any]:
        """What the session of this lineage says of the step it holds, and the reply without its `ok`. A verb proves that the
        session is there. Of `ask` this only says that it may: the question is the caller's to keep."""
        delivery = self._deliver(lineage, cast(FinishVerb, said), deliver) if said.get("artifact") else None
        with self.db.write() as conn:
            self._arrive(conn, lineage, "up")
            held = _held(conn, lineage)
            if held is None:
                return self._too_late(conn, lineage, said)
            run, step = held
            if said["verb"] == "brief":
                return self._brief(conn, held)
            if said["verb"] == "done" and step["state"] == "done":
                return self._ended(conn, held, step["result"], _sub_steps(conn, step), replayed=True)
            if run["state"] != "open":
                raise PlaybookRefused("run_over", "the playbook run is over")
            if step["state"] != "running":
                raise PlaybookRefused("bad_state", "the step is settled")
            if said["verb"] == "sub":
                return {"sub_step": self._sub_step(conn, step, cast(SubVerb, said))}
            if said["verb"] == "caveat":
                return {"caveat": self._caveat(conn, step, cast(CaveatVerb, said))}
            if said["verb"] == "done":
                text = cast(LineVerb, said)["text"]
                again = _asks_again(conn, held, json.loads(run["body"]), said)
                sub_steps = _sub_steps(conn, step)  # a next round takes them from the step
                self._settle(conn, held, "finish", "agent", text, delivery, again=again)
                return self._ended(conn, held, text, sub_steps, replayed=False)
            return {}

    def session_row(self, lineage: str) -> SessionRow | None:
        """What the snapshot says of a session that holds a step."""
        held = self.session_rows([lineage]).get(lineage)
        return held.row if held is not None else None

    def session_rows(self, lineages: Iterable[str]) -> dict[str, HeldRow]:
        """`session_row` of each of these that holds a step or held one in an earlier round, in one read of the file."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            asked = ((lineage, _held(conn, lineage) or _passed(conn, lineage)) for lineage in lineages)
            held = {lineage: found for lineage, found in asked if found is not None}
        rows = {}
        for lineage, (run, step) in held.items():
            body: Body = json.loads(run["body"])
            row = SessionRow(
                run=run["id"],
                playbook=run["playbook_id"],
                step=step["step"],
                title=body["title"],
                step_title=_step_of(body, step["step"])["title"],
            )
            waited_for = run["state"] == "open" and step["state"] not in PLAYBOOK_SETTLED
            done_at = step["ended_at"] if step["state"] == "done" else None
            rows[lineage] = HeldRow(row, done_at, waited_for, step["started_at"])
        return rows

    def groups(self, playbooks: Iterable[str], runs: Iterable[str]) -> dict[str, PlaybookGroup]:
        """What heads the sessions of each of these playbooks on the rack: its title now, and how far its run is. That is the
        open one, else the newest of `runs`, the ones its sessions hold a step of. One that was deleted has no group."""
        found: dict[str, PlaybookGroup] = {}
        with self.db.read() as conn:
            conn.execute("BEGIN")
            found_runs = (conn.execute(f"{_RUN} WHERE r.id = ?", (run,)).fetchone() for run in sorted(set(runs)))
            held = [run for run in found_runs if run is not None]  # one can be deleted since its id was read
            for playbook in sorted(set(playbooks)):
                head = conn.execute(f"{_HEAD} WHERE p.id = ?", (playbook,)).fetchone()
                if head is None:
                    continue
                group = PlaybookGroup(playbook=playbook, title=json.loads(head["body"])["title"])
                own = [run for run in held if run["playbook_id"] == playbook]
                run = _run(conn, head["open_run"]) if head["open_run"] else max(own, key=lambda one: one["seq"], default=None)
                if run is not None:
                    counted = [step["state"] for step in _steps(conn, run) if step["state"] != "skipped"]
                    group["run"] = GroupRun(id=run["id"], done=counted.count("done"), total=len(counted))
                found[playbook] = group
        return found

    # ── Reads ──

    def done_since(self, moment: int) -> dict[str, DoneStep]:
        """Every step that was `done` at `moment` or later, in this round of its loop or an earlier one, by the lineage that it had
        then, whatever became of its run."""
        done = " UNION ALL ".join(
            f"SELECT lineage, started_at, ended_at FROM {table} WHERE state = 'done' AND lineage IS NOT NULL AND ended_at >= ?"
            for table in ("playbook_run_steps", "playbook_rounds")
        )
        with self.db.read() as conn:
            rows = conn.execute(done, (moment, moment)).fetchall()
        return {row["lineage"]: DoneStep(row["started_at"], row["ended_at"]) for row in rows}

    def open_runs(self) -> list[StoredRun]:
        """Every open run, the newest first: all that a bridge needs to go on after a restart."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            return _open_runs(conn)

    def listing(self, read: ListRead) -> dict[str, Any]:
        """The playbooks, `live` or `archived`, how many are archived, and every open run and draft."""
        with self.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file: each open run a row names is there
            rows = conn.execute(
                "SELECT p.id, p.rev, v.at, p.archived, json_extract(v.body, '$.title') AS title,"
                " json_extract(v.body, '$.summary') AS summary, json_array_length(v.body, '$.steps') AS steps,"
                " o.id AS open_run, l.id AS last_run, l.state AS last_state, l.ended_at AS last_at"
                " FROM playbooks p JOIN playbook_revisions v ON v.playbook = p.seq AND v.rev = p.rev"
                " LEFT JOIN playbook_runs o ON o.seq = (SELECT MAX(seq) FROM playbook_runs WHERE playbook = p.seq AND state = 'open')"
                " LEFT JOIN playbook_runs l"
                " ON l.seq = (SELECT MAX(seq) FROM playbook_runs WHERE playbook = p.seq AND state <> 'open')"
                " WHERE p.archived = ? ORDER BY p.seq DESC",
                (read["show"] == "archived",),
            ).fetchall()
            archived = conn.execute("SELECT COUNT(*) FROM playbooks WHERE archived = 1").fetchone()[0]
            runs = _open_runs(conn)
            waiting = conn.execute(
                "SELECT d.id, d.at, d.lineage, d.name, d.rev, p.id AS playbook_id, json_extract(d.body, '$.title') AS title"
                " FROM playbook_drafts d LEFT JOIN playbooks p ON p.seq = d.playbook ORDER BY d.seq DESC"
            ).fetchall()
        playbooks = [
            PlaybookRow(
                id=row["id"],
                rev=row["rev"],
                updated_at=row["at"],
                archived=bool(row["archived"]),
                open_run=row["open_run"],
                title=row["title"],
                summary=row["summary"],
                steps=row["steps"],
                last_run=LastRun(id=row["last_run"], state=row["last_state"], ended_at=row["last_at"])
                if row["last_run"] is not None
                else None,
            )
            for row in rows
        ]
        drafts = [cast(DraftRow, {**_draft_head(row), "title": row["title"]}) for row in waiting]
        return {"playbooks": playbooks, "archived": archived, "runs": runs, "drafts": drafts}

    def draft(self, draft_id: str) -> Draft | None:
        with self.db.read() as conn:
            try:
                row = _draft_row(conn, draft_id)
            except PlaybookRefused:
                return None
        return cast(Draft, {**_draft_head(row), "body": json.loads(row["body"])})

    def detail(self, read: DetailRead) -> dict[str, Any]:
        """One playbook with a page of its versions, newest first."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            try:
                head = _head(conn, read["id"])
            except PlaybookRefused:
                return {"playbook": None, "versions": [], "next_before": None}
            rows = conn.execute(
                f"SELECT {_VERSION} FROM playbook_revisions WHERE playbook = ? AND rev < ? ORDER BY rev DESC LIMIT ?",
                (head["seq"], read.get("before", head["rev"] + 1), PLAYBOOK_VERSIONS_PAGE + 1),
            ).fetchall()
        shown = [_version(row) for row in rows[:PLAYBOOK_VERSIONS_PAGE]]
        return {
            "playbook": _playbook(head),
            "versions": shown,
            "next_before": shown[-1]["rev"] if len(rows) > len(shown) else None,
        }

    def version(self, read: VersionRead) -> dict[str, Any]:
        """One version with its body. None when there is none at that rev, or a later save took its place."""
        with self.db.read() as conn:
            row = conn.execute(
                f"SELECT {_VERSION}, body FROM playbook_revisions"
                " WHERE playbook = (SELECT seq FROM playbooks WHERE id = ?) AND rev = ?",
                (read["id"], read["rev"]),
            ).fetchone()
        return {"version": {**_version(row), "body": json.loads(row["body"])} if row is not None else None}

    def run(self, run_id: str) -> StoredRun | None:
        with self.db.read() as conn:
            conn.execute("BEGIN")
            try:
                return _whole(conn, _run(conn, run_id))
            except PlaybookRefused:
                return None

    def learned(self, run: StoredRun) -> list[Learned]:
        """What a run offers its playbook as that is now: the wire's `learned`."""
        if run["state"] == "open":
            return []
        with self.db.read() as conn:
            conn.execute("BEGIN")
            try:
                return _offers(conn, run, _playbook(_head(conn, run["playbook"])))
            except PlaybookRefused:  # deleted since the run was read
                return []

    def past_runs(self, read: RunsRead) -> dict[str, Any]:
        """A page of one playbook's runs that are over, newest first."""
        before = (" AND r.seq < ?", (read["before"],)) if "before" in read else ("", ())
        with self.db.read() as conn:
            conn.execute("BEGIN")
            rows = conn.execute(
                f"{_RUN} WHERE p.id = ? AND r.state <> 'open'{before[0]} ORDER BY r.seq DESC LIMIT ?",
                (read["runs"], *before[1], read["limit"] + 1),
            ).fetchall()
            runs = [run_row(_whole(conn, row)) for row in rows[: read["limit"]]]
        return {"runs": runs, "next_before": runs[-1]["seq"] if len(rows) > len(runs) else None}

    # ── Inside the caller's transaction ──

    @staticmethod
    def _put_down(conn: sqlite3.Connection, action: ArchiveAction) -> sqlite3.Row:
        """The playbook that `archive` or `delete` is about: at the rev it names, and with no open run."""
        head = _head(conn, action["id"])
        if head["rev"] != action["if_rev"]:
            raise _stale(_playbook(head))
        if head["open_run"] is not None:
            run = _whole(conn, _run(conn, head["open_run"]))
            raise PlaybookRefused("run_open", "the playbook has an open run", {"run": run})
        return head

    def _fresh_id(self, conn: sqlite3.Connection, prefix: str, table: str) -> str:
        found = self.new_id(prefix)
        while conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (found,)).fetchone() is not None:
            found = self.new_id(prefix)
        return found

    def _create(self, conn: sqlite3.Connection, body: Body, made: Made) -> Playbook:
        playbook_id = self._fresh_id(conn, "P", "playbooks")
        _insert(conn, "playbooks", id=playbook_id, rev=1)
        seq = conn.execute("SELECT seq FROM playbooks WHERE id = ?", (playbook_id,)).fetchone()["seq"]
        self._add_version(conn, seq, 1, None, body, made)
        return _playbook(_head(conn, playbook_id))

    def _write(self, conn: sqlite3.Connection, head: sqlite3.Row, body: Body, made: Made) -> None:
        """A playbook's next version. A plain save can take the place of the one before it (`folds`). A body that is there
        already writes none."""
        if compact_json(body) == head["body"]:
            return
        newest = f"SELECT {_VERSION}, body FROM playbook_revisions WHERE playbook = ? ORDER BY rev DESC LIMIT 1"
        last = conn.execute(newest, (head["seq"],)).fetchone()
        used = "SELECT 1 FROM playbook_runs WHERE playbook = ? AND playbook_rev = ?"
        pinned = conn.execute(used, (head["seq"], last["rev"])).fetchone() is not None
        # Retain the comparison base across the first drag. Later drags may still fold together.
        if made == Made() and not pinned:
            waiting = "SELECT 1 FROM playbook_drafts WHERE playbook = ? AND rev = ?"
            if conn.execute(waiting, (head["seq"], head["rev"])).fetchone():
                pinned = _without_positions(json.loads(head["body"])) == _without_positions(body)
        if made == Made() and folds(_version(last), pinned, self._now()):
            conn.execute("DELETE FROM playbook_revisions WHERE playbook = ? AND rev = ?", (head["seq"], last["rev"]))
            last = conn.execute(newest, (head["seq"],)).fetchone()
        conn.execute("UPDATE playbooks SET rev = ? WHERE seq = ?", (head["rev"] + 1, head["seq"]))
        self._add_version(conn, head["seq"], head["rev"] + 1, last, body, made)

    def _add_version(
        self, conn: sqlite3.Connection, seq: int, rev: int, before: sqlite3.Row | None, body: Body, made: Made
    ) -> None:
        text = compact_json(body)
        changed = compact_json(changes(json.loads(before["body"]) if before is not None else None, body))
        _insert(
            conn,
            "playbook_revisions",
            playbook=seq,
            rev=rev,
            at=self._now(),
            made_by=made.by,
            run=made.run,
            back_to=made.back_to,
            previous=before["rev"] if before is not None else None,
            bytes=utf8_bytes(text) + utf8_bytes(changed),
            changes=changed,
            body=text,
        )
        self._hold_room(conn, writing=seq)

    def _usable(self, playbook_id: str, rev: int, saved_directories: Iterable[str]) -> set[str]:
        """The directories of that version that are saved ones, by real path. A version's body never changes, so this holds
        under the lock that is taken later."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT v.body FROM playbooks p JOIN playbook_revisions v ON v.playbook = p.seq WHERE p.id = ? AND v.rev = ?",
                (playbook_id, rev),
            ).fetchone()
        if row is None:
            return set()
        return usable_directories(json.loads(row["body"]), saved_directories)

    def _pressed(self, conn: sqlite3.Connection, action: DoneAction | StepAction) -> _Held:
        """The step of an operator's press that applies to it."""
        run = _run(conn, action["run"])
        step = next((one for one in _steps(conn, run) if one["step"] == action["step"]), None)
        if step is None:
            raise PlaybookRefused("unknown_step", "the playbook run has no such step")
        if step["rev"] != action["if_rev"]:
            raise PlaybookRefused("stale_rev", "the step has changed since that rev", {"run": _whole(conn, run)})
        if run["state"] != "open":
            raise PlaybookRefused("run_over", "the playbook run is over")
        if next_state(step["state"], action["action"]) is None:
            raise PlaybookRefused("bad_state", "that does not apply to the step as it stands")
        return _Held(run, step)

    @staticmethod
    def _at_rev(conn: sqlite3.Connection, action: OpenRunAction | JoinAction) -> sqlite3.Row:
        run = _run(conn, action["run"])
        if _run_rev(run) != action["if_rev"]:
            raise PlaybookRefused("stale_rev", "the playbook run has changed since that rev", {"run": _whole(conn, run)})
        return run

    @staticmethod
    def _arrive(conn: sqlite3.Connection, lineage: str | None, event: str) -> Arrived | None:
        """`up` or `lost`, of a step that is `starting` in an open run. Any other step is left as it is."""
        held = _held(conn, lineage)
        if held is None:
            return None
        run, step = held
        to = next_state(step["state"], event) if run["state"] == "open" else None
        if to is not None:
            _move(conn, step, event, **({"lineage": None, "started_at": None} if event == "lost" else {}))
        return Arrived(run["id"], step["step"], to or step["state"], changed=to is not None)

    def _settle(
        self,
        conn: sqlite3.Connection,
        held: _Held,
        event: str,
        by: str,
        result: str | None,
        delivery: Delivery | None = None,
        *,
        again: bool = False,
    ) -> None:
        """End a step, free what waited for it, and end the run when nothing is left. `again`: it ends a round of its loop and
        asks for another one, which begins unless that was the last there may be."""
        body: Body = json.loads(held.run["body"])
        loop = next(one for one in loops(body["steps"]) if one["step"] == held.step["step"]) if again else None
        spent = loop is not None and self._rounds_kept(conn, held.step) + 1 >= loop["rounds"]
        if event != "skip" and _step_of(body, held.step["step"]).get("artifact") and not delivery:
            raise PlaybookRefused(
                "bad_state",
                "missing artifact: the agent must use playbook done --artifact FILE or the operator must skip the step",
            )
        _move(
            conn,
            held.step,
            event,
            settled_by=by,
            result=result,
            ended_at=self._now(),
            **({"delivery": compact_json(delivery)} if delivery else {}),
            **({"spent": 1} if spent else {}),
        )
        if loop is not None and not spent:
            self._next_round(conn, held.run, loop)
        steps = {step["step"]: step for step in _steps(conn, held.run)}
        for name in freed(body["steps"], {name: step["state"] for name, step in steps.items()}):
            _move(conn, steps[name], "free")
        if all(step["state"] in PLAYBOOK_SETTLED for step in steps.values()):
            self._end(conn, held.run, "done")
            self._teach(conn, held.run["id"])

    @staticmethod
    def _rounds_kept(conn: sqlite3.Connection, step: sqlite3.Row) -> int:
        kept = "SELECT COUNT(*) FROM playbook_rounds WHERE run = ? AND ord = ?"
        return conn.execute(kept, (step["run"], step["ord"])).fetchone()[0]

    def _next_round(self, conn: sqlite3.Connection, run: sqlite3.Row, loop: Loop) -> None:
        """Keep what each step of a loop came to, and have it wait again. Each is settled: `_asks_again`."""
        for step in _steps(conn, run):
            if step["step"] not in loop["steps"]:
                continue
            sub_steps, caveats = _sub_steps(conn, step), _caveats(conn, step)
            as_it_ended = ("run", "ord", "rev", "state", "attempt", "lineage", "started_at", "ended_at", "result", "delivery")
            _insert(
                conn,
                "playbook_rounds",
                round=self._rounds_kept(conn, step) + 1,
                bytes=sum(utf8_bytes(line["text"]) for line in (*sub_steps, *caveats)),
                sub_steps=compact_json(sub_steps),
                caveats=compact_json(caveats),
                **{name: step[name] for name in as_it_ended},
            )
            for table in ("playbook_sub_steps", "playbook_caveats"):
                conn.execute(f"DELETE FROM {table} WHERE run = ? AND ord = ?", (step["run"], step["ord"]))
            nothing = ("lineage", "started_at", "ended_at", "settled_by", "result", "delivery")
            _move(conn, step, "again", **dict.fromkeys(nothing))

    def _teach(self, conn: sqlite3.Connection, run_id: str) -> None:
        """`learn: auto`, as the playbook has it now: a run that just ended as `done` adds its own `again` items."""
        run = _whole(conn, _run(conn, run_id))
        head = _head(conn, run["playbook"])
        playbook = _playbook(head)
        if playbook["body"]["learn"] != "auto":
            return
        body, _ = apply_learned(playbook["body"], [one for one in _offers(conn, run, playbook) if one["again"]])
        conn.execute("SAVEPOINT teach")
        try:
            self._write(conn, head, body, Made(by="run", run=run_id))
        except PlaybookRefused:  # no room for a version: the run ends all the same
            conn.execute("ROLLBACK TO teach")
        conn.execute("RELEASE teach")

    def _end(self, conn: sqlite3.Connection, run: sqlite3.Row, state: str) -> None:
        conn.execute("UPDATE playbook_runs SET state = ?, ended_at = ? WHERE seq = ?", (state, self._now(), run["seq"]))

    @staticmethod
    def _ended(
        conn: sqlite3.Connection, held: _Held, result: str | None, sub_steps: Iterable[SubStep], *, replayed: bool
    ) -> dict[str, Any]:
        """What a `done` is answered: also how the loop stands now, when the step ends one."""
        said = {"result": result, "open": [row for row in sub_steps if row["state"] != "done"], "replayed": replayed}
        of_run = _run_loops(conn, held.run, json.loads(held.run["body"]), _steps(conn, held.run))
        loop = next((one for one in of_run if one["step"] == held.step["step"]), None)
        if loop is None:
            return said
        return {**said, "loop": LoopNow(round=loop["round"], rounds=loop["rounds"], ended=loop["ended"])}

    def _too_late(self, conn: sqlite3.Connection, lineage: str | None, said: Verb) -> dict[str, Any]:
        """A verb of a session that holds no step. The `done` of an earlier round, sent again because its answer was lost, has the
        answer it had. Nothing else is taken."""
        passed = _passed(conn, lineage)
        if passed is None:
            raise PlaybookRefused("no_step", "this session holds no step of a playbook run")
        if said["verb"] == "done" and passed.step["state"] == "done":
            return self._ended(conn, passed, passed.step["result"], json.loads(passed.step["sub_steps"]), replayed=True)
        said_of = (
            f"this session's step ended in round {passed.step['round']} of its loop, and a later round has a session of its own"
        )
        raise PlaybookRefused("no_step", f"{said_of}: nothing was changed, and there is nothing more to do here")

    def _sub_step(self, conn: sqlite3.Connection, step: sqlite3.Row, said: SubVerb) -> SubStep:
        """Add a sub-step, or move one. The same text again is the one that is there."""
        rows = _sub_steps(conn, step)
        if "text" not in said:
            moved = next((row for row in rows if row["n"] == said["n"]), None)
            if moved is None:
                raise PlaybookRefused("unknown_sub_step", "the step has no sub-step of that number")
            conn.execute(
                "UPDATE playbook_sub_steps SET state = ? WHERE run = ? AND ord = ? AND n = ?",
                (said["state"], step["run"], step["ord"], said["n"]),
            )
            return SubStep(n=moved["n"], text=moved["text"], state=said["state"])
        known = next((row for row in rows if row["text"] == said["text"]), None)
        if known is not None:
            return known
        added = SubStep(n=len(rows) + 1, text=said["text"], state="todo")
        self._add_line(conn, "playbook_sub_steps", step, PLAYBOOK_SUB_STEPS_MAX, "sub-steps", **added)
        return added

    def _caveat(self, conn: sqlite3.Connection, step: sqlite3.Row, said: CaveatVerb) -> Caveat:
        """Record a caveat. The same text again is one caveat, and `again` stays once it was said."""
        rows = _caveats(conn, step)
        known = next((row for row in rows if row["text"] == said["text"]), None)
        if known is None:
            line = {"n": len(rows) + 1, "text": said["text"], "again": said["again"]}
            self._add_line(conn, "playbook_caveats", step, PLAYBOOK_CAVEATS_MAX, "caveats", **line)
            return Caveat(text=said["text"], again=said["again"])
        if said["again"] and not known["again"]:
            conn.execute(
                "UPDATE playbook_caveats SET again = 1 WHERE run = ? AND ord = ? AND text = ?",
                (step["run"], step["ord"], said["text"]),
            )
        return Caveat(text=known["text"], again=known["again"] or said["again"])

    def _add_line(self, conn: sqlite3.Connection, table: str, step: sqlite3.Row, most: int, called: str, **line: Any) -> None:
        if line["n"] > most:
            raise PlaybookRefused("full", f"the step has {most} {called}, the most it may")
        _insert(conn, table, run=step["run"], ord=step["ord"], bytes=utf8_bytes(line["text"]), **line)
        self._hold_room(conn)

    @staticmethod
    def _brief(conn: sqlite3.Connection, held: _Held) -> dict[str, Any]:
        """The wire's `Brief` without its `ok`."""
        run, step = held
        body: Body = json.loads(run["body"])
        work = _step_of(body, step["step"])
        steps = _steps(conn, run)
        by_step = {one["step"]: one for one in steps}
        rounds = {loop["step"]: loop for loop in _run_loops(conn, run, body, steps)}
        before = []
        for name in work["after"]:
            said = Before(title=_step_of(body, name)["title"], state=by_step[name]["state"], result=by_step[name]["result"])
            if name in rounds and rounds[name]["ended"] == "spent":
                said["spent"] = rounds[name]["rounds"]
            before.append(said)
        inside = next((loop for loop in loops(body["steps"]) if step["step"] in loop["steps"]), None)
        # A next round is no retry: only the sessions of this one count.
        earlier = "SELECT COALESCE(MAX(attempt), 0) FROM playbook_rounds WHERE run = ? AND ord = ?"
        attempts = conn.execute(earlier, (step["run"], step["ord"])).fetchone()[0]
        return {
            "playbook": body["title"],
            "step": work["id"],
            **{name: work[name] for name in ("title", "instruction", "skills", "ask_first", "caveats", "usual")},
            **({"artifact": work["artifact"]} if work.get("artifact") else {}),
            "run_note": run["note"],
            "note": step["note"],
            "before": before,
            "attempt": step["attempt"] - attempts,
            "sub_steps": _sub_steps(conn, step),
            "met": _caveats(conn, step),
            **({"loop": _brief_loop(body, work, rounds[inside["step"]])} if inside is not None else {}),
        }

    @staticmethod
    def _hold_room(conn: sqlite3.Connection, *, writing: int | None = None) -> None:
        """Refuse the write just made, and so undo it, when the store holds more with it than it may. `writing`: the `seq` of
        the playbook that got a version. Versions are counted for each playbook, so a full one never stops another."""
        versions = conn.execute("SELECT COUNT(*) FROM playbook_revisions WHERE playbook = ?", (writing,)).fetchone()[0]
        if versions > PLAYBOOK_VERSIONS_MAX:
            said = f"this playbook has {PLAYBOOK_VERSIONS_MAX} versions, the most it may: nothing was stored"
            raise PlaybookRefused("full", said)
        caps: Sequence[tuple[str, int, str]] = (
            ("(SELECT COUNT(*) FROM playbooks)", PLAYBOOKS_MAX, "playbooks, archived ones too"),
            ("(SELECT COUNT(*) FROM playbook_runs)", PLAYBOOK_RUNS_MAX, "playbook runs"),
            (_HELD, PLAYBOOK_STORE_MAX_BYTES, "bytes of playbooks"),
        )
        held = conn.execute(f"SELECT {', '.join(count for count, _, _ in caps)}").fetchone()
        for size, (_, most, called) in zip(held, caps, strict=True):
            if size > most:
                raise PlaybookRefused("full", f"the store holds {most} {called}, the most it may: nothing was stored")
