"""A `lead tell`'s receipt: every tell a lead may make gets a T-id and a stored outcome.

── WHY A RECEIPT ─────────────────────────────────────────────────────────────
A tell used to answer `delivered` when its line was gone from the waiting list after one flush. Gone
also means DROPPED: superseded by a tell the lead sent a moment later, taken back with `lead drop`, or a
new agent wearing the worker's name. Each of those read as typed, and a refused tell had no id at all,
so neither the lead nor anyone auditing the run could say what became of a message. So the answer is
now read off the line's own row, in the transaction that writes it down, and each tell names exactly
one of:

  delivered   typed into the worker's pane and seen to leave the input (pane_typist.py § SUBMITTED)
  queued      waiting for the worker; `reason` is why it waits right now
  refused     never queued, or dropped before this tell answered; `reason` is why

── ONE ID, FOR EVERY TELL THE LEAD WAS ALLOWED TO MAKE ─────────────────────────
A caller who leads the run gets a receipt; one who leads nothing gets a plain refusal, and nothing is
written. The T-id is the line's `typed_queue` id (pane_typist.py § QUEUED), so `lead drop T-…`,
`lead status` § QUEUED and this receipt all name the same thing, and a refused tell reserves one as a
row born dropped. `lead_tells` (rack_db.py) keeps what the tell ANSWERED, never changed after; the
line's own row keeps what has happened to it since, in the typist's trail (pane_typist.py § SUBMITTED:
`typed_at`, `delivered_at` and its `receipt`, `dropped`), read from there and never copied here. `lead receipt T-…` shows both, so a tell that answered
`queued` and went stale an hour on reads as exactly that.

── ONE TRANSACTION PER DECISION ──────────────────────────────────────────────
Under the typist's `transaction` (its claim lock, then the database's), so no flush claim, hook
settle or drop lands between the parts:

  accept   reopen every question whose answer was dropped since the last sweep, supersede the step's
           waiting tells and reopen the questions they had answered, check the question this one
           answers is open and this run's, queue the line, write the receipt, resolve the question.
           Any refusal rolls all of it back, the typist's memory of the dropped lines included, and
           writes a refused receipt. Only a tell that did not end refused leaves a `told` event.
  answer   after the flush, read the line's row: delivered, dropped (refused) or waiting (queued).

── AN ANSWER IS KEPT ─────────────────────────────────────────────────────────
A worker that asked with `--assume` works on, so its pane is busy and the answer waits. Dropped at the 20-minute limit,
it never arrived, and the worker built what the lead had ruled out. So a tell that answers a question waits until it
is delivered, as `--keep-until-delivered` does. The lead can still replace it or take it back, and the step's end drops
it. It counts for no `KEPT_MAX`: a question takes one answer, so the worker's questions bound them. What a worker that
finishes first is told: owned by lead/service.py § READY WITH A TELL UNREAD — see the note there.

A question is resolved only by an answer that was queued. When that answer's line is dropped before
it arrives (superseded, taken back, the name reused), the question opens again (`reopen`), so
the lead sees it in `lead status` and may answer it again instead of being told it is settled. A
refused answer never touches the question at all.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from typing import Any

from tldrack.lead.brief import note_of
from tldrack.lead.runs import LeadError
from tldrack.pane_typist import PaneTypist

DELIVERED, QUEUED, REFUSED = "delivered", "queued", "refused"
OUTCOMES = (DELIVERED, QUEUED, REFUSED)
SUPERSEDED = "superseded"
STEP_ID_MAX = 64
TELL_KIND = "tell"
#: The kept tells (lead/service.py § A TELL WHILE ITS WORKER SPAWNS) one worker may have waiting at once: no age
#: limit clears them, so the lead does, with `--supersede` or `lead drop`. Answers are not among them (§ AN ANSWER IS KEPT).
KEPT_MAX = 3
#: The receipts whose tell resolved a question and whose line was dropped since (`reopen`).
ANSWERS_DROPPED = (
    "SELECT t.id, t.question FROM lead_tells t JOIN typed_queue q ON q.id = t.id "
    "WHERE t.question_settled = 1 AND q.dropped IS NOT NULL"
)


class TellRefused(LeadError):
    """A refused tell that was written down: its receipt rides on the error's answer."""

    def __init__(self, message: str, status: int, receipt: Mapping[str, Any]) -> None:
        super().__init__(message, status)
        self.receipt = dict(receipt)


def tell_id(item_id: int) -> str:
    return f"T-{item_id}"


class Tells:
    """The receipts, over the typist's queue and database (one file: rack_db.py owns why)."""

    def __init__(self, typist: PaneTypist, clock: Callable[[], float]) -> None:
        self.typist = typist
        self._clock = clock

    # ── writing ───────────────────────────────────────────────────────────────

    def _record(
        self,
        conn: sqlite3.Connection,
        item_id: int,
        run_id: str,
        step_id: str,
        outcome: str,
        reason: str | None,
        *,
        question: str | None,
        source: str | None,
        settled: bool = False,
        superseded: int = 0,
    ) -> None:
        conn.execute(
            "INSERT INTO lead_tells (id, run_id, step_id, at, outcome, reason, question, question_settled, source, "
            "superseded) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (item_id, run_id, step_id, self._clock(), outcome, reason, question, int(settled), source, superseded),
        )

    def refuse(
        self,
        run_id: str,
        step_id: str,
        session: str | None,
        text: str,
        error: LeadError,
        *,
        question: str | None = None,
        source: str | None = None,
    ) -> TellRefused:
        """Write down a tell refused before it was queued; the error to raise carries its receipt."""
        step_id = step_id[:STEP_ID_MAX]
        reason = str(error)
        with self.typist.transaction() as conn:
            item_id = self.typist.refuse(session or "", TELL_KIND, text, reason, conn=conn)
            self._record(conn, item_id, run_id, step_id, REFUSED, reason, question=question, source=source)
        return TellRefused(reason, error.status, self.receipt(item_id) or {})

    def accept(
        self,
        run: Mapping[str, Any],
        step: Mapping[str, Any],
        line: str,
        lineage: str | None,
        *,
        question: str | None,
        resolution: str,
        source: str | None,
        supersede: bool,
        raw: str,
        after: int | None = None,
        keep: bool = False,
    ) -> tuple[int, int]:
        """Queue one tell (§ ONE TRANSACTION PER DECISION): its id and how many earlier tells it
        superseded. A refusal raises `TellRefused` with nothing changed but its own receipt. `after` and
        `keep`: a tell bound behind its worker's brief, and one kept until delivered (pane_typist.py
        § BOUND AND KEPT); `lineage` is None for a bound one, which its worker's proof pins."""
        session = step["worker_session"]
        try:
            with self.typist.transaction() as conn:
                # First, whatever answer was dropped since the last sweep: its question is open, not "already resolved".
                self._reopen(conn)
                superseded = 0
                if supersede:
                    # The lead says this tell replaces what it said before: the older ones are never typed.
                    superseded = self.typist.drop_pending(session, SUPERSEDED, kinds=(TELL_KIND,), conn=conn)
                    self._reopen(conn)
                if question:
                    self._check_question(conn, run["id"], question)
                if keep and not question:
                    self._check_kept(conn, session)
                item_id = self.typist.queue(
                    session, lineage, TELL_KIND, line, after=after, keep=keep or bool(question), conn=conn
                )
                self._record(
                    conn,
                    item_id,
                    run["id"],
                    step["step_id"],
                    QUEUED,
                    None,
                    question=question,
                    source=source,
                    settled=bool(question),
                    superseded=superseded,
                )
                if question:
                    conn.execute(
                        "UPDATE worker_questions SET state = 'resolved', resolution = ?, source = ?, decision_key = NULL "
                        "WHERE id = ? AND state = 'open'",
                        (resolution[:1000], source, question),
                    )
        except TellRefused:
            raise
        except LeadError as err:
            raise self.refuse(run["id"], step["step_id"], session, raw, err, question=question, source=source) from err
        return item_id, superseded

    @staticmethod
    def _check_kept(conn: sqlite3.Connection, session: str) -> None:
        waiting = conn.execute(
            "SELECT COUNT(*) FROM typed_queue WHERE session = ? AND kind = ? AND keep = 1 AND delivered_at IS NULL "
            "AND dropped IS NULL AND id NOT IN (SELECT id FROM lead_tells WHERE question IS NOT NULL)",
            (session, TELL_KIND),
        ).fetchone()[0]
        if waiting >= KEPT_MAX:
            raise LeadError(
                f"this worker already has {waiting} kept tells waiting (at most {KEPT_MAX}): `--supersede` them, "
                "`lead drop` one, or send this one without --keep-until-delivered",
                429,
            )

    @staticmethod
    def _check_question(conn: sqlite3.Connection, run_id: str, qid: str) -> None:
        row = conn.execute("SELECT run_id, state FROM worker_questions WHERE id = ?", (qid,)).fetchone()
        if row is None or row["run_id"] != run_id:
            raise LeadError(f"no question {qid} in {run_id}", 404)
        if row["state"] != "open":
            raise LeadError(f"{qid} is already {row['state']}: its answer would be a second one", 409)

    def answer(self, item_id: int, *, hold: str | None, ahead: int) -> dict:
        """What the tell answers once its flush ran: read off its line in the transaction that stores it,
        so a hook settle or a drop that raced the flush is what it says, never inferred from absence."""
        with self.typist.transaction() as conn:
            line = self.typist.line(item_id, conn=conn) or {}
            if line.get("delivered_at") is not None:
                outcome, reason = DELIVERED, None
            elif line.get("dropped") is not None:
                outcome, reason = REFUSED, f"dropped before it was typed: {line['dropped']}"
            else:
                waiting = f"{ahead} older line(s) for this worker go first" if ahead else "waiting for the next flush"
                outcome, reason = QUEUED, hold or line.get("hold") or line.get("last_hold") or waiting
            conn.execute("UPDATE lead_tells SET outcome = ?, reason = ? WHERE id = ?", (outcome, reason, item_id))
            if outcome == REFUSED:
                self._reopen(conn)
        return self.receipt(item_id) or {}

    def reopen(self) -> list[str]:
        """Open again every question whose queued answer was dropped before it arrived (§ ONE
        TRANSACTION PER DECISION). The question ids opened. Every flush asks, so it writes only when a
        read finds one."""
        with self.typist.db.read() as conn:
            if not conn.execute(ANSWERS_DROPPED).fetchall():
                return []
        with self.typist.transaction() as conn:
            return self._reopen(conn)

    @staticmethod
    def _reopen(conn: sqlite3.Connection) -> list[str]:
        rows = conn.execute(ANSWERS_DROPPED).fetchall()
        opened: list[str] = []
        for row in rows:
            # Only this answer could have resolved it: a second answer to a resolved question is refused.
            changed = conn.execute(
                "UPDATE worker_questions SET state = 'open', resolution = NULL, source = NULL WHERE id = ? AND state = 'resolved'",
                (row["question"],),
            ).rowcount
            conn.execute("UPDATE lead_tells SET question_settled = 0 WHERE id = ?", (row["id"],))
            if changed:
                opened.append(row["question"])
        return opened

    # ── reading ───────────────────────────────────────────────────────────────

    def last_delivered(self, run_id: str) -> dict[tuple[str, str], dict]:
        """Per (step, worker lineage), the newest tell of `run_id` the typist delivered, `{id, at}`: one read per run,
        for the watcher's `told` (lead/watcher.py § LIVE CHILDREN). A tell dropped or still waiting is not here."""
        with self.typist.db.read() as conn:
            rows = conn.execute(
                "SELECT t.step_id, q.lineage, t.id, MAX(q.delivered_at) AS at FROM lead_tells t "
                "JOIN typed_queue q ON q.id = t.id "
                "WHERE t.run_id = ? AND q.delivered_at IS NOT NULL AND q.lineage IS NOT NULL "
                "GROUP BY t.step_id, q.lineage",
                (run_id,),
            ).fetchall()
        # SQLite takes a bare column of a MAX() aggregate from the row holding that maximum: `id` is that tell's.
        return {(row["step_id"], row["lineage"]): {"id": row["id"], "at": row["at"]} for row in rows}

    def receipt(self, item_id: int, *, run_id: str | None = None) -> dict | None:
        """One receipt: what the tell answered, and what its line has done since (`now`: delivered,
        queued or dropped, with `dropped` naming why). None when no tell of `run_id` has that id."""
        with self.typist.db.read() as conn:
            row = conn.execute(
                "SELECT t.*, q.delivered_at, q.dropped, q.session, q.typed_at, q.receipt AS proof, q.last_hold, q.keep, q.text "
                "FROM lead_tells t JOIN typed_queue q ON q.id = t.id "
                "WHERE t.id = ?",
                (item_id,),
            ).fetchone()
        if row is None or (run_id is not None and row["run_id"] != run_id):
            return None
        now = DELIVERED if row["delivered_at"] is not None else "dropped" if row["dropped"] is not None else QUEUED
        return {
            "id": tell_id(row["id"]),
            "run": row["run_id"],
            "step_id": row["step_id"],
            "at": row["at"],
            "outcome": row["outcome"],
            "reason": row["reason"],
            "question": row["question"],
            "source": row["source"],
            "superseded": row["superseded"],
            "now": now,
            "typed_at": row["typed_at"],
            "delivered_at": row["delivered_at"],
            # What proved it sent (pane_typist.py `RECEIPTS`): the typist's own record, never a second copy.
            "proof": row["proof"],
            "dropped": row["dropped"],
            # Kept until delivered (pane_typist.py § BOUND AND KEPT), and why it waits now: the typist's own trail.
            "keep": bool(row["keep"]),
            "hold": row["last_hold"] if now == QUEUED else None,
            # A long tell went as a file the line names (lead/service.py § A LONG TELL IS A FILE): which one.
            "note": note_of(row["text"]) if row["outcome"] != REFUSED else None,
        }


def refused_body(err: TellRefused) -> dict:
    """A refused tell's answer: the refusal, its receipt's id and reason, and the fields of a tell's
    answer as a refusal reads them, so a client reads one shape whatever the outcome."""
    receipt = err.receipt
    return {
        "ok": False,
        "error": str(err),
        "id": receipt.get("id"),
        "outcome": REFUSED,
        "reason": receipt.get("reason") or str(err),
        "queued": False,
        "delivered": False,
    }


def receipt_text(receipt: Mapping[str, Any]) -> str:
    """One receipt as the lead reads it: `T-7 S3 queued (a draft is in the input box); now delivered`."""
    said = receipt["outcome"] + (f" ({receipt['reason']})" if receipt.get("reason") and receipt["outcome"] != REFUSED else "")
    if receipt["outcome"] == REFUSED:
        said += f": {receipt['reason']}"
    line = f"{receipt['id']} {receipt['step_id']} {said}"
    if receipt["outcome"] != REFUSED:
        why = receipt["dropped"] if receipt["now"] == "dropped" else f"by {receipt['proof']}" if receipt.get("proof") else None
        line += f"; now {receipt['now']}" + (f" ({why})" if why else "")
        if receipt.get("keep") and receipt["now"] == QUEUED:
            line += f"; kept until delivered, waiting: {receipt.get('hold') or 'not tried yet'}"
    if receipt.get("note"):
        line += f"; kept as a file: '{receipt['note']['path']}'"
    if receipt.get("question"):
        line += f"; answers {receipt['question']}"
    return line
