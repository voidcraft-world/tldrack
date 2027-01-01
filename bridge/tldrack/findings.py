"""Findings' store: a bug noticed beside the work, kept with its evidence until the operator decides about it.

THE WIRE is `schemas/src/findings.ts`: the shapes, the bounds, the transitions and the refusals. The constants below are
its Python twin, pinned by `schemas/tests/twins.test.ts`; the behavior is pinned by replaying
`schemas/tests/fixtures/findings-exchange.json` against this store.

NOT A MEMORY VALUE. Findings live in their own tables of rack.sqlite (`rack_db.py` V20), which no memory key reaches.
`promote` reads a note and never writes one; `shared_memory.py` knows nothing of a finding.

A FINDING IS WHAT IT WAS MADE WITH, PLUS A HISTORY. `findings.made` (the report or the copied note, its observer and its
place) is written once. Everything after is an entry in `finding_entries`: a repeat, a link, an ungroup, a fix claim, a
decision with its reason, each with its actor and its time. The head (`state`, `rev`, `repeats`, `updated_at`) follows
the newest entry in the same transaction, and `rev` is the number of entries. Triggers refuse an edited entry and a
removed row, so a later bug here cannot lose a decision either.

A GROUP, A FIX AND WHAT CAME BACK ARE READ FROM THE ENTRIES, NEVER STORED. `_groups` replays the operator's `linked` repeats
and `ungrouped` entries in the order they were written, and holds each to the rule a new link is held to (`_Groups.join`).
So a link that an older bridge stored without a check joins as it would today, and one that would close a loop, or pass
FINDING_GROUP_MAX, groups nothing. `_trails` says the newest fix, decision and sighting. Each is one statement, whatever
the page holds: a read never walks the findings one by one. Both use what the row says beside its text: an entry with no
producer is the operator's, and a claim's digest starts with _CLAIM.

ONE TRANSACTION PER WRITE. Each write reads what it depends on (the retry id, the finding's rev, the note, the caps) and
appends inside one `RackDb.write()`: `BEGIN IMMEDIATE` takes the file's write lock before the read, so of two decisions
at one rev, in this process or another, the second reads what the first committed and is refused with it. A refusal at
any point rolls the whole write back. A decision about a problem is one such write: every finding of it, or none.

SAFE TO RETRY. A `submission_id` belongs to its producer: the session's lineage, or the audit; a report and a fix claim
share one set. Its entry keeps the digest of the submission as parsed, so the same submission answers with the first
receipt and another body under that id is a conflict. A note is promoted once per key and rev (a rev never comes back:
`shared_memory.py` § A revision). A replay is answered before any cap is read: a full store still says that the first
one landed.

FULL IS A REFUSAL, NEVER AN EVICTION, on every cap. Nothing here removes a row, so the last FINDING_STORE_DECISION_BYTES
of the store are kept for the operator's links, ungroups and decisions: a store that agents filled still takes what the operator decides.

A SESSION RESOLVES ONLY WHAT HAS LANDED (`claim_landed`). A claim with a proof asks for it, and the route asks GitHub first. It
is resolved in the transaction of the claim, whole, with the session as the actor and its proof as the reason. What the operator
decided stands: a problem that came back, was dismissed, or was reopened after a resolve is left to them. That the fix is of
this problem is the session's word, so the page marks it, and a REOPEN takes it back for good.

WHO IS THE CALLER'S TO PROVE. `FindingProducer` is what the bridge resolved (the pane's lineage, the audit), never a
field of a request: a submission that names an author, a source or a state is refused. `promote`, `link`, `ungroup`,
`transition` and `decide_problem` are the operator's; the route holds them behind the decision secret.

TEXT STAYS ON ITS ROUTE. Nothing here logs, no refusal's message quotes what it refused, and `counts` opens no report: only
states, times and ids leave SQLite for it.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, NamedTuple

from tldrack.finding_match import closest
from tldrack.plans import LINEAGE
from tldrack.rack_db import RackDb, where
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
#: What came of a claim that asks to resolve: `resolved`, or why it is only claimed.
FINDING_RESOLUTIONS = (
    "resolved",
    "not_landed",
    "unproven",
    "not_served",
    "came_back",
    "decided",
    "other_fix",
    "new_report",
    "changed",
    "full",
)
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


def is_text(value: object, most: int) -> bool:
    """Is this a text that a report may hold: not blank, valid Unicode, and at most this many bytes of it?"""
    return _text_issue(value, most) is None


def is_link(value: object) -> bool:
    """Is this a plain https link?"""
    return isinstance(value, str) and len(value) <= FINDING_LINK_MAX and _matches(FINDING_LINK_RE, value)


def is_fix_ref(value: object) -> bool:
    """Is this what a fix may name: an https link, a commit or a digest?"""
    return is_link(value) or _matches(FINDING_REVISION_RE, value)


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
    pull: str | None = None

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
        stamped(self.pull is None or is_link(self.pull), "a pull request is an https link")
        if self.observer.kind == "agent":
            stamped(self.observer.id == self.source_lineage, "an agent reports from its own session")
            stamped(self.pull is None, "only an audit reads a pull request")
        else:
            stamped(self.revision is not None, "an audit names the revision it read")

    def place(self) -> dict[str, Any]:
        """The wire's `place_fields`. `pull` is there only when an audit read one, as on every row from before it was kept."""
        return {
            "source": {"lineage": self.source_lineage, "label": self.source_label},
            "run": {"id": self.run_id, "step": self.run_step} if self.run_id is not None else None,
            "turn": self.turn,
            "revision": self.revision,
            **({"pull": self.pull} if self.pull is not None else {}),
        }


# ── What a request carries ────────────────────────────────────────────────────────────────────────────────────
# Each checks itself when made, so the store never holds one that the wire would refuse.


@dataclass(frozen=True)
class FindingEvidence:
    text: str
    link: str | None = None

    def __post_init__(self) -> None:
        _text("evidence text", self.text, FINDING_EVIDENCE_MAX_BYTES)
        if self.link is not None and not is_link(self.link):
            raise _invalid("an evidence link is a plain https link")

    def wire(self) -> dict[str, str]:
        return {"text": self.text, **({"link": self.link} if self.link is not None else {})}


_SUBMISSION_ID_RULE = "submission_id is 8 to 80 letters, digits, '.', '_' and '-'"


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
            raise _invalid(_SUBMISSION_ID_RULE)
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


#: What a fix claim's stored digest starts with: the kind of an agent's entry, said without reading the entry.
_CLAIM = "claim:"


@dataclass(frozen=True)
class FindingFixClaim:
    """A session's word that the pull request or the commit at `ref` fixes a finding. With a `proof` it also says that it has
    landed, and asks to resolve the problem. The proof is no part of the digest: a claim that was made first can ask later."""

    submission_id: str
    id: str
    ref: str
    proof: str | None = None

    def __post_init__(self) -> None:
        if not _matches(FINDING_SUBMISSION_ID_RE, self.submission_id):
            raise _invalid(_SUBMISSION_ID_RULE)
        _id("id", self.id)
        if not is_link(self.ref):
            raise _invalid("a claimed fix is the https link of a pull request")
        if self.proof is not None:
            _text("proof", self.proof, FINDING_NOTE_MAX_BYTES)

    def digest(self) -> str:
        said = compact_json({"submission_id": self.submission_id, "id": self.id, "ref": self.ref})
        return f"{_CLAIM}{hashlib.sha256(said.encode('utf-8')).hexdigest()}"


@dataclass(frozen=True)
class FindingMatchRequest:
    """Which known problems does this description look like? `submission_id` is the one the asker is about to send."""

    description: str
    submission_id: str | None = None

    def __post_init__(self) -> None:
        _text("description", self.description, FINDING_DESCRIPTION_MAX_BYTES)
        if self.submission_id is not None and not _matches(FINDING_SUBMISSION_ID_RE, self.submission_id):
            raise _invalid(_SUBMISSION_ID_RULE)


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
        elif not is_fix_ref(self.ref):
            raise _invalid("a fix is an https link, a commit or a digest")

    def wire(self) -> dict[str, str]:
        return {"kind": self.kind, "finding" if self.kind == "repeat" else "ref": self.ref}


@dataclass(frozen=True)
class FindingUngroup:
    """Take a finding out of the problem it is grouped under, with whatever it brought there."""

    id: str
    if_rev: int

    def __post_init__(self) -> None:
        _id("id", self.id)
        _int("if_rev", self.if_rev, 1, FINDING_HISTORY_MAX)


@dataclass(frozen=True)
class FindingMember:
    """A finding under a problem's head, at the rev the operator read."""

    id: str
    if_rev: int

    def __post_init__(self) -> None:
        _id("a member's id", self.id)
        _int("a member's if_rev", self.if_rev, 1, FINDING_HISTORY_MAX)


@dataclass(frozen=True)
class FindingDecision:
    """The operator's decision about a finding as it stood at `if_rev`, and why. With `members` it is about the whole
    problem that `id` heads: they are the rest of it as it was read, none for a problem of one."""

    decision: str
    id: str
    if_rev: int
    reason: str
    members: tuple[FindingMember, ...] | None = None

    def __post_init__(self) -> None:
        if self.decision not in FINDING_DECISIONS:
            raise _invalid(f"a decision is one of {', '.join(FINDING_DECISIONS)}")
        _id("id", self.id)
        _int("if_rev", self.if_rev, 1, FINDING_HISTORY_MAX)
        _text("reason", self.reason, FINDING_NOTE_MAX_BYTES)
        members = self.members or ()
        if len(members) >= FINDING_GROUP_MAX:
            raise _invalid(f"a problem holds at most {FINDING_GROUP_MAX} findings, its head included")
        if len({self.id, *(member.id for member in members)}) != len(members) + 1:
            raise _invalid("a problem holds a finding once, and its head is not a member")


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


@dataclass(frozen=True, kw_only=True)
class FindingFacts:
    """What a problem's standing is read from: no text. `fix` is the newest one, as the wire's `finding_fix_schema`."""

    state: str
    created_at: float
    fix: Mapping[str, Any] | None = None
    decided_at: float | None = None
    decided_by: str | None = None
    seen_at: float


@dataclass(frozen=True, kw_only=True)
class FindingRecord(FindingFacts):
    """A finding as it stands: its head, `made`, what it was made with (`finding_record_schema`'s other fields), and
    `same_as`, the head of the problem it is grouped under."""

    id: str
    seq: int
    rev: int
    repeats: int
    updated_at: float
    made: Mapping[str, Any]
    same_as: str | None

    def wire(self) -> dict[str, Any]:
        head = {"id": self.id, "seq": self.seq, "rev": self.rev, "state": self.state}
        tail = {"repeats": self.repeats, "created_at": self.created_at, "updated_at": self.updated_at}
        problem = {"same_as": self.same_as, "fix": self.fix, "decided_at": self.decided_at, "seen_at": self.seen_at}
        by_agent = {"decided_by": "agent"} if self.decided_by == "agent" else {}
        return {**head, **self.made, **tail, **problem, **by_agent}


@dataclass(frozen=True)
class FindingProblem:
    """What a problem's findings say together: the twin of `FindingProblem` in schemas/src/findings.ts."""

    state: str
    standing: str
    fix: Mapping[str, Any] | None


def _decided_at(finding: FindingFacts) -> float:
    return float("-inf") if finding.decided_at is None else finding.decided_at


def finding_problem(findings: Sequence[FindingFacts]) -> FindingProblem:
    """Where a problem stands, its head first. The rules: owned by schemas/src/findings.ts `finding_problem` — see the note
    there. `problems.standings` of the exchange pins the two."""
    waiting = [finding for finding in findings if finding.state in ("open", "deferred")]
    if any(finding.state == "open" for finding in waiting):
        state = "open"
    else:
        state = "deferred" if waiting else findings[0].state
    fix = max((finding.fix for finding in findings if finding.fix is not None), key=lambda fix: fix["at"], default=None)
    resolved = [_decided_at(finding) for finding in findings if finding.state == "resolved"]
    if resolved and any(finding.seen_at > max(*resolved, _decided_at(finding)) for finding in findings):
        return FindingProblem(state, "came_back", fix)
    if waiting and fix is not None and fix["at"] > max(map(_decided_at, waiting)):
        return FindingProblem(state, "fix_waits", fix)
    return FindingProblem(state, state, fix)


@dataclass(frozen=True)
class FindingReceipt:
    """What a submission or a fix claim answers: the finding, and the entry it made there. `replayed`: it was already there."""

    id: str
    rev: int
    replayed: bool

    def wire(self) -> dict[str, Any]:
        return {"ok": True, "id": self.id, "rev": self.rev, "replayed": self.replayed}


@dataclass(frozen=True)
class FindingMatch:
    """A known problem that a description looks like, by its head."""

    id: str
    description: str
    problem: FindingProblem
    strength: str

    def wire(self) -> dict[str, Any]:
        said = {"id": self.id, "description": self.description, "state": self.problem.state, "fix": self.problem.fix}
        return {**said, "strength": self.strength}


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
_DECIDING = ("linked", "ungrouped", "decided")
#: The standings that wait for the operator, in the order the wire names them.
_WAITING = ("open", "fix_waits", "came_back")


@dataclass(frozen=True)
class _Head:
    """What a write reads of a finding: no text."""

    id: str
    seq: int
    rev: int
    state: str
    repeats: int


def _find(conn: sqlite3.Connection, finding_id: str) -> _Head | None:
    row = conn.execute("SELECT id, seq, rev, state, repeats FROM findings WHERE id = ?", (finding_id,)).fetchone()
    return _Head(**dict(row)) if row is not None else None


def _known(conn: sqlite3.Connection, finding_id: str) -> _Head:
    found = _find(conn, finding_id)
    if found is None:
        raise FindingRefused("unknown_finding", "no such finding")
    return found


def _at_rev(conn: sqlite3.Connection, finding_id: str, if_rev: int) -> _Head:
    found = _known(conn, finding_id)
    if found.rev != if_rev:
        raise FindingRefused(
            "stale_rev", "the finding has changed since that rev", {"current": _served(conn, [found.id])[0].wire()}
        )
    return found


# ── Problems, read from the entries ───────────────────────────────────────────────────────────────────────────


class _Groups:
    """Which finding is grouped under which, by id. `_over` holds each one's own newest group entry; the end of that chain is
    the head it is served with, so whatever a head brought leaves with it."""

    def __init__(self) -> None:
        self._over: dict[str, str] = {}
        self._under: dict[str, set[str]] = {}

    def head(self, finding: str) -> str:
        while finding in self._over:
            finding = self._over[finding]
        return finding

    def same_as(self, finding: str) -> str | None:
        return self.head(finding) if finding in self._over else None

    def tree(self, finding: str) -> list[str]:
        """The finding, then all that is under it, however many links away."""
        held = [finding]
        for each in held:
            held.extend(self._under.get(each, ()))
        return held

    def join(self, finding: str, other: str) -> str | None:
        """Group `finding` under the head of `other`'s problem. The refusal's code when that may not be, and nothing moves."""
        head = self.head(other)
        if head == finding:
            return "group_cycle"
        if self.head(finding) != head and len(self.tree(head)) + len(self.tree(finding)) > FINDING_GROUP_MAX:
            return "full"
        self.leave(finding)
        self._over[finding] = head
        self._under.setdefault(head, set()).add(finding)
        return None

    def leave(self, finding: str) -> None:
        over = self._over.pop(finding, None)
        if over is not None:
            self._under[over].discard(finding)


#: A finding that was grouped under another, or under none (None), and the rowid of the entry that says so.
_Regrouping = tuple[int, str, str | None]


def _regroupings(conn: sqlite3.Connection) -> list[_Regrouping]:
    """Every one in the store. The rowid is the order the entries were written in: no row is ever removed."""
    rows = conn.execute(
        "SELECT e.rowid, f.id, json_extract(e.entry, '$.kind') AS kind, json_extract(e.entry, '$.link.finding') AS other"
        " FROM finding_entries e JOIN findings f ON f.seq = e.finding"
        " WHERE e.producer_kind IS NULL AND e.rev > 1 AND (other IS NOT NULL OR kind = 'ungrouped') ORDER BY e.rowid"
    )
    return [(row, finding, None if kind == "ungrouped" else other) for row, finding, kind, other in rows]


def _grouped(regroupings: Iterable[_Regrouping]) -> _Groups:
    groups = _Groups()
    for _row, finding, other in regroupings:
        if other is None:
            groups.leave(finding)
        else:
            groups.join(finding, other)
    return groups


def _groups(conn: sqlite3.Connection) -> _Groups:
    """Every problem in the store."""
    return _grouped(_regroupings(conn))


@dataclass
class _Trail:
    """What a finding's history says beside its head: the newest of each, or None."""

    fix: dict[str, Any] | None = None
    decided_at: float | None = None
    decided_by: str | None = None
    repeated_at: float | None = None

    def facts(self, created_at: float) -> dict[str, Any]:
        seen_at = created_at if self.repeated_at is None else self.repeated_at
        return {"fix": self.fix, "decided_at": self.decided_at, "decided_by": self.decided_by, "seen_at": seen_at}


_NO_TRAIL = _Trail()


def _trails(conn: sqlite3.Connection, seqs: Collection[int] | None = None) -> dict[int, _Trail]:
    """The trail of each finding of `seqs` (of all, without it) that has one, by `seq`. A repeat's report is never read."""
    among = f" AND finding IN ({', '.join('?' * len(seqs))})" if seqs is not None else ""
    trails: dict[int, _Trail] = {}
    claimed = f"substr(digest, 1, {len(_CLAIM)}) = '{_CLAIM}'"
    for finding, at, kind, ref, actor in conn.execute(
        "SELECT finding, at,"
        f" CASE WHEN producer_kind IS NULL THEN json_extract(entry, '$.kind') WHEN {claimed} THEN 'claimed' ELSE 'repeated' END,"
        f" CASE WHEN producer_kind IS NULL THEN json_extract(entry, '$.link.ref') WHEN {claimed} THEN json_extract(entry, '$.ref') END,"
        " CASE WHEN producer_kind IS NULL THEN json_extract(entry, '$.actor.kind') END"
        f" FROM finding_entries WHERE rev > 1{among} ORDER BY finding, rev",
        tuple(seqs or ()),
    ):
        trail = trails.setdefault(finding, _Trail())
        if kind == "decided":
            trail.decided_at, trail.decided_by = at, actor
        elif kind == "repeated":
            trail.repeated_at = at
        elif ref is not None:
            trail.fix = {"ref": ref, "at": at, "by": "agent" if kind == "claimed" else "operator"}
    return trails


def _facts(row: sqlite3.Row, trails: Mapping[int, _Trail]) -> FindingFacts:
    """What a finding says to its problem, from its row's `seq`, `state` and `created_at`."""
    created_at = row["created_at"]
    return FindingFacts(state=row["state"], created_at=created_at, **trails.get(row["seq"], _NO_TRAIL).facts(created_at))


def _dressed(rows: Sequence[sqlite3.Row], groups: _Groups, trails: Mapping[int, _Trail]) -> tuple[FindingRecord, ...]:
    """Rows of _COLUMNS as they are served."""
    return tuple(
        FindingRecord(
            **{**dict(row), "made": json.loads(row["made"])},
            **trails.get(row["seq"], _NO_TRAIL).facts(row["created_at"]),
            same_as=groups.same_as(row["id"]),
        )
        for row in rows
    )


def _served(conn: sqlite3.Connection, ids: Collection[str], groups: _Groups | None = None) -> tuple[FindingRecord, ...]:
    """These findings as they stand, newest first by `seq`."""
    asked = ", ".join("?" * len(ids))
    rows = conn.execute(f"SELECT {_COLUMNS} FROM findings WHERE id IN ({asked}) ORDER BY seq DESC", tuple(ids)).fetchall()
    return _dressed(rows, groups or _groups(conn), _trails(conn, [row["seq"] for row in rows]))


def _problem(conn: sqlite3.Connection, groups: _Groups, finding_id: str) -> tuple[FindingRecord, ...]:
    """The whole problem a finding is in: its head, then its members, newest first."""
    head, *members = groups.tree(groups.head(finding_id))
    return _served(conn, [head], groups) + (_served(conn, members, groups) if members else ())


@dataclass(frozen=True)
class _Retry:
    """The retry id an entry keeps, and the digest of the body it carried."""

    kind: str
    producer: str
    submission_id: str
    digest: str


@dataclass(frozen=True)
class _Change:
    """One entry to append, and what it moves in its finding's head."""

    found: _Head
    entry: Mapping[str, Any]
    state: str | None = None
    repeats: int | None = None
    retry: _Retry | None = None


def _decided(found: _Head, decision: FindingDecision, more: Mapping[str, Any] = MappingProxyType({})) -> _Change | None:
    """The change this decision makes, or None when it does not apply to the finding's state."""
    state = finding_next_state(found.state, decision.decision)
    if state is None:
        return None
    entry = {
        "kind": "decided",
        "actor": dict(_OPERATOR),
        "decision": decision.decision,
        "from": found.state,
        "to": state,
        "reason": decision.reason,
        **more,
    }
    return _Change(found, entry, state=state)


def _claims(conn: sqlite3.Connection, seq: int) -> int:
    """How many fix claims a finding holds."""
    held = "SELECT COUNT(*) FROM finding_entries WHERE finding = ? AND substr(digest, 1, ?) = ?"
    return int(conn.execute(held, (seq, len(_CLAIM), _CLAIM)).fetchone()[0])


class FindingSighting(NamedTuple):
    """One report of a problem: a finding of it as it was made, or a repeat of one. `said` is what was stored, with the session
    and the run it came from."""

    finding: str
    at: float
    said: Mapping[str, Any]


class FindingMove(NamedTuple):
    """What was done about a problem: a change named as its fix (`ref`, by a session or by the operator), or a `decision` with
    its `reason`: the operator's, the rack's (`by`) on the strength of their START, or a session's, of a fix that had landed
    (`resolve_in`)."""

    at: float
    by: str
    ref: str | None
    decision: str | None
    reason: str | None


class FindingProblems:
    """The problems as they stand on a caller's connection, for what is stored beside them (fixes/store.py, lessons/store.py).
    It reads the groups and the trails once, and a text only in `reports` and `moves`."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn, self._regroupings, self._trails = conn, _regroupings(conn), _trails(conn)
        self._groups = _grouped(self._regroupings)

    def _groups_at(self, row: int) -> _Groups:
        """The problems as they stood when the entry with this rowid was written."""
        return _grouped(itertools.takewhile(lambda regrouping: regrouping[0] < row, self._regroupings))

    def head(self, finding_id: str) -> str:
        """The head of the problem a finding is in: itself, when it is under no other."""
        return self._groups.head(finding_id)

    def ids(self, finding_id: str) -> list[str]:
        """Every finding of the problem that `finding_id` is in, its head first."""
        return self._groups.tree(self.head(finding_id))

    def rev(self, finding_id: str) -> int | None:
        """None: there is no such finding."""
        found = _find(self._conn, finding_id)
        return found.rev if found is not None else None

    def revs(self, finding_id: str) -> dict[str, int]:
        """The rev of every finding of a known finding's problem: whether it is still the one that was read."""
        return {each: _known(self._conn, each).rev for each in self.ids(finding_id)}

    def was_reopened(self, finding_id: str) -> bool:
        """Whether the operator reopened the problem of a known finding after somebody had resolved it. Which fix it was is not
        asked: one change has many links (a pull request, its commit, a short hash)."""
        decisions = [move.decision for move in self.moves(finding_id) if move.decision is not None]
        return "resolve" in decisions and "reopen" in decisions[decisions.index("resolve") :]

    def state(self, finding_id: str) -> str:
        """The state that the problem of a known finding is in: `open` while any of it is."""
        return self._stands(finding_id).state

    def standing(self, finding_id: str) -> str:
        """Where the problem of a known finding stands."""
        return self._stands(finding_id).standing

    def fix(self, finding_id: str) -> Mapping[str, Any] | None:
        """The newest fix of the problem of a known finding, or None."""
        return self._stands(finding_id).fix

    def reports(self, finding_id: str) -> Iterator[FindingSighting]:
        """Every report of the problem of a known finding: its head's own, then the newest first. A decision and a fix claim
        are none."""
        head, ids = self.head(finding_id), compact_json(self.ids(finding_id))
        rows = self._conn.execute(
            "SELECT id, created_at AS at, made AS said, seq, 1 AS rev, id <> ? AS after FROM findings"
            " WHERE id IN (SELECT value FROM json_each(?))"
            " UNION ALL SELECT f.id, e.at, e.entry, f.seq, e.rev, 1 FROM finding_entries e JOIN findings f ON f.seq = e.finding"
            " WHERE f.id IN (SELECT value FROM json_each(?)) AND e.rev > 1 AND e.producer_kind IS NOT NULL"
            " AND substr(e.digest, 1, ?) <> ? ORDER BY after, at DESC, seq DESC, rev DESC",
            (head, ids, ids, len(_CLAIM), _CLAIM),
        )
        return (FindingSighting(row["id"], row["at"], json.loads(row["said"])) for row in rows)

    def pulls(self, finding_id: str) -> tuple[str, ...]:
        """The pull requests that the problem of a known finding was ONLY ever seen in. None when a report of it that counts came from
        somewhere else: then it may be on the default branch already. Only an audit's report names one (`FindingProducer`).

        A REPORT COUNTS unless its own finding was resolved after it, and that resolve still stands: what was seen before a fix says
        nothing of where the problem came back. A REOPEN before anything new was reported of the problem says that there was no fix, so
        what was seen before it counts again. One that comes after a new report only takes the problem up again. A report of a
        finding that was no part of the problem when REOPEN was pressed is not new of it. Each finding is asked for itself: one that was resolved and then grouped under another says nothing of that other one. When no report
        counts, every one does.

        The history is asked, in the order it was written, because REOPEN clears the state."""
        rows = self._conn.execute(
            "SELECT e.rowid AS row, f.id AS finding, CASE WHEN e.producer_kind IS NULL THEN json_extract(e.entry, '$.decision') END AS decision,"
            " e.rev = 1 OR (e.producer_kind IS NOT NULL AND substr(e.digest, 1, ?) <> ?) AS is_report,"
            " json_extract(CASE e.rev WHEN 1 THEN f.made ELSE e.entry END, '$.pull') AS pull"
            " FROM finding_entries e JOIN findings f ON f.seq = e.finding"
            " WHERE f.id IN (SELECT value FROM json_each(?)) ORDER BY e.rowid",
            (len(_CLAIM), _CLAIM, compact_json(self.ids(finding_id))),
        )
        pulls: list[str | None] = []
        reported: list[str] = []  # the finding that each of `pulls` is a report of
        counts: dict[str, set[int]] = {}  # of each finding: its reports that count, as their places in `pulls`
        undoable: dict[str, tuple[int, set[int]]] = {}  # of a resolved one: how many reports there were, and its own that counted
        for row in rows:
            finding = row["finding"]
            if row["is_report"]:
                counts.setdefault(finding, set()).add(len(pulls))
                pulls.append(row["pull"])
                reported.append(finding)
            elif row["decision"] == "resolve":
                undoable[finding] = (len(pulls), counts.pop(finding, set()))
            elif row["decision"] == "reopen" and finding in undoable:
                before, counted = undoable.pop(finding)
                then = self._groups_at(row["row"])
                if all(then.head(each) != then.head(finding) for each in reported[before:]):
                    counts.setdefault(finding, set()).update(counted)
        found = {pulls[each] for of_one in counts.values() for each in of_one} or set(pulls)
        return tuple(sorted(pull for pull in found if pull is not None)) if None not in found else ()

    def deferred_since(self, finding_id: str, rev: int, at: int) -> bool:
        """Whether the problem of a known finding was deferred after this finding was at `rev`, in the second `at`. A decision on a
        problem is stored on each finding of it that it applies to. Of this one its rev says the order for sure. Of the others only
        the time does, and one in that same second counts as the earlier. What was decided of another before the two were one
        problem says nothing of this one."""
        later = self._conn.execute(
            "SELECT e.rowid AS row, f.id AS finding FROM finding_entries e JOIN findings f ON f.seq = e.finding"
            " WHERE f.id IN (SELECT value FROM json_each(?))"
            " AND e.producer_kind IS NULL AND json_extract(e.entry, '$.decision') = 'defer'"
            " AND CASE f.id WHEN ? THEN e.rev > ? ELSE e.at >= ? END",
            (compact_json(self.ids(finding_id)), finding_id, rev, at + 1),
        ).fetchall()
        return any(
            row["finding"] == finding_id or (then := self._groups_at(row["row"])).head(row["finding"]) == then.head(finding_id)
            for row in later
        )

    def seen(self, finding_id: str) -> list[float]:
        """When each report of the problem of a known finding came, the oldest first. No report is read."""
        ids = compact_json(self.ids(finding_id))
        rows = self._conn.execute(
            "SELECT created_at AS at FROM findings WHERE id IN (SELECT value FROM json_each(?))"
            " UNION ALL SELECT e.at FROM finding_entries e JOIN findings f ON f.seq = e.finding"
            " WHERE f.id IN (SELECT value FROM json_each(?)) AND e.rev > 1 AND e.producer_kind IS NOT NULL"
            " AND substr(e.digest, 1, ?) <> ? ORDER BY at",
            (ids, ids, len(_CLAIM), _CLAIM),
        )
        return [row["at"] for row in rows]

    def moves(self, finding_id: str) -> list[FindingMove]:
        """What was done about the problem of a known finding, the oldest first. A decision on the whole problem is stored on
        each finding of it, and is one move here."""
        rows = self._conn.execute(
            "SELECT e.at, e.producer_kind, e.entry FROM finding_entries e JOIN findings f ON f.seq = e.finding"
            " WHERE f.id IN (SELECT value FROM json_each(?)) AND e.rev > 1"
            " AND (e.producer_kind IS NULL OR substr(e.digest, 1, ?) = ?) ORDER BY e.at, e.rowid",
            (compact_json(self.ids(finding_id)), len(_CLAIM), _CLAIM),
        )
        moves, together = [], set()
        for row in rows:
            entry = json.loads(row["entry"])
            by = "operator" if row["producer_kind"] is None else "agent"
            if entry["kind"] == "decided":
                press = (row["at"], entry["decision"], entry["reason"], entry.get("group"))
                if entry.get("group") is None or press not in together:
                    by = "rack" if "by_itself" in entry else str(entry["actor"]["kind"])
                    moves.append(FindingMove(row["at"], by, None, entry["decision"], entry["reason"]))
                together.add(press)
            elif (ref := entry.get("ref") or entry.get("link", {}).get("ref")) is not None:
                moves.append(FindingMove(row["at"], by, ref, None, None))
        return moves

    def _stands(self, finding_id: str) -> FindingProblem:
        ids = self.ids(finding_id)
        rows = {
            row["id"]: row
            for row in self._conn.execute(
                f"SELECT id, seq, state, created_at FROM findings WHERE id IN ({', '.join('?' * len(ids))})", ids
            )
        }
        return finding_problem([_facts(rows[each], self._trails) for each in ids])

    def takes_a_claim(self, finding_id: str) -> bool:
        """Whether a known finding, and the store, have room for one more fix claim now."""
        found = _known(self._conn, finding_id)
        if found.rev >= FINDING_HISTORY_MAX or _claims(self._conn, found.seq) >= FINDING_CLAIMS_MAX:
            return False
        try:
            FindingStore._room(self._conn, "claimed", 2 * FINDING_LINK_MAX)
        except FindingRefused:
            return False
        return True


def _unresolved(problems: FindingProblems, claim: FindingFixClaim) -> str | None:
    """Why a claim that is stored cannot resolve its problem, `resolved` when that is done already, or None when it can."""
    standing, fix = problems.standing(claim.id), problems.fix(claim.id)
    if standing in ("resolved", "came_back"):
        return standing
    if standing != "fix_waits" or problems.was_reopened(claim.id):
        return "decided"
    if fix is None or fix["ref"] != claim.ref:
        return "other_fix"
    return "new_report" if problems.seen(claim.id)[-1] > fix["at"] else None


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
            before = self._sent(conn, retry)
            if before is not None:
                return before
            if submission.repeats is None:
                made = {
                    "submission_id": submission.submission_id,
                    "note": None,
                    "author": observer.wire(),
                    **producer.place(),
                    **submission.report(),
                }
                stored = self._create(conn, made, {"kind": "captured", "actor": observer.wire()}, retry=retry)
                return FindingReceipt(stored, 1, replayed=False)
            found = _known(conn, submission.repeats)
            if found.repeats >= FINDING_REPEATS_MAX:
                raise _full(f"this finding holds {FINDING_REPEATS_MAX} repeats, the most it may")
            sighting = {"submission_id": submission.submission_id, **producer.place(), **submission.report()}
            entry = {"kind": "repeated", "actor": observer.wire(), **sighting}
            self._append(conn, _Change(found, entry, repeats=found.repeats + 1, retry=retry))
            return FindingReceipt(found.id, found.rev + 1, replayed=False)

    def claim(self, claim: FindingFixClaim, producer: FindingProducer) -> FindingReceipt:
        """Store a session's claim that a pull request fixes a finding. It moves no state. Sent again, the first receipt."""
        with self.db.write() as conn:
            return self.claim_in(conn, claim, producer)

    def problem_revs(self, finding_id: str) -> dict[str, int]:
        """What `claim_landed` compares with: read it before GitHub is asked."""
        with self.db.read() as conn:
            _known(conn, finding_id)
            return FindingProblems(conn).revs(finding_id)

    def claim_landed(
        self, claim: FindingFixClaim, producer: FindingProducer, read: Mapping[str, int], unproven: str | None
    ) -> tuple[FindingReceipt, str]:
        """Store the claim, and resolve its whole problem with the proof as the reason. Beside the receipt, one of
        FINDING_RESOLUTIONS. `read` is the problem before GitHub was asked, and `unproven` why it did not say that the fix landed."""
        if claim.proof is None:
            raise ValueError("a claim with no proof is claim's")
        with self.db.write() as conn:
            _known(conn, claim.id)
            changed = FindingProblems(conn).revs(claim.id) != read
            receipt = self.claim_in(conn, claim, producer)
            problems = FindingProblems(conn)
            why = _unresolved(problems, claim) or unproven or ("changed" if changed else None)
            if why is None:
                try:
                    self.resolve_in(conn, problems.head(claim.id), claim.proof, {"actor": producer.observer.wire()})
                except FindingRefused:  # its history, or the store, has no room for a decision: nothing of it was written
                    why = "full"
            return receipt, why or "resolved"

    def claim_in(self, conn: sqlite3.Connection, claim: FindingFixClaim, producer: FindingProducer) -> FindingReceipt:
        """`claim`, inside the caller's transaction: a fix job's pull request and its claim are stored together
        (fixes/store.py)."""
        observer = producer.observer
        if observer.kind != "agent":
            raise FindingRefused("no_writer", "a fix is claimed by a session")
        retry = _Retry(observer.kind, observer.id, claim.submission_id, claim.digest())
        before = self._sent(conn, retry)
        if before is not None:
            return before
        found = _known(conn, claim.id)
        if _claims(conn, found.seq) >= FINDING_CLAIMS_MAX:
            raise _full(f"this finding holds {FINDING_CLAIMS_MAX} fix claims, the most it may")
        said = {"submission_id": claim.submission_id, **producer.place(), "ref": claim.ref}
        self._append(conn, _Change(found, {"kind": "claimed", "actor": observer.wire(), **said}, retry=retry))
        return FindingReceipt(found.id, found.rev + 1, replayed=False)

    def promote(self, promotion: FindingPromotion) -> FindingRecord:
        """Copy a rack note, as it stands at that rev, into a finding whose author is the note's. Promoted before: the
        finding it made, whatever became of the note."""
        with self.db.write() as conn:
            made_before = conn.execute(
                "SELECT id FROM findings WHERE note_key = ? AND note_rev = ?", (promotion.key, promotion.rev)
            ).fetchone()
            if made_before is not None:
                return _served(conn, [made_before["id"]])[0]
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
            stored = self._create(conn, made, {"kind": "promoted", "actor": dict(_OPERATOR)}, note=promotion)
            return _served(conn, [stored])[0]

    def link(self, link: FindingLink) -> FindingRecord:
        """Attach a fix, or group the finding under another's problem. Each keeps its own observer, and no state moves."""
        with self.db.write() as conn:
            found = _at_rev(conn, link.id, link.if_rev)
            attached = link.wire()
            if link.kind == "repeat":
                groups = _groups(conn)
                refused = groups.join(found.id, _known(conn, link.ref).id)
                if refused == "group_cycle":
                    raise FindingRefused(refused, "the other finding is in this one's own problem")
                if refused is not None:
                    raise _full(f"the problem would pass {FINDING_GROUP_MAX} findings, the most it may hold")
                attached["finding"] = groups.head(found.id)
            self._append(conn, _Change(found, {"kind": "linked", "actor": dict(_OPERATOR), "link": attached}))
            return _served(conn, [found.id])[0]

    def ungroup(self, ungroup: FindingUngroup) -> FindingRecord:
        """Take a finding out of its problem. What it brought there leaves with it."""
        with self.db.write() as conn:
            found = _at_rev(conn, ungroup.id, ungroup.if_rev)
            head = _groups(conn).same_as(found.id)
            if head is None:
                raise FindingRefused("not_grouped", "the finding is under no other")
            self._append(conn, _Change(found, {"kind": "ungrouped", "actor": dict(_OPERATOR), "finding": head}))
            return _served(conn, [found.id])[0]

    def transition(self, decision: FindingDecision) -> FindingRecord:
        """Record the operator's decision about one finding, if it is still at the rev it was read at."""
        if decision.members is not None:
            raise ValueError("a decision that names members is decide_problem's")
        with self.db.write() as conn:
            change = _decided(_at_rev(conn, decision.id, decision.if_rev), decision)
            if change is None:
                raise FindingRefused("bad_transition", "that decision does not apply to its state")
            self._append(conn, change)
            return _served(conn, [decision.id])[0]

    def decide_problem(self, decision: FindingDecision) -> tuple[FindingRecord, ...]:
        """Record the operator's decision on every finding of a problem that it applies to, if the problem is still the one
        that was read. The whole of it as it then stands, its head first."""
        read = {decision.id: decision.if_rev, **{member.id: member.if_rev for member in decision.members or ()}}
        with self.db.write() as conn:
            _known(conn, decision.id)
            groups = _groups(conn)
            head = groups.head(decision.id)
            problem = [_known(conn, finding) for finding in groups.tree(head)]
            if head != decision.id or {found.id: found.rev for found in problem} != read:
                current = [finding.wire() for finding in _problem(conn, groups, head)]
                raise FindingRefused("stale_group", "the problem has changed since it was read", {"current": current})
            changes = [change for found in problem if (change := _decided(found, decision, {"group": head})) is not None]
            if not changes:
                raise FindingRefused("bad_transition", "that decision does not apply to any finding of the problem")
            self._append(conn, *changes)
            return _problem(conn, groups, head)

    def resolve_in(self, conn: sqlite3.Connection, head: str, reason: str, who: Mapping[str, Any]) -> None:
        """Resolve the whole problem of this head inside the caller's transaction, which has asked whether it is still the
        one that was fixed. `who` stays in the history, so that it never reads as a press that nobody made: `by_itself`, a fix
        job and when the operator asked for it (fixes/finishes.py), or the session as the `actor` (`claim_landed`)."""
        decision = FindingDecision("resolve", head, 1, reason, ())
        problem = [_known(conn, finding) for finding in _groups(conn).tree(head)]
        more = {"group": head, **who}
        changes = [change for found in problem if (change := _decided(found, decision, more)) is not None]
        if not changes:
            raise FindingRefused("bad_transition", "that decision does not apply to any finding of the problem")
        self._append(conn, *changes)

    # ── Reads ──

    def page(self, read: FindingPageRead) -> FindingPage:
        """Newest first by `seq`, which a finding keeps for good: nothing written between two pages moves a row."""
        among, held = where(("state = ?", read.state), ("source_lineage = ?", read.lineage), ("seq < ?", read.before))
        with self.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file: the groups and trails are those of these rows
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM findings{among} ORDER BY seq DESC LIMIT ?",
                (*held, read.limit + 1),
            ).fetchall()
            shown = rows[: read.limit]
            findings = _dressed(shown, _groups(conn), _trails(conn, [row["seq"] for row in shown])) if shown else ()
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
            finding = _served(conn, [found.id])[0]
        history = tuple({**json.loads(row["entry"]), "rev": row["rev"], "at": row["at"]} for row in rows[:FINDING_HISTORY_PAGE])
        return FindingDetail(finding, history, history[-1]["rev"] if len(rows) > FINDING_HISTORY_PAGE else None)

    def match(self, asked: FindingMatchRequest, lineage: str | None = None) -> tuple[FindingMatch, ...]:
        """The known problems that a description looks like, in every state, the closest first (finding_match.py). Each is
        said by its head, whichever of its findings is alike. A repeat's words are not compared: an agent put them there, and
        a wrong one would draw more reports to the same problem.

        A submission that the session `lineage` has sent already matches nothing. Its report is one of those held, and its
        sender needs the receipt, which sending it again gives."""
        with self.db.read() as conn:
            conn.execute("BEGIN")  # as in `page`
            sent = conn.execute(
                "SELECT 1 FROM finding_entries WHERE producer_kind = 'agent' AND producer = ? AND submission_id = ?",
                (lineage, asked.submission_id),
            ).fetchone()
            if sent is not None:
                return ()
            rows = conn.execute(
                "SELECT id, seq, state, created_at, json_extract(made, '$.description') AS description FROM findings"
            ).fetchall()
            groups = _groups(conn)
            by_id = {row["id"]: row for row in rows}
            known = [(groups.head(row["id"]), row["description"]) for row in rows]
            alike = closest(asked.description, known, FINDING_MATCHES_MAX)
            problems = {found.problem: [by_id[each] for each in groups.tree(found.problem)] for found in alike}
            trails = _trails(conn, [row["seq"] for problem in problems.values() for row in problem])
        return tuple(
            FindingMatch(
                found.problem,
                by_id[found.problem]["description"],
                finding_problem([_facts(row, trails) for row in problems[found.problem]]),
                "strong" if found.strong else "weak",
            )
            for found in alike
        )

    def counts(self, lineage: str | None = None) -> dict[str, Any]:
        """How many findings are in each state, and how many problems wait for the operator, of one source session or of all.
        A problem is that session's when any finding of it is."""
        if lineage is not None:
            _lineage(lineage)
        with self.db.read() as conn:
            conn.execute("BEGIN")  # as in `page`
            rows = conn.execute("SELECT id, seq, state, source_lineage, created_at FROM findings").fetchall()
            groups, trails = _groups(conn), _trails(conn)
        by_id = {row["id"]: row for row in rows}
        states, waiting = dict.fromkeys(FINDING_STATES, 0), dict.fromkeys(_WAITING, 0)
        for row in rows:
            if lineage in (None, row["source_lineage"]):
                states[row["state"]] += 1
            if groups.same_as(row["id"]) is not None:
                continue
            problem = [by_id[finding] for finding in groups.tree(row["id"])]
            if lineage is not None and all(each["source_lineage"] != lineage for each in problem):
                continue
            standing = finding_problem([_facts(each, trails) for each in problem]).standing
            if standing in waiting:
                waiting[standing] += 1
        return {**states, "problems": waiting}

    # ── Appending, inside the caller's transaction ──

    @staticmethod
    def _sent(conn: sqlite3.Connection, retry: _Retry) -> FindingReceipt | None:
        """The receipt of a request this producer sent before, or None when it may store this one."""
        before = conn.execute(
            "SELECT f.id, e.rev, e.digest FROM finding_entries e JOIN findings f ON f.seq = e.finding"
            " WHERE e.producer_kind = ? AND e.producer = ? AND e.submission_id = ?",
            (retry.kind, retry.producer, retry.submission_id),
        ).fetchone()
        if before is not None:
            if before["digest"] != retry.digest:
                raise FindingRefused(
                    "submission_conflict", "this submission id already carried another body", {"id": before["id"]}
                )
            return FindingReceipt(before["id"], before["rev"], replayed=True)
        sent = conn.execute(
            "SELECT COUNT(*) FROM finding_entries WHERE producer_kind = ? AND producer = ?", (retry.kind, retry.producer)
        ).fetchone()[0]
        if sent >= FINDING_PRODUCER_MAX:
            raise _full(f"this producer has stored {FINDING_PRODUCER_MAX} submissions, the most it may")
        return None

    def _create(
        self,
        conn: sqlite3.Connection,
        made: Mapping[str, Any],
        entry: Mapping[str, Any],
        *,
        retry: _Retry | None = None,
        note: FindingPromotion | None = None,
    ) -> str:
        """Store a new finding and its first entry. Its id."""
        held, newest = conn.execute("SELECT COUNT(*), COALESCE(MAX(seq), 0) FROM findings").fetchone()
        if held >= FINDING_STORE_MAX:
            raise _full(f"the store holds {FINDING_STORE_MAX} findings, the most it may")
        finding_id = self.new_id()
        while _find(conn, finding_id) is not None:
            finding_id = self.new_id()
        at, text, first = float(self.clock()), compact_json(made), compact_json(entry)
        size = utf8_bytes(first) + utf8_bytes(text)  # the first entry counts the finding made with it
        self._room(conn, entry["kind"], size)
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
        self._enter(conn, newest + 1, 1, at, first, size, retry)
        return finding_id

    def _append(self, conn: sqlite3.Connection, *changes: _Change) -> None:
        """Append each change to its own finding, all at one moment and of one kind."""
        if any(change.found.rev >= FINDING_HISTORY_MAX for change in changes):
            raise _full(f"a finding's history holds {FINDING_HISTORY_MAX} entries, the most it may")
        at = float(self.clock())
        entries = [(change, compact_json(change.entry)) for change in changes]
        first = changes[0].entry
        kind = "claimed" if first["actor"]["kind"] == "agent" else first["kind"]  # a session's resolve has a claim's room
        self._room(conn, kind, sum(utf8_bytes(text) for _, text in entries))
        for change, text in entries:
            found = change.found
            self._enter(conn, found.seq, found.rev + 1, at, text, utf8_bytes(text), change.retry)
            conn.execute(
                "UPDATE findings SET rev = ?, updated_at = ?, state = ?, repeats = ? WHERE seq = ?",
                (
                    found.rev + 1,
                    at,
                    change.state or found.state,
                    found.repeats if change.repeats is None else change.repeats,
                    found.seq,
                ),
            )

    @staticmethod
    def _room(conn: sqlite3.Connection, kind: str, size: int) -> None:
        """Refuse a write of `size` bytes that the store has no room for."""
        most = FINDING_STORE_MAX_BYTES - (0 if kind in _DECIDING else FINDING_STORE_DECISION_BYTES)
        if conn.execute("SELECT COALESCE(SUM(bytes), 0) FROM finding_entries").fetchone()[0] + size > most:
            raise _full(f"the store would pass {most} bytes, the most this write may fill")

    @staticmethod
    def _enter(conn: sqlite3.Connection, seq: int, rev: int, at: float, text: str, size: int, retry: _Retry | None) -> None:
        """Write one history entry."""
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


def claim_request(body: object) -> FindingFixClaim:
    """`POST /findings/fix` from its parsed JSON body."""
    return FindingFixClaim(**_fields("a fix claim", body, ("submission_id", "id", "ref"), ("proof",)))


def match_request(body: object) -> FindingMatchRequest:
    """`POST /findings/match` from its parsed JSON body."""
    return FindingMatchRequest(**_fields("a match", body, ("description",), ("submission_id",)))


def _members(fields: Mapping[str, Any]) -> tuple[FindingMember, ...] | None:
    """The members a group decision names, or None for a decision about one finding."""
    if "group" not in fields and "members" not in fields:
        return None
    members = fields.get("members")
    if fields.get("group") is not True or not isinstance(members, list):
        raise _invalid("a group decision, and no other, says group: true and lists its members")
    if len(members) >= FINDING_GROUP_MAX:  # before each is read: FindingDecision's own cap
        raise _invalid(f"a problem holds at most {FINDING_GROUP_MAX} findings, its head included")
    return tuple(FindingMember(**_fields("a member", member, ("id", "if_rev"))) for member in members)


def action_request(body: object) -> FindingPromotion | FindingLink | FindingUngroup | FindingDecision:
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
    if action == "ungroup":
        fields = _fields("an ungroup", body, ("action", "id", "if_rev"))
        return FindingUngroup(fields["id"], fields["if_rev"])
    if isinstance(action, str) and action in FINDING_DECISIONS:
        fields = _fields("a decision", body, ("action", "id", "if_rev", "reason"), ("group", "members"))
        return FindingDecision(action, fields["id"], fields["if_rev"], fields["reason"], _members(fields))
    raise _invalid(f"an action is one of promote, link, ungroup, {', '.join(FINDING_DECISIONS)}")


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
