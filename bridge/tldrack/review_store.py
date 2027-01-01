"""Reviews' store: every audit of a branch or a finished turn, with the report it ended in, kept after the session, its terminal and
the bridge that ran it are gone.

THE WIRE is `schemas/src/reviews.ts`: the shapes, the bounds and the rules between them. The constants below, and the shared
ones of `review_wire.py`, are its Python twin, pinned by `schemas/tests/twins.test.ts`; the behavior is pinned by replaying
the audits of `schemas/tests/fixtures/reviews.json`. Targets, digests, freshness, reports, counts and usage arrive as plain JSON:
`review_evidence.py` and `reviewer.py` make and check them. This store checks what it relies on, and no more.

ONE AUDIT IS ONE ATTEMPT, and its id is the fence. `reserve` makes it, `pin` names the evidence, `send` says the reviewer
is about to get it, and one end closes it: a report, a reason or a cancel. Every write names the attempt and lands only
while it is in the state the write needs, so what comes for an attempt that is over changes nothing and is told so
(`changed: False`). A rerun is another audit with its own id, numbered after the one before it: an answer to the old
attempt can never land on the new one.

NOTHING IS SENT TWICE. A target with an audit answers a second `reserve` with its newest one. `send` commits before the
reviewer is started, so a bridge that stops in between leaves an attempt that may have been charged and says so, never
one that was charged and looks unsent. `recover` closes what a stopped bridge left as `interrupted`. It starts nothing.
Who may ask for another attempt: owned by `review_service.py` — see the note there.

ROOM IS TAKEN AT THE START. `reserve` counts the largest report and status an attempt can end with, and refuses (`full`)
before anything is sent. An attempt that is over gives back what it did not use. So a cancel, an end, a save and a
freshness check never ask for room: once reserved, they fit. Nothing is ever evicted.

THREE SEPARATE FACTS, as on the wire. An end never moves once written. `freshness` moves by itself: a report on older work
stays a report on that work, and work known to have moved stays `stale` when its source can no longer be read. `saves` say
which defects reached the findings; a new report's are all `not_tried`, so a stop before the first save shows as unsaved.
The store does not know the Shared memory switch, so a report is readable whatever the switch says.

WHAT IS KEPT is the report: what was claimed, on which evidence, by label, digest and a short excerpt. A packet is refused
(`ReportEnd`), so the texts the reviewer read are never stored here, and neither is a transcript or a login. Report text
leaves only through `detail`. Nothing here logs, and no message quotes what it refused.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import KW_ONLY, asdict, dataclass
from types import MappingProxyType
from typing import Any

from tldrack.claude_cli import MODEL_ALIASES
from tldrack.findings import FINDING_HISTORY_MAX, FINDING_ID_RE, compact_json, utf8_bytes
from tldrack.rack_db import RackDb, where
from tldrack.review_wire import (
    REVIEW_CONCERNS_MAX,
    REVIEW_DIGEST_RE,
    REVIEW_EXCERPT_MAX_BYTES,
    REVIEW_REPORT_MAX_BYTES,
    REVIEWS_PAGE_DEFAULT,
    REVIEWS_PAGE_MAX,
    TARGET_FIELDS,
    ReviewRefused,
)
from tldrack.shared_memory import AUTHOR_NAME_MAX

# ── The twin of schemas/src/reviews.ts ────────────────────────────────────────────────────────────────────────────
# Bounds, patterns, states and reasons: owned by schemas/src/reviews.ts — see the notes there.

REVIEW_STORE_MAX = 10_000
REVIEW_STORE_MAX_BYTES = 512 * 1024 * 1024

REVIEW_STATES = ("reserved", "running", "complete", "incomplete")
#: Whether anything had been sent by then.
REVIEW_INCOMPLETE_REASONS: Mapping[str, str] = MappingProxyType(
    {
        "off": "before",
        "platform": "before",
        "client_version": "before",
        "no_login": "before",
        "login_refused": "before",
        "not_subscription": "either",
        "canary_failed": "before",
        "plan_unknown": "before",
        "plan_window": "either",
        "evidence_missing": "before",
        "evidence_changed": "before",
        "evidence_too_large": "before",
        "cancelled": "either",
        "interrupted": "either",
        "timeout": "after",
        "limit_reached": "after",
        "output_too_large": "after",
        "client_error": "after",
        "no_answer": "after",
        "invalid_answer": "after",
        "missing_proof": "after",
    }
)
#: Why a confirmed defect is not a finding.
REVIEW_UNSAVED_REASONS = ("not_tried", "off", "full", "unreachable", "refused")
#: The wire's cap on the longest of them.
_TARGET_PART_MAX = 128
_REPORT_FIELDS = {"target", "tasks", "omissions", "evidence", "coverage", "concerns"}
#: A report of a packet from before the field has none.
_LATER_REPORT_FIELDS = {"changed_files"}
_EVIDENCE_FIELDS = {"id", "kind", "label", "digest", "excerpt"}
_ACTIVE = ("reserved", "running")

#: The most a status takes as JSON without its saves, and one save. What usage and freshness may take of it is held below.
STATUS_ROOM_BYTES = 4 * 1024
SAVE_ROOM_BYTES = 96
_USAGE_MAX_BYTES = 1024
_FRESHNESS_MAX_BYTES = 256
#: What an attempt that is not over counts for.
AUDIT_ROOM_BYTES = STATUS_ROOM_BYTES + REVIEW_CONCERNS_MAX * SAVE_ROOM_BYTES + REVIEW_REPORT_MAX_BYTES


def _need(holds: bool, message: str) -> None:
    if not holds:
        raise ValueError(message)


def _is_count(value: object, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


# ── How an attempt ends ───────────────────────────────────────────────────────────────────────────────────────
# Each checks itself when made, so a bad one is refused before the attempt is touched.


@dataclass(frozen=True)
class ReportEnd:
    """A checked report: `complete`, or `incomplete` for `missing_proof` when a task stayed unproven. A complete review says
    what it used, so without `usage` it is not one: end it with `client_error`."""

    report: Mapping[str, Any]
    counts: Mapping[str, int]
    usage: Mapping[str, Any] | None

    def __post_init__(self) -> None:
        _need(set(self.report) - _LATER_REPORT_FIELDS == _REPORT_FIELDS, "a report has the wire's fields and no others")
        for item in self.report["evidence"]:
            _need(
                set(item) == _EVIDENCE_FIELDS, "a report's evidence is a label, a digest and an excerpt, never the packet's text"
            )
            excerpt = item["excerpt"]
            _need(excerpt is None or utf8_bytes(excerpt) <= REVIEW_EXCERPT_MAX_BYTES, "an excerpt is past its cap")
        _need(
            utf8_bytes(compact_json(self.report)) <= REVIEW_REPORT_MAX_BYTES,
            f"a report is at most {REVIEW_REPORT_MAX_BYTES} bytes",
        )
        _need(len(self.report["concerns"]) <= REVIEW_CONCERNS_MAX, f"a report has at most {REVIEW_CONCERNS_MAX} concerns")
        _need(self.counts["defects"] == len(self.defects), "the counts are of another report")
        _need(self.usage is not None or self.counts["unproven"] > 0, "a complete review says what it used")
        _usage(self.usage)

    @property
    def defects(self) -> tuple[str, ...]:
        """The concerns that become findings, by id."""
        return tuple(concern["id"] for concern in self.report["concerns"] if concern["kind"] == "defect")

    @property
    def reason(self) -> str | None:
        return "missing_proof" if self.counts["unproven"] else None


@dataclass(frozen=True)
class NoReportEnd:
    """An attempt with no report, and why. `usage` is what the call said it used; None when that is not known."""

    reason: str
    usage: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        _need(self.reason in REVIEW_INCOMPLETE_REASONS, "an attempt ends for one of the wire's reasons")
        _need(self.reason != "missing_proof", "missing proof comes with its report")
        _usage(self.usage)


def _usage(usage: Mapping[str, Any] | None) -> None:
    _need(usage is None or utf8_bytes(compact_json(usage)) <= _USAGE_MAX_BYTES, f"usage is at most {_USAGE_MAX_BYTES} bytes")


# ── What a read answers ───────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ReviewStatus:
    """One audit without a word of its report: the wire's `review_status_schema`, field for field."""

    id: str
    seq: int
    target: Mapping[str, str]
    label: str
    attempt: int
    rerun_of: str | None
    model: str
    evidence_digest: str | None
    requested_at: float
    sent_at: float | None
    ended_at: float | None
    state: str
    reason: str | None
    usage: Mapping[str, Any] | None
    counts: Mapping[str, int] | None
    freshness: Mapping[str, Any]
    saves: tuple[Mapping[str, Any], ...]

    @property
    def over(self) -> bool:
        return self.state not in _ACTIVE

    @property
    def unsaved(self) -> tuple[str, ...]:
        """Confirmed defects no finding holds yet: what a save retry sends."""
        return tuple(save["concern"] for save in self.saves if save["state"] == "unsaved")

    def wire(self) -> dict[str, Any]:
        return {**asdict(self), "saves": [dict(save) for save in self.saves]}


@dataclass(frozen=True)
class ReviewWrite:
    """The audit as it stands after a write, and whether this write is what changed it."""

    review: ReviewStatus
    changed: bool


@dataclass(frozen=True)
class ReviewPage:
    """Newest first. `next_before` is None when it reached the oldest audit."""

    reviews: tuple[ReviewStatus, ...]
    next_before: int | None

    def wire(self) -> dict[str, Any]:
        return {"reviews": [review.wire() for review in self.reviews], "next_before": self.next_before}


@dataclass(frozen=True)
class ReviewDetail:
    """One audit and its report. Both are None when the id is not there."""

    review: ReviewStatus | None
    report: Mapping[str, Any] | None

    def wire(self) -> dict[str, Any]:
        return {"review": self.review.wire() if self.review is not None else None, "report": self.report}


#: Ties a new or a found audit to who asked for it (its id, whether it is new), or raises, and then nothing was made.
Bind = Callable[[sqlite3.Connection, str, bool], None]
#: Whether an attempt may still be sent, asked with the write that says it was.
Allowed = Callable[[sqlite3.Connection, str], bool]


def _always(_conn: sqlite3.Connection, _audit_id: str) -> bool:
    return True


# ── The store ─────────────────────────────────────────────────────────────────────────────────────────────────

_COLUMNS = (
    f"id, seq, {', '.join(TARGET_FIELDS)}, label, attempt, rerun_of, model, evidence_digest,"
    " requested_at, sent_at, ended_at, state, reason, usage, counts, freshness, saves"
)
_OF_TARGET = " AND ".join(f"{name} = ?" for name in TARGET_FIELDS)
_JSON_COLUMNS = ("usage", "counts", "freshness", "saves")


def _status(row: sqlite3.Row) -> ReviewStatus:
    fields = dict(row)
    target = {name: fields.pop(name) for name in TARGET_FIELDS}
    parsed: dict[str, Any] = {name: json.loads(fields[name]) if fields[name] is not None else None for name in _JSON_COLUMNS}
    return ReviewStatus(**{**fields, **parsed, "target": target, "saves": tuple(parsed["saves"])})


def find_audit(conn: sqlite3.Connection, audit_id: str) -> ReviewStatus | None:
    """One audit inside the caller's own transaction: a LEAD run's reviews read theirs with it (lead/reviews.py)."""
    row = conn.execute(f"SELECT {_COLUMNS} FROM review_audits WHERE id = ?", (audit_id,)).fetchone()
    return _status(row) if row is not None else None


def _known(conn: sqlite3.Connection, audit_id: str) -> ReviewStatus:
    found = find_audit(conn, audit_id)
    if found is None:
        raise ReviewRefused("unknown_review", "no such review")
    return found


def _newest(conn: sqlite3.Connection, target: Mapping[str, str]) -> ReviewStatus | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM review_audits WHERE {_OF_TARGET} ORDER BY attempt DESC LIMIT 1",
        tuple(target[name] for name in TARGET_FIELDS),
    ).fetchone()
    return _status(row) if row is not None else None


def _update(conn: sqlite3.Connection, audit: ReviewStatus, **columns: object) -> ReviewWrite:
    names = ", ".join(f"{name} = ?" for name in columns)
    conn.execute(f"UPDATE review_audits SET {names} WHERE seq = ?", (*columns.values(), audit.seq))
    return ReviewWrite(_known(conn, audit.id), changed=True)


def _checked_target(target: Mapping[str, str]) -> dict[str, str]:
    _need(set(target) == set(TARGET_FIELDS), f"a target is {', '.join(TARGET_FIELDS)}, and nothing else")
    parts = target.values()
    _need(all(isinstance(part, str) and 1 <= len(part) <= _TARGET_PART_MAX for part in parts), "a target's parts are short ids")
    return dict(target)


def _checked_model(model: str) -> str:
    _need(model in MODEL_ALIASES, "a review runs on one of the client's model aliases")
    return model


def _checked_request(target: Mapping[str, str], label: str, model: str) -> dict[str, str]:
    """The target of a first attempt, once everything it is stored with is held to its bounds."""
    _need(1 <= len(label) <= AUTHOR_NAME_MAX, f"a session's label is 1 to {AUTHOR_NAME_MAX} characters")
    _checked_model(model)
    return _checked_target(target)


def _new_id() -> str:
    return f"audit-{secrets.token_hex(6)}"


@dataclass(frozen=True)
class ReviewStore:
    """Audits in rack.sqlite. Each write is one `RackDb.write()`: it reads the attempt and moves it under the file's write
    lock, so of a cancel and an answer at once, in this process or another, the second sees what the first left."""

    db: RackDb
    _: KW_ONLY
    clock: Callable[[], float] = time.time
    new_id: Callable[[], str] = _new_id

    # ── The attempt, from its start to its end ──

    def reserve(self, target: Mapping[str, str], *, label: str, model: str) -> ReviewWrite:
        """The first attempt at `target`. A target that has an audit, in any state, answers with its newest one: that is what
        a double click, a lost reply and a second page get. `label` is the session's name now."""
        wanted = _checked_request(target, label, model)
        with self.db.write() as conn:
            newest = _newest(conn, wanted)
            if newest is not None:
                return ReviewWrite(newest, changed=False)
            return self._create(conn, wanted, label, model, before=None)

    def rerun(self, audit_id: str, *, model: str) -> ReviewWrite:
        """One more attempt at the target of `audit_id`, once that is over and nothing came after it. Otherwise the target's
        newest attempt, so the same request sent twice starts one."""
        _checked_model(model)
        with self.db.write() as conn:
            before = _known(conn, audit_id)
            newest = _newest(conn, before.target) or before
            if newest.id != before.id or not before.over:
                return ReviewWrite(newest, changed=False)
            return self._create(conn, before.target, before.label, model, before=before)

    def claim(self, target: Mapping[str, str], *, label: str, model: str, bind: Bind) -> ReviewWrite:
        """The audit that a LEAD run or an automatic review gets for `target`, tied to its row by `bind` in the same
        transaction, so no attempt is ever there without what it was made for. An attempt that is alive, or one of this model
        that has a report, is that audit and costs nothing. Any other one is history, and this makes the next: a caller that
        may not follow one raises in `bind`."""
        wanted = _checked_request(target, label, model)
        with self.db.write() as conn:
            newest = _newest(conn, wanted)
            if newest is not None and (not newest.over or (newest.counts is not None and newest.model == model)):
                bind(conn, newest.id, False)
                return ReviewWrite(newest, changed=False)
            write = self._create(conn, wanted, label, model, before=newest)
            bind(conn, write.review.id, True)
            return write

    def pin(self, audit_id: str, evidence_digest: str, *, pull: str | None = None) -> ReviewWrite:
        """The evidence is captured: name it, once. `pull` is the link of the pull request it is of (`pull_of`)."""
        _need(REVIEW_DIGEST_RE.fullmatch(evidence_digest) is not None, "evidence is named by its sha256 digest")
        with self.db.write() as conn:
            audit = _known(conn, audit_id)
            if audit.over:
                return ReviewWrite(audit, changed=False)
            _need(audit.evidence_digest is None, "this attempt's evidence is already pinned")
            return _update(conn, audit, evidence_digest=evidence_digest, **({"pull": pull} if pull is not None else {}))

    def send(self, audit_id: str, *, allowed: Allowed = _always) -> ReviewWrite:
        """The reviewer is about to be started. Start it only on `changed: True`: anything else is an attempt that was
        cancelled meanwhile, or one that somebody already sent. `allowed` is asked in the same transaction, and its no ends
        the attempt unsent, as `interrupted`."""
        with self.db.write() as conn:
            audit = _known(conn, audit_id)
            if audit.state != "reserved":
                return ReviewWrite(audit, changed=False)
            _need(audit.evidence_digest is not None, "evidence is pinned before it is sent")
            if not allowed(conn, audit_id):
                return ReviewWrite(self._end(conn, audit, NoReportEnd("interrupted")).review, changed=False)
            return _update(conn, audit, state="running", sent_at=float(self.clock()))

    def finish(self, audit_id: str, end: ReportEnd | NoReportEnd) -> ReviewWrite:
        """Close the attempt. An answer that comes after its end is dropped whole (`changed: False`)."""
        with self.db.write() as conn:
            return self._end(conn, _known(conn, audit_id), end)

    def cancel(self, audit_id: str) -> ReviewWrite:
        """The attempt ends now. One that is over stays as it is."""
        return self.finish(audit_id, NoReportEnd("cancelled"))

    def recover(self) -> tuple[ReviewStatus, ...]:
        """Close every attempt a stopped bridge left open, oldest first, and say which. For a starting bridge, before it takes
        an action: it alone knows that nothing of these runs any more. Called again, it finds nothing."""
        with self.db.write() as conn:
            rows = conn.execute(f"SELECT {_COLUMNS} FROM review_audits WHERE state IN {_ACTIVE} ORDER BY seq").fetchall()
            return tuple(self._end(conn, _status(row), NoReportEnd("interrupted")).review for row in rows)

    # ── What moves after the end ──

    def mark_freshness(self, audit_id: str, freshness: Mapping[str, Any]) -> ReviewWrite:
        """Whether the work still is what was reviewed (`review_freshness_schema`). A check older than the one stored is dropped,
        and so is an `unknown` after a `stale`: the work did move, and a closed session does not take that back."""
        text = compact_json(freshness)
        _need(freshness["state"] in ("current", "stale", "unknown"), "freshness is current, stale or unknown")
        _need(utf8_bytes(text) <= _FRESHNESS_MAX_BYTES, f"freshness is at most {_FRESHNESS_MAX_BYTES} bytes")
        with self.db.write() as conn:
            audit = _known(conn, audit_id)
            forgets = freshness["state"] == "unknown" and audit.freshness["state"] == "stale"
            if forgets or freshness["checked_at"] < audit.freshness["checked_at"]:
                return ReviewWrite(audit, changed=False)
            return _update(conn, audit, freshness=text)

    def mark_saved(self, audit_id: str, concern: str, *, finding: str, rev: int) -> ReviewWrite:
        """A finding holds this defect: the receipt's id and rev."""
        _need(FINDING_ID_RE.fullmatch(finding) is not None, "a receipt names a finding")
        _need(_is_count(rev, 1, FINDING_HISTORY_MAX), "a receipt names a rev")
        return self._save(audit_id, {"concern": concern, "state": "saved", "finding": finding, "rev": rev})

    def mark_unsaved(self, audit_id: str, concern: str, reason: str) -> ReviewWrite:
        """A try to save this defect failed, and why."""
        _need(reason in REVIEW_UNSAVED_REASONS, "a defect is unsaved for one of the wire's reasons")
        return self._save(audit_id, {"concern": concern, "state": "unsaved", "reason": reason})

    # ── Reads ──

    def status(self, audit_id: str) -> ReviewStatus | None:
        with self.db.read() as conn:
            return find_audit(conn, audit_id)

    def pull_of(self, audit_id: str) -> str | None:
        """The link of the pull request an audit is of, None for any other and for one from before it was kept. No part of the
        wire's status: a page has the target, and the finding has this."""
        with self.db.read() as conn:
            row = conn.execute("SELECT pull FROM review_audits WHERE id = ?", (audit_id,)).fetchone()
        return row["pull"] if row is not None else None

    def latest(self, target: Mapping[str, str]) -> ReviewStatus | None:
        """The newest attempt at this exact target: what an offer names."""
        with self.db.read() as conn:
            return _newest(conn, _checked_target(target))

    def history(self, lineage: str | None = None, *, limit: int = REVIEWS_PAGE_DEFAULT, before: int | None = None) -> ReviewPage:
        """Audits newest first by `seq`, which one keeps for good, so nothing written between two pages moves a row. `before`
        is the last page's `next_before`. No report is read."""
        _need(_is_count(limit, 1, REVIEWS_PAGE_MAX), f"a page is 1 to {REVIEWS_PAGE_MAX} reviews")
        among, held = where(("lineage = ?", lineage), ("seq < ?", before))
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM review_audits{among} ORDER BY seq DESC LIMIT ?",
                (*held, limit + 1),
            ).fetchall()
        reviews = tuple(_status(row) for row in rows[:limit])
        return ReviewPage(reviews, reviews[-1].seq if len(rows) > limit else None)

    def detail(self, audit_id: str) -> ReviewDetail:
        with self.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file: a status and its report
            found = find_audit(conn, audit_id)
            if found is None:
                return ReviewDetail(None, None)
            row = conn.execute("SELECT report FROM review_reports WHERE audit = ?", (found.seq,)).fetchone()
        return ReviewDetail(found, json.loads(row["report"]) if row is not None else None)

    # ── Inside the caller's transaction ──

    def _create(
        self, conn: sqlite3.Connection, target: Mapping[str, str], label: str, model: str, *, before: ReviewStatus | None
    ) -> ReviewWrite:
        held, newest, used = conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(seq), 0), COALESCE(SUM(bytes), 0) FROM review_audits"
        ).fetchone()
        if held >= REVIEW_STORE_MAX or used + AUDIT_ROOM_BYTES > REVIEW_STORE_MAX_BYTES:
            raise ReviewRefused("full", "the review store has no room for another review")
        audit_id = self.new_id()
        while find_audit(conn, audit_id) is not None:
            audit_id = self.new_id()
        at = float(self.clock())
        attempt, rerun_of = (before.attempt + 1, before.id) if before is not None else (1, None)
        columns = {
            "seq": newest + 1,
            "id": audit_id,
            **target,
            "label": label,
            "attempt": attempt,
            "rerun_of": rerun_of,
            "model": model,
            "requested_at": at,
            "state": "reserved",
            "freshness": compact_json({"state": "current", "checked_at": at}),
            "saves": "[]",
            "bytes": AUDIT_ROOM_BYTES,
        }
        marks = ", ".join("?" * len(columns))
        conn.execute(f"INSERT INTO review_audits ({', '.join(columns)}) VALUES ({marks})", tuple(columns.values()))
        return ReviewWrite(_known(conn, audit_id), changed=True)

    def _end(self, conn: sqlite3.Connection, audit: ReviewStatus, end: ReportEnd | NoReportEnd) -> ReviewWrite:
        if audit.over:
            return ReviewWrite(audit, changed=False)
        sent = audit.sent_at is not None
        _need(sent or end.usage is None, "what was never sent used nothing")
        _need(
            end.reason is None or REVIEW_INCOMPLETE_REASONS[end.reason] != ("before" if sent else "after"),
            "that is no end of this state",
        )
        report, counts = "", None
        defects: tuple[str, ...] = ()
        if isinstance(end, ReportEnd):
            _need(sent, "only what was sent has a report")
            _need(end.report["target"] == audit.target, "the report is about another target")
            report, defects, counts = compact_json(end.report), end.defects, compact_json(end.counts)
            conn.execute("INSERT INTO review_reports (audit, report) VALUES (?, ?)", (audit.seq, report))
        return _update(
            conn,
            audit,
            state="complete" if end.reason is None else "incomplete",
            reason=end.reason,
            ended_at=float(self.clock()),
            usage=compact_json(end.usage) if end.usage is not None else None,
            counts=counts,
            saves=compact_json([{"concern": concern, "state": "unsaved", "reason": "not_tried"} for concern in defects]),
            bytes=STATUS_ROOM_BYTES + len(defects) * SAVE_ROOM_BYTES + utf8_bytes(report),
        )

    def _save(self, audit_id: str, save: Mapping[str, Any]) -> ReviewWrite:
        """Put one defect's save in its place. A saved defect stays saved with its first receipt: a slower try that failed, or
        the same submission sent again, says nothing new."""
        with self.db.write() as conn:
            audit = _known(conn, audit_id)
            _need(save["concern"] in {each["concern"] for each in audit.saves}, "a save names a confirmed defect of the report")
            if save["concern"] not in audit.unsaved:
                return ReviewWrite(audit, changed=False)
            return _update(
                conn, audit, saves=compact_json([save if each["concern"] == save["concern"] else each for each in audit.saves])
            )
