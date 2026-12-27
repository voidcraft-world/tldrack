"""Findings' store: a bug noticed beside the work, kept with its evidence until the operator decides about it.

THE WIRE is `schemas/src/findings.ts`: the shapes, the bounds, the transitions and the refusals. The constants below are
its Python twin, pinned by `schemas/tests/twins.test.ts`; the behavior is pinned by replaying
`schemas/tests/fixtures/findings-exchange.json` against this store.

NOT A MEMORY VALUE. Findings live in their own tables of rack.sqlite (`rack_db.py` V20), which no memory key reaches.
`promote` reads a note and never writes one; `shared_memory.py` knows nothing of a finding.

A FINDING IS WHAT IT WAS MADE WITH, PLUS A HISTORY. `findings.made` (the report or the copied note, its observer and its
place) is written once. Everything after is an entry in `finding_entries`: a repeat, a link, a decision with its reason,
each with its actor and its time. The head (`state`, `rev`, `repeats`, `updated_at`) follows the newest entry in the same
transaction, and `rev` is the number of entries. Triggers refuse an edited entry and a removed row, so a later bug here
cannot lose a decision either.

ONE TRANSACTION PER WRITE. Each write reads what it depends on (the retry id, the finding's rev, the note, the caps) and
appends inside one `RackDb.write()`: `BEGIN IMMEDIATE` takes the file's write lock before the read, so of two decisions
at one rev, in this process or another, the second reads what the first committed and is refused with it. A refusal at
any point rolls the whole write back.

SAFE TO RETRY. A `submission_id` belongs to its producer: the session's lineage, or the audit. Its entry keeps the digest
of the submission as parsed, so the same submission answers with the first receipt and another body under that id is a
conflict. A note is promoted once per key and rev (a rev never comes back: `shared_memory.py` § A revision). A replay is
answered before any cap is read: a full store still says that the first one landed.

FULL IS A REFUSAL, NEVER AN EVICTION, on every cap. Nothing here removes a row, so the last FINDING_STORE_DECISION_BYTES
of the store are kept for links and decisions: a store that agents filled still takes what the operator decides.

WHO IS THE CALLER'S TO PROVE. `FindingProducer` is what the bridge resolved (the pane's lineage, the audit), never a
field of a request: a submission that names an author, a source or a state is refused. `promote`, `link` and `transition`
are the operator's; the route holds them behind the decision secret.

TEXT STAYS ON ITS ROUTE. Nothing here logs, no refusal's message quotes what it refused, and `counts` reads only indexes.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from tldrack.plans import LINEAGE
from tldrack.rack_db import RackDb
from tldrack.shared_memory import (
    AUTHOR_NAME_MAX,
    MEMORY_KEY_MAX,
    MEMORY_KEY_RE,
    MEMORY_REV_MAX,
    MemoryScope,
    query_fields,
    read_record,
)

# ── The twin of schemas/src/findings.ts ───────────────────────────────────────────────────────────────────────────
# Routes, bounds, patterns, transitions and refusals: owned by schemas/src/findings.ts — see the notes there.

FINDINGS_ROUTE = "/findings"
FINDINGS_COUNTS_ROUTE = "/findings/counts"
FINDINGS_ACTION_ROUTE = "/findings/action"
FINDINGS_FIX_ROUTE = "/findings/fix"
FINDINGS_MATCH_ROUTE = "/findings/match"

FINDING_DESCRIPTION_MAX_BYTES = 4096
FINDING_NOTE_MAX_BYTES = 2048
FINDING_EVIDENCE_MAX_BYTES = 4096
FINDING_EVIDENCE_MAX = 10
FINDING_LINK_MAX = 2048
FINDING_SUBMISSION_MAX_BYTES = 16 * 1024
FINDING_BODY_MAX_BYTES = 36 * 1024
FINDING_HISTORY_MAX = 500
FINDING_REPEATS_MAX = 100
FINDING_CLAIMS_MAX = 50
FINDING_GROUP_MAX = 100
FINDING_PRODUCER_MAX = 200
FINDING_STORE_MAX = 10_000
FINDING_STORE_MAX_BYTES = 64 * 1024 * 1024
FINDING_STORE_DECISION_BYTES = 4 * 1024 * 1024
FINDINGS_PAGE_DEFAULT = 25
FINDINGS_PAGE_MAX = 100
FINDING_HISTORY_PAGE = 50
FINDING_MATCHES_MAX = 5
FINDING_ERROR_MAX = 500

FINDING_ID_RE = re.compile(r"f-[0-9a-f]{12}")
FINDING_SUBMISSION_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{7,79}")
FINDING_STAMP_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
FINDING_REVISION_RE = re.compile(r"(?:[0-9a-f]{40}|sha256:[0-9a-f]{64})")
FINDING_LINK_RE = re.compile(r"https://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?(?:[/?#][!#-&(-;=?-[\]-_a-~]*)?")
FINDING_NOTE_PREFIX = "observations/"

FINDING_STATES = ("open", "deferred", "resolved", "dismissed")
FINDING_DECISIONS = ("defer", "resolve", "dismiss", "reopen")
FINDING_STANDINGS = ("came_back", "fix_waits", "open", "deferred", "resolved", "dismissed")
FINDING_STRENGTHS = ("strong", "weak")
#: What each decision applies to, and the state it leaves.
FINDING_TRANSITIONS: Mapping[str, tuple[tuple[str, ...], str]] = MappingProxyType(
    {
        "defer": (("open",), "deferred"),
        "resolve": (("open", "deferred"), "resolved"),
        "dismiss": (("open", "deferred"), "dismissed"),
        "reopen": (("deferred", "resolved", "dismissed"), "open"),
    }
)
FINDING_REFUSALS: Mapping[str, int] = MappingProxyType(
    {
        "invalid": 400,
        "no_writer": 403,
        "not_operator": 403,
        "stale_rev": 409,
        "stale_group": 409,
        "stale_note": 409,
        "submission_conflict": 409,
        "unknown_finding": 422,
        "bad_transition": 422,
        "group_cycle": 422,
        "not_grouped": 422,
        "not_a_note": 422,
        "off": 503,
        "full": 507,
    }
)

#: What the wire calls blank.
_BLANK = " \t\r\n"
#: The wire's cap on a run's id and a step's.
_RUN_PART_MAX = 40


def finding_next_state(state: str, decision: str) -> str | None:
    """The state `decision` leaves a finding in, or None when it does not apply to `state`."""
    before, after = FINDING_TRANSITIONS[decision]
    return after if state in before else None


def finding_note_description(value: object) -> str | None:
    """A promoted finding's description: the note's text from its first non-blank character, cut to the longest whole
    characters that fit. None when the value cannot be a finding."""
    if not isinstance(value, str) or _text_issue(value, None) is not None:
        return None
    cut = value.lstrip(_BLANK).encode("utf-8")[:FINDING_DESCRIPTION_MAX_BYTES]
    return cut.decode("utf-8", "ignore")  # only a character the cut went through can be undecodable


# ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────


class FindingRefused(Exception):
    """A refused read or write, which stored nothing: `code` is a key of FINDING_REFUSALS, `reply()` the body. `more` is
    what a 409 carries for the reader to decide again."""

    def __init__(self, code: str, message: str, more: Mapping[str, Any] | None = None) -> None:
        if code not in FINDING_REFUSALS:
            raise ValueError(f"unknown refusal {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.more = dict(more or {})

    @property
    def status(self) -> int:
        return FINDING_REFUSALS[self.code]

    def reply(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "error": self.message, **self.more}


def _invalid(message: str) -> FindingRefused:
    return FindingRefused("invalid", message)


def _full(message: str) -> FindingRefused:
    return FindingRefused("full", message)


# ── Parts ─────────────────────────────────────────────────────────────────────────────────────────────────────


def compact_json(value: object) -> str:
    """Compact JSON: what the byte caps count and what a row keeps."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def utf8_bytes(text: str) -> int:
    return len(text.encode("utf-8"))


def _text_issue(value: object, most: int | None) -> str | None:
    if not isinstance(value, str) or not value.strip(_BLANK):
        return "is text, and not blank"
    # The length check first: a character is at least one byte, so a huge string is refused before it is encoded.
    if most is not None and len(value) > most:
        return f"is at most {most} bytes of UTF-8"
    try:
        size = utf8_bytes(value)
    except UnicodeEncodeError:
        return "is valid Unicode (no lone surrogates)"
    return f"is at most {most} bytes of UTF-8" if most is not None and size > most else None


def _text(name: str, value: object, most: int) -> None:
    issue = _text_issue(value, most)
    if issue is not None:
        raise _invalid(f"{name} {issue}")


def _matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _id(name: str, value: object) -> None:
    if not _matches(FINDING_ID_RE, value):
        raise _invalid(f"{name} is a finding id: f- and 12 hex digits")


def _int(name: str, value: object, low: int, high: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _invalid(f"{name} is an integer from {low} to {high}")


def _is_link(value: object) -> bool:
    return isinstance(value, str) and len(value) <= FINDING_LINK_MAX and _matches(FINDING_LINK_RE, value)


def _lineage(value: object) -> None:
    if not _matches(LINEAGE, value):
        raise _invalid("lineage is a session's lineage id")


# ── Who saw it, and where: resolved by the bridge ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class FindingObserver:
    """Who saw the bug. `id` is the identity (a session's lineage, or an audit's id); `name` is a label of the moment, so
    two sessions that carried one name are two observers."""

    kind: str
    id: str
    name: str

    def __post_init__(self) -> None:
        if self.kind not in ("agent", "reviewer"):
            raise FindingRefused("no_writer", "an observer is an agent or a reviewer")
        if not _matches(LINEAGE if self.kind == "agent" else FINDING_STAMP_RE, self.id):
            raise FindingRefused("no_writer", "a finding needs its observer's lineage, or its audit's id")
        if not (isinstance(self.name, str) and 1 <= len(self.name) <= AUTHOR_NAME_MAX):
            raise FindingRefused("no_writer", f"an observer's name is 1 to {AUTHOR_NAME_MAX} characters")

    def wire(self) -> dict[str, str]:
        return {"kind": self.kind, "lineage" if self.kind == "agent" else "audit_id": self.id, "name": self.name}


@dataclass(frozen=True)
class FindingProducer:
    """An observer and the place it reported from. `source_*` is the session whose work it was seen in. What the bridge
    could not tell is None, never a guess."""

    observer: FindingObserver
    source_lineage: str
    source_label: str
    run_id: str | None = None
    run_step: str | None = None
    turn: str | None = None
    revision: str | None = None

    def __post_init__(self) -> None:
        def stamped(holds: bool, message: str) -> None:
            if not holds:
                raise FindingRefused("no_writer", message)

        stamped(_matches(LINEAGE, self.source_lineage), "a finding needs the lineage of the session it was seen in")
        stamped(1 <= len(self.source_label) <= AUTHOR_NAME_MAX, f"a session's label is 1 to {AUTHOR_NAME_MAX} characters")
        parts = [part for part in (self.run_id, self.run_step) if part is not None]
        stamped(all(1 <= len(part) <= _RUN_PART_MAX for part in parts), f"a run and a step are 1 to {_RUN_PART_MAX} characters")
        stamped(self.run_id is not None or self.run_step is None, "a step belongs to a run")
        stamped(self.turn is None or _matches(FINDING_STAMP_RE, self.turn), "a turn is a plain id")
        stamped(self.revision is None or _matches(FINDING_REVISION_RE, self.revision), "a revision is a commit or a digest")
        if self.observer.kind == "agent":
            stamped(self.observer.id == self.source_lineage, "an agent reports from its own session")
        else:
            stamped(self.revision is not None, "an audit names the revision it read")

    def place(self) -> dict[str, Any]:
        return {
            "source": {"lineage": self.source_lineage, "label": self.source_label},
            "run": {"id": self.run_id, "step": self.run_step} if self.run_id is not None else None,
            "turn": self.turn,
            "revision": self.revision,
        }


# ── What a request carries ────────────────────────────────────────────────────────────────────────────────────
# Each checks itself when made, so the store never holds one that the wire would refuse.


@dataclass(frozen=True)
class FindingEvidence:
    text: str
    link: str | None = None

    def __post_init__(self) -> None:
        _text("evidence text", self.text, FINDING_EVIDENCE_MAX_BYTES)
        if self.link is not None and not _is_link(self.link):
            raise _invalid("an evidence link is a plain https link")

    def wire(self) -> dict[str, str]:
        return {"text": self.text, **({"link": self.link} if self.link is not None else {})}


@dataclass(frozen=True)
class FindingSubmission:
    """An agent's or a reviewer's report. `repeats` names the finding this is another sighting of."""

    submission_id: str
    description: str
    impact: str
    evidence: tuple[FindingEvidence, ...]
    next_check: str
    repeats: str | None = None

    def __post_init__(self) -> None:
        if not _matches(FINDING_SUBMISSION_ID_RE, self.submission_id):
            raise _invalid("submission_id is 8 to 80 letters, digits, '.', '_' and '-'")
        _text("description", self.description, FINDING_DESCRIPTION_MAX_BYTES)
        _text("impact", self.impact, FINDING_NOTE_MAX_BYTES)
        _text("next_check", self.next_check, FINDING_NOTE_MAX_BYTES)
        if not 1 <= len(self.evidence) <= FINDING_EVIDENCE_MAX:
            raise _invalid(f"evidence is 1 to {FINDING_EVIDENCE_MAX} items")
        if self.repeats is not None:
            _id("repeats", self.repeats)
        if utf8_bytes(self.canonical()) > FINDING_SUBMISSION_MAX_BYTES:
            raise _invalid(f"a submission is at most {FINDING_SUBMISSION_MAX_BYTES} bytes of compact JSON")

    def report(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "impact": self.impact,
            "evidence": [item.wire() for item in self.evidence],
            "next_check": self.next_check,
        }

    def canonical(self) -> str:
        """The submission as parsed, in one field order: two bodies that say the same are the same text."""
        repeats = {"repeats": self.repeats} if self.repeats is not None else {}
        return compact_json({"submission_id": self.submission_id, **self.report(), **repeats})

    def digest(self) -> str:
        return hashlib.sha256(self.canonical().encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class FindingPromotion:
    """Keep the rack note at `key` as a finding, as it stood at `rev`. The scope is always `rack`."""

    key: str
    rev: int

    def __post_init__(self) -> None:
        held = isinstance(self.key, str) and len(self.key) <= MEMORY_KEY_MAX and self.key.startswith(FINDING_NOTE_PREFIX)
        if not (held and _matches(MEMORY_KEY_RE, self.key)):
            raise _invalid(f"only a note under {FINDING_NOTE_PREFIX} can be promoted")
        _int("rev", self.rev, 1, MEMORY_REV_MAX)


@dataclass(frozen=True)
class FindingLink:
    """What the operator attaches to a finding: `repeat` (another finding's id) or `fix` (a link, a commit, a digest)."""

    id: str
    if_rev: int
    kind: str
    ref: str

    def __post_init__(self) -> None:
        _id("id", self.id)
        _int("if_rev", self.if_rev, 1, FINDING_HISTORY_MAX)
        if self.kind == "repeat":
            _id("a repeat", self.ref)
            if self.ref == self.id:
                raise _invalid("a finding does not repeat itself")
        elif self.kind != "fix":
            raise _invalid("a link is a repeat or a fix")
        elif not (_is_link(self.ref) or _matches(FINDING_REVISION_RE, self.ref)):
            raise _invalid("a fix is an https link, a commit or a digest")

    def wire(self) -> dict[str, str]:
        return {"kind": self.kind, "finding" if self.kind == "repeat" else "ref": self.ref}


@dataclass(frozen=True)
class FindingDecision:
    """The operator's decision about a finding as it stood at `if_rev`, and why."""

    decision: str
    id: str
    if_rev: int
    reason: str

    def __post_init__(self) -> None:
        if self.decision not in FINDING_DECISIONS:
            raise _invalid(f"a decision is one of {', '.join(FINDING_DECISIONS)}")
        _id("id", self.id)
        _int("if_rev", self.if_rev, 1, FINDING_HISTORY_MAX)
        _text("reason", self.reason, FINDING_NOTE_MAX_BYTES)


@dataclass(frozen=True)
class FindingPageRead:
    """`before` is the last page's `next_before`, a `seq`."""

    state: str | None = None
    lineage: str | None = None
    limit: int = FINDINGS_PAGE_DEFAULT
    before: int | None = None

    def __post_init__(self) -> None:
        if self.state is not None and self.state not in FINDING_STATES:
            raise _invalid(f"state is one of {', '.join(FINDING_STATES)}")
        if self.lineage is not None:
            _lineage(self.lineage)
        _int("limit", self.limit, 1, FINDINGS_PAGE_MAX)
        if self.before is not None:
            _int("before", self.before, 1, MEMORY_REV_MAX)


@dataclass(frozen=True)
class FindingDetailRead:
    """`before` is a `rev`: read further back in this one's history."""

    id: str
    before: int | None = None

    def __post_init__(self) -> None:
        _id("id", self.id)
        if self.before is not None:
            _int("before", self.before, 1, FINDING_HISTORY_MAX)


# ── What a read answers ───────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class FindingRecord:
    """A finding as it stands: its head, and `made`, what it was made with (`finding_record_schema`'s other fields)."""

    id: str
    seq: int
    rev: int
    state: str
    repeats: int
    created_at: float
    updated_at: float
    made: Mapping[str, Any]

    def wire(self) -> dict[str, Any]:
        head = {"id": self.id, "seq": self.seq, "rev": self.rev, "state": self.state}
        tail = {"repeats": self.repeats, "created_at": self.created_at, "updated_at": self.updated_at}
        return {**head, **self.made, **tail}


@dataclass(frozen=True)
class FindingReceipt:
    """What a submission answers: the finding, and the entry this submission made in it. `replayed`: it was already there."""

    id: str
    rev: int
    replayed: bool

    def wire(self) -> dict[str, Any]:
        return {"ok": True, "id": self.id, "rev": self.rev, "replayed": self.replayed}


@dataclass(frozen=True)
class FindingPage:
    findings: tuple[FindingRecord, ...]
    next_before: int | None

    def wire(self) -> dict[str, Any]:
        return {"findings": [finding.wire() for finding in self.findings], "next_before": self.next_before}


@dataclass(frozen=True)
class FindingDetail:
    """One finding and a page of its history, newest first; `finding` is None when the id is not there."""

    finding: FindingRecord | None
    history: tuple[Mapping[str, Any], ...]
    next_before: int | None

    def wire(self) -> dict[str, Any]:
        finding = self.finding.wire() if self.finding is not None else None
        return {"finding": finding, "history": [dict(entry) for entry in self.history], "next_before": self.next_before}


# ── The store ─────────────────────────────────────────────────────────────────────────────────────────────────

_COLUMNS = "id, seq, rev, state, repeats, created_at, updated_at, made"
_OPERATOR = MappingProxyType({"kind": "operator"})
#: The entries that may use the whole store. Any other kind stops short of the room kept for these.
_DECIDING = ("linked", "decided")


def _record(row: sqlite3.Row) -> FindingRecord:
    return FindingRecord(**{**dict(row), "made": json.loads(row["made"])})


def _find(conn: sqlite3.Connection, finding_id: str) -> FindingRecord | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM findings WHERE id = ?", (finding_id,)).fetchone()
    return _record(row) if row is not None else None


def _known(conn: sqlite3.Connection, finding_id: str) -> FindingRecord:
    found = _find(conn, finding_id)
    if found is None:
        raise FindingRefused("unknown_finding", "no such finding")
    return found


def _at_rev(conn: sqlite3.Connection, finding_id: str, if_rev: int) -> FindingRecord:
    found = _known(conn, finding_id)
    if found.rev != if_rev:
        raise FindingRefused("stale_rev", "the finding has changed since that rev", {"current": found.wire()})
    return found


@dataclass(frozen=True)
class _Retry:
    """The retry id an entry keeps, and the digest of the body it carried."""

    kind: str
    producer: str
    submission_id: str
    digest: str


def _new_id() -> str:
    return f"f-{secrets.token_hex(6)}"


class FindingStore:
    """Findings in rack.sqlite."""

    def __init__(self, db: RackDb, *, clock: Callable[[], float] = time.time, new_id: Callable[[], str] = _new_id) -> None:
        self.db = db
        self.clock = clock
        self.new_id = new_id

    # ── Writes ──

    def capture(self, submission: FindingSubmission, producer: FindingProducer) -> FindingReceipt:
        """Store a report as a new finding, or as one more sighting of the finding it `repeats`. Sent again, the first
        receipt."""
        observer = producer.observer
        retry = _Retry(observer.kind, observer.id, submission.submission_id, submission.digest())
        with self.db.write() as conn:
            before = conn.execute(
                "SELECT f.id, e.rev, e.digest FROM finding_entries e JOIN findings f ON f.seq = e.finding"
                " WHERE e.producer_kind = ? AND e.producer = ? AND e.submission_id = ?",
                (retry.kind, retry.producer, retry.submission_id),
            ).fetchone()
            if before is not None:
                if before["digest"] != retry.digest:
                    message = "this submission id already carried another body"
                    raise FindingRefused("submission_conflict", message, {"id": before["id"]})
                return FindingReceipt(before["id"], before["rev"], replayed=True)
            sent = conn.execute(
                "SELECT COUNT(*) FROM finding_entries WHERE producer_kind = ? AND producer = ?", (retry.kind, retry.producer)
            ).fetchone()[0]
            if sent >= FINDING_PRODUCER_MAX:
                raise _full(f"this producer has stored {FINDING_PRODUCER_MAX} submissions, the most it may")
            if submission.repeats is None:
                made = {
                    "submission_id": submission.submission_id,
                    "note": None,
                    "author": observer.wire(),
                    **producer.place(),
                    **submission.report(),
                }
                stored = self._create(conn, made, {"kind": "captured", "actor": observer.wire()}, retry=retry)
            else:
                found = _known(conn, submission.repeats)
                if found.repeats >= FINDING_REPEATS_MAX:
                    raise _full(f"this finding holds {FINDING_REPEATS_MAX} repeats, the most it may")
                sighting = {"submission_id": submission.submission_id, **producer.place(), **submission.report()}
                entry = {"kind": "repeated", "actor": observer.wire(), **sighting}
                stored = self._append(conn, found, entry, repeats=found.repeats + 1, retry=retry)
            return FindingReceipt(stored.id, stored.rev, replayed=False)

    def promote(self, promotion: FindingPromotion) -> FindingRecord:
        """Copy a rack note, as it stands at that rev, into a finding whose author is the note's. Promoted before: the
        finding it made, whatever became of the note."""
        with self.db.write() as conn:
            made_before = conn.execute(
                f"SELECT {_COLUMNS} FROM findings WHERE note_key = ? AND note_rev = ?", (promotion.key, promotion.rev)
            ).fetchone()
            if made_before is not None:
                return _record(made_before)
            note = read_record(conn, MemoryScope.rack(), promotion.key)
            if note is None or note.rev != promotion.rev:
                current = note.wire() if note is not None else None
                raise FindingRefused("stale_note", "the note is not at that rev", {"current": current})
            description = finding_note_description(note.value)
            if description is None:
                raise FindingRefused("not_a_note", "only a text note can be promoted")
            author = FindingObserver("agent", note.author.lineage, note.author.name)
            made = {
                "submission_id": None,
                "note": {"key": note.key, "rev": note.rev, "text": note.value, "updated_at": note.updated_at},
                "author": author.wire(),
                **FindingProducer(author, author.id, author.name).place(),
                "description": description,
                "impact": None,
                "evidence": [],
                "next_check": None,
            }
            return self._create(conn, made, {"kind": "promoted", "actor": dict(_OPERATOR)}, note=promotion)

    def link(self, link: FindingLink) -> FindingRecord:
        """Attach a repeat or a fix. Both findings of a repeat keep their own observer, and no state moves."""
        with self.db.write() as conn:
            found = _at_rev(conn, link.id, link.if_rev)
            if link.kind == "repeat":
                _known(conn, link.ref)
            return self._append(conn, found, {"kind": "linked", "actor": dict(_OPERATOR), "link": link.wire()})

    def transition(self, decision: FindingDecision) -> FindingRecord:
        """Record the operator's decision, if the finding is still at the rev it was read at."""
        with self.db.write() as conn:
            found = _at_rev(conn, decision.id, decision.if_rev)
            state = finding_next_state(found.state, decision.decision)
            if state is None:
                raise FindingRefused("bad_transition", "that decision does not apply to its state")
            entry = {
                "kind": "decided",
                "actor": dict(_OPERATOR),
                "decision": decision.decision,
                "from": found.state,
                "to": state,
                "reason": decision.reason,
            }
            return self._append(conn, found, entry, state=state)

    # ── Reads ──

    def page(self, read: FindingPageRead) -> FindingPage:
        """Newest first by `seq`, which a finding keeps for good: nothing written between two pages moves a row."""
        wanted = [("state = ?", read.state), ("source_lineage = ?", read.lineage), ("seq < ?", read.before)]
        held = [(clause, value) for clause, value in wanted if value is not None]
        where = f" WHERE {' AND '.join(clause for clause, _ in held)}" if held else ""
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM findings{where} ORDER BY seq DESC LIMIT ?",
                (*(value for _, value in held), read.limit + 1),
            ).fetchall()
        findings = tuple(_record(row) for row in rows[: read.limit])
        return FindingPage(findings, findings[-1].seq if len(rows) > read.limit else None)

    def detail(self, read: FindingDetailRead) -> FindingDetail:
        with self.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file: no entry newer than the finding beside it
            found = _find(conn, read.id)
            if found is None:
                return FindingDetail(None, (), None)
            rows = conn.execute(
                "SELECT rev, at, entry FROM finding_entries WHERE finding = ? AND rev < ? ORDER BY rev DESC LIMIT ?",
                (found.seq, read.before if read.before is not None else found.rev + 1, FINDING_HISTORY_PAGE + 1),
            ).fetchall()
        history = tuple({**json.loads(row["entry"]), "rev": row["rev"], "at": row["at"]} for row in rows[:FINDING_HISTORY_PAGE])
        return FindingDetail(found, history, history[-1]["rev"] if len(rows) > FINDING_HISTORY_PAGE else None)

    def counts(self, lineage: str | None = None) -> dict[str, int]:
        """How many findings are in each state, of one source session or of all. Read from an index: no text is."""
        if lineage is not None:
            _lineage(lineage)
        where, args = (" WHERE source_lineage = ?", (lineage,)) if lineage is not None else ("", ())
        with self.db.read() as conn:
            rows = conn.execute(f"SELECT state, COUNT(*) FROM findings{where} GROUP BY state", args).fetchall()
        return {**dict.fromkeys(FINDING_STATES, 0), **{state: count for state, count in rows}}

    # ── Appending, inside the caller's transaction ──

    def _create(
        self,
        conn: sqlite3.Connection,
        made: Mapping[str, Any],
        entry: Mapping[str, Any],
        *,
        retry: _Retry | None = None,
        note: FindingPromotion | None = None,
    ) -> FindingRecord:
        held, newest = conn.execute("SELECT COUNT(*), COALESCE(MAX(seq), 0) FROM findings").fetchone()
        if held >= FINDING_STORE_MAX:
            raise _full(f"the store holds {FINDING_STORE_MAX} findings, the most it may")
        finding_id = self.new_id()
        while _find(conn, finding_id) is not None:
            finding_id = self.new_id()
        at, text = float(self.clock()), compact_json(made)
        conn.execute(
            "INSERT INTO findings (seq, id, state, rev, repeats, source_lineage, note_key, note_rev, created_at, updated_at, made)"
            " VALUES (?, ?, 'open', 1, 0, ?, ?, ?, ?, ?, ?)",
            (
                newest + 1,
                finding_id,
                made["source"]["lineage"],
                note.key if note is not None else None,
                note.rev if note is not None else None,
                at,
                at,
                text,
            ),
        )
        self._enter(conn, newest + 1, 1, at, entry, retry, made_bytes=utf8_bytes(text))
        return FindingRecord(finding_id, newest + 1, 1, "open", 0, at, at, json.loads(text))

    def _append(
        self,
        conn: sqlite3.Connection,
        found: FindingRecord,
        entry: Mapping[str, Any],
        *,
        state: str | None = None,
        repeats: int | None = None,
        retry: _Retry | None = None,
    ) -> FindingRecord:
        if found.rev >= FINDING_HISTORY_MAX:
            raise _full(f"this finding's history holds {FINDING_HISTORY_MAX} entries, the most it may")
        rev, at = found.rev + 1, float(self.clock())
        self._enter(conn, found.seq, rev, at, entry, retry)
        conn.execute(
            "UPDATE findings SET rev = ?, updated_at = ?, state = ?, repeats = ? WHERE seq = ?",
            (rev, at, state or found.state, found.repeats if repeats is None else repeats, found.seq),
        )
        return _known(conn, found.id)

    @staticmethod
    def _enter(
        conn: sqlite3.Connection,
        seq: int,
        rev: int,
        at: float,
        entry: Mapping[str, Any],
        retry: _Retry | None,
        *,
        made_bytes: int = 0,
    ) -> None:
        """Write one history entry, if the store has room for it and, for a first entry, for the finding made with it."""
        text = compact_json(entry)
        size = utf8_bytes(text) + made_bytes
        most = FINDING_STORE_MAX_BYTES - (0 if entry["kind"] in _DECIDING else FINDING_STORE_DECISION_BYTES)
        if conn.execute("SELECT COALESCE(SUM(bytes), 0) FROM finding_entries").fetchone()[0] + size > most:
            raise _full(f"the store would pass {most} bytes, the most this write may fill")
        kept = (retry.kind, retry.producer, retry.submission_id, retry.digest) if retry is not None else (None,) * 4
        conn.execute(
            "INSERT INTO finding_entries (finding, rev, at, bytes, producer_kind, producer, submission_id, digest, entry)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (seq, rev, at, size, *kept, text),
        )


# ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────
# Strict, as the wire's schemas are: a field the request does not name is refused, never dropped. The message names the
# fields a request has, not the ones it carried.

_REPORT_FIELDS = ("submission_id", "description", "impact", "evidence", "next_check")


def _fields(what: str, body: object, needs: Collection[str], may: Collection[str] = ()) -> dict[str, Any]:
    if not isinstance(body, dict) or not set(needs) <= set(body) <= {*needs, *may}:
        takes = " and ".join(part for part in (", ".join(needs), f"at most {', '.join(may)}" if may else "") if part)
        raise _invalid(f"{what} takes {takes}, and nothing else")
    if any(body[name] is None for name in may if name in body):
        raise _invalid(f"{what} leaves out what it does not say, never null")
    return body


def submission_request(body: object) -> FindingSubmission:
    """`POST /findings` from its parsed JSON body."""
    fields = _fields("a submission", body, _REPORT_FIELDS, ("repeats",))
    if not isinstance(fields["evidence"], list):
        raise _invalid("evidence is a list")
    evidence = [_fields("an evidence item", item, ("text",), ("link",)) for item in fields["evidence"]]
    return FindingSubmission(**{**fields, "evidence": tuple(FindingEvidence(**item) for item in evidence)})


def action_request(body: object) -> FindingPromotion | FindingLink | FindingDecision:
    """`POST /findings/action` from its parsed JSON body."""
    action = body.get("action") if isinstance(body, dict) else None
    if action == "promote":
        fields = _fields("a promotion", body, ("action", "scope", "key", "rev"))
        if fields["scope"] != "rack":
            raise _invalid("only a note in the rack scope can be promoted")
        return FindingPromotion(fields["key"], fields["rev"])
    if action == "link":
        fields = _fields("a link", body, ("action", "id", "if_rev", "link"))
        link = fields["link"]
        ref = "finding" if isinstance(link, dict) and link.get("kind") == "repeat" else "ref"
        attached = _fields("an attachment", link, ("kind", ref))
        return FindingLink(fields["id"], fields["if_rev"], attached["kind"], attached[ref])
    if isinstance(action, str) and action in FINDING_DECISIONS:
        fields = _fields("a decision", body, ("action", "id", "if_rev", "reason"))
        return FindingDecision(action, fields["id"], fields["if_rev"], fields["reason"])
    raise _invalid(f"an action is one of promote, link, {', '.join(FINDING_DECISIONS)}")


def _query(query: str, *ints: str) -> dict[str, Any]:
    try:
        return query_fields(query, ints)
    except ValueError:
        raise _invalid("a read names each parameter once") from None


def read_request(query: str) -> FindingPageRead | FindingDetailRead:
    """`GET /findings` from its query string (no `?`): one finding when it names an id, else a page."""
    raw = _query(query, "limit", "before")
    if "id" in raw:
        return FindingDetailRead(**_fields("a read of one finding", raw, ("id",), ("before",)))
    return FindingPageRead(**_fields("a page read", raw, (), ("state", "lineage", "limit", "before")))


def counts_request(query: str) -> str | None:
    """`GET /findings/counts` from its query string: the source lineage it asks about, or None for every finding."""
    lineage = _fields("a counts read", _query(query), (), ("lineage",)).get("lineage")
    if lineage is not None:
        _lineage(lineage)
    return lineage
