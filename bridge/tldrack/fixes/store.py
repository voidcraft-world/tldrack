"""The store of fix jobs: each job, every move it made, the operator's presses, and how many may work at once.

THE WIRE is `schemas/src/fixes.ts`, which owns the shapes, the rules and the why. `wire.py` is its twin here, and the behavior
is pinned by replaying `schemas/tests/fixtures/fixes-exchange.json` against this store. Requests arrive checked, and who asks
is the caller's to prove: the operator's secret, a session's pane, the switch.

ONE TRANSACTION PER WRITE. Each write reads what it depends on and changes it inside one `RackDb.write()`. So of two presses at
once, in this process or another, the second sees what the first left. The CHECKs, the unique indexes and the triggers
(`rack_db.py` V28) hold the same promises whatever this file does.

A JOB IS STARTED ONCE, as a playbook's step is (`playbooks/store.py`). `claim` moves the oldest queued job to `starting` and
commits, with a lineage made here, BEFORE its session is started. It is queued again only through `lost`, which names that
lineage. So a bridge that is killed at any moment leaves a job that says which session to look for. This file starts nothing.

A FIX AND ITS CLAIM ARE ONE WRITE. The fix is a pull request, or a commit that has landed with none (`proof` says so of a job). `ready` moves the job and adds the claim to its finding or its lesson in the same
transaction, so neither is ever there alone. A claim is taken whatever became of a lesson meanwhile, and changes no state.

AN APPLIED LESSON THAT CAME BACK IS A SUBJECT AGAIN (`lessons/store.py` `_whole` owns when). Its first job is `ready` for good, with
a pull request that was applied, so of a lesson only the newest job can hold it.

WHAT A JOB THAT FINISHES BY ITSELF NEEDS is kept beside it (`finishes.py`). Two of its facts are written here, because they belong
to these transactions: that a START asked for it, and the commit and the problem that a `ready` stood for.

WHILE LESSONS ARE OFF a press on one starts nothing (`off`). A job that was pressed before goes on: STOP is what ends it.

TEXT STAYS ON ITS ROUTE. Nothing here logs, no refusal quotes what it refused, and no text of a finding or a lesson is read.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import KW_ONLY, dataclass
from typing import Any, NamedTuple, TypedDict, cast

from tldrack.findings import (
    FindingFixClaim,
    FindingObserver,
    FindingProblems,
    FindingProducer,
    FindingRefused,
    FindingStore,
    compact_json,
)
from tldrack.fixes import wire
from tldrack.fixes.wire import (
    FIX_AT_WORK,
    FIX_LIMIT_DEFAULT,
    FIX_PULL_HOLDS,
    FIX_REFUSALS,
    FIX_UNSETTLED,
    FIXES_PAGE_DEFAULT,
)
from tldrack.lessons.store import LessonRefused, LessonSubjects
from tldrack.rack_db import RackDb, where


class FixRefused(Exception):
    """A refused request, which stored nothing: `code` is a key of FIX_REFUSALS, `reply()` the body. `more` is what the reader
    needs to decide again: the job's state, or the pull request that it named."""

    def __init__(self, code: str, message: str, more: Mapping[str, Any] | None = None) -> None:
        if code not in FIX_REFUSALS:
            raise ValueError(f"unknown refusal {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.more = dict(more or {})

    @property
    def status(self) -> int:
        return FIX_REFUSALS[self.code]

    def reply(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "error": self.message, **self.more}


class StoredJob(TypedDict):
    """The wire's `FixJob`, but `session` is the name it was started with, beside its lineage: `engine.py` says what it is
    called and does now."""

    id: str
    seq: int
    subject: str
    repository: str
    state: str
    held: str | None
    lineage: str | None
    session: str | None
    pr: str | None
    proof: str | None
    reason: str | None
    at: int
    started_at: int | None
    settled_at: int | None
    finish: dict[str, Any] | None


class Asked(NamedTuple):
    """One subject of a press: its rev as the page showed it, and the repository to work in."""

    id: str
    if_rev: int
    repository: str


class Outcome(NamedTuple):
    """What became of one subject of a press. `job`: the one it made, or the one that holds the subject."""

    subject: str
    outcome: str
    job: StoredJob | None


class Pressed(NamedTuple):
    subjects: list[Outcome]
    replayed: bool


class Claimed(NamedTuple):
    """A job to start a session for, under this lineage and this name."""

    job: str
    repository: str
    lineage: str
    session: str


class Said(NamedTuple):
    """A verb's job as it stands, and whether an earlier call had said the same."""

    job: StoredJob
    replayed: bool


class Outlook(NamedTuple):
    """What queued jobs are about, as it stands now. `over`: the jobs that were decided since FIX was pressed (`_Subjects.is_over`).
    `pulls`: of each other job whose problem was only ever seen in pull requests, those. One that the
    operator had started now waits for none."""

    over: list[str]
    pulls: dict[str, tuple[str, ...]]


class Queue(NamedTuple):
    """What the engine works from: the queued jobs, the oldest first, those that hold a session, and the limit."""

    queued: list[StoredJob]
    at_work: list[StoredJob]
    limit: int


#: Each job with its `finish`, as the wire has it: null while the operator has not asked for it. Only a `ready` job waits.
_JOB = (
    "SELECT *, (SELECT json_object('asked_at', f.asked_at, 'waits', CASE fix_jobs.state WHEN 'ready' THEN f.waits END,"
    " 'repairs', f.repairs, 'merged_at', f.merged_at,"
    " 'resolved_at', CASE WHEN f.merged_at IS NOT NULL AND f.waits IS NULL THEN f.over_at END)"
    " FROM fix_finishes f WHERE f.job = fix_jobs.seq AND f.asked_at IS NOT NULL) AS finish FROM fix_jobs"
)
#: The jobs about any of a list, as one argument of JSON.
_ABOUT = "subject IN (SELECT value FROM json_each(?))"


def _among(names: Collection[str]) -> str:
    return f"({', '.join('?' * len(names))})"


#: Why a job is held, in the two columns that keep it: the CHECK of `held` takes no word that came later (`rack_db.py` V48).
_HELD_FOR = FIX_PULL_HOLDS


def _held(reason: str | None) -> dict[str, str | None]:
    later = reason in _HELD_FOR
    return {"held": None if later else reason, "held_for": reason if later else None}


def _jobs(rows: Iterable[sqlite3.Row]) -> list[StoredJob]:
    return [_job(dict(row)) for row in rows]


def _job(row: dict[str, Any]) -> StoredJob:
    held_for = row.pop("held_for")
    del row["start_now"]  # no part of a job on the wire: what it ends is the hold
    finish = json.loads(row["finish"]) if row["finish"] is not None else None
    return cast(StoredJob, {**row, "held": row["held"] or held_for, "finish": finish})


def note_finish(conn: sqlite3.Connection, seq: int, event: str, detail: str | None, at: float, /, **columns: object) -> None:
    """Change what is known of how a job finishes, and add the line of its history. The row is made at the first."""
    conn.execute("INSERT OR IGNORE INTO fix_finishes (job) VALUES (?)", (seq,))
    set_finish(conn, seq, **columns)
    conn.execute(
        "INSERT INTO fix_finish_moves (job, n, event, detail, at) SELECT ?, COUNT(*) + 1, ?, ?, ? FROM fix_finish_moves WHERE job = ?",
        (seq, event, detail, int(at), seq),
    )


def set_finish(conn: sqlite3.Connection, seq: int, **columns: object) -> None:
    names = ", ".join(f"{name} = ?" for name in columns)
    conn.execute(f"UPDATE fix_finishes SET {names} WHERE job = ?", (*columns.values(), seq))


def _one(conn: sqlite3.Connection, column: str, value: str | None) -> StoredJob | None:
    return next(iter(_jobs(conn.execute(f"{_JOB} WHERE {column} = ?", (value,)))), None)


def known_job(conn: sqlite3.Connection, job_id: str) -> StoredJob:
    job = _one(conn, "id", job_id)
    if job is None:
        raise FixRefused("unknown_job", "no such fix job")
    return job


def _limit(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT at_once FROM fix_limit").fetchone()
    return int(row["at_once"]) if row is not None else FIX_LIMIT_DEFAULT


def _how_many(conn: sqlite3.Connection, states: Collection[str]) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM fix_jobs WHERE state IN {_among(states)}", tuple(states)).fetchone()[0])


def _about(conn: sqlite3.Connection, subjects: Sequence[str]) -> list[StoredJob]:
    """Every job about any of these, the oldest first: a problem's jobs are those about any of its findings."""
    return _jobs(conn.execute(f"{_JOB} WHERE {_ABOUT} ORDER BY seq", (compact_json(subjects),)))


class _Subjects:
    """What a job can be about, as it stands on one connection. A problem is known by any of its findings, and a lesson is alone."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn, self.problems, self.lessons = conn, FindingProblems(conn), LessonSubjects(conn)

    def head(self, subject: str) -> str:
        return subject if wire.fix_is_lesson(subject) else self.problems.head(subject)

    def ids(self, subject: str) -> list[str]:
        return [subject] if wire.fix_is_lesson(subject) else self.problems.ids(subject)

    def rev(self, subject: str) -> int | None:
        """None: there is no such subject."""
        return self._of(subject).rev(subject)

    def standings(self, subjects: Collection[str]) -> dict[str, str]:
        """Of known subjects: where the problem of each stands, or the lesson."""
        problems = {one: self.problems.standing(one) for one in subjects if not wire.fix_is_lesson(one)}
        return {**problems, **self.lessons.standings([one for one in subjects if one not in problems])}

    def can_start(self, subject: str) -> bool:
        """Whether a job about a known subject still has something to do."""
        return wire.fix_can_start(self.standings([subject])[subject])

    def is_over(self, job: StoredJob) -> bool:
        """Whether a job that is queued is to get no session: its subject has nothing left to do, or LATER put its problem aside since
        FIX was pressed. FIX can be pressed on a problem that is put aside, and then it starts. This is asked at every look, so a
        LATER holds whatever came between it and the job: a start that was under way and failed, or a bridge that stopped."""
        subject = job["subject"]
        if not self.can_start(subject):
            return True
        if wire.fix_is_lesson(subject) or self.problems.state(subject) != "deferred":
            return False
        return self.problems.deferred_since(subject, _pressed_at_rev(self._conn, job), job["at"])

    def takes_a_claim(self, subject: str) -> bool:
        return self._of(subject).takes_a_claim(subject)

    def _of(self, subject: str) -> FindingProblems | LessonSubjects:
        return self.lessons if wire.fix_is_lesson(subject) else self.problems


def _pressed_at_rev(conn: sqlite3.Connection, job: StoredJob) -> int:
    """The rev that the subject of a job had when FIX was pressed: the press that made the job names it, and was refused otherwise."""
    (rev,) = conn.execute(
        "SELECT json_extract(asked.value, '$[1]') FROM fix_presses p, json_each(p.made) made,"
        " json_each(CASE json_type(p.body) WHEN 'object' THEN json_extract(p.body, '$.subjects') ELSE p.body END) asked"
        " WHERE json_extract(made.value, '$[1]') = 'queued' AND json_extract(made.value, '$[2]') = ?"
        " AND json_extract(asked.value, '$[0]') = ?",
        (job["id"], job["subject"]),
    ).fetchone()
    return int(rev)


def problem_revs(conn: sqlite3.Connection, subject: str) -> dict[str, int]:
    """Every finding of a problem and its rev: whether anything of the problem moved since."""
    return FindingProblems(conn).revs(subject)


def _new_id() -> str:
    return f"FIX-{secrets.token_hex(4)}"


def _new_lineage() -> str:
    return str(uuid.uuid4())


@dataclass(frozen=True)
class FixStore:
    """Fix jobs in rack.sqlite. `name_of` gives the session of a job its name before it is started: the worktree plugin's
    (`worktrees.py` `session_name`). `lessons_on`: whether LEAD lessons are switched on."""

    db: RackDb
    name_of: Callable[[str], str]
    _: KW_ONLY
    clock: Callable[[], float] = time.time
    new_id: Callable[[], str] = _new_id
    new_lineage: Callable[[], str] = _new_lineage
    lessons_on: Callable[[], bool] = lambda: False

    def _now(self) -> int:
        return int(self.clock())

    # ── The operator's presses ──

    def start(self, press: str, asked: Sequence[Asked], repositories: Collection[str], *, finish: bool = False) -> Pressed:
        """Queue a job for each subject that can have one. `repositories`: the keys of those that are served now. The same
        press again starts nothing, and answers with each job as it stands. `finish`: each job it makes merges and resolves by
        itself. A job that was there before is left as it was."""
        subjects_asked = [list(one) for one in asked]
        body = compact_json({"finish": True, "subjects": subjects_asked} if finish else subjects_asked)
        with self.db.write() as conn:
            before = conn.execute("SELECT body, made FROM fix_presses WHERE press = ?", (press,)).fetchone()
            if before is not None:
                if before["body"] != body:
                    raise FixRefused("press_conflict", "this press already carried another body")
                made = json.loads(before["made"])
                return Pressed([Outcome(subject, said, self._as_it_stands(conn, job)) for subject, said, job in made], True)
            subjects = _Subjects(conn)
            outcomes = [self._start_one(conn, subjects, one, repositories, finish) for one in asked]
            if any(one.outcome == "queued" for one in outcomes):
                made = [[one.subject, one.outcome, one.job["id"] if one.job is not None else None] for one in outcomes]
                conn.execute(
                    "INSERT INTO fix_presses (press, at, body, made) VALUES (?, ?, ?, ?)",
                    (press, self._now(), body, compact_json(made)),
                )
            return Pressed(outcomes, False)

    def stop(self, job_id: str) -> StoredJob:
        """Stop one job, whose session is left open. One that is stopped already stays so."""
        with self.db.write() as conn:
            job = known_job(conn, job_id)
            if job["state"] != "stopped" and self._move(conn, job, "stop") is None:
                raise FixRefused("bad_state", "a fix job that is over cannot be stopped", {"state": job["state"]})
            return known_job(conn, job_id)

    def stop_queued(self) -> int:
        """Stop every queued job, and none that is at work. How many."""
        with self.db.write() as conn:
            return self._stop_each(conn, _jobs(conn.execute(f"{_JOB} WHERE state = 'queued' ORDER BY seq")))

    def start_now(self, job_id: str) -> StoredJob:
        """Have a queued job wait for no pull request, for good (`outlook`). What else holds it still does. One that has started stays
        as it is."""
        with self.db.write() as conn:
            job = known_job(conn, job_id)
            if job["state"] not in (*FIX_UNSETTLED, "ready"):
                raise FixRefused("bad_state", "a fix job that is over cannot be started", {"state": job["state"]})
            if job["state"] == "queued":
                held = _held(None if job["held"] in FIX_PULL_HOLDS else job["held"])
                conn.execute(
                    "UPDATE fix_jobs SET start_now = COALESCE(start_now, ?), held = ?, held_for = ? WHERE seq = ?",
                    (self.clock(), held["held"], held["held_for"], job["seq"]),
                )
            return known_job(conn, job_id)

    def decided(self, finding: str) -> int:
        """The operator has decided about a finding, and that is stored. Stop the queued jobs of its problem that are over with it, as
        `let_go` would at the next look. One that has started is left to STOP. How many."""
        with self.db.write() as conn:
            subjects = _Subjects(conn)
            queued = [job for job in _about(conn, subjects.ids(finding)) if job["state"] == "queued"]
            return self._stop_each(conn, [job for job in queued if subjects.is_over(job)])

    def set_limit(self, limit: int) -> int:
        """How many jobs are at work at once, from now on. A lower one stops nothing."""
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO fix_limit (one, at_once) VALUES (1, ?) ON CONFLICT (one) DO UPDATE SET at_once = excluded.at_once",
                (limit,),
            )
        return limit

    # ── The engine's moves ──

    def queue(self) -> Queue:
        with self.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file
            jobs = _jobs(conn.execute(f"{_JOB} WHERE state IN {_among(FIX_UNSETTLED)} ORDER BY seq", FIX_UNSETTLED))
            limit = _limit(conn)
        return Queue([job for job in jobs if job["state"] == "queued"], [job for job in jobs if job["state"] != "queued"], limit)

    def outlook(self, queued: Sequence[StoredJob]) -> Outlook:
        """What these queued jobs are about now: a job can be held for days, and its problem decided meanwhile."""
        if not queued:
            return Outlook([], {})
        with self.db.read() as conn:
            conn.execute("BEGIN")
            subjects = _Subjects(conn)
            over = [job["id"] for job in queued if subjects.is_over(job)]
            problems = [job for job in queued if job["id"] not in over and not wire.fix_is_lesson(job["subject"])]
            at_once = {
                row["id"] for row in conn.execute("SELECT id FROM fix_jobs WHERE state = 'queued' AND start_now IS NOT NULL")
            }
            pulls = {job["id"]: subjects.problems.pulls(job["subject"]) for job in problems if job["id"] not in at_once}
        return Outlook(over, {job: links for job, links in pulls.items() if links})

    def let_go(self, ids: Collection[str]) -> int:
        """Stop each of these that is queued still and is over (`outlook`). How many."""
        with self.db.write() as conn:
            subjects = _Subjects(conn)
            jobs = _jobs(conn.execute(f"{_JOB} WHERE id IN {_among(ids)} AND state = 'queued' ORDER BY seq", tuple(ids)))
            return self._stop_each(conn, [job for job in jobs if subjects.is_over(job)])

    def claim(self, job_id: str | None = None) -> Claimed | None:
        """Take the oldest queued job, or only this one, and move it to `starting`. None: it is not queued, or the most jobs
        are at work. One whose subject was decided since FIX was pressed is stopped instead, in the same transaction, so that no
        decision can come in between. Start a session only for what this returns, under its lineage."""
        with self.db.write() as conn:
            if _how_many(conn, FIX_AT_WORK) >= _limit(conn):
                return None
            among, held = where(("id = ?", job_id), ("state = ?", "queued"))
            subjects = _Subjects(conn)
            for job in _jobs(conn.execute(f"{_JOB}{among} ORDER BY seq", held)):
                if subjects.is_over(job):
                    self._move(conn, job, "stop")
                    continue
                lineage, session = self.new_lineage(), self.name_of(job["id"])
                self._move(conn, job, "claim", lineage=lineage, session=session, started_at=self._now())
                return Claimed(job["id"], job["repository"], lineage, session)
            return None

    def up(self, lineage: str | None) -> StoredJob | None:
        """The session of this lineage is there. The job as it stands, or None: no job holds that lineage."""
        return self._arrive(lineage, "up")

    def lost(self, lineage: str, held: str | None = None) -> StoredJob | None:
        """The session of this lineage never came, so its job is queued again, in its old place. Say it only of a session that
        can no longer appear. A job that was stopped meanwhile stays so. `held`: why the start failed."""
        return self._arrive(lineage, "lost", lineage=None, session=None, started_at=None, **_held(held))

    def gone(self, lineage: str) -> StoredJob | None:
        """The session of this lineage was there, and is not any more."""
        return self._arrive(lineage, "gone")

    def hold(self, why: Mapping[str, str | None]) -> bool:
        """Say why each of these jobs did not start, or None that it only waits for its turn. One that is not queued any more
        is left as it is. Whether anything changed."""
        with self.db.write() as conn:
            changed = conn.executemany(
                "UPDATE fix_jobs SET held = :held, held_for = :held_for WHERE id = :id AND state = 'queued'"
                " AND (held IS NOT :held OR held_for IS NOT :held_for)",
                [{"id": job, **_held(reason)} for job, reason in why.items()],
            )
            return changed.rowcount > 0

    # ── What a job's session says ──
    # That it says anything proves that it is up, whether or not the engine has seen it and whatever becomes of the verb.

    def lineages(self) -> set[str]:
        """Every session that ever worked on a job, by its lineage: a job keeps its last one only, and its moves have them all."""
        with self.db.read() as conn:
            return {
                row["lineage"] for row in conn.execute("SELECT DISTINCT lineage FROM fix_job_moves WHERE lineage IS NOT NULL")
            }

    def of_session(self, lineage: str | None) -> StoredJob:
        """The job of the session that asks for its brief."""
        self.up(lineage)
        with self.db.read() as conn:
            return self._speaking(conn, lineage)

    def ready(
        self,
        lineage: str | None,
        name: str,
        link: str,
        head: str | None = None,
        *,
        already_merged: bool = False,
        proof: str | None = None,
    ) -> Said:
        """This session's pull request is ready: it is stored, and claimed on the finding or the lesson that the job is about.
        `name`: what the session is called now. `head`: the commit the pull request was at when this was said, None when nobody
        could read it. Said again of the same pull request it is no second claim, but it stands for the commit of now.
        `proof`: `link` is a commit instead, which the caller saw on the default branch, and this is why it fixes the problem."""
        self.up(lineage)
        with self.db.write() as conn:
            job = self._speaking(conn, lineage)
            pr = wire.fix_pull_request(link) if proof is None else wire.fix_commit(link)
            if pr is None and proof is None:
                raise FixRefused("not_a_pull_request", "that is not the link of a pull request on GitHub")
            if pr is None:
                raise FixRefused("not_a_commit", "that is not the link of a commit on GitHub, with its whole hash")
            if proof is not None and wire.fix_is_lesson(job["subject"]):
                raise FixRefused(
                    "bad_state", "only a problem is fixed by a commit: a lesson takes a pull request", {"state": job["state"]}
                )
            if job["state"] == "ready":
                if job["pr"] != pr:
                    raise FixRefused("other_pull_request", "this fix job already named another", {"pr": job["pr"]})
                if head is not None:
                    self._stands_for(conn, job, head)
                return Said(known_job(conn, job["id"]), True)
            self._move(conn, job, "ready", pr=pr, proof=proof)
            self._claim_fix(conn, job, name, pr)
            self._stands_for(conn, job, head)
            if already_merged and head and not wire.fix_is_lesson(job["subject"]):
                # Only the first ready can identify an existing fix. A replay cannot undo a withdrawal.
                asked_at = job["finish"]["asked_at"] if job["finish"] else job["at"]
                set_finish(conn, job["seq"], already_merged=1, asked_at=asked_at)
            return Said(known_job(conn, job["id"]), False)

    def cannot(self, lineage: str | None, reason: str) -> Said:
        """This session could not fix it, and says why."""
        self.up(lineage)
        with self.db.write() as conn:
            job = _one(conn, "lineage", lineage)
            if job is not None and job["state"] == "cannot" and job["reason"] == reason:
                return Said(job, True)
            job = self._speaking(conn, lineage)
            if self._move(conn, job, "cannot", reason=reason) is None:
                raise FixRefused("bad_state", "this fix job already named its pull request", {"state": job["state"]})
            return Said(known_job(conn, job["id"]), False)

    # ── Reads ──

    def newest(self, subjects: Sequence[str]) -> list[tuple[str, StoredJob]]:
        """The newest job of each subject that has one, under the id it was asked by."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            known = _Subjects(conn)
            return [(one, jobs[-1]) for one in subjects if (jobs := _about(conn, known.ids(one)))]

    def page(
        self,
        *,
        subject: str | None = None,
        state: str | None = None,
        limit: int = FIXES_PAGE_DEFAULT,
        before: int | None = None,
    ) -> tuple[list[StoredJob], int | None]:
        """Newest first by `seq`, and where the next page starts. `subject`: the jobs of its whole problem."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            ids = compact_json(_Subjects(conn).ids(subject)) if subject is not None else None
            among, held = where(("state = ?", state), ("seq < ?", before), (_ABOUT, ids))
            jobs = _jobs(conn.execute(f"{_JOB}{among} ORDER BY seq DESC LIMIT ?", (*held, limit + 1)))
        shown = jobs[:limit]
        return shown, shown[-1]["seq"] if len(jobs) > limit else None

    def jobs(self, ids: Collection[str]) -> dict[str, StoredJob]:
        """These jobs by their ids. One that is not there is left out."""
        with self.db.read() as conn:
            return {job["id"]: job for job in _jobs(conn.execute(f"{_JOB} WHERE id IN {_among(ids)}", tuple(ids)))}

    def counts(self) -> dict[str, int]:
        """The wire's `FixCounts`: `ready` and `short` count subjects, by their newest job."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            subjects = _Subjects(conn)
            newest = {
                subjects.head(row["subject"]): row["state"]
                for row in conn.execute("SELECT subject, state FROM fix_jobs ORDER BY seq")
            }
            over = {head: state for head, state in newest.items() if state in ("ready", "cannot", "ended")}
            standing = subjects.standings(over)
            return {
                "queued": _how_many(conn, ("queued",)),
                "working": _how_many(conn, FIX_AT_WORK),
                "ready": sum(state == "ready" and wire.fix_job_holds(state, standing[head]) for head, state in over.items()),
                "short": sum(state != "ready" and wire.fix_can_start(standing[head]) for head, state in over.items()),
                "limit": _limit(conn),
            }

    # ── Inside the caller's transaction ──

    @staticmethod
    def _as_it_stands(conn: sqlite3.Connection, job_id: str | None) -> StoredJob | None:
        return known_job(conn, job_id) if job_id is not None else None

    def _start_one(
        self, conn: sqlite3.Connection, subjects: _Subjects, asked: Asked, repositories: Collection[str], finish: bool
    ) -> Outcome:
        """One subject of a press. The order of the questions is the wire's (`FIX_OUTCOMES`)."""
        subject = asked.id
        if wire.fix_is_lesson(subject) and not self.lessons_on():
            return Outcome(subject, "off", None)
        rev = subjects.rev(subject)
        if rev is None:
            return Outcome(subject, "unknown_subject", None)
        is_head = subjects.head(subject) == subject
        standing = subjects.standings([subject])[subject]
        if is_head:
            about = _about(conn, subjects.ids(subject))
            may_hold = about[-1:] if wire.fix_is_lesson(subject) else about
            held = [job for job in may_hold if wire.fix_job_holds(job["state"], standing)]
            if held:
                return Outcome(subject, "has_job", held[-1])
        if rev != asked.if_rev:
            return Outcome(subject, "stale_rev", None)
        if not is_head or not wire.fix_can_start(standing):
            return Outcome(subject, "bad_state", None)
        if asked.repository not in repositories:
            return Outcome(subject, "unknown_repository", None)
        stored = conn.execute("SELECT COUNT(*) FROM fix_jobs").fetchone()[0]
        if stored >= wire.FIX_JOBS_MAX or not subjects.takes_a_claim(subject):
            return Outcome(subject, "full", None)
        job_id = self.new_id()
        while _one(conn, "id", job_id) is not None:
            job_id = self.new_id()
        conn.execute(
            "INSERT INTO fix_jobs (id, subject, repository, state, at) VALUES (?, ?, ?, 'queued', ?)",
            (job_id, subject, asked.repository, self._now()),
        )
        made = known_job(conn, job_id)
        self._note(conn, made["seq"], "start", "queued", None)
        if finish and not wire.fix_is_lesson(subject):
            note_finish(conn, made["seq"], "asked", None, self.clock(), asked_at=self._now())
        return Outcome(subject, "queued", known_job(conn, job_id))

    def _stop_each(self, conn: sqlite3.Connection, jobs: Sequence[StoredJob]) -> int:
        for job in jobs:
            self._move(conn, job, "stop")
        return len(jobs)

    def _move(self, conn: sqlite3.Connection, job: StoredJob, event: str, **more: object) -> str | None:
        """One change of a job's state, and its line in the history. The new state, or None: `event` does not apply to it, and
        nothing moved."""
        to = wire.fix_next_state(job["state"], event)
        if to is None:
            return None
        settled_at = None if to in FIX_UNSETTLED else self._now()
        columns = {**_held(None), **more, "state": to, "settled_at": settled_at}
        conn.execute(
            f"UPDATE fix_jobs SET {', '.join(f'{name} = ?' for name in columns)} WHERE seq = ?", (*columns.values(), job["seq"])
        )
        self._note(conn, job["seq"], event, to, more.get("lineage") or job["lineage"])
        return to

    def _note(self, conn: sqlite3.Connection, seq: int, event: str, state: str, lineage: object) -> None:
        conn.execute(
            "INSERT INTO fix_job_moves (job, n, event, state, lineage, at)"
            " SELECT ?, COUNT(*) + 1, ?, ?, ?, ? FROM fix_job_moves WHERE job = ?",
            (seq, event, state, lineage, self._now(), seq),
        )

    def _arrive(self, lineage: str | None, event: str, /, **more: object) -> StoredJob | None:
        """What became of a lineage's session. A job that `event` does not apply to is left as it is."""
        with self.db.write() as conn:
            job = _one(conn, "lineage", lineage)
            if job is None:
                return None
            self._move(conn, job, event, **more)
            return known_job(conn, job["id"])

    @staticmethod
    def _speaking(conn: sqlite3.Connection, lineage: str | None) -> StoredJob:
        """The job of a session that may still say something about it."""
        job = _one(conn, "lineage", lineage)
        if job is None:
            raise FixRefused("no_job", "this session holds no fix job")
        if job["state"] not in ("working", "ready"):
            raise FixRefused("job_over", "this fix job is over: do nothing more for it", {"state": job["state"]})
        return job

    def _stands_for(self, conn: sqlite3.Connection, job: StoredJob, head: str | None) -> None:
        """Keep the commit that a `ready` was said of, and the problem as the first one found it: what is reported after that was
        in no brief that the agent read. Once the merge is proven nothing of it moves."""
        if wire.fix_is_lesson(job["subject"]):
            return
        before = conn.execute(
            "SELECT problem, merged_at, already_merged FROM fix_finishes WHERE job = ?", (job["seq"],)
        ).fetchone()
        if before is not None and (before["merged_at"] is not None or before["already_merged"]):
            return
        problem = (before["problem"] if before is not None else None) or compact_json(problem_revs(conn, job["subject"]))
        said = {"head": head, "ready_at": self.clock(), "problem": problem, "waits": None, "over_at": None}
        note_finish(conn, job["seq"], "ready", head, self.clock(), **said)

    def _claim_fix(self, conn: sqlite3.Connection, job: StoredJob, name: str, pr: str) -> None:
        lineage = job["lineage"] or ""
        if wire.fix_is_lesson(job["subject"]):
            try:
                LessonSubjects(conn).claim(job["subject"], {"lineage": lineage, "name": name}, pr, self._now())
            except LessonRefused as refused:
                raise FixRefused("full", "the lesson has no room for this pull request: tell the operator") from refused
            return
        producer = FindingProducer(FindingObserver("agent", lineage, name), lineage, name)
        try:
            FindingStore(self.db, clock=self.clock).claim_in(conn, FindingFixClaim(job["id"], job["subject"], pr), producer)
        except FindingRefused as refused:
            if refused.code != "full":
                raise
            raise FixRefused("full", "the problem has no room for this fix: tell the operator") from refused
