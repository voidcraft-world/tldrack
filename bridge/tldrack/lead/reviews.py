"""The reviews a LEAD run reserves: at most one for each approved target and revision, and never past the approval.

`review_choice.py` owns what the operator approved and how it reaches a run. This file spends it. The wire is
`schemas/src/lead.ts` § REVIEWS A LEAD RUN MAY ASK FOR. When a step is reviewed, and what a final review is about, are
modules of their own that plug in as `ReviewCallbacks`; this file knows neither. With no callback nothing here runs.

ONE WAY TO A CALL, in this order, and each part stops the rest:

1. `reserve_review` refuses a run with no approval, a target that was not chosen, and a run that is held or over: nothing
   is stored. A target and revision that has a row, in any state, is answered with it. So a repeated event, two at once, a
   restart and an adopted run get the review that is there, and never a second one. A review that could not run is not
   tried again for that revision either: a new commit is a new revision, and the operator can always press REVIEW.
2. It asks the ReviewService why nothing can be sent now: the switch, the login, how full the plan is. A reason is a
   `skipped` row and uses no call.
3. One transaction counts the calls and writes the `reserved` row, before any evidence is read. THE LAST CALLS ARE KEPT: a
   target that already had its review may only use a call that no chosen target still waiting for its first one needs, so
   early rework cannot use up the final review's. A chosen step the plan calls done or dropped waits for nothing.
4. `send_review` collects the evidence and hands it to `ReviewService.start_for_run`. The audit is made and tied to the row
   in one transaction. The service then runs its own launch check, as for a press, and writes `sent` only if the run is
   still open, not held and inside the wait (`_may_send`). That launch is the only one: an automatic review goes through it too.

WHAT COUNTS AS USED: a row still `reserved`, and one whose own audit was sent or may yet be. An audit that ended unsent
gives its call back. A report that was already there, which somebody else asked for, costs the run nothing (`own` 0).

A RESTART sends nothing. `ReviewStore.recover` ends the audits first. A row with an audit then reads as that audit does:
`interrupted`, and sent when it was, so its call stays used although nobody knows what it cost. A row with none was never
sent, because no audit is made without its row: `recover` ends it as `interrupted`.

A WORKER'S PULL REQUEST is reviewed once. Where the operator chose its step, that review is the one, and the automatic one waits
for it or stands back (`covers`, asked by `auto_reviews.py`). A worker may open its pull request long before it says `lead ready`,
and its step gets its review only then, so the two waits are two words: `working` has no end of its own.

A REVIEW NEVER STARTS ANOTHER. No route, no CLI verb and no hook reaches `reserve_review`; the callbacks are called by the
bridge for a worker's step or a run's end. The reviewer is neither: it has no pane, no lineage and no tool.

IT ONLY ADVISES. A callback answers nothing, and its failure is a log line that names the kind of error and no text. The
merge, the close and the end go on as if it were not there. What is stored and served is ids, counts, reasons and times.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any, NamedTuple

from tldrack.lead.review_choice import LEAD_REVIEWS_MAX
from tldrack.lead.runs import FINAL as FINAL_STATES
from tldrack.lead.runs import LeadRuns, plan_step_in
from tldrack.review_evidence import EvidenceRefused, PinnedEvidence
from tldrack.review_service import UNAVAILABLE, ReviewService, RunAudit
from tldrack.review_store import REVIEW_INCOMPLETE_REASONS, ReviewStatus, find_audit
from tldrack.review_wire import REVIEW_DIGEST_RE, ReviewRefused

Json = dict[str, Any]

LEAD_REVIEW_SKIP_REASONS = (*UNAVAILABLE, "calls_used", "plan_changed", "ambiguous_step")
FINAL = "final"
#: A step's states once its worker said it is done, until it goes on (`runs.py` `STATES`).
DELIVERED_STATES = ("ready", "published", "reported")
_STEP = "step:"
_COMMIT = re.compile(r"[0-9a-f]{40}")


def step_target(plan_step: str) -> str:
    """The target of one chosen plan step. The other one is `FINAL`."""
    return f"{_STEP}{plan_step}"


def _is_revision(value: object) -> bool:
    return isinstance(value, str) and bool(_COMMIT.fullmatch(value) or REVIEW_DIGEST_RE.fullmatch(value))


# ── What later steps plug in ──────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ReviewEvent:
    """A moment of an approved run. `step` is the run step whose plan step was chosen, None at the run's end, where the
    revision is None too: whoever reviews a whole run names it by the digest of what it combined."""

    run: Mapping[str, Any]
    target: str
    step: Mapping[str, Any] | None = None
    revision: str | None = None
    #: What the worker said of its delivery (its pull request's title and body), where the moment has it: `ready` alone.
    said: str | None = None


def _nothing(_event: ReviewEvent) -> None:
    return None


#: What it answers is dropped.
Callback = Callable[[ReviewEvent], object]


@dataclass(frozen=True)
class ReviewCallbacks:
    """What happens at each moment; nothing, until a mode is built. `ready` and `report` come after the delivery was
    accepted, `before` when a merge or a close of the step would go on, `merge` before the one call that merges, `close`
    before the worker is ended, and `end` before the run is. `before` is the one that may wait: no budget of time is running
    yet, and the merge or the close reads every fact again after it. A `merge` callback may not: the merge has one budget
    (lead/merge.py), and it is running."""

    ready: Callback = _nothing
    report: Callback = _nothing
    merge: Callback = _nothing
    close: Callback = _nothing
    end: Callback = _nothing
    before: Callback = _nothing


@dataclass(frozen=True)
class RunEvidence:
    """What a run's review is about: a packet, the reviewed session's name, and whether the work has moved since."""

    pinned: PinnedEvidence
    label: str
    moved: Callable[[], bool]


class Cover(NamedTuple):
    """What a chosen step means for its worker's pull request. `reviewed`: a review of it was sent or brought a report. `working`:
    its worker has not delivered it yet. `waits`: its review may still come, `since` the delivery or the reservation."""

    said: str
    since: float = 0.0


@dataclass(frozen=True)
class Reservation:
    """A target's row. Only the caller whose reservation is `new` may send it."""

    run_id: str
    target: str
    revision: str
    seq: int
    new: bool


# ── One row, as it reads now ──────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Row:
    seq: int
    target: str
    revision: str
    state: str
    reason: str | None
    audit: str | None
    own: bool
    at: float
    until: float
    review: ReviewStatus | None

    @property
    def uses_call(self) -> bool:
        if self.state == "reserved":
            return True
        if self.state != "bound" or not self.own:
            return False
        return self.review is None or self.review.sent_at is not None or not self.review.over

    @property
    def served(self) -> bool:
        """Its target has had a review: one that used a call, or a report that cost nothing."""
        return self.uses_call or (self.review is not None and self.review.counts is not None)

    def wire(self, now: float) -> Json:
        """`lead_review_summary_schema`."""
        kind = {"kind": FINAL} if self.target == FINAL else {"kind": "step", "step": self.target.removeprefix(_STEP)}
        about = {"target": kind, "revision": self.revision}
        if self.state == "skipped":
            return {**about, "at": self.at, "state": "skipped", "reason": self.reason}
        if self.state == "ended":
            return {**about, "at": self.at, **_incomplete(self.reason, None, sent=False)}
        review = self.review
        if self.state == "bound" and review is None:  # its audit is lost: it may have been sent
            return {**about, "at": self.at, **_incomplete("interrupted", None, sent=True)}
        if review is None or not review.over:
            if now >= self.until:
                sent = review is not None and review.sent_at is not None
                return {**about, "at": self.until, **_incomplete("wait_over", self.audit, sent=sent)}
            at = self.at if review is None else (review.sent_at or self.at)
            return {**about, "at": at, "state": "pending", "review": self.audit, "until": self.until}
        at = max(self.at, review.ended_at or 0.0)  # a report that was already there is older than its row
        cost = (review.usage or {}).get("list_usd") if review.sent_at is not None else None
        if review.reason is None:
            counts = dict(review.counts or {})
            finished = {"state": "finished", "review": review.id, "counts": counts, "list_usd": cost}
            return {**about, "at": at, **finished, **self._stale}
        ended = _incomplete(review.reason, review.id, sent=review.sent_at is not None)
        found = dict(review.counts) if review.counts else None
        return {**about, "at": at, **ended, "counts": found, "list_usd": cost, **(self._stale if found else {})}

    @property
    def _stale(self) -> Json:
        return {"stale": True} if self.review is not None and self.review.freshness["state"] == "stale" else {}


def _incomplete(reason: str | None, review: str | None, *, sent: bool) -> Json:
    return {"state": "incomplete", "reason": reason, "review": review, "sent": sent, "counts": None, "list_usd": None}


def _rows(conn: sqlite3.Connection, run_id: str) -> list[_Row]:
    """A run's rows, newest first."""
    names = "seq, target, revision, state, reason, audit, own, at, until"
    found = conn.execute(f"SELECT {names} FROM lead_reviews WHERE run_id = ? ORDER BY seq DESC", (run_id,)).fetchall()
    return [
        _Row(**{**dict(row), "own": bool(row["own"])}, review=find_audit(conn, row["audit"]) if row["audit"] else None)
        for row in found
    ]


def _open_and_free(conn: sqlite3.Connection, run_id: str) -> bool:
    sql = "SELECT 1 FROM lead_runs WHERE id = ? AND state = 'open' AND hold IS NULL AND reviews IS NOT NULL"
    return conn.execute(sql, (run_id,)).fetchone() is not None


def _targets(choice: Mapping[str, Any]) -> list[str]:
    return [*(step_target(step) for step in choice["steps"]), *([FINAL] if choice["final"] else [])]


# ── The reviews of every run ──────────────────────────────────────────────────────────────────────────────────


class LeadReviews:
    """`service` is the bridge's one ReviewService, or None: then no launch may name reviews and nothing can be sent.
    `plan_of` reads the plan mirror by key (plans.py `get`)."""

    def __init__(
        self,
        runs: LeadRuns,
        service: ReviewService | None = None,
        *,
        plan_of: Callable[[object], dict | None] = lambda _key: None,
        callbacks: ReviewCallbacks = ReviewCallbacks(),
        clock: Callable[[], float] = time.time,
        log: Callable[[str], None] = print,
    ) -> None:
        self._runs, self._service, self._plan_of = runs, service, plan_of
        self._db = runs.db
        self._callbacks, self._clock, self._log = callbacks, clock, log

    def switched_on(self) -> bool:
        return self._service is not None and self._service.is_on()

    def plug(self, **callbacks: Callback) -> None:
        """Add a mode's callbacks, by moment. After the service is built: a mode reads the step it reviews from it."""
        self._callbacks = replace(self._callbacks, **callbacks)

    # ── From the LEAD's verbs ──

    @staticmethod
    def chosen(run: Mapping[str, Any], step: Mapping[str, Any]) -> str | None:
        """The target of the plan step this run step delivers, when the operator chose it for this run."""
        approval = run.get("reviews")
        plan_step = plan_step_in(step, run.get("plan_waves") or {}) if approval is not None else None
        target = step_target(plan_step) if plan_step is not None else None
        return target if approval is not None and target in _targets(approval["choice"]) else None

    def notify(
        self,
        moment: str,
        run: Mapping[str, Any],
        step: Mapping[str, Any] | None = None,
        revision: object = None,
        said: str | None = None,
    ) -> None:
        """Tell the callback of `moment` (a field of ReviewCallbacks) about an approved target. Never raises."""
        approval = run.get("reviews")
        if approval is None:
            return
        try:
            if step is None:
                target = FINAL if approval["choice"]["final"] else None
            else:
                target = self.chosen(run, step) if _is_revision(revision) else None
            if target is not None:
                about = str(revision) if step is not None else None
                getattr(self._callbacks, moment)(ReviewEvent(run, target, step, about, said))
        except Exception as err:  # noqa: BLE001 — a review only advises: its fault may not stop a merge or a close
            self._log(f"lead reviews: {run.get('id')} went on without the review at {moment} ({type(err).__name__})")

    # ── Reserving ──

    def reserve_review(self, run_id: str, target: str, revision: str) -> Reservation | None:
        """The row of `target` at `revision`, `new` when this call reserved it for the caller to send. None: this run may
        not have it now (module note, 1)."""
        if not _is_revision(revision):
            raise ValueError("a revision is a full commit or a sha256 digest")
        run = self._runs.run(run_id)
        approval = run.get("reviews")
        if approval is None or target not in _targets(approval["choice"]):
            return None
        with self._db.read() as conn:
            if not _open_and_free(conn, run_id):
                return None
            there = self._there(conn, run_id, target, revision)
        if there is not None:
            return there
        plan = self._plan_of(approval["plan_key"])
        states = {step["id"]: step["state"] for step in plan["plan"]["steps"]} if plan is not None else {}
        if plan is None or (target != FINAL and states.get(target.removeprefix(_STEP), "dropped") == "dropped"):
            reason: str | None = "plan_changed"
        else:
            reason = self._service.unavailable() if self._service is not None else "off"
        return self._write(run_id, target, revision, approval["choice"], states, reason)

    def skip_review(self, run_id: str, target: str, revision: str, reason: str) -> Reservation | None:
        """Say why a chosen target is not reviewed at `revision`, for a reason only the caller can see. Uses no call."""
        if reason not in LEAD_REVIEW_SKIP_REASONS or not _is_revision(revision):
            raise ValueError("a review is skipped at a revision, for one of the wire's reasons")
        approval = self._runs.run(run_id).get("reviews")
        if approval is None or target not in _targets(approval["choice"]):
            return None
        return self._write(run_id, target, revision, approval["choice"], {}, reason)

    @staticmethod
    def _there(conn: sqlite3.Connection, run_id: str, target: str, revision: str) -> Reservation | None:
        sql = "SELECT seq FROM lead_reviews WHERE run_id = ? AND target = ? AND revision = ?"
        row = conn.execute(sql, (run_id, target, revision)).fetchone()
        return Reservation(run_id, target, revision, row["seq"], new=False) if row is not None else None

    def _write(
        self, run_id: str, target: str, revision: str, choice: Mapping[str, Any], states: Mapping[str, str], reason: str | None
    ) -> Reservation | None:
        """The row, in one transaction with everything it is held to: the first of two callers makes it."""
        with self._db.write() as conn:
            if not _open_and_free(conn, run_id):
                return None
            there = self._there(conn, run_id, target, revision)
            if there is not None:
                return there
            if reason is None and not self._has_call(_rows(conn, run_id), target, choice, states):
                reason = "calls_used"
            now = self._clock()
            seq = conn.execute(
                "INSERT INTO lead_reviews (run_id, target, revision, state, reason, at, until) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    target,
                    revision,
                    "reserved" if reason is None else "skipped",
                    reason,
                    now,
                    now + choice["wait_seconds"],
                ),
            ).lastrowid
        return Reservation(run_id, target, revision, int(seq or 0), new=reason is None)

    @staticmethod
    def _has_call(rows: Iterable[_Row], target: str, choice: Mapping[str, Any], states: Mapping[str, str]) -> bool:
        """Whether `target` may use one more call (module note, THE LAST CALLS ARE KEPT)."""
        rows = list(rows)
        left = choice["calls_max"] - sum(row.uses_call for row in rows)
        served = {row.target for row in rows if row.served}
        if target not in served:
            return left > 0
        over = {step_target(step) for step, state in states.items() if state in ("done", "dropped")}
        return left > len(set(_targets(choice)) - served - over)

    # ── Sending ──

    def send_review(self, reserved: Reservation, evidence: Callable[[], RunEvidence]) -> None:
        """Start the reviewer of a new reservation, or end it with why not. Returns once the audit is on its own thread."""
        service = self._service
        if not reserved.new or service is None:
            return
        reason = "interrupted"
        try:
            choice = self._runs.run(reserved.run_id)["reviews"]["choice"]
            found = evidence()
            service.start_for_run(
                RunAudit(
                    pinned=found.pinned,
                    label=found.label,
                    model=choice["model"],
                    list_usd=choice["list_usd_max"],
                    moved=found.moved,
                    bind=lambda conn, audit, new: self._bind(conn, reserved, audit, new),
                    allowed=lambda conn, audit: self._may_send(conn, reserved, audit),
                )
            )
        except EvidenceRefused as refused:
            reason = refused.reason
        except ReviewRefused as refused:
            reason = str(refused.more.get("reason") or reason) if refused.more else reason
        except _NotAllowed:
            pass
        finally:
            self._settle(reserved, reason)

    def _bind(self, conn: sqlite3.Connection, reserved: Reservation, audit: str, new: bool) -> None:
        sql = "UPDATE lead_reviews SET state = 'bound', audit = ?, own = ?, at = ? WHERE seq = ? AND state = 'reserved'"
        bound = (audit, int(new), self._clock(), reserved.seq)
        if not self._still_wanted(conn, reserved) or conn.execute(sql, bound).rowcount != 1:
            raise _NotAllowed

    def _still_wanted(self, conn: sqlite3.Connection, reserved: Reservation) -> bool:
        row = conn.execute("SELECT until FROM lead_reviews WHERE seq = ?", (reserved.seq,)).fetchone()
        return row is not None and self._clock() < row["until"] and _open_and_free(conn, reserved.run_id)

    def _may_send(self, conn: sqlite3.Connection, reserved: Reservation, audit: str) -> bool:
        """Asked in the transaction that writes `sent`: the call is this audit's own, and the run still wants it."""
        sql = "SELECT 1 FROM lead_reviews WHERE seq = ? AND audit = ? AND own = 1"
        return conn.execute(sql, (reserved.seq, audit)).fetchone() is not None and self._still_wanted(conn, reserved)

    def _settle(self, reserved: Reservation, reason: str) -> None:
        """End a reservation no audit took. One that has its audit reads as that does, and stays."""
        state = "skipped" if reason in LEAD_REVIEW_SKIP_REASONS else "ended"
        if state == "ended" and REVIEW_INCOMPLETE_REASONS.get(reason) != "before":
            reason = "interrupted"  # the one end that may be unsent and has no better word
        with self._db.write() as conn:
            conn.execute(
                "UPDATE lead_reviews SET state = ?, reason = ?, at = ? WHERE seq = ? AND state = 'reserved'",
                (state, reason, self._clock(), reserved.seq),
            )

    # ── After it ──

    def wait_review(self, reserved: Reservation) -> Json:
        """The review's summary once it ended, or once the approval's wait is over (`wait_over`)."""
        with self._db.read() as conn:
            row = next(row for row in _rows(conn, reserved.run_id) if row.seq == reserved.seq)
        if row.audit is not None and self._service is not None:
            self._service.join(row.audit, row.until - self._clock())
        with self._db.read() as conn:
            row = next(row for row in _rows(conn, reserved.run_id) if row.seq == reserved.seq)
        return row.wire(self._clock())

    def view(self, run: Mapping[str, Any]) -> Json | None:
        """A run's `reviews` on `/lead/state` (`lead_run_reviews_schema`), or None: manual only."""
        approval = run.get("reviews")
        if approval is None:
            return None
        with self._db.read() as conn:
            conn.execute("BEGIN")  # one view of the file: a row and its audit
            rows = _rows(conn, run["id"])
        free: set[str] = set()  # of the rows that used no call, a target's newest is kept
        shown = []
        for row in rows:
            if row.uses_call or row.target not in free:
                shown.append(row)
            if not row.uses_call:
                free.add(row.target)
        now = self._clock()
        summaries = [row.wire(now) for row in shown[: 2 * LEAD_REVIEWS_MAX]]
        return {"choice": approval["choice"], "calls_used": sum(row.uses_call for row in rows), "summaries": summaries}

    # ── For the automatic reviews ──

    def worker_of(self, group: str, branch: str) -> str | None:
        """The lineage of the worker on `branch` in a task group of a run, or None: no run's, or no worker was seen yet."""
        sql = (
            "SELECT s.worker_lineage FROM lead_steps s JOIN lead_runs r ON r.id = s.run_id"
            " WHERE r.group_id = ? AND s.branch = ? AND s.worker_lineage IS NOT NULL ORDER BY s.rowid DESC LIMIT 1"
        )
        with self._db.read() as conn:
            row = conn.execute(sql, (group, branch)).fetchone()
        return row["worker_lineage"] if row is not None else None

    def covers(self, lineage: str) -> Cover | None:
        """See `Cover`. None: no step of this worker was chosen, or its review could not run."""
        with self._db.read() as conn:
            sql = "SELECT run_id, step_id FROM lead_steps WHERE worker_lineage = ? ORDER BY rowid DESC"
            steps = [(row["run_id"], row["step_id"]) for row in conn.execute(sql, (lineage,))]
        said: Cover | None = None
        for run_id, step_id in steps:
            run, step = self._runs.run(run_id), self._runs.step(run_id, step_id)
            target = self.chosen(run, step)
            if target is None:
                continue
            with self._db.read() as conn:
                conn.execute("BEGIN")  # one view of the file: a row and its audit
                rows = [row for row in _rows(conn, run_id) if row.target == target]
                sql = "SELECT MAX(at) AS at FROM lead_events WHERE run_id = ? AND step_id = ? AND kind = 'ready'"
                delivered_at = conn.execute(sql, (run_id, step_id)).fetchone()["at"]
            if any(row.review is not None and (row.review.sent_at is not None or row.review.counts is not None) for row in rows):
                return Cover("reviewed")
            if said is not None and said.said == "working":
                continue
            reserved = max((row.at for row in rows if row.uses_call), default=None)
            if reserved is not None:
                said = Cover("waits", reserved)
            elif not rows and run["state"] == "open" and step["state"] not in FINAL_STATES:
                said = Cover("waits", delivered_at or 0.0) if step["state"] in DELIVERED_STATES else Cover("working")
        return said

    def recover(self) -> int:
        """For a starting bridge, after `ReviewStore.recover`: end every reservation that never got its audit (module note,
        A RESTART), and say how many there were."""
        with self._db.write() as conn:
            sql = "UPDATE lead_reviews SET state = 'ended', reason = 'interrupted', at = ? WHERE state = 'reserved'"
            return conn.execute(sql, (self._clock(),)).rowcount


class _NotAllowed(Exception):
    """The run was held or ended, or its wait was over, before the audit was made."""
