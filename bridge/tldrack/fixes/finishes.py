"""What the bridge keeps of a fix job that finishes by itself: that the operator asked for it, what each `ready` stood for, and how
far its merge came (`rack_db.py` V32). `finish.py` decides from it and speaks to GitHub. Nothing here does.

WHO ASKED IS THE OPERATOR. `asked_at` is the START time for an existing fix, otherwise the time of the merge request. Taken away it is null, and the job is an
ordinary one. It is asked in the transaction that marks a merge as sent, so none is sent after it was taken away.

A MERGE IS ON DISK BEFORE IT IS SENT, with its commit (`sending`). A bridge that is killed after that finds the mark and asks
GitHub before it does anything else. So no merge is sent twice, and none that landed is missed:

- `flight` is `sent` from the mark until GitHub said that it did not merge, and `taken` when `gh` said that it did. While it is
  set nothing else of that repository is merged, and the wish cannot be taken away: nobody can say what came of it.
- `sent_head` stays. A read can lag behind a merge, so a pull request that is found merged at that commit is this job's own.
  One that the operator merged by hand has it from the moment that is proven, and no `sent` in its history.

A PROBLEM IS RESOLVED ONLY AS IT WAS FIXED (`settle`), and in the transaction that says so. It is compared with what the first
`ready` found, finding by finding. Whatever came after that is in no brief the agent read, so it is the operator's to judge.

The columns are the state of now. `fix_finish_moves` is the history, which nothing edits.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple

from tldrack.findings import FindingProblems, FindingRefused, FindingStore
from tldrack.fixes.store import FixRefused, FixStore, StoredJob, known_job, note_finish, problem_revs, set_finish
from tldrack.fixes.wire import FIX_REPAIRS_MAX, FIX_UNSETTLED, fix_is_lesson
from tldrack.lessons.store import LessonStore, LessonSubjects
from tldrack.lessons.wire import AppliedAction

#: Type a line into the session of this name, once the one with this lineage can take it, as part of a transaction.
Tell = Callable[[sqlite3.Connection, str, str, str], object]


class LessonClaim(NamedTuple):
    job: str
    lesson: str
    repository: str
    link: str
    rev: int


# Only the ready job that wrote the current revision. A stop leaves the claim in history. A later decision,
# edit or wrong report leaves the choice to the operator, even if the original PR subsequently lands.
_CLAIMS = """
    SELECT j.id, l.id, j.repository, j.pr, l.rev
    FROM fix_jobs j JOIN lessons l ON j.subject = l.id
    JOIN lesson_entries e ON e.lesson = l.seq AND e.rev = l.rev
    WHERE j.state = 'ready' AND json_extract(e.entry, '$.kind') = 'claimed'
      AND json_extract(e.entry, '$.by.lineage') = j.lineage AND json_extract(e.entry, '$.link') = j.pr
"""


class Finish(NamedTuple):
    """A `ready` job that is still to be finished, as it stands. The names are the columns'."""

    job: StoredJob
    head: str | None
    ready_at: float
    already_merged: bool
    repairs: int
    repair: str | None
    repaired_at: float | None
    sent_head: str | None
    flight: str | None
    waits: str | None
    merged_at: int | None
    over_at: int | None


_OPEN = (
    "SELECT j.id, f.* FROM fix_finishes f JOIN fix_jobs j ON j.seq = f.job"
    " WHERE f.asked_at IS NOT NULL AND j.state = 'ready' AND f.ready_at IS NOT NULL"
    " AND (f.over_at IS NULL OR (f.merged_at IS NOT NULL AND f.waits IS NULL AND f.closed_at IS NULL))"
)


def _finish(conn: sqlite3.Connection, row: sqlite3.Row) -> Finish:
    return Finish(known_job(conn, row["id"]), **{name: row[name] for name in Finish._fields if name != "job"})


@dataclass(frozen=True)
class FixFinishes:
    store: FixStore
    lessons: LessonStore | None = None

    def lesson_claims(self) -> list[LessonClaim]:
        """Current claims, including new jobs for lessons whose first change did not hold."""
        if self.lessons is None or not self.store.lessons_on():
            return []
        with self.store.db.read() as conn:
            conn.execute("BEGIN")
            claims = [LessonClaim(*row) for row in conn.execute(_CLAIMS)]
            states = LessonSubjects(conn).standings([one.lesson for one in claims])
            return [one for one in claims if states[one.lesson] in ("kept", "paused", "applied_fix_waits")]

    def apply_landed(self, claim: LessonClaim) -> bool:
        """Recheck the job and the revision under the writer lock, after GitHub answered."""
        if self.lessons is None:
            return False
        with self.store.db.write() as conn:
            row = conn.execute(_CLAIMS + " AND j.id = ?", (claim.job,)).fetchone()
            if row is None or tuple(row) != claim or not self.store.lessons_on():
                return False
            action = AppliedAction(
                action="applied",
                id=claim.lesson,
                if_rev=claim.rev,
                link=claim.link,
                reason="Automatically applied after GitHub confirmed the merge on the default branch.",
            )
            self.lessons.decide_in(conn, action)
            return True

    # ── The operator's presses ──

    def want(self, job_id: str, on: bool) -> StoredJob:
        """Have this job finish by itself, or not. Said again it changes nothing."""
        with self.store.db.write() as conn:
            job = known_job(conn, job_id)
            row = conn.execute("SELECT flight, merged_at FROM fix_finishes WHERE job = ?", (job["seq"],)).fetchone()
            if (job["finish"] is not None) == on:
                return job
            merged = row is not None and row["merged_at"] is not None
            if merged or fix_is_lesson(job["subject"]) or job["state"] not in (*FIX_UNSETTLED, "ready"):
                raise FixRefused(
                    "bad_state", "only a problem's fix job that is not over finishes by itself", {"state": job["state"]}
                )
            if row is not None and row["flight"] is not None:
                raise FixRefused("merging", "its merge was sent to GitHub, which has not said yet what came of it")
            self._want(conn, job, on)
            return known_job(conn, job_id)

    def want_none(self) -> tuple[int, list[str]]:
        """Take it away from every job that is not merged yet. How many, and those whose merge was sent already."""
        with self.store.db.write() as conn:
            rows = conn.execute(
                "SELECT j.id, f.flight FROM fix_finishes f JOIN fix_jobs j ON j.seq = f.job"
                " WHERE f.asked_at IS NOT NULL AND f.merged_at IS NULL AND j.state IN ('queued', 'starting', 'working', 'ready')"
                " ORDER BY j.seq"
            ).fetchall()
            free = [row["id"] for row in rows if row["flight"] is None]
            for job_id in free:
                self._want(conn, known_job(conn, job_id), False)
            return len(free), [row["id"] for row in rows if row["flight"] is not None]

    def _want(self, conn: sqlite3.Connection, job: StoredJob, on: bool) -> None:
        now = self.store.clock()
        asked_at = int(now) if on else None
        note_finish(conn, job["seq"], "asked" if on else "withdrawn", None, now, asked_at=asked_at, waits=None, over_at=None)

    # ── The finisher's moves ──

    def open(self) -> list[Finish]:
        """Every job that is still to be finished, the oldest first."""
        with self.store.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file
            return [_finish(conn, row) for row in conn.execute(f"{_OPEN} ORDER BY f.job").fetchall()]

    def problem_waits(self, one: Finish) -> str | None:
        """None: the problem still waits with this job's pull request and no other. Else what it does instead."""
        with self.store.db.read() as conn:
            conn.execute("BEGIN")
            return _moved_on(conn, one.job)

    def resolved(self, one: Finish) -> bool:
        """The problem is resolved, and this job's pull request is what it waited with."""
        with self.store.db.read() as conn:
            conn.execute("BEGIN")
            problems = FindingProblems(conn)
            fix = problems.fix(one.job["subject"])
            return problems.standing(one.job["subject"]) == "resolved" and fix is not None and fix["ref"] == one.job["pr"]

    def wait(self, one: Finish, why: str | None, *, over: bool = False) -> bool:
        """Say why this job is not merged. `over`: it will not be by itself, whatever GitHub says next. Whether it is news."""
        with self.store.db.write() as conn:
            now = self._now(conn, one)
            if now is None or now.merged_at is not None or (now.waits == why and not over):
                return False
            if over:
                note_finish(conn, one.job["seq"], "left", why, self.store.clock(), waits=why, over_at=int(self.store.clock()))
            else:
                set_finish(conn, one.job["seq"], waits=why)
            return True

    def ask_repair(self, one: Finish, why: str, tell: Tell, session: str, line: str) -> bool:
        """Have its agent repair the pull request: the count and the line are one write, so neither is there alone. False: it
        was asked as often as it may be, or the job moved."""
        with self.store.db.write() as conn:
            now = self._now(conn, one)
            if now is None or now.repairs >= FIX_REPAIRS_MAX or now.flight is not None:
                return False
            at = self.store.clock()
            asked = {"repairs": now.repairs + 1, "repair": why, "repaired_at": at, "waits": "repairing"}
            note_finish(conn, one.job["seq"], "repair", why, at, **asked)
            tell(conn, session, one.job["lineage"] or "", line)
            return True

    def sending(self, one: Finish) -> bool:
        """Mark that this job's merge is sent now. Send it only after a True. False: something of it moved since it was read, or
        another merge of its repository is on its way."""
        with self.store.db.write() as conn:
            now = self._now(conn, one)
            if now is None or now.flight is not None or now.merged_at is not None or _moved_on(conn, now.job) is not None:
                return False
            others = "SELECT 1 FROM fix_finishes f JOIN fix_jobs j ON j.seq = f.job"
            others += " WHERE f.flight IS NOT NULL AND j.state = 'ready' AND j.repository = ?"
            if conn.execute(others, (now.job["repository"],)).fetchone() is not None:
                return False
            sent = {"sent_head": now.head, "flight": "sent", "waits": "merging"}
            note_finish(conn, one.job["seq"], "sent", now.head, self.store.clock(), **sent)
            return True

    def taken(self, one: Finish) -> None:
        """`gh` said that it merged."""
        self._note(one, "taken", flight="taken")

    def not_merged(self, one: Finish) -> None:
        """GitHub says that what was sent did not merge."""
        self._note(one, "not_merged", flight=None)

    def merged(self, one: Finish) -> bool:
        """GitHub says that it is merged at the commit that was sent, or by hand at that of the last `ready`, and is on the default
        branch."""
        with self.store.db.write() as conn:
            now = self._now(conn, one)
            if now is None:
                return False
            at = self.store.clock()
            note_finish(
                conn,
                one.job["seq"],
                "merged",
                None,
                at,
                flight=None,
                sent_head=now.sent_head or now.head,
                merged_at=int(at),
                waits="merging",
            )
            return True

    def settle(self, one: Finish) -> bool:
        """Resolve the problem of a job whose merge is proven, or say why that is left to the operator. Whether it is resolved."""
        with self.store.db.write() as conn:
            now = self._now(conn, one)
            if now is None or now.merged_at is None or now.over_at is not None:
                return now is not None and now.over_at is not None  # one that was left to the operator is not open
            job, at = now.job, self.store.clock()
            why = _moved_on(conn, job) or _grew(conn, job)
            if why is None:
                by_itself = {"job": job["id"], "asked_at": (job["finish"] or {})["asked_at"]}
                try:
                    findings = FindingStore(self.store.db, clock=self.store.clock)
                    findings.resolve_in(
                        conn, FindingProblems(conn).head(job["subject"]), job["pr"] or "", {"by_itself": by_itself}
                    )
                except FindingRefused:  # its history, or the store, has no room for a decision: nothing was written
                    why = "full"
            note_finish(conn, job["seq"], "resolved" if why is None else "left", why, at, waits=why, over_at=int(at))
            return why is None

    def closed(self, one: Finish) -> None:
        """Its session was looked at once, and closed if it was idle."""
        self._note(one, "closed", closed_at=int(self.store.clock()))

    def _note(self, one: Finish, event: str, **columns: Any) -> None:
        with self.store.db.write() as conn:
            note_finish(conn, one.job["seq"], event, None, self.store.clock(), **columns)

    @staticmethod
    def _now(conn: sqlite3.Connection, one: Finish) -> Finish | None:
        """This job as it stands, or None when it is not the one that was read: stopped, taken back, or `ready` said again."""
        row = conn.execute(f"{_OPEN} AND j.id = ?", (one.job["id"],)).fetchone()
        now = _finish(conn, row) if row is not None else None
        return now if now is not None and (now.ready_at, now.head) == (one.ready_at, one.head) else None


def _moved_on(conn: sqlite3.Connection, job: StoredJob) -> str | None:
    problems = FindingProblems(conn)
    standing, fix = problems.standing(job["subject"]), problems.fix(job["subject"])
    if standing == "came_back":
        return "came_back"
    if fix is None or fix["ref"] != job["pr"]:
        return "other_fix"
    return None if standing == "fix_waits" else "decided"


def _grew(conn: sqlite3.Connection, job: StoredJob) -> str | None:
    """What came to the problem since the job was first `ready`."""
    before = json.loads(conn.execute("SELECT problem FROM fix_finishes WHERE job = ?", (job["seq"],)).fetchone()["problem"])
    now = problem_revs(conn, job["subject"])
    if before.keys() != now.keys():
        return "grouped"
    return None if before == now else "new_report"
