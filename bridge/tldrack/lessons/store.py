"""The lessons' store: each attempt to read a finished run or a problem, the lesson it drafted, every decision and report about that
lesson, and which steps were given it. Kept after the session, the run and the bridge that made them are gone.

THE WIRE is `schemas/src/lessons.ts`, checked by `wire.py`, which also owns the rules between states. The behavior is pinned
by replaying `schemas/tests/fixtures/lessons-exchange.json` against this store. Requests arrive checked (`check_action`,
`check_wrong`, `read_request`). Who asks is the caller's to prove: the operator's secret, a worker's pane, the switch.

ONE TRANSACTION PER WRITE. Each write reads what it depends on and changes it inside one `RackDb.write()`, so of two presses
at one rev, in this process or another, the second sees what the first left. A lesson's head and the entry that moved it are
written together, and `rev` is the number of its entries. A refusal at any point rolls the whole write back. Triggers
(`rack_db.py` V23) refuse a removed row and an edited entry whatever this file does.

A RUN IS READ FROM ITS OWN TABLE. Nothing is written when a run ends: a run is there for lessons when its row says it ended
after `first_on` with a repository key (`_ended_runs`). What it had of friction is read from its record when asked. That
reads files, so it is never done under the write lock.

A PROBLEM IS READ FROM THE FINDINGS (`FindingProblems`), and its attempts by every finding in it. So one that is grouped under
another head keeps what was read of it, and the attempts of a problem that was grouped are those of both: the one that runs
speaks for it, else the one that read it, else the newest. An attempt says the head it was pressed on and the repository its
lesson is for. SUBJECT is the word here for the id of either, a run or a finding: neither can be the other (`_of`).

NOTHING IS READ TWICE. `reflect` and `reflect_problem` store the attempt, `sending` says that its reader is up, and one `settle` closes it.
Each names the subject and the attempt, and changes nothing once that attempt is over (`changed: False`), so a late answer to a
cancelled one is dropped whole. `recover` ends what a stopped bridge left running, and starts nothing.

FULL IS A REFUSAL, NEVER AN EVICTION. A running attempt counts for the most it can end with (`ATTEMPT_ROOM_BYTES`) and for
the lesson it may draft. A press with no room for that is refused before anything is sent, and an end never asks for room,
so no answer is paid for and then lost. Only decisions may use the last LESSON_STORE_DECISION_BYTES.

WHAT BECAME OF A LESSON IS READ, NEVER STORED BESIDE IT (`_whole`): its runs from what its steps were given, its newest claim and
what took its place from its history, and that it came back from the runs that ended after that and taught it again. Of a problem
that taught it, first or again, a report after that is enough: the change was to stop just that, and nobody has to read it
again. So no head can disagree with the rows it is about. `again` counts runs, and what problems said is beside it.

ONE THAT CAME BACK CAN BE APPLIED AGAIN. `back` is where it stands: nothing was claimed since its newest `applied`, or a claim
waits. It is asked inside the transaction that starts a job or applies it again, so no page's word is taken for it.

A FIX JOB IS ABOUT A LESSON through `LessonSubjects`, on the job's own connection, so its claim and its move are one write. What
it reads of a lesson says nothing of the steps that went without: an arm is no news to an agent.

AN IMPORTED LESSON was kept on the backtest's page, from a run that ended before lessons were first on. `import_kept` stores
its attempt, its draft and its KEEP at once. Its run is still not there: on no page, not waiting, and not to be pressed.

ONE REPOSITORY'S LESSONS NEVER REACH ANOTHER. `known` and `preview` ask for one repository, `assign` refuses a lesson of
another, and an answer can only be the `same_as` of its own.

TEXT STAYS ON ITS ROUTE. Nothing here logs, no refusal quotes what it refused, and `counts` reads no text.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import KW_ONLY, asdict, dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, TypedDict, cast

from tldrack.findings import FINDING_ID_RE, FINDING_LINK_MAX, FindingProblems, FindingSighting, compact_json, is_link, utf8_bytes
from tldrack.lessons import match, outcome
from tldrack.lessons.evidence import title_line
from tldrack.lessons.wire import (
    LESSON_ASSIGNED_MAX,
    LESSON_ASSIGNMENTS_SHOWN,
    LESSON_CLAIMS_MAX,
    LESSON_EXCERPT_MAX,
    LESSON_FAILED_REASONS,
    LESSON_HISTORY_MAX,
    LESSON_HISTORY_PAGE,
    LESSON_PREVIEW_SHOWN,
    LESSON_PREVIEW_STEPS,
    LESSON_PROBLEM_REPORTS,
    LESSON_REFUSALS,
    LESSON_REPOSITORY_RE,
    LESSON_STORE_DECISION_BYTES,
    LESSON_STORE_MAX,
    LESSON_STORE_MAX_BYTES,
    LESSON_WRONG_MAX,
    Answer,
    AnyPacket,
    AppliedAction,
    Assignment,
    CameBack,
    Counts,
    DecideAction,
    DetailRead,
    Evidence,
    KeepAction,
    Known,
    LessonInvalid,
    Matched,
    NamedChange,
    OfProblems,
    Packet,
    PageRead,
    PreviewRead,
    Problem,
    ProblemRead,
    ReflectAction,
    Reflection,
    ReflectProblemAction,
    Run,
    RunContext,
    RunsRead,
    Source,
    Stored,
    Words,
    Wrong,
    WrongReport,
    applied_again,
    can_reflect,
    check_answer,
    cited,
    date_after,
    edited,
    next_state,
    run_listed,
    run_stopped,
    run_waits,
    standing,
)
from tldrack.rack_db import RackDb, where
from tldrack.review_wire import REVIEW_DIGEST_RE, digest_of
from tldrack.session_names import is_generated
from tldrack.session_topics import title_slug

#: The most an attempt can end with, as JSON: 40 rows of what was tried whose every character is escaped, the texts of a
#: whole packet cited, the lesson twice (made, and its first entry), and the attempt itself.
ATTEMPT_ROOM_BYTES = 800 * 1024


class LessonRefused(Exception):
    """A refused read or write, which stored nothing: `code` is a key of LESSON_REFUSALS, `reply()` the body. `more` is
    what a 409 carries for the reader to decide again."""

    def __init__(self, code: str, message: str, more: Mapping[str, Any] | None = None) -> None:
        if code not in LESSON_REFUSALS:
            raise ValueError(f"unknown refusal {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.more = dict(more or {})

    @property
    def status(self) -> int:
        return LESSON_REFUSALS[self.code]

    def reply(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "error": self.message, **self.more}


def _need(holds: bool, message: str) -> None:
    """A rule the caller keeps. Broken, it is a fault of the bridge and not of a request."""
    if not holds:
        raise ValueError(message)


# ── What the bridge itself brings ─────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Answered:
    """An attempt ends with an answer to a packet that held `evidence`. `usage` is None when it is not known, as of a session."""

    answer: Answer
    evidence: Sequence[Evidence]
    usage: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Unanswered:
    """An attempt ends without one: `no_friction`, or a LESSON_FAILED_REASONS. `usage` is None when it is not known."""

    reason: str
    usage: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        _need(
            self.reason == "no_friction" or self.reason in LESSON_FAILED_REASONS, "an attempt ends for one of the wire's reasons"
        )


class KeptBefore(TypedDict):
    """A lesson the operator kept on the backtest's page: its call, as it was recorded, with the answer and what it cites."""

    run: str
    repository: str
    started_at: int
    sent_at: int
    ended_at: int
    packet_digest: str
    usage: dict[str, Any]
    answer: Answer
    evidence: list[Evidence]


class ChosenLesson(TypedDict):
    id: str
    match: Matched


class Chosen(TypedDict):
    """A change step at its first spawn, with the arm it drew and what fits it. `title` is the step's own."""

    run: str
    step: str
    title: str
    repository: str
    arm: str
    lessons: list[ChosenLesson]


# ── What a write answers ──────────────────────────────────────────────────────────────────────────────────────────


class Pressed(NamedTuple):
    """The run with the attempt this press started, or, `replayed`, the one that was running."""

    run: Run
    replayed: bool


class ProblemPressed(NamedTuple):
    """The same of a problem."""

    problem: Problem
    replayed: bool


class Attempt(NamedTuple):
    """An attempt as it stands after a write, and whether this write is what changed it."""

    reflection: Reflection
    changed: bool


class Imported(NamedTuple):
    reflection: Reflection
    lesson: Stored


class Reported(NamedTuple):
    """The rev of a wrong report. `replayed`: this step had said the same before."""

    lesson: str
    rev: int
    replayed: bool


# ── Rows ──────────────────────────────────────────────────────────────────────────────────────────────────────────

_ATTEMPT = "run_id AS run, problem, attempt, state, reason, said, lesson, packet_digest, started_at, sent_at, ended_at, usage"
_NEWEST = "attempt = (SELECT MAX(attempt) FROM lesson_reflections WHERE run_id = r.run_id)"
_ASSIGNED = "run_id AS run, step_id AS step, title, repository, at, arm, lessons, read_at"
#: The assignments of a repository that name a lesson: its repository, then its id.
_NAMING = (
    "FROM lesson_assignments WHERE repository = ?"
    " AND EXISTS (SELECT 1 FROM json_each(lessons) WHERE json_extract(value, '$.id') = ?)"
)
#: Whether a row of `lessons` became code.
_APPLIED = (
    "(state = 'retired' AND EXISTS (SELECT 1 FROM lesson_entries e"
    " WHERE e.lesson = lessons.seq AND json_extract(e.entry, '$.decision') = 'applied'))"
)
#: Everything the store holds, a running attempt at the most it can end with.
_HELD = " + ".join(
    f"(SELECT COALESCE(SUM(bytes), 0) FROM {table})"
    for table in ("lessons", "lesson_entries", "lesson_reflections", "lesson_assignments")
)


@dataclass(frozen=True)
class _Ended:
    """A run that lessons can be read from, and its newest attempt. `title` is as its row has it."""

    run: str
    title: str
    repository: str
    ended_at: int
    reflection: Reflection | None

    def wire(self, friction: bool, context: RunContext) -> Run:
        rev = self.reflection["attempt"] if self.reflection is not None else 0
        return cast(
            Run,
            {
                **asdict(self),
                "title": title_line(self.title, self.run),
                "friction": friction,
                "rev": rev,
                "context": dict(context),
            },
        )


def _of(subject: str) -> str:
    """The column that a subject is in, of `lessons` and of `lesson_reflections`."""
    return "problem" if FINDING_ID_RE.fullmatch(subject) else "run_id"


def _subject(said: Reflection) -> str:
    return said["problem"] if "problem" in said else cast(str, said["run"])


def _reflection(row: sqlite3.Row) -> Reflection:
    said = {**dict(row), "usage": json.loads(row["usage"]) if row["usage"] is not None else None}
    if said["problem"] is None:
        del said["problem"]  # it is of a run
    return cast(Reflection, said)


def _assignment(row: sqlite3.Row) -> Assignment:
    return cast(Assignment, {**dict(row), "lessons": json.loads(row["lessons"])})


def _stored(row: sqlite3.Row) -> Stored:
    made = json.loads(row["made"])
    words: Words = json.loads(row["words"])
    stored = Stored(
        id=row["id"],
        seq=row["seq"],
        rev=row["rev"],
        repository=row["repository"],
        run=row["run_id"],
        at=row["created_at"],
        updated_at=row["updated_at"],
        state=row["state"],
        expires_at=row["expires_at"],
        cue=words["cue"],
        lesson=words["lesson"],
        scope=words["scope"],
        evidence=made["evidence"],
        confidence=made["confidence"],
        why=made["why"],
        again=row["again"],
        reports=row["reports"],
        wrong=json.loads(row["wrong"]) if row["wrong"] is not None else None,
    )
    if row["problem"] is not None:
        stored["problem"] = row["problem"]
    return stored


def _whole(conn: sqlite3.Connection, lessons: Sequence[Stored]) -> list[Stored]:
    """These lessons as a reply has them: each with its runs, its newest claim, what it became, whether it came back, and where
    that leaves it. What came back is counted from the newest `applied` on."""
    if not lessons:
        return []
    ids = compact_json([lesson["id"] for lesson in lessons])
    among = "IN (SELECT value FROM json_each(?))"
    runs: dict[str, int] = dict(
        conn.execute(
            "SELECT json_extract(l.value, '$.id') AS id, COUNT(DISTINCT a.run_id) FROM lesson_assignments a, json_each(a.lessons) l"
            f" WHERE json_extract(l.value, '$.id') {among} GROUP BY 1",
            (ids,),
        ).fetchall()
    )
    claims: dict[str, NamedChange] = {}
    applied: dict[str, NamedChange] = {}
    waits: set[str] = set()  # those with a claim after their newest `applied`
    for row in conn.execute(
        "SELECT l.id, e.at, json_extract(e.entry, '$.kind') AS kind, json_extract(e.entry, '$.link') AS link"
        f" FROM lessons l JOIN lesson_entries e ON e.lesson = l.seq WHERE l.id {among} AND link IS NOT NULL ORDER BY e.rev",
        (ids,),
    ):
        is_claim = row["kind"] == "claimed"
        (claims if is_claim else applied)[row["id"]] = NamedChange(link=row["link"], at=row["at"])
        (waits.add if is_claim else waits.discard)(row["id"])
    back: dict[str, CameBack] = {}
    for row in conn.execute(
        "SELECT r.lesson, r.run_id, CAST(l.ended_at AS INTEGER) AS ended FROM lesson_reflections r"
        f" JOIN lead_runs l ON l.id = r.run_id WHERE r.state = 'same_as' AND r.lesson {among} ORDER BY ended, r.run_id",
        (ids,),
    ):
        lesson = row["lesson"]
        if lesson in applied and row["ended"] > applied[lesson]["at"]:
            before = back[lesson]["runs"] if lesson in back else 0
            back[lesson] = CameBack(runs=before + 1, run=row["run_id"], at=row["ended"])
    again: dict[str, OfProblems] = {}
    taught = {lesson["id"]: [lesson["problem"]] for lesson in lessons if "problem" in lesson}
    for row in conn.execute(
        "SELECT lesson, problem, ended_at FROM lesson_reflections"
        f" WHERE state = 'same_as' AND problem IS NOT NULL AND lesson {among} ORDER BY ended_at, seq",
        (ids,),
    ):
        told = again.get(row["lesson"])
        problems = told["problems"] + 1 if told is not None else 1
        again[row["lesson"]] = OfProblems(problems=problems, problem=row["problem"], at=row["ended_at"])
        taught.setdefault(row["lesson"], []).append(row["problem"])
    reported = _reported_since(conn, {lesson: taught[lesson] for lesson in taught.keys() & applied.keys()}, applied)
    stands = {one: "applied_fix_waits" if one in waits else "applied_came_back" for one in back.keys() | reported.keys()}
    return [
        Stored(
            **{
                **lesson,
                "runs": runs.get(lesson["id"], 0),
                "claim": claims.get(lesson["id"]),
                "applied": applied.get(lesson["id"]),
                "came_back": back.get(lesson["id"]),
                "again_problems": again.get(lesson["id"]),
                "came_back_problems": reported.get(lesson["id"]),
                "back": stands.get(lesson["id"]),
            }
        )
        for lesson in lessons
    ]


def _reported_since(
    conn: sqlite3.Connection, taught: Mapping[str, Iterable[str]], applied: Mapping[str, NamedChange]
) -> dict[str, OfProblems]:
    """Of each applied lesson, the problems it was learned from that were reported again after that. Two that are one problem by
    now are one."""
    since: dict[str, OfProblems] = {}
    problems = FindingProblems(conn) if taught else None
    for lesson, findings in taught.items():
        assert problems is not None
        newest = {head: int(problems.seen(head)[-1]) for head in map(problems.head, findings)}
        later = sorted((at, head) for head, at in newest.items() if at > applied[lesson]["at"])
        if later:
            at, head = later[-1]
            since[lesson] = OfProblems(problems=len(later), problem=head, at=at)
    return since


def _history(conn: sqlite3.Connection, seq: int, before: int, limit: int) -> list[dict[str, Any]]:
    """The entries of a lesson below the rev `before`, the newest first."""
    rows = conn.execute(
        "SELECT rev, at, entry FROM lesson_entries WHERE lesson = ? AND rev < ? ORDER BY rev DESC LIMIT ?", (seq, before, limit)
    )
    return [{**json.loads(row["entry"]), "rev": row["rev"], "at": row["at"]} for row in rows]


def _words(lesson: Stored) -> Words:
    return Words(cue=lesson["cue"], lesson=lesson["lesson"], scope=lesson["scope"])


def _find(conn: sqlite3.Connection, lesson_id: str) -> Stored | None:
    row = conn.execute("SELECT * FROM lessons WHERE id = ?", (lesson_id,)).fetchone()
    return _stored(row) if row is not None else None


def _lesson(conn: sqlite3.Connection, lesson_id: str) -> Stored:
    found = _find(conn, lesson_id)
    if found is None:
        raise LessonRefused("unknown_lesson", "no such lesson")
    return found


def _known(conn: sqlite3.Connection, repository: str) -> list[Known]:
    rows = conn.execute(f"SELECT id, words FROM lessons WHERE repository = ? ORDER BY {_APPLIED} DESC, seq DESC", (repository,))
    said: list[tuple[str, Words]] = [(row["id"], json.loads(row["words"])) for row in rows]
    return [Known(id=lesson_id, cue=words["cue"], lesson=words["lesson"]) for lesson_id, words in said]


def _ended_runs(conn: sqlite3.Connection, run_id: str | None = None) -> list[_Ended]:
    """The runs lessons can be read from, or the one of `run_id`: newest first by the second they ended in, then by id."""
    one, args = (" AND l.id = ?", (run_id,)) if run_id is not None else ("", ())
    rows = conn.execute(
        "SELECT l.id, l.title, l.repo, CAST(l.ended_at AS INTEGER) AS ended FROM lead_runs l, lesson_switch s"
        f" WHERE l.state = 'ended' AND l.ended_at >= s.first_on{one} ORDER BY ended DESC, l.id DESC",
        args,
    ).fetchall()
    own, args = (" AND r.run_id = ?", (run_id,)) if run_id is not None else ("", ())
    newest = {
        row["run"]: _reflection(row)
        for row in conn.execute(f"SELECT {_ATTEMPT} FROM lesson_reflections r WHERE {_NEWEST}{own}", args)
    }
    return [
        _Ended(row["id"], row["title"], row["repo"], row["ended"], newest.get(row["id"]))
        for row in rows
        if LESSON_REPOSITORY_RE.fullmatch(row["repo"] or "")
    ]


def _ended_run(conn: sqlite3.Connection, run_id: str) -> _Ended:
    found = _ended_runs(conn, run_id)
    if not found:
        raise LessonRefused("unknown_run", "no finished run that lessons can be read from")
    return found[0]


def _problem(conn: sqlite3.Connection, finding_id: str) -> Problem | None:
    """How the reading of the problem that this finding is in stands, or None: there is no such finding."""
    problems = FindingProblems(conn)
    if problems.rev(finding_id) is None:
        return None
    row = conn.execute(
        f"SELECT {_ATTEMPT}, repository FROM lesson_reflections WHERE problem IN (SELECT value FROM json_each(?))"
        " ORDER BY state = 'running' DESC, state <> 'failed' DESC, attempt DESC, seq DESC LIMIT 1",
        (compact_json(problems.ids(finding_id)),),
    ).fetchone()
    reflection = cast(Reflection, {k: v for k, v in _reflection(row).items() if k != "repository"}) if row is not None else None
    return Problem(
        problem=problems.head(finding_id),
        reports=len(problems.seen(finding_id)),
        rev=reflection["attempt"] if reflection is not None else 0,
        reflection=reflection,
        repository=row["repository"] if row is not None else None,
    )


def _attempt(conn: sqlite3.Connection, subject: str, attempt: int) -> Reflection:
    row = conn.execute(
        f"SELECT {_ATTEMPT} FROM lesson_reflections WHERE {_of(subject)} = ? AND attempt = ?", (subject, attempt)
    ).fetchone()
    _need(row is not None, "no such attempt")
    return _reflection(row)


def _insert(conn: sqlite3.Connection, table: str, **row: object) -> None:
    conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


def _json(value: object) -> str | None:
    return compact_json(value) if value is not None else None


def _size(value: object) -> int:
    return utf8_bytes(compact_json(value))


def _new_id() -> str:
    return f"L-{secrets.token_hex(4)}"


# ── The store ─────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LessonStore:
    """Lessons in rack.sqlite. `run_root` holds a folder for each run, where its longer texts are."""

    db: RackDb
    run_root: Path
    _: KW_ONLY
    clock: Callable[[], float] = time.time
    new_id: Callable[[], str] = _new_id
    #: A finished run no longer changes. Read its events and tells once, outside the write lock.
    _contexts: dict[str, tuple[bool, RunContext]] = field(default_factory=dict, init=False, repr=False, compare=False)

    def _now(self) -> int:
        return int(self.clock())

    # ── The switch ──

    def note_on(self) -> None:
        """Lessons are on. The first time counts, and no later one: a run that ended before it is never there."""
        with self.db.read() as conn:
            if conn.execute("SELECT 1 FROM lesson_switch").fetchone() is not None:
                return
        with self.db.write() as conn:
            conn.execute("INSERT INTO lesson_switch (id, first_on) VALUES (1, ?) ON CONFLICT DO NOTHING", (float(self.clock()),))

    def note_unassigned(self, conn: sqlite3.Connection) -> None:
        """A step starts with no assignment, because storing it failed: counted inside the transaction that starts it. Lessons
        are on then, so where that was never noted, it is now."""
        conn.execute(
            "INSERT INTO lesson_switch (id, first_on, unassigned) VALUES (1, ?, 1)"
            " ON CONFLICT (id) DO UPDATE SET unassigned = unassigned + 1",
            (float(self.clock()),),
        )

    # ── An attempt, from the press to its end ──

    def reflect(self, action: ReflectAction) -> Pressed:
        """Start an attempt to read a run. While one runs, every press gets that one and starts nothing."""
        with self.db.read() as conn:
            context = self._context(conn, _ended_run(conn, action["run"]))
        with self.db.write() as conn:
            found = _ended_run(conn, action["run"])
            run = found.wire(*context)
            if run["reflection"] is not None and run["reflection"]["state"] == "running":
                return Pressed(run, replayed=True)
            if run["rev"] != action["if_rev"]:
                raise LessonRefused("stale_rev", "the run has changed since that rev", {"run": run})
            if not can_reflect(run["reflection"]):
                raise LessonRefused("bad_transition", "this run was read already")
            self._begin(conn, run["rev"] + 1, run_id=run["run"])
            return Pressed(_ended_run(conn, run["run"]).wire(*context), replayed=False)

    def reflect_problem(self, action: ReflectProblemAction) -> ProblemPressed:
        """The same of a problem, for the repository that the press names."""
        with self.db.write() as conn:
            found = _problem(conn, action["problem"])
            if found is None:
                raise LessonRefused("unknown_problem", "no such finding")
            if found["reflection"] is not None and found["reflection"]["state"] == "running":
                return ProblemPressed(found, replayed=True)
            if found["reports"] < LESSON_PROBLEM_REPORTS:
                raise LessonRefused(
                    "too_few_reports", f"a lesson is made from a problem with {LESSON_PROBLEM_REPORTS} reports or more"
                )
            if found["rev"] != action["if_rev"]:
                raise LessonRefused("stale_rev", "the problem has changed since that rev", {"problem": found})
            if not can_reflect(found["reflection"]):
                raise LessonRefused("bad_transition", "this problem was read already")
            # Of the finding it is stored on, not of what is shown: an attempt of another one in it may have a higher number.
            newest = conn.execute(
                "SELECT COALESCE(MAX(attempt), 0) FROM lesson_reflections WHERE problem = ?", (found["problem"],)
            ).fetchone()[0]
            attempt = max(newest, found["rev"]) + 1
            self._begin(conn, attempt, problem=found["problem"], repository=action["repository"])
            pressed = _problem(conn, found["problem"])
            assert pressed is not None
            return ProblemPressed(pressed, replayed=False)

    def _begin(self, conn: sqlite3.Connection, attempt: int, **subject: str) -> None:
        now = self._now()
        _insert(conn, "lesson_reflections", **subject, attempt=attempt, state="running", started_at=now, bytes=ATTEMPT_ROOM_BYTES)
        self._hold_room(conn)

    def sending(self, subject: str, attempt: int, packet_digest: str) -> Attempt:
        """Its reader is up, and may read the packet of this digest. Go on only on `changed: True`: anything else is an attempt
        that is over, or one that somebody already sent."""
        _need(REVIEW_DIGEST_RE.fullmatch(packet_digest) is not None, "a packet is named by its sha256 digest")
        with self.db.write() as conn:
            changed = conn.execute(
                "UPDATE lesson_reflections SET packet_digest = ?, sent_at = ?"
                f" WHERE {_of(subject)} = ? AND attempt = ? AND state = 'running' AND sent_at IS NULL",
                (packet_digest, self._now(), subject, attempt),
            ).rowcount
            return Attempt(_attempt(conn, subject, attempt), changed=changed == 1)

    def settle(self, subject: str, attempt: int, end: Answered | Unanswered) -> Attempt:
        """Close the attempt. What comes for one that is over is dropped whole."""
        with self.db.write() as conn:
            return self._settle(conn, _attempt(conn, subject, attempt), end)

    def recover(self) -> tuple[Reflection, ...]:
        """End every attempt a stopped bridge left running, and say which. For a starting bridge, before it takes a press: it
        alone knows that nothing of these runs any more. Called again, it finds nothing."""
        with self.db.write() as conn:
            rows = conn.execute(f"SELECT {_ATTEMPT} FROM lesson_reflections WHERE state = 'running' ORDER BY seq").fetchall()
            return tuple(self._settle(conn, _reflection(row), Unanswered("interrupted")).reflection for row in rows)

    def import_kept(self, kept: KeptBefore) -> Imported:
        """Store a lesson of the backtest, kept now, with the attempt that drafted it. Imported before: what is there, whatever
        was decided about it since."""
        answer, repository = kept["answer"], kept["repository"]
        _need("lesson" in answer, "only a lesson is imported")
        with self.db.write() as conn:
            row = conn.execute(f"SELECT {_ATTEMPT} FROM lesson_reflections WHERE run_id = ?", (kept["run"],)).fetchone()
            if row is not None and row["packet_digest"] == kept["packet_digest"] and row["state"] == "lesson":
                return Imported(_reflection(row), *_whole(conn, [_lesson(conn, row["lesson"])]))
            if _ended_runs(conn, kept["run"]):
                raise LessonRefused("bad_transition", "that run ended after lessons were first on: it is read with a press")
            _need(row is None, "another attempt to read that run is stored")
            of_run = "SELECT 1 FROM lead_runs WHERE id = ? AND repo = ? AND state = 'ended'"
            if conn.execute(of_run, (kept["run"], repository)).fetchone() is None:
                raise LessonRefused("unknown_run", "no finished run of that repository")
            check_answer(answer, self._packet(conn, kept["run"], repository, kept["evidence"]))
            draft = self._draft(conn, kept["run"], repository, 1, answer, kept["evidence"], kept["ended_at"])
            reflection = Reflection(
                run=kept["run"],
                attempt=1,
                state="lesson",
                reason=None,
                said=None,
                lesson=draft["id"],
                packet_digest=kept["packet_digest"],
                started_at=kept["started_at"],
                sent_at=kept["sent_at"],
                ended_at=kept["ended_at"],
                usage=kept["usage"],
            )
            columns = {name: value for name, value in reflection.items() if name not in ("run", "usage")}
            _insert(
                conn,
                "lesson_reflections",
                run_id=kept["run"],
                **columns,
                usage=compact_json(kept["usage"]),
                bytes=_size(reflection),
            )
            self._hold_room(conn)
            kept_now = self._decide(conn, draft, KeepAction(action="keep", id=draft["id"], if_rev=1))
            return Imported(reflection, *_whole(conn, [kept_now]))

    # ── The operator's decisions, and a worker's report ──

    def decide(self, action: KeepAction | DecideAction | AppliedAction, by: Mapping[str, str] | None = None) -> Stored:
        """Record a decision, if the lesson is still at the rev it was read at. It is the operator's, or an `applied` of the session `by`."""
        with self.db.write() as conn:
            return self.decide_in(conn, action, by)

    def decide_in(
        self,
        conn: sqlite3.Connection,
        action: KeepAction | DecideAction | AppliedAction,
        by: Mapping[str, str] | None = None,
    ) -> Stored:
        """A decision in the same transaction as the fix job check (fixes/finishes.py)."""
        found = _lesson(conn, action["id"])
        if found["rev"] != action["if_rev"]:
            (now,) = _whole(conn, [found])
            raise LessonRefused("stale_rev", "the lesson has changed since that rev", {"lesson": now})
        (decided,) = _whole(conn, [self._decide(conn, found, action, by)])
        return decided

    def wrong(self, said: Wrong, run_id: str, step_id: str) -> Reported:
        """Record that a lesson is wrong, from a step that was given it. The same words from the same step are one report."""
        with self.db.write() as conn:
            row = self._assigned(conn, run_id, step_id)
            if row is None or row["arm"] != "given" or said["lesson"] not in (given["id"] for given in row["lessons"]):
                raise LessonRefused("not_assigned", "this step was given no such lesson")
            found = _lesson(conn, said["lesson"])
            digest = digest_of(said["reason"])
            before = conn.execute(
                "SELECT rev FROM lesson_entries WHERE lesson = ? AND run_id = ? AND step_id = ? AND digest = ?",
                (found["seq"], run_id, step_id, digest),
            ).fetchone()
            if before is not None:
                return Reported(found["id"], before["rev"], replayed=True)
            to = next_state(found["state"], "wrong")
            if to is None:
                raise LessonRefused("bad_transition", "a report does not apply to its state")
            if found["reports"] >= LESSON_WRONG_MAX:
                raise LessonRefused("full", f"this lesson holds {LESSON_WRONG_MAX} reports, the most it may")
            at = self._now()
            report = WrongReport(run=run_id, step=step_id, reason=said["reason"], at=at)
            entry = {
                "kind": "reported",
                "run": run_id,
                "step": step_id,
                "reason": said["reason"],
                "from": found["state"],
                "to": to,
            }
            head = {"state": to, "reports": found["reports"] + 1, "wrong": compact_json(report)}
            stored = self._append(conn, found, entry, at, head, report=(run_id, step_id, digest))
            self._hold_room(conn)
            return Reported(stored["id"], stored["rev"], replayed=False)

    # ── What a step is given ──

    def given_now(self, conn: sqlite3.Connection, repository: str) -> list[match.ScopedLesson]:
        """The lessons a step of `repository` may be given now: kept, and not expired."""
        rows = conn.execute(
            "SELECT id, created_at, words FROM lessons WHERE repository = ? AND state = 'kept' AND expires_at > ?",
            (repository, self._now()),
        )
        return [
            match.ScopedLesson(id=row["id"], repository=repository, at=row["created_at"], scope=json.loads(row["words"])["scope"])
            for row in rows
        ]

    @staticmethod
    def arms_since(conn: sqlite3.Connection, repository: str, block: int) -> list[str]:
        """The arms of the repository's matching steps since the last whole `block` of them, the newest first."""
        matching = "FROM lesson_assignments WHERE repository = ? AND arm <> 'no_match'"
        count = conn.execute(f"SELECT COUNT(*) {matching}", (repository,)).fetchone()[0]
        rows = conn.execute(f"SELECT arm {matching} ORDER BY seq DESC LIMIT ?", (repository, count % block))
        return [row["arm"] for row in rows]

    def assign(self, conn: sqlite3.Connection, step: Chosen) -> Assignment:
        """Store a step's arm, inside the transaction that starts it. The first one stays, whatever is chosen later."""
        before = self._assigned(conn, step["run"], step["step"])
        if before is not None:
            return before
        _need(len(step["lessons"]) <= LESSON_ASSIGNED_MAX, f"a step is given at most {LESSON_ASSIGNED_MAX} lessons")
        at = self._now()
        lessons = []
        for chosen in step["lessons"]:
            found = _lesson(conn, chosen["id"])
            _need(found["repository"] == step["repository"], "a lesson stays in its own repository")
            _need(standing(found["state"], found["expires_at"], at) == "kept", "only a kept lesson is given")
            lessons.append({"id": found["id"], "rev": found["rev"], "match": chosen["match"]})
        columns = {
            "title": title_line(step["title"], step["step"]),
            "repository": step["repository"],
            "at": at,
            "arm": step["arm"],
            "lessons": compact_json(lessons),
        }
        size = _size({"run": step["run"], "step": step["step"], **columns, "lessons": lessons, "read_at": at})
        _insert(conn, "lesson_assignments", run_id=step["run"], step_id=step["step"], **columns, bytes=size)
        self._hold_room(conn)
        stored = self._assigned(conn, step["run"], step["step"])
        assert stored is not None
        return stored

    def brief(self, run_id: str, step_id: str) -> list[Known]:
        """The lessons a step's brief shows: its own, in the words of the rev it was given, but for those retired since. The
        first time there are any, that is noted."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            row = self._assigned(conn, run_id, step_id)
            if row is None or row["arm"] != "given":
                return []
            shown = []
            for given in row["lessons"]:
                found = _lesson(conn, given["id"])
                if found["state"] != "retired":
                    words = self._words_at(conn, found["seq"], given["rev"])
                    shown.append(Known(id=found["id"], cue=words["cue"], lesson=words["lesson"]))
        if shown and row["read_at"] is None:
            with self.db.write() as conn:
                conn.execute(
                    "UPDATE lesson_assignments SET read_at = ? WHERE run_id = ? AND step_id = ? AND read_at IS NULL",
                    (self._now(), run_id, step_id),
                )
        return shown

    @classmethod
    def given_to(cls, conn: sqlite3.Connection, session: str, lineage: str) -> list[Known]:
        """What the steps of this session were given, in the words of the rev each was given: retired ones too, and those of a step
        that is closed. A step whose worker is not known by lineage yet is the session's by name while it is open, as in
        `lead/runs.py` `worker_step`."""
        rows = conn.execute(
            "SELECT a.lessons FROM lead_steps s JOIN lesson_assignments a ON a.run_id = s.run_id AND a.step_id = s.step_id"
            " WHERE a.arm = 'given' AND (s.worker_lineage = ? OR"
            " (s.worker_lineage IS NULL AND s.worker_session = ? AND s.state NOT IN ('closed', 'abandoned')))",
            (lineage, session),
        ).fetchall()
        told = []
        for given in (lesson for row in rows for lesson in json.loads(row["lessons"])):
            words = cls._words_at(conn, _lesson(conn, given["id"])["seq"], given["rev"])
            told.append(Known(id=given["id"], cue=words["cue"], lesson=words["lesson"]))
        return told

    # ── Reads ──

    def known(self, repository: str) -> list[Known]:
        """Every lesson of one repository, dropped ones too: what its next packet names, so that a lesson is recognized and not
        written again. How many of them a packet takes is the caller's to bound, from the first one on. So those that became code
        come first, whatever their age: one that no reflection is told of could never be seen to come back. Then the newest."""
        with self.db.read() as conn:
            return _known(conn, repository)

    def ever_known(self, repository: str) -> list[Known]:
        """Every lesson of one repository in each of its wordings, the drafts too. A step was given the words of its day, and a lesson that
        was reworded since is still what its worker read."""
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT l.id, e.entry FROM lessons l JOIN lesson_entries e ON e.lesson = l.seq WHERE l.repository = ? ORDER BY l.seq, e.rev",
                (repository,),
            ).fetchall()
        said = [(row["id"], json.loads(row["entry"]).get("words")) for row in rows]
        return [Known(id=lesson_id, cue=words["cue"], lesson=words["lesson"]) for lesson_id, words in said if words is not None]

    def page(self, read: PageRead) -> dict[str, Any]:
        """Newest first by `seq`, which a lesson keeps for good. `state` is a standing: `kept` leaves the expired ones out. Or it is
        `applied`: those of the retired ones that became code."""
        state, now = read.get("state"), self._now()
        among, held = where(
            ("state = ?", {"expired": "kept", "applied": "retired"}.get(state or "", state)),
            (f"{_APPLIED} = ?", 1 if state == "applied" else None),
            ("expires_at > ?", now if state == "kept" else None),
            ("expires_at <= ?", now if state == "expired" else None),
            ("seq < ?", read.get("before")),
        )
        with self.db.read() as conn:
            conn.execute("BEGIN")
            rows = conn.execute(f"SELECT * FROM lessons{among} ORDER BY seq DESC LIMIT ?", (*held, read["limit"] + 1)).fetchall()
            unassigned = conn.execute("SELECT COALESCE(SUM(unassigned), 0) FROM lesson_switch").fetchone()[0]
            lessons = _whole(conn, [_stored(row) for row in rows[: read["limit"]]])
        more = len(rows) > read["limit"]
        return {"lessons": lessons, "next_before": lessons[-1]["seq"] if more else None, "unassigned": unassigned}

    def repositories(self) -> list[str]:
        """Every repository with a lesson, or with a step that lessons were chosen for: the one with the newest such step first."""
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT repository FROM (SELECT repository, seq, 1 AS step FROM lesson_assignments"
                " UNION ALL SELECT repository, seq, 0 FROM lessons)"
                " GROUP BY repository ORDER BY MAX(step) DESC, MAX(CASE WHEN step THEN seq END) DESC, MAX(seq) DESC"
            ).fetchall()
        return [row["repository"] for row in rows]

    def runs(self, read: RunsRead) -> dict[str, Any]:
        """The runs that wait to be read, or all that are there, newest first, each with whether it had friction."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            runs = _ended_runs(conn)
            if "before_run" in read:
                at = next((place for place, run in enumerate(runs) if run.run == read["before_run"]), None)
                if at is None:
                    raise LessonRefused("unknown_run", "no finished run that lessons can be read from")
                runs = runs[at + 1 :]
            if read["runs"] == "waiting":
                runs = [run for run in runs if run_listed(run.reflection)]
            shown = runs[: read["limit"]]
            page = [run.wire(*self._context(conn, run)) for run in shown]
        return {"runs": page, "next_before_run": shown[-1].run if len(runs) > len(shown) else None}

    def ended(self, run_id: str) -> Run:
        """One finished run, as its page has it. Raises LessonRefused."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            run = _ended_run(conn, run_id)
            return run.wire(*self._context(conn, run))

    def took_part(self, run_id: str, lineages: Sequence[str]) -> bool:
        """Whether a session with one of these lineages led this run or worked on a step of it."""
        among = compact_json(list(lineages))
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT 1 FROM lead_runs WHERE id = ? AND lead_identity IN (SELECT value FROM json_each(?))"
                " UNION SELECT 1 FROM lead_steps WHERE run_id = ? AND worker_lineage IN (SELECT value FROM json_each(?))",
                (run_id, among, run_id, among),
            ).fetchone()
        return row is not None

    def detail(self, read: DetailRead) -> dict[str, Any]:
        """One lesson with a page of its history, newest first, and the newest steps that got it or went without."""
        with self.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file: no entry newer than the lesson beside it
            row = conn.execute("SELECT * FROM lessons WHERE id = ?", (read["id"],)).fetchone()
            if row is None:
                nothing: dict[str, Any] = {"lesson": None, "source": None, "history": [], "next_before": None}
                return {**nothing, "assignments": [], "given": 0, "held_out": 0}
            (lesson,) = _whole(conn, [_stored(row)])
            history = _history(conn, row["seq"], read.get("before", row["rev"] + 1), LESSON_HISTORY_PAGE + 1)
            about = (row["repository"], row["id"])
            arms: dict[str, int] = {arm: n for arm, n in conn.execute(f"SELECT arm, COUNT(*) {_NAMING} GROUP BY arm", about)}
            assigned = conn.execute(
                f"SELECT {_ASSIGNED} {_NAMING} ORDER BY seq DESC LIMIT ?", (*about, LESSON_ASSIGNMENTS_SHOWN)
            ).fetchall()
        shown = history[:LESSON_HISTORY_PAGE]
        return {
            "lesson": lesson,
            "source": json.loads(row["made"])["source"],
            "history": shown,
            "next_before": shown[-1]["rev"] if len(history) > len(shown) else None,
            "assignments": [_assignment(one) for one in assigned],
            "given": arms.get("given", 0),
            "held_out": arms.get("held_out", 0),
        }

    def problem(self, read: ProblemRead) -> dict[str, Any]:
        """How the reading of a problem stands."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            return {"problem": _problem(conn, read["problem"])}

    def preview(self, read: PreviewRead) -> dict[str, Any]:
        """Which past steps of its repository a lesson fits, with its own scope or with the one asked about. A past step is a
        change step that was started, the newest start first."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            found = _lesson(conn, read["preview"])
            steps = conn.execute(
                "SELECT s.run_id, s.step_id, s.title, s.brief FROM lead_steps s JOIN lead_runs l ON l.id = s.run_id"
                " WHERE l.repo = ? AND s.kind = 'change' AND s.spawned_at IS NOT NULL"
                " ORDER BY s.spawned_at DESC, s.run_id DESC, s.ord DESC LIMIT ?",
                (found["repository"], LESSON_PREVIEW_STEPS),
            ).fetchall()
        tried = match.ScopedLesson(
            id=found["id"], repository=found["repository"], at=found["at"], scope=read.get("scope", found["scope"])
        )
        fits = [
            {
                "run": step["run_id"],
                "step": step["step_id"],
                "title": title_line(step["title"], step["step_id"]),
                "match": match.matched(fit),
            }
            for step in steps
            if (fit := match.matches(tried, match.step_facts(dict(step), found["repository"]))) is not None
        ]
        return {"steps": len(steps), "matched": len(fits), "shown": fits[:LESSON_PREVIEW_SHOWN]}

    def counts(self) -> Counts:
        """How many wait for the operator, and how many of those pressed are not over."""
        now = self._now()
        with self.db.read() as conn:
            conn.execute("BEGIN")
            runs = _ended_runs(conn)
            drafts, paused, expired = conn.execute(
                "SELECT COALESCE(SUM(state = 'draft'), 0), COALESCE(SUM(state = 'paused'), 0),"
                " COALESCE(SUM(state = 'kept' AND expires_at <= ?), 0) FROM lessons",
                (now,),
            ).fetchone()
        waiting = [run for run in runs if run_waits(run.reflection)]
        pressed = [run.reflection for run in runs if run.reflection is not None and run.reflection["state"] == "running"]
        oldest = waiting[-1].ended_at if waiting else None
        return Counts(
            waiting=len(waiting),
            oldest_waiting_at=oldest,
            drafts=drafts,
            paused=paused,
            expired=expired,
            stopped=sum(run_stopped(run.reflection) for run in waiting),
            queued=sum(attempt["sent_at"] is None for attempt in pressed),
            reading=sum(attempt["sent_at"] is not None for attempt in pressed),
        )

    # ── Inside the caller's transaction ──

    def _context(self, conn: sqlite3.Connection, run: _Ended) -> tuple[bool, RunContext]:
        if run.run in self._contexts:
            return self._contexts[run.run]
        record = outcome.read_run(conn, self.run_root, run.run)
        row = conn.execute("SELECT lead_session, report FROM lead_runs WHERE id = ?", (run.run,)).fetchone()
        merges = [event["detail"].get("pr") for event in record.events if event["kind"] == "merged"]
        context: RunContext = {
            "steps": len(record.steps),
            "merges": len(merges),
            "questions": record.questions,
            "failed_checks": record.failed_checks,
        }
        if len(merges) == 1 and isinstance(merges[0], str) and is_link(merges[0]):
            context["merged_pr"] = merges[0]
        ended: dict = next((e["detail"] for e in record.events if e["kind"] == "ended"), {})
        session = title_line(row["lead_session"] or "", "")
        if session:
            context["lead_session"] = session
        name = ended.get("lead_name")
        if isinstance(name, str) and name:
            context["lead_name"] = title_line(name, session or run.run)
        elif is_generated(session) and (slug := title_slug(title_line(run.title, ""))):
            # Older runs did not save the label. Today's occupant may have an unrelated name.
            context["lead_name"] = slug
            context["inferred"] = True
        if report := title_line(row["report"] or "", "", LESSON_EXCERPT_MAX):
            context["report"] = report
        elif record.steps:
            first = record.steps[0]
            context["first_step"] = title_line(first["title"], first["step_id"])
        self._contexts[run.run] = outcome.has_friction(record), context
        return self._contexts[run.run]

    @staticmethod
    def _assigned(conn: sqlite3.Connection, run_id: str, step_id: str) -> Assignment | None:
        sql = f"SELECT {_ASSIGNED} FROM lesson_assignments WHERE run_id = ? AND step_id = ?"
        row = conn.execute(sql, (run_id, step_id)).fetchone()
        return _assignment(row) if row is not None else None

    @staticmethod
    def _words_at(conn: sqlite3.Connection, seq: int, rev: int) -> Words:
        """What a lesson said at `rev`: the words of the newest entry up to it that sets them. The draft always does."""
        entries = conn.execute("SELECT entry FROM lesson_entries WHERE lesson = ? AND rev <= ? ORDER BY rev DESC", (seq, rev))
        return next(words for row in entries if (words := json.loads(row["entry"]).get("words")) is not None)

    @staticmethod
    def _packet(conn: sqlite3.Connection, subject: str, repository: str, evidence: Iterable[Evidence]) -> AnyPacket:
        """What an answer is held to: the evidence it had, and every lesson of its repository."""
        known = _known(conn, repository)
        return Packet(run=subject, repository=repository, steps=[], evidence=list(evidence), omissions=[], known=known)

    def _settle(self, conn: sqlite3.Connection, before: Reflection, end: Answered | Unanswered) -> Attempt:
        if before["state"] != "running":
            return Attempt(before, changed=False)
        subject, at, sent = _subject(before), self._now(), before["sent_at"] is not None
        after = Reflection(**{**before, "ended_at": at, "usage": dict(end.usage) if end.usage is not None else None})
        room = ATTEMPT_ROOM_BYTES
        if isinstance(end, Unanswered):
            when = LESSON_FAILED_REASONS.get(end.reason, "before")
            _need(when != ("before" if sent else "after"), f"{end.reason} is known {when} sending")
            _need(sent or end.usage is None, "what was never sent used nothing")
            after["state"] = "none" if end.reason == "no_friction" else "failed"
            after["reason"] = end.reason
        else:
            _need(sent, "an answer comes after sending")
            of_problem = "SELECT repository FROM lesson_reflections WHERE problem = ? AND attempt = ?"
            row = (
                conn.execute(of_problem, (subject, before["attempt"])).fetchone()
                if "problem" in before
                else conn.execute("SELECT repo AS repository FROM lead_runs WHERE id = ?", (subject,)).fetchone()
            )
            repository = row["repository"]
            answer = check_answer(end.answer, self._packet(conn, subject, repository, end.evidence))
            if "lesson" in answer:
                held = self._held(conn)
                drafted = self._draft(conn, subject, repository, before["attempt"], answer, end.evidence, at)
                room -= self._held(conn) - held
                after["state"], after["lesson"] = "lesson", drafted["id"]
            elif "same_as" in answer:
                if "problem" not in before:  # `again` counts runs: what a problem taught again is read (`_whole`)
                    conn.execute("UPDATE lessons SET again = again + 1 WHERE id = ?", (answer["same_as"],))
                after["state"], after["lesson"] = "same_as", answer["same_as"]
            else:
                after["state"], after["reason"], after["said"] = "none", "nothing_new", answer["none"]["reason"]
        size = _size(after)
        _need(size <= room, "an attempt ends with more than was kept for it")
        conn.execute(
            "UPDATE lesson_reflections SET state = ?, reason = ?, said = ?, lesson = ?, ended_at = ?, usage = ?, bytes = ?"
            f" WHERE {_of(subject)} = ? AND attempt = ?",
            (
                *(after["state"], after["reason"], after["said"], after["lesson"], at, _json(after["usage"]), size),
                *(subject, after["attempt"]),
            ),
        )
        return Attempt(after, changed=True)

    def _draft(
        self,
        conn: sqlite3.Connection,
        subject: str,
        repository: str,
        attempt: int,
        answer: Answer,
        evidence: Iterable[Evidence],
        at: int,
    ) -> Stored:
        """The lesson of a checked answer, with what was tried and the start of each text that either cites."""
        drafted = answer["lesson"]
        names = {name for row in answer["tried"] for name in row["evidence"]} | set(drafted["evidence"])
        source = Source(attempt=attempt, tried=answer["tried"], cited=[cited(item) for item in evidence if item["id"] in names])
        made = {
            "evidence": drafted["evidence"],
            "confidence": drafted["confidence"],
            "why": drafted["why"],
            "source": source,
        }
        words = Words(cue=drafted["cue"], lesson=drafted["lesson"], scope=drafted["scope"])
        lesson_id = self.new_id()
        while _find(conn, lesson_id) is not None:
            lesson_id = self.new_id()
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM lessons").fetchone()[0]
        _insert(
            conn,
            "lessons",
            seq=seq,
            id=lesson_id,
            repository=repository,
            **{_of(subject): subject},
            state="draft",
            rev=1,
            words=compact_json(words),
            created_at=at,
            updated_at=at,
            made=compact_json(made),
            bytes=_size(made),
        )
        self._enter(conn, seq, 1, at, {"kind": "drafted", "words": words})
        return _lesson(conn, lesson_id)

    def _decide(
        self,
        conn: sqlite3.Connection,
        found: Stored,
        action: KeepAction | DecideAction | AppliedAction,
        by: Mapping[str, str] | None = None,
    ) -> Stored:
        decision, state = action["action"], found["state"]
        again = state == "retired" and applied_again(_whole(conn, [found])[0], decision)
        if again:
            state = self._last_advice(conn, found["seq"])
        to = next_state(state, decision)
        if to is None:
            raise LessonRefused("bad_transition", "that decision does not apply to its state")
        words = None
        if decision == "keep":
            try:
                words = edited(_words(found), cast(KeepAction, action))
            except LessonInvalid as invalid:
                raise LessonRefused("invalid", str(invalid)) from None
        at = self._now()
        expires_at = date_after(found["state"], found["expires_at"], decision, at)
        entry = {
            "kind": "decided",
            "decision": decision,
            "from": state,
            "to": to,
            "reason": action.get("reason"),
            "words": words,
            "expires_at": expires_at,
            **({"link": cast(AppliedAction, action)["link"]} if decision == "applied" else {}),
            **({"again": True} if again else {}),
            **({"by": dict(by)} if by is not None else {}),
        }
        head = {"state": to, "expires_at": expires_at, "words": compact_json(words or _words(found))}
        stored = self._append(conn, found, entry, at, head)
        self._hold_room(conn, deciding=True)
        return stored

    @staticmethod
    def _last_advice(conn: sqlite3.Connection, seq: int) -> str:
        """The state an applied lesson was in when it was advice: what its newest `applied` took it from."""
        applied = "json_extract(entry, '$.decision') = 'applied' ORDER BY rev DESC LIMIT 1"
        row = conn.execute(f"SELECT json_extract(entry, '$.from') FROM lesson_entries WHERE lesson = ? AND {applied}", (seq,))
        return cast(str, row.fetchone()[0])

    @classmethod
    def _append(
        cls,
        conn: sqlite3.Connection,
        found: Stored,
        entry: Mapping[str, Any],
        at: int,
        head: Mapping[str, object],
        *,
        report: tuple[str, str, str] | None = None,
    ) -> Stored:
        """One more entry, and the head it leaves. `report`: the run, the step and the digest of a worker's words."""
        if found["rev"] >= LESSON_HISTORY_MAX:
            raise LessonRefused("full", f"this lesson's history holds {LESSON_HISTORY_MAX} entries, the most it may")
        rev = found["rev"] + 1
        cls._enter(conn, found["seq"], rev, at, entry, report)
        names = ", ".join(f"{name} = ?" for name in head)
        conn.execute(
            f"UPDATE lessons SET rev = ?, updated_at = ?, {names} WHERE seq = ?", (rev, at, *head.values(), found["seq"])
        )
        return _lesson(conn, found["id"])

    @staticmethod
    def _enter(
        conn: sqlite3.Connection,
        seq: int,
        rev: int,
        at: int,
        entry: Mapping[str, Any],
        report: tuple[str, str, str] | None = None,
    ) -> None:
        run_id, step_id, digest = report or (None, None, None)
        _insert(
            conn,
            "lesson_entries",
            lesson=seq,
            rev=rev,
            at=at,
            run_id=run_id,
            step_id=step_id,
            digest=digest,
            entry=compact_json(entry),
            bytes=_size(entry),
        )

    @staticmethod
    def _held(conn: sqlite3.Connection) -> int:
        return conn.execute(f"SELECT {_HELD}").fetchone()[0]

    @classmethod
    def _hold_room(cls, conn: sqlite3.Connection, *, deciding: bool = False) -> None:
        """Refuse the write just made, and so undo it, when the store holds more with it than it may."""
        most = LESSON_STORE_MAX_BYTES - (0 if deciding else LESSON_STORE_DECISION_BYTES)
        if cls._held(conn) > most:
            raise LessonRefused("full", "the store of lessons is full: nothing was stored or started")
        drafted = "(SELECT COUNT(*) FROM lessons) + (SELECT COUNT(*) FROM lesson_reflections WHERE state = 'running')"
        if not deciding and conn.execute(f"SELECT {drafted}").fetchone()[0] > LESSON_STORE_MAX:
            raise LessonRefused("full", f"the store holds {LESSON_STORE_MAX} lessons, the most it may")


# ── A lesson that a fix job is about ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LessonSubjects:
    """The lessons as they stand on a caller's connection, for what is stored beside them (fixes/store.py)."""

    conn: sqlite3.Connection

    def rev(self, lesson_id: str) -> int | None:
        """None: there is no such lesson."""
        found = _find(self.conn, lesson_id)
        return found["rev"] if found is not None else None

    def standings(self, lesson_ids: Iterable[str]) -> dict[str, str]:
        """Where each of these known lessons stands (`fixes.ts` `fix_lesson_standing`): its state, or its `back`."""
        found = [_lesson(self.conn, one) for one in lesson_ids]
        applied = _whole(self.conn, [lesson for lesson in found if lesson["state"] == "retired"])
        return {lesson["id"]: lesson.get("back") or lesson["state"] for lesson in (*found, *applied)}

    def repository(self, lesson_id: str) -> str | None:
        """The one it was learned in, or None: there is no such lesson."""
        found = _find(self.conn, lesson_id)
        return found["repository"] if found is not None else None

    def takes_a_claim(self, lesson_id: str) -> bool:
        """Whether a known lesson, and the store, have room for one more claim now."""
        found = _lesson(self.conn, lesson_id)
        room = LESSON_STORE_MAX_BYTES - LESSON_STORE_DECISION_BYTES - LessonStore._held(self.conn)
        return found["rev"] < LESSON_HISTORY_MAX and self._claims(found) < LESSON_CLAIMS_MAX and room >= 2 * FINDING_LINK_MAX

    def claim(self, lesson_id: str, by: Mapping[str, str], link: str, at: int) -> None:
        """The session `by` says that `link` makes it code. That moves its rev and no state, whatever that is by now."""
        found = _lesson(self.conn, lesson_id)
        if self._claims(found) >= LESSON_CLAIMS_MAX:
            raise LessonRefused("full", f"this lesson holds {LESSON_CLAIMS_MAX} claims, the most it may")
        LessonStore._append(self.conn, found, {"kind": "claimed", "by": dict(by), "link": link}, at, {"state": found["state"]})
        LessonStore._hold_room(self.conn)

    def for_a_job(self, lesson_id: str) -> dict[str, Any]:
        """A known lesson as its job's agent reads it (`fix_lesson_schema`), the newest history and steps first. That a step went
        without, and how many runs it fits, are left out."""
        (lesson,) = _whole(self.conn, [_lesson(self.conn, lesson_id)])
        made = self.conn.execute("SELECT made FROM lessons WHERE id = ?", (lesson_id,)).fetchone()["made"]
        rows = self.conn.execute(
            f"SELECT {_ASSIGNED} {_NAMING} AND arm = 'given' ORDER BY seq DESC LIMIT ?",
            (lesson["repository"], lesson_id, LESSON_ASSIGNMENTS_SHOWN),
        )
        given = [
            {**{name: step[name] for name in ("run", "step", "title", "at")}, "match": one["match"]}
            for step in map(_assignment, rows)
            for one in step["lessons"]
            if one["id"] == lesson_id
        ]
        return {
            "lesson": {name: value for name, value in lesson.items() if name != "runs"},
            "source": json.loads(made)["source"],
            "history": _history(self.conn, lesson["seq"], lesson["rev"] + 1, LESSON_HISTORY_PAGE),
            "given": given,
        }

    def reported_since(self, lesson_id: str) -> list[FindingSighting]:
        """The reports, the newest first, that the problems a known lesson was learned from got after it was applied: what its
        `came_back_problems` counts the problems of."""
        (lesson,) = _whole(self.conn, [_lesson(self.conn, lesson_id)])
        applied = lesson.get("applied")
        if applied is None or not lesson.get("came_back_problems"):
            return []
        rows = self.conn.execute(
            "SELECT problem FROM lessons WHERE id = ?1 AND problem IS NOT NULL UNION"
            " SELECT problem FROM lesson_reflections WHERE lesson = ?1 AND state = 'same_as' AND problem IS NOT NULL",
            (lesson_id,),
        ).fetchall()
        problems = FindingProblems(self.conn)
        heads = {problems.head(row["problem"]) for row in rows}
        later = [one for head in heads for one in problems.reports(head) if int(one.at) > applied["at"]]
        return sorted(later, key=lambda one: (one.at, one.finding), reverse=True)

    def _claims(self, found: Stored) -> int:
        claims = "SELECT COUNT(*) FROM lesson_entries WHERE lesson = ? AND json_extract(entry, '$.kind') = 'claimed'"
        return int(self.conn.execute(claims, (found["seq"],)).fetchone()[0])
