"""The project map's sources, records, edges, requests and replies: their shapes, and the checks of each.

THE WIRE is `schemas/src/project-map.ts`, which owns every shape, bound and truth rule: see the notes there. This is its
Python twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both languages replay
`schemas/tests/fixtures/project-map.json`, down to the place each refusal names.

`parse_request` reads a request from its body. Each `check_…` takes any JSON value and gives it back typed, unchanged, or raises
`MapInvalid`. What a store or a route writes goes through them too, so nothing leaves that a page would refuse. They read no
clock: whatever depends on the time has it in it.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from types import MappingProxyType
from typing import Any, NoReturn, TypedDict, cast

from tldrack.checklists import LINEAGE
from tldrack.findings import (
    FINDING_ERROR_MAX,
    FINDING_REVISION_RE,
    FINDING_STAMP_RE,
    FINDING_SUBMISSION_ID_RE,
    compact_json,
    is_link,
    utf8_bytes,
)
from tldrack.lead.runs import RUN_ID_RE, STEP_ID_RE
from tldrack.plan_doc import PLAN_ID
from tldrack.wire_checks import Checks, WireInvalid

MAP_ROUTE = "/map"

MAP_LINE_MAX = 200
MAP_TEXT_MAX = 2000
MAP_EXCERPT_MAX = 8000
MAP_PATH_MAX = 400
MAP_SCOPE_PATHS_MAX = 20
MAP_EVIDENCE_MAX = 20
MAP_REV_MAX = 9007199254740991
MAP_PROJECTS_MAX = 100
MAP_PAGE_DEFAULT = 25
MAP_PAGE_MAX = 100
MAP_REPLY_MAX = 1000
MAP_SEARCH_LOOK_MAX = 2000
MAP_BODY_MAX_BYTES = 64 * 1024

MAP_PROJECT_ID_RE = re.compile(r"prj-[0-9a-f]{12}")
MAP_SOURCE_ID_RE = re.compile(r"src-[0-9a-f]{16}")
MAP_RECORD_ID_RE = re.compile(r"(?:result|decision|idea)-[0-9a-f]{12}")
MAP_EDGE_ID_RE = re.compile(r"edge-[0-9a-f]{12}")
MAP_COMMIT_RE = re.compile(r"[0-9a-f]{40}")
MAP_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
MAP_DECISION_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")
MAP_REPOSITORY_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{8}")
MAP_PATH_RE = re.compile(r"(?!~|[A-Za-z]:)(?!.*\\)(?!(?:.*/)?\.{0,2}(?:/|$)).+")
MAP_TEXT_RE = re.compile(r"[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ufeff]*")
#: The wire's `PLAN_KEY`: what `plans.py` makes of a path.
_PLAN_KEY_RE = re.compile(r"[0-9a-f]{16}")

MAP_NODE_KINDS = ("source", "result", "decision", "idea")
MAP_ACTOR_KINDS = ("operator", "session", "bridge", "unknown")
MAP_SCOPE_REASONS = ("unavailable", "no_repository", "not_served", "ambiguous", "moved", "taken")

MAP_COVERAGE_STATES = ("covered", "partial", "missing", "unavailable")
MAP_COVERAGE_REASONS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "covered": (),
        "partial": ("limit", "older_unread"),
        "missing": ("none_recorded", "removed"),
        "unavailable": ("off", "no_scoped_read", "unproven_scope", "unreadable", "not_checked"),
    }
)

MAP_SOURCE_KINDS = ("run", "step", "report", "merge", "decision", "plan_step", "turn", "file")
MAP_LOCATOR_FIELDS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "run": ("run",),
        "step": ("run", "step"),
        "report": ("run", "step"),
        "merge": ("run", "step"),
        "decision": ("decision",),
        "plan_step": ("plan", "step"),
        "turn": ("conversation", "turn"),
        "file": ("path",),
    }
)
MAP_PINNED_BY: Mapping[str, str] = MappingProxyType({"report": "digest", "merge": "commit", "file": "commit"})

MAP_CARD_STANDINGS = ("provisional", "settled")
MAP_PROOF_KINDS = ("report", "merge", "claim")
MAP_DECISION_STATES = ("asked", "answered", "dismissed", "withdrawn")
MAP_OPERATOR_DECIDED = ("answered", "dismissed")
MAP_IDEA_STATES = ("proposed", "open", "parked", "declined", "settled")
MAP_IDEA_REASONED = ("parked", "declined", "settled")
MAP_IDEA_CHANGES: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        "accept": {"proposed": "open"},
        "park": {"proposed": "parked", "open": "parked"},
        "decline": {"proposed": "declined", "open": "declined", "parked": "declined"},
        "settle": {"open": "settled", "parked": "settled"},
        "reopen": {"parked": "open", "declined": "open", "settled": "open"},
    }
)

MAP_RELATIONS: Mapping[str, Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "part_of": {"from": ("source",), "to": ("source",)},
        "delivers": {"from": ("source",), "to": ("source",)},
        "follows": {"from": ("result", "decision", "idea"), "to": ("result", "decision", "idea")},
        "raises": {"from": ("result", "decision"), "to": ("decision", "idea")},
        "settles": {"from": ("result", "decision"), "to": ("decision", "idea")},
        "contradicts": {"from": ("result", "decision"), "to": ("result", "decision", "idea")},
        "replaces": {"from": ("result", "decision", "idea"), "to": ("result", "decision", "idea")},
    }
)
MAP_ACYCLIC_RELATIONS = ("part_of", "replaces")
MAP_STANDINGS = ("exact", "suggested", "confirmed")
MAP_BASES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "exact": ("stored_id", "report_digest", "verified_merge"),
        "suggested": ("title_id", "ambiguous", "shared_terms", "shared_path", "proposed"),
        "confirmed": ("operator",),
    }
)
MAP_STANDING_ACTORS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {"exact": ("bridge",), "suggested": ("bridge", "session"), "confirmed": ("operator",)}
)

MAP_OPS: Mapping[str, str] = MappingProxyType(
    {
        "projects": "reader",
        "enrolled": "operator",
        "enroll": "operator",
        "configure": "operator",
        "reconcile": "operator",
        "runs": "reader",
        "select": "reader",
        "tree": "reader",
        "source": "reader",
        "history": "reader",
        "search": "reader",
        "pin": "operator",
        "propose": "session",
        "decide": "operator",
        "edit": "operator",
    }
)
MAP_ABSENT_STATES = ("elsewhere", "missing", "unavailable")
MAP_REFUSALS: Mapping[str, int] = MappingProxyType(
    {
        "invalid": 400,
        "not_operator": 403,
        "no_session": 403,
        "ahead": 409,
        "press_conflict": 409,
        "stale_rev": 409,
        "unplaced": 409,
        "unknown_project": 422,
        "unknown_ref": 422,
        "bad_transition": 422,
        "unsupported": 501,
        "off": 503,
        "full": 507,
    }
)
MAP_ANSWER_KINDS = ("report", "merge", "decision")
MAP_QUESTION_STANDINGS = ("settled", "dropped", "open", "unknown")


# ── The shapes ────────────────────────────────────────────────────────────────────────────────────────────────────


class ProjectRef(TypedDict):
    id: str
    label: str


class Enrolled(TypedDict):
    """A project as only the operator sees it."""

    kind: str
    id: str
    label: str
    enabled: bool
    rev: int
    repository: str | None
    standing: str | None
    enrolled_at: int


class Repository(TypedDict):
    key: str
    label: str


class Scope(TypedDict):
    paths: list[str]
    revision: str | None
    conditions: str | None


class SessionActor(TypedDict):
    kind: str
    lineage: str
    name: str


class Coverage(TypedDict):
    state: str
    reason: str | None


class Abandoned(TypedDict):
    """That the lead gave up a step, when, and why. None where nobody recorded that."""

    at: int | None
    reason: str | None


class SourceRef(TypedDict):
    """`abandoned` is there only on a step that its lead gave up."""

    id: str
    project: str
    locator: dict[str, str]
    title: str
    revision: str | None
    latest: str | None
    observed_at: int
    effective_at: int | None
    coverage: Coverage
    abandoned: Abandoned


class ReportProof(TypedDict):
    kind: str
    digest: str
    commit: str | None


class MergeProof(TypedDict):
    kind: str
    head: str
    commit: str | None
    pr: str | None
    by_hand: bool


class ClaimProof(TypedDict):
    kind: str
    pr: str | None


class Fact(TypedDict):
    """What every record has."""

    id: str
    kind: str
    project: str
    rev: int
    title: str
    observed_at: int
    effective_at: int | None
    actor: dict[str, str]
    scope: Scope | None
    reason: str | None
    revisit: str | None
    evidence: list[str]


class CardNext(TypedDict):
    decision: str
    changes: str | None
    unless: str | None


class Card(TypedDict):
    standing: str
    how: str
    next: CardNext | None


class Result(Fact):
    """`card` is there only when a turn wrote the result itself."""

    proof: dict[str, Any]
    outcome: str | None
    limits: str | None
    card: Card | None


class Decision(Fact):
    state: str
    detail: str | None
    answer: str | None


class Idea(Fact):
    state: str
    detail: str | None
    test: str | None
    owner: str | None
    origin: str | None


Record = Result | Decision | Idea


class Edge(TypedDict):
    id: str
    project: str
    rev: int
    from_id: str
    to_id: str
    relation: str
    standing: str
    basis: str
    observed_at: int
    effective_at: int | None
    actor: dict[str, str]
    reason: str | None
    evidence: list[str]


class Selection(TypedDict):
    project: str
    ref: str | None
    known_at: int | None


class ProjectsRequest(TypedDict):
    op: str


class EnrolledRequest(TypedDict):
    op: str


class EnrollRequest(TypedDict):
    op: str
    repository: str
    label: str
    anew: bool


class ConfigureRequest(TypedDict):
    op: str
    project: str
    if_rev: int
    label: str | None
    enabled: bool | None


class ReconcileRequest(TypedDict):
    op: str
    project: str
    if_rev: int
    repository: str


class RunsRequest(TypedDict, total=False):
    op: str
    project: str
    limit: int
    before: str


class SelectRequest(TypedDict, total=False):
    """`limit` is there once it was parsed. `rev` and `before` are a further page's."""

    op: str
    project: str
    ref: str | None
    known_at: int | None
    limit: int
    rev: int
    before: int


class TreeRequest(TypedDict, total=False):
    op: str
    project: str
    ref: str
    known_at: int | None
    rev: int


class SourceRequest(TypedDict):
    op: str
    project: str
    source: str


class HistoryRequest(TypedDict, total=False):
    op: str
    project: str
    record: str
    limit: int
    before: int


class SearchRequest(TypedDict, total=False):
    op: str
    project: str
    text: str
    known_at: int | None
    limit: int
    rev: int
    before: int


class KeepRequest(TypedDict):
    op: str
    press: str
    project: str
    title: str
    detail: str | None
    test: str | None
    owner: str | None
    origin: str | None
    scope: Scope | None
    revisit: str | None
    evidence: list[str]


class IdeaChanges(TypedDict, total=False):
    title: str
    detail: str | None
    test: str | None
    owner: str | None
    revisit: str | None


class EditRequest(TypedDict):
    op: str
    press: str
    project: str
    idea: str
    if_rev: int
    changes: IdeaChanges


class DecideRequest(TypedDict):
    op: str
    press: str
    project: str
    idea: str
    if_rev: int
    decision: str
    reason: str | None
    scope: Scope | None
    revisit: str | None
    evidence: list[str]


Request = (
    ProjectsRequest
    | EnrolledRequest
    | EnrollRequest
    | ConfigureRequest
    | ReconcileRequest
    | RunsRequest
    | SelectRequest
    | TreeRequest
    | SourceRequest
    | HistoryRequest
    | SearchRequest
    | KeepRequest
    | EditRequest
    | DecideRequest
)


class Absent(TypedDict):
    id: str
    state: str
    reason: str | None


class Area(TypedDict):
    kind: str
    state: str
    reason: str | None


class ProjectsReply(TypedDict):
    projects: list[ProjectRef]


class EnrolledReply(TypedDict):
    projects: list[Enrolled]
    repositories: list[Repository]


class SettingsReply(TypedDict):
    ok: bool
    project: Enrolled


class RunRecord(TypedDict):
    id: str
    project: str
    title: str


class Run(TypedDict):
    source: str
    run: str
    title: str
    started_at: int
    ended_at: int | None
    read: bool
    record: RunRecord | None


class RunsReply(TypedDict):
    project: ProjectRef
    runs: list[Run]
    next_before: str | None


class SelectReply(TypedDict):
    project: ProjectRef
    selection: Selection
    rev: int
    read_at: int
    records: list[Record]
    sources: list[SourceRef]
    edges: list[Edge]
    absent: list[Absent]
    coverage: list[Area]
    next_before: int | None


class TreeBranch(TypedDict):
    id: str
    status: str
    grounds: list[str]


class TreeReply(TypedDict):
    page: SelectReply
    branches: list[TreeBranch]


class Excerpt(TypedDict):
    text: str
    cut: bool


class SourceReply(TypedDict):
    project: ProjectRef
    source: SourceRef
    excerpt: Excerpt | None


class HistoryReply(TypedDict):
    project: ProjectRef
    records: list[Record]
    next_before: int | None


class SearchReply(TypedDict):
    project: ProjectRef
    known_at: int | None
    rev: int
    read_at: int
    records: list[Record]
    unread: int
    next_before: int | None


class IdeaReply(TypedDict):
    ok: bool
    idea: Idea
    replayed: bool


class ErrorReply(TypedDict, total=False):
    """`ok`, `code` and `error`, with `stale_rev` the idea or the project's settings as they are, and with `unplaced` why."""

    ok: bool
    code: str
    error: str
    current: Idea | Enrolled
    reason: str


class MapInvalid(WireInvalid):
    """Not what the wire of the project map takes."""


# The checks of any value: owned by `tldrack/wire_checks.py`, see the notes there.
_CHECKS = Checks(MapInvalid)
_object, _fields, _only, _items, _distinct = _CHECKS.mapping, _CHECKS.fields, _CHECKS.only, _CHECKS.items, _CHECKS.distinct
_match, _whole, _bool, _one_of = _CHECKS.match, _CHECKS.whole, _CHECKS.boolean, _CHECKS.one_of


# ── Ids ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def node_kind(ref: str) -> str:
    """What an id is of."""
    prefix = ref.rpartition("-")[0]
    return prefix if prefix in MAP_NODE_KINDS else "source"


def source_key(project: str, locator: Mapping[str, str]) -> str:
    """What a source's id is the digest of. The project is in it, so an id says nothing about another project."""
    kind = locator["kind"]
    return compact_json([project, kind, *(locator[name] for name in MAP_LOCATOR_FIELDS[kind])])


def source_id(project: str, locator: Mapping[str, str]) -> str:
    """The id of what `locator` names in `project`. An index that is built again gives it the same one."""
    return f"src-{hashlib.sha256(source_key(project, locator).encode('utf-8')).hexdigest()[:16]}"


def edge_key(project: str, relation: str, from_id: str, to_id: str) -> str:
    """What an edge's id is the digest of: its project and what it joins, and never how that is known."""
    return compact_json([project, relation, from_id, to_id])


def edge_id(project: str, relation: str, from_id: str, to_id: str) -> str:
    """The id of the one edge that joins two things in one way, so that a guess and what the operator makes of it are one."""
    return f"edge-{hashlib.sha256(edge_key(project, relation, from_id, to_id).encode('utf-8')).hexdigest()[:12]}"


# ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────────


def parse_request(body: bytes | str) -> Request:
    """A request from its body, with its defaults."""
    return check_request(read_body(body))


def read_body(body: bytes | str) -> object:
    """The JSON value of a body. Its size is checked before anything reads it."""
    try:
        # The length check first: a character is at least one byte, so a huge body is refused before it is encoded.
        if len(body) > MAP_BODY_MAX_BYTES or (isinstance(body, str) and utf8_bytes(body) > MAP_BODY_MAX_BYTES):
            raise MapInvalid("request", f"is at most {MAP_BODY_MAX_BYTES} bytes of UTF-8")
        text = body if isinstance(body, str) else body.decode("utf-8")
        return json.loads(text, parse_float=_number, parse_constant=_no_number)
    except MapInvalid:
        raise
    except (ValueError, RecursionError):
        raise MapInvalid("request", "is one JSON value") from None


def check_request(value: object) -> Request:
    """A request that is JSON already. Whether what it names is there, and who may ask, is not in it: see `MAP_OPS`."""
    at = "request"
    said = _object(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_OPS))
    if op == "projects":
        return cast(ProjectsRequest, _fields(at, said, ProjectsRequest))
    if op == "enrolled":
        return cast(EnrolledRequest, _fields(at, said, EnrolledRequest))
    if op in ("enroll", "configure", "reconcile"):
        return _settings_request(at, op, said)
    if op == "runs":
        asked = _fields(at, {"limit": MAP_PAGE_DEFAULT, **said}, RunsRequest, optional=("before",))
        _match(f"{at}.project", asked["project"], MAP_PROJECT_ID_RE)
        _whole(f"{at}.limit", asked["limit"], 1, MAP_PAGE_MAX)
        if "before" in asked:
            _match(f"{at}.before", asked["before"], MAP_SOURCE_ID_RE)
        return cast(RunsRequest, asked)
    if op == "tree":
        asked = _fields(at, said, TreeRequest, optional=("rev",))
        _selection(at, asked)
        _record_id("request.ref", asked["ref"], "result")
        if "rev" in asked:
            _rev("request.rev", asked["rev"])
        return cast(TreeRequest, asked)
    if op == "select":
        asked = _fields(at, {"limit": MAP_PAGE_DEFAULT, **said}, SelectRequest, optional=("rev", "before"))
        _selection(at, asked)
        _page_of(at, asked)
        return cast(SelectRequest, asked)
    if op == "search":
        asked = _fields(at, {"limit": MAP_PAGE_DEFAULT, **said}, SearchRequest, optional=("rev", "before"))
        _match(f"{at}.project", asked["project"], MAP_PROJECT_ID_RE)
        _line(f"{at}.text", asked["text"], MAP_LINE_MAX)
        _maybe(f"{at}.known_at", asked["known_at"], _at)
        _page_of(at, asked)
        return cast(SearchRequest, asked)
    if op == "source":
        asked = _fields(at, said, SourceRequest)
        _match(f"{at}.project", asked["project"], MAP_PROJECT_ID_RE)
        _match(f"{at}.source", asked["source"], MAP_SOURCE_ID_RE)
        return cast(SourceRequest, asked)
    if op == "history":
        asked = _fields(at, {"limit": MAP_PAGE_DEFAULT, **said}, HistoryRequest, optional=("before",))
        _match(f"{at}.project", asked["project"], MAP_PROJECT_ID_RE)
        _match(f"{at}.record", asked["record"], MAP_RECORD_ID_RE)
        _whole(f"{at}.limit", asked["limit"], 1, MAP_PAGE_MAX)
        if "before" in asked:
            _rev(f"{at}.before", asked["before"])
        return cast(HistoryRequest, asked)
    if op == "edit":
        return _edit(at, said)
    return _decide(at, said) if op == "decide" else _keep(at, said)


def _page_of(at: str, asked: dict[str, Any]) -> None:
    """The page of a view: how much, and for a further one the revision of the first and where that ended."""
    _whole(f"{at}.limit", asked["limit"], 1, MAP_PAGE_MAX)
    for name in ("rev", "before"):
        if name in asked:
            _rev(f"{at}.{name}", asked[name])
    if "before" in asked and ("rev" not in asked or asked["before"] > asked["rev"]):
        raise MapInvalid(f"{at}.before", "is of the revision of the first page")


def _settings_request(at: str, op: str, value: object) -> EnrollRequest | ConfigureRequest | ReconcileRequest:
    if op == "enroll":
        asked = _fields(at, value, EnrollRequest)
        _repository(f"{at}.repository", asked["repository"])
        _line(f"{at}.label", asked["label"], MAP_LINE_MAX)
        _bool(f"{at}.anew", asked["anew"])
        return cast(EnrollRequest, asked)
    asked = _fields(at, value, ConfigureRequest if op == "configure" else ReconcileRequest)
    _match(f"{at}.project", asked["project"], MAP_PROJECT_ID_RE)
    _rev(f"{at}.if_rev", asked["if_rev"])
    if op == "reconcile":
        _repository(f"{at}.repository", asked["repository"])
        return cast(ReconcileRequest, asked)
    if asked["label"] is not None:
        _line(f"{at}.label", asked["label"], MAP_LINE_MAX)
    _maybe(f"{at}.enabled", asked["enabled"], _bool)
    if asked["label"] is None and asked["enabled"] is None:
        raise MapInvalid(f"{at}.enabled", "changes something, or the label does")
    return cast(ConfigureRequest, asked)


def _keep(at: str, value: object) -> KeepRequest:
    asked = _fields(at, value, KeepRequest)
    _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    _match(f"{at}.project", asked["project"], MAP_PROJECT_ID_RE)
    _line(f"{at}.title", asked["title"], MAP_LINE_MAX)
    _idea_fields(at, asked)
    _maybe(f"{at}.scope", asked["scope"], _scope)
    _maybe(f"{at}.revisit", asked["revisit"], _words)
    _evidence(f"{at}.evidence", asked["evidence"])
    return cast(KeepRequest, asked)


def _edit(at: str, value: object) -> EditRequest:
    asked = _fields(at, value, EditRequest)
    _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    _match(f"{at}.project", asked["project"], MAP_PROJECT_ID_RE)
    _record_id(f"{at}.idea", asked["idea"], "idea")
    _rev(f"{at}.if_rev", asked["if_rev"])
    path = f"{at}.changes"
    changes = _fields(path, asked["changes"], IdeaChanges, optional=tuple(IdeaChanges.__annotations__))
    if not changes:
        raise MapInvalid(path, "needs a field to edit")
    if "title" in changes:
        _line(f"{path}.title", changes["title"], MAP_LINE_MAX)
    _idea_fields(path, {"detail": None, "test": None, "owner": None, "origin": None, **changes})
    _maybe(f"{path}.revisit", changes.get("revisit"), _words)
    return cast(EditRequest, asked)


def _decide(at: str, value: object) -> DecideRequest:
    asked = _fields(at, value, DecideRequest)
    _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    _match(f"{at}.project", asked["project"], MAP_PROJECT_ID_RE)
    _record_id(f"{at}.idea", asked["idea"], "idea")
    _rev(f"{at}.if_rev", asked["if_rev"])
    _one_of(f"{at}.decision", asked["decision"], tuple(MAP_IDEA_CHANGES))
    _maybe(f"{at}.reason", asked["reason"], _words)
    _maybe(f"{at}.scope", asked["scope"], _scope)
    _maybe(f"{at}.revisit", asked["revisit"], _words)
    _evidence(f"{at}.evidence", asked["evidence"])
    reasoned = idea_reasoned(asked["decision"])
    if reasoned and asked["reason"] is None:
        raise MapInvalid(f"{at}.reason", "is there when an idea is set aside or closed")
    if asked["decision"] == "settle" and asked["scope"] is None:
        raise MapInvalid(f"{at}.scope", "is there when an idea is settled")
    if not reasoned and (asked["scope"] is not None or asked["revisit"] is not None or asked["evidence"]):
        raise MapInvalid(f"{at}.decision", "keeps the scope, the evidence and what the idea waits for")
    return cast(DecideRequest, asked)


# ── What there is ─────────────────────────────────────────────────────────────────────────────────────────────────


def check_source(value: object, at: str = "source") -> SourceRef:
    """A source. The one check the browser's schema cannot make is here: its id is of its project and its locator."""
    source = _fields(at, value, SourceRef, optional=("abandoned",))
    _match(f"{at}.id", source["id"], MAP_SOURCE_ID_RE)
    _match(f"{at}.project", source["project"], MAP_PROJECT_ID_RE)
    _locator(f"{at}.locator", source["locator"])
    _line(f"{at}.title", source["title"], MAP_LINE_MAX)
    for name in ("revision", "latest"):
        if source[name] is not None:
            _match(f"{at}.{name}", source[name], FINDING_REVISION_RE)
    _dates(at, source)
    _coverage(f"{at}.coverage", source["coverage"])
    if "abandoned" in source:
        abandoned = _fields(f"{at}.abandoned", source["abandoned"], Abandoned)
        _maybe(f"{at}.abandoned.at", abandoned["at"], _at)
        _maybe(f"{at}.abandoned.reason", abandoned["reason"], _words)
    _happened(at, source)
    kind, revision, latest = source["locator"]["kind"], source["revision"], source["latest"]
    read = _was_read(source["coverage"])
    if (kind in MAP_PINNED_BY and read) if revision is None else not _pins(kind, revision):
        raise MapInvalid(f"{at}.revision", "is the digest of a report that was read, or the commit of a merge or a file")
    if latest is not None and not (read and _pins(kind, latest)):
        raise MapInvalid(f"{at}.latest", "is said of a source that was read, and of no other")
    if "abandoned" in source and (kind != "step" or (source["abandoned"]["at"] or 0) > source["observed_at"]):
        raise MapInvalid(f"{at}.abandoned", "is said of a step, once it happened")
    if source["id"] != source_id(source["project"], source["locator"]):
        raise MapInvalid(f"{at}.id", "is not of its project and its locator")
    return cast(SourceRef, source)


def check_record(value: object, at: str = "record") -> Record:
    """A result, a decision or an idea."""
    kind = _kind(at, value, MAP_NODE_KINDS[1:])
    shape = {"result": Result, "decision": Decision, "idea": Idea}[kind]
    record = _fields(at, value, shape, optional=("card",) if kind == "result" else ())
    _record_id(f"{at}.id", record["id"], kind)
    _match(f"{at}.project", record["project"], MAP_PROJECT_ID_RE)
    _rev(f"{at}.rev", record["rev"])
    _line(f"{at}.title", record["title"], MAP_LINE_MAX)
    _dates(at, record)
    _actor(f"{at}.actor", record["actor"])
    _maybe(f"{at}.scope", record["scope"], _scope)
    _maybe(f"{at}.reason", record["reason"], _words)
    _maybe(f"{at}.revisit", record["revisit"], _words)
    _evidence(f"{at}.evidence", record["evidence"])
    {"result": _result, "decision": _decision, "idea": _idea}[kind](at, record)
    return cast(Record, record)


def _result(at: str, record: dict[str, Any]) -> None:
    _proof(f"{at}.proof", record["proof"])
    _maybe(f"{at}.outcome", record["outcome"], _words)
    _maybe(f"{at}.limits", record["limits"], _words)
    _maybe(f"{at}.card", record.get("card"), check_card)
    _fact(at, record)
    if record["proof"]["kind"] != "claim" and not record["evidence"]:
        raise MapInvalid(f"{at}.evidence", "names the source of a proven result")


def check_card(at: str, value: object) -> None:
    card = _fields(at, value, Card)
    _one_of(f"{at}.standing", card["standing"], MAP_CARD_STANDINGS)
    _words(f"{at}.how", card["how"])
    _maybe(f"{at}.next", card["next"], check_card_next)


def check_card_next(at: str, value: object) -> None:
    after = _fields(at, value, CardNext)
    _words(f"{at}.decision", after["decision"])
    for name in ("changes", "unless"):
        _maybe(f"{at}.{name}", after[name], _words)


def _decision(at: str, record: dict[str, Any]) -> None:
    _one_of(f"{at}.state", record["state"], MAP_DECISION_STATES)
    _maybe(f"{at}.detail", record["detail"], _words)
    _maybe(f"{at}.answer", record["answer"], _words)
    _fact(at, record)
    if (record["state"] == "answered") != (record["answer"] is not None):
        raise MapInvalid(f"{at}.answer", "is there when a decision is answered, and only then")
    if record["state"] in MAP_OPERATOR_DECIDED:
        _operator(at, record)


def _idea(at: str, record: dict[str, Any]) -> None:
    _one_of(f"{at}.state", record["state"], MAP_IDEA_STATES)
    _idea_fields(at, record)
    _fact(at, record)
    if record["state"] in MAP_IDEA_REASONED and record["reason"] is None:
        raise MapInvalid(f"{at}.reason", "is there when an idea is set aside or closed")
    if record["state"] == "settled" and record["scope"] is None:
        raise MapInvalid(f"{at}.scope", "is there when an idea is settled")
    if record["state"] != "proposed":
        _operator(at, record)


def check_edge(value: object, at: str = "edge") -> Edge:
    """An edge alone. Whether its ends are there is a reply's to say."""
    edge = _fields(at, value, Edge)
    _match(f"{at}.id", edge["id"], MAP_EDGE_ID_RE)
    _match(f"{at}.project", edge["project"], MAP_PROJECT_ID_RE)
    _rev(f"{at}.rev", edge["rev"])
    _ref(f"{at}.from_id", edge["from_id"])
    _ref(f"{at}.to_id", edge["to_id"])
    _one_of(f"{at}.relation", edge["relation"], tuple(MAP_RELATIONS))
    _one_of(f"{at}.standing", edge["standing"], MAP_STANDINGS)
    _one_of(f"{at}.basis", edge["basis"], tuple(basis for bases in MAP_BASES.values() for basis in bases))
    _dates(at, edge)
    _actor(f"{at}.actor", edge["actor"])
    _maybe(f"{at}.reason", edge["reason"], _words)
    _evidence(f"{at}.evidence", edge["evidence"])
    _happened(at, edge)
    starts, ends, allowed = node_kind(edge["from_id"]), node_kind(edge["to_id"]), MAP_RELATIONS[edge["relation"]]
    if starts not in allowed["from"]:
        raise MapInvalid(f"{at}.from_id", "is nothing this relation starts at")
    if ends not in allowed["to"]:
        raise MapInvalid(f"{at}.to_id", "is nothing this relation ends at")
    if edge["from_id"] == edge["to_id"]:
        raise MapInvalid(f"{at}.to_id", "is another thing than where the edge starts")
    if edge["relation"] == "replaces" and starts != ends:
        raise MapInvalid(f"{at}.to_id", "is of the kind of what replaces it")
    if edge["basis"] not in MAP_BASES[edge["standing"]]:
        raise MapInvalid(f"{at}.basis", "is a basis of its standing")
    if edge["actor"]["kind"] not in MAP_STANDING_ACTORS[edge["standing"]]:
        raise MapInvalid(f"{at}.actor", "is the bridge for an exact link, and the operator for a confirmed one")
    return cast(Edge, edge)


# ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────────


def check_reply(op: str, value: object) -> object:
    """The reply to `op`, at 200."""
    return _REPLIES[op](value)


def check_projects_reply(value: object) -> ProjectsReply:
    reply = _fields("reply", value, ProjectsReply)
    projects = [check_project(item, at) for at, item in _items("reply.projects", reply["projects"], most=MAP_PROJECTS_MAX)]
    _distinct("reply.projects", (project["id"] for project in projects))
    return cast(ProjectsReply, reply)


def check_enrolled_reply(value: object) -> EnrolledReply:
    reply = _fields("reply", value, EnrolledReply)
    projects = [_enrolled(at, item) for at, item in _items("reply.projects", reply["projects"], most=MAP_PROJECTS_MAX)]
    _distinct("reply.projects", (project["id"] for project in projects))
    repositories = []
    for at, item in _items("reply.repositories", reply["repositories"], most=MAP_REPLY_MAX):
        repository = _fields(at, item, Repository)
        _repository(f"{at}.key", repository["key"])
        _line(f"{at}.label", repository["label"], MAP_LINE_MAX)
        repositories.append(repository)
    _distinct("reply.repositories", (repository["key"] for repository in repositories))
    return cast(EnrolledReply, reply)


def check_settings_reply(value: object) -> SettingsReply:
    reply = _fields("reply", value, SettingsReply)
    if reply["ok"] is not True:
        raise MapInvalid("reply.ok", "is true")
    _enrolled("reply.project", reply["project"])
    return cast(SettingsReply, reply)


def check_runs_reply(value: object) -> RunsReply:
    reply = _fields("reply", value, RunsReply)
    project = check_project(reply["project"], "reply.project")
    runs = []
    for at, item in _items("reply.runs", reply["runs"], most=MAP_PAGE_MAX):
        run = _fields(at, item, Run)
        _match(f"{at}.source", run["source"], MAP_SOURCE_ID_RE)
        _match(f"{at}.run", run["run"], RUN_ID_RE)
        _line(f"{at}.title", run["title"], MAP_LINE_MAX)
        _at(f"{at}.started_at", run["started_at"])
        _maybe(f"{at}.ended_at", run["ended_at"], _at)
        _bool(f"{at}.read", run["read"])
        if run["record"] is not None:
            record = _fields(f"{at}.record", run["record"], RunRecord)
            _match(f"{at}.record.id", record["id"], MAP_RECORD_ID_RE)
            _match(f"{at}.record.project", record["project"], MAP_PROJECT_ID_RE)
            _line(f"{at}.record.title", record["title"], MAP_LINE_MAX)
        runs.append(run)
    if reply["next_before"] is not None:
        _match("reply.next_before", reply["next_before"], MAP_SOURCE_ID_RE)
    for place, run in enumerate(runs):
        if run["record"] is not None and run["record"]["project"] != project["id"]:
            raise MapInvalid(f"reply.runs.{place}.record.project", "is the one project of the reply")
    _distinct("reply.runs", (run["source"] for run in runs))
    if reply["next_before"] is not None and (not runs or reply["next_before"] != runs[-1]["source"]):
        raise MapInvalid("reply.next_before", "is the last run")
    return cast(RunsReply, reply)


def check_select_reply(value: object, *, most: int = MAP_PAGE_MAX) -> SelectReply:
    """A page: each part alone, then what they may not say together, in the order the owner asks."""
    reply = _fields("reply", value, SelectReply)
    check_project(reply["project"], "reply.project")
    _selection("reply.selection", _fields("reply.selection", reply["selection"], Selection))
    _whole("reply.rev", reply["rev"], 0, MAP_REV_MAX)
    _at("reply.read_at", reply["read_at"])
    for at, item in _items("reply.records", reply["records"], most=most):
        check_record(item, at)
    for at, item in _items("reply.sources", reply["sources"], most=MAP_REPLY_MAX):
        check_source(item, at)
    for at, item in _items("reply.edges", reply["edges"], most=MAP_REPLY_MAX):
        check_edge(item, at)
    for at, item in _items("reply.absent", reply["absent"], most=MAP_REPLY_MAX):
        _absent(at, item)
    every = len(MAP_SOURCE_KINDS)
    for at, item in _items("reply.coverage", reply["coverage"], least=every, most=every):
        area = _fields(at, item, Area)
        _one_of(f"{at}.kind", area["kind"], MAP_SOURCE_KINDS)
        _explained(at, area)
    _maybe("reply.next_before", reply["next_before"], _rev)
    _together(cast(SelectReply, reply))
    return cast(SelectReply, reply)


def event_time(record: Record) -> tuple[bool, int, int]:
    when = record["effective_at"]
    return when is None, when or 0, record["rev"]


def _settlements(question: Decision | Idea, reply: SelectReply) -> set[str]:
    return {
        edge["from_id"]
        for edge in reply["edges"]
        if edge["to_id"] == question["id"] and edge["relation"] == "settles" and edge["standing"] != "suggested"
    }


#: The standings of a branch that nobody closed. They have no grounds.
BRANCH_WAITS = ("open", "unknown", "proposed")


def branch_status(question: Decision | Idea, reply: SelectReply) -> str:
    """How a question on the checked page can be shown. An inbox answer can be a fact on the path without closing a branch. A draft
    is no question until the operator takes it for one, so it is never `open`."""
    state = question["state"]
    if state == "proposed":
        return state
    if state == "answered" and not can_settle(question):
        return "answered"
    if state in ("parked", "declined"):
        return state
    standing = question_standing(question, reply)
    if standing == "open" and question["kind"] == "decision":
        # An explicit answer off this page cannot be checked here.
        closing = _settlements(question, reply)
        if any(item["id"] in closing for item in reply["absent"]):
            return "unknown"
    return standing


def branch_grounds(question: Decision | Idea, status: str, reply: SelectReply) -> tuple[str, ...]:
    if status == "settled" and question["state"] == "asked":
        closing = _settlements(question, reply)
        return tuple(record["id"] for record in sorted(reply["records"], key=event_time) if record["id"] in closing)
    return (question["id"],) if status in ("settled", "parked", "declined") else ()


def check_tree_reply(value: object) -> TreeReply:
    reply = _fields("reply", value, TreeReply)
    try:
        page = check_select_reply(reply["page"], most=MAP_REPLY_MAX)
    except MapInvalid as wrong:
        raise MapInvalid("reply.page" + wrong.at.removeprefix("reply"), "is not a valid selection") from None
    anchor = page["selection"]["ref"]
    if not any(row["kind"] == "result" and row["id"] == anchor for row in page["records"]):
        raise MapInvalid("reply.page.selection.ref", "names a result on the path")
    if page["next_before"] is not None:
        raise MapInvalid("reply.page.next_before", "is null for a tree")
    expected = {}
    for row in page["records"]:
        if row["kind"] != "result":
            question = cast(Decision | Idea, row)
            status = branch_status(question, page)
            grounds = branch_grounds(question, status, page)
            if grounds or status in BRANCH_WAITS:
                expected[row["id"]] = TreeBranch(id=row["id"], status=status, grounds=list(grounds))
    for at, branch in _items("reply.branches", reply["branches"], most=MAP_REPLY_MAX):
        item = _fields(at, branch, TreeBranch)
        _match(f"{at}.id", item["id"], MAP_RECORD_ID_RE)
        _one_of(f"{at}.status", item["status"], ("settled", "parked", "declined", *BRANCH_WAITS))
        for place, ref in _items(f"{at}.grounds", item["grounds"], most=MAP_REPLY_MAX):
            _match(place, ref, MAP_RECORD_ID_RE)
        if item != expected.pop(item["id"], None):
            raise MapInvalid(at, "is a unique branch with its checked standing and grounds")
    if expected:
        raise MapInvalid("reply.branches", "accounts for every branch")
    return cast(TreeReply, reply)


def _together(reply: SelectReply) -> None:
    project, selection, records, edges = reply["project"]["id"], reply["selection"], reply["records"], reply["edges"]
    if selection["project"] != project:
        raise MapInvalid("reply.selection.project", "is the project that was asked about")
    known_at = selection["known_at"]
    if known_at is not None and known_at > reply["read_at"]:
        raise MapInvalid("reply.selection.known_at", "is not in the future")
    _distinct("reply.coverage", (area["kind"] for area in reply["coverage"]))

    held = _held(reply, reply["read_at"] if known_at is None else known_at)
    for at, ref in _named(reply):
        if ref is not None and ref not in held:
            raise MapInvalid(at, "is in the reply, or in its absent")

    by_id = {record["id"]: record for record in records}
    for place, edge in enumerate(edges):
        start = by_id.get(edge["from_id"])
        if edge["relation"] == "settles" and edge["standing"] != "suggested" and start is not None and not can_settle(start):
            raise MapInvalid(f"reply.edges.{place}.from_id", "closes a branch with proof or an answer, a scope and a reason")
    joined: set[tuple[str, str, str]] = set()
    for place, edge in enumerate(edges):
        join = (edge["relation"], edge["from_id"], edge["to_id"])
        if join in joined:
            raise MapInvalid(f"reply.edges.{place}", "is there once")
        joined.add(join)
    for relation in MAP_ACYCLIC_RELATIONS:
        if goes_round([edge for edge in edges if edge["relation"] == relation and edge["standing"] != "suggested"]):
            raise MapInvalid("reply.edges", f"has a {relation} that goes round")
    _paged(records, reply["next_before"])


def _held(reply: SelectReply, seen_from: int) -> set[str]:
    """Every id a reply accounts for. Each thing in it is of its project, no newer than the view, and there once."""
    held: set[str] = set()
    parts: tuple[tuple[str, list[Any]], ...] = (
        ("records", reply["records"]),
        ("sources", reply["sources"]),
        ("edges", reply["edges"]),
    )
    for name, items in parts:
        for place, item in enumerate(items):
            at = f"reply.{name}.{place}"
            if item["project"] != reply["project"]["id"]:
                raise MapInvalid(f"{at}.project", "is the one project of the reply")
            if item.get("rev", 0) > reply["rev"]:
                raise MapInvalid(f"{at}.rev", "is not newer than the view")
            if item["observed_at"] > seen_from:
                raise MapInvalid(f"{at}.observed_at", "is not after the time of the view")
            if item["id"] in held:
                raise MapInvalid(f"{at}.id", "is there once")
            held.add(item["id"])
    for place, absent in enumerate(reply["absent"]):
        if absent["id"] in held:
            raise MapInvalid(f"reply.absent.{place}.id", "is absent, and there once")
        held.add(absent["id"])
    return held


def _named(reply: SelectReply) -> Iterable[tuple[str, str | None]]:
    """Every id a reply names, with its place."""
    yield "reply.selection.ref", reply["selection"]["ref"]
    for place, record in enumerate(reply["records"]):
        at = f"reply.records.{place}"
        yield from ((f"{at}.evidence.{j}", ref) for j, ref in enumerate(record["evidence"]))
        if record["kind"] == "idea":
            yield f"{at}.origin", cast(Idea, record)["origin"]
    for place, edge in enumerate(reply["edges"]):
        at = f"reply.edges.{place}"
        yield f"{at}.from_id", edge["from_id"]
        yield f"{at}.to_id", edge["to_id"]
        yield from ((f"{at}.evidence.{j}", ref) for j, ref in enumerate(edge["evidence"]))


def check_source_reply(value: object) -> SourceReply:
    reply = _fields("reply", value, SourceReply)
    project = check_project(reply["project"], "reply.project")
    source = check_source(reply["source"], "reply.source")
    if reply["excerpt"] is not None:
        excerpt = _fields("reply.excerpt", reply["excerpt"], Excerpt)
        _text("reply.excerpt.text", excerpt["text"], MAP_EXCERPT_MAX)
        _bool("reply.excerpt.cut", excerpt["cut"])
    if source["project"] != project["id"]:
        raise MapInvalid("reply.source.project", "is the one project of the reply")
    if reply["excerpt"] is not None and not _was_read(source["coverage"]):
        raise MapInvalid("reply.excerpt", "is of a source that was read")
    return cast(SourceReply, reply)


def check_history_reply(value: object) -> HistoryReply:
    reply = _fields("reply", value, HistoryReply)
    project = check_project(reply["project"], "reply.project")
    records = [check_record(item, at) for at, item in _items("reply.records", reply["records"], most=MAP_PAGE_MAX)]
    _maybe("reply.next_before", reply["next_before"], _rev)
    for place, record in enumerate(records):
        if record["project"] != project["id"]:
            raise MapInvalid(f"reply.records.{place}.project", "is the one project of the reply")
        if record["id"] != records[0]["id"]:
            raise MapInvalid(f"reply.records.{place}.id", "is the one record of the history")
    _paged(records, reply["next_before"])
    return cast(HistoryReply, reply)


def check_search_reply(value: object) -> SearchReply:
    reply = _fields("reply", value, SearchReply)
    project = check_project(reply["project"], "reply.project")
    _maybe("reply.known_at", reply["known_at"], _at)
    _whole("reply.rev", reply["rev"], 0, MAP_REV_MAX)
    _at("reply.read_at", reply["read_at"])
    records = [check_record(item, at) for at, item in _items("reply.records", reply["records"], most=MAP_PAGE_MAX)]
    _whole("reply.unread", reply["unread"], 0, MAP_REV_MAX)
    _maybe("reply.next_before", reply["next_before"], _rev)
    known_at, read_at, next_before = reply["known_at"], reply["read_at"], reply["next_before"]
    if known_at is not None and known_at > read_at:
        raise MapInvalid("reply.known_at", "is not in the future")
    for place, record in enumerate(records):
        if record["project"] != project["id"]:
            raise MapInvalid(f"reply.records.{place}.project", "is the one project of the reply")
        if record["rev"] > reply["rev"]:
            raise MapInvalid(f"reply.records.{place}.rev", "is not newer than the view")
        if record["observed_at"] > (read_at if known_at is None else known_at):
            raise MapInvalid(f"reply.records.{place}.observed_at", "is not after the time of the view")
    _distinct("reply.records", (record["id"] for record in records))
    _newest_first(records)
    if next_before is not None and next_before > (records[-1]["rev"] if records else reply["rev"]):
        raise MapInvalid("reply.next_before", "is no newer than the last record")
    return cast(SearchReply, reply)


def check_idea_reply(value: object) -> IdeaReply:
    reply = _fields("reply", value, IdeaReply)
    if reply["ok"] is not True:
        raise MapInvalid("reply.ok", "is true")
    _an_idea("reply.idea", reply["idea"])
    _bool("reply.replayed", reply["replayed"])
    return cast(IdeaReply, reply)


def check_error_reply(value: object) -> ErrorReply:
    """A refusal of the ops in this file."""
    return check_refusal(value, _item_or_project)


def check_refusal(value: object, current: Callable[[str, object], object]) -> ErrorReply:
    """Any refusal of the map, in its one form. `MAP_REFUSALS` has the status of its code. `current` checks what a stale revision
    comes with, which is the one thing that differs between the parts."""
    reply = _fields("reply", value, ErrorReply, optional=("current", "reason"))
    if reply["ok"] is not False:
        raise MapInvalid("reply.ok", "is false")
    _one_of("reply.code", reply["code"], tuple(MAP_REFUSALS))
    _line("reply.error", reply["error"], FINDING_ERROR_MAX)
    if "current" in reply:
        current("reply.current", reply["current"])
    if "reason" in reply:
        _one_of("reply.reason", reply["reason"], MAP_SCOPE_REASONS)
    if (reply["code"] == "stale_rev") != ("current" in reply):
        raise MapInvalid("reply.current", "comes with a stale revision, and with no other refusal")
    if (reply["code"] == "unplaced") != ("reason" in reply):
        raise MapInvalid("reply.reason", "comes with an unplaced project, and with no other refusal")
    return cast(ErrorReply, reply)


def check_part_refusal(value: object, kind: str, shape: type, check: Callable[[str, dict[str, Any]], None]) -> ErrorReply:
    """A refusal of the ops of one part, whose `current` is a shape of its own with this `kind`. `check` reads the rest of it."""

    def current(at: str, found: object) -> None:
        said = _fields(at, found, shape)
        _one_of(f"{at}.kind", said["kind"], (kind,))
        check(at, said)

    return check_refusal(value, current)


def _item_or_project(at: str, value: object) -> None:
    settings = _kind(at, value, ("idea", "project")) == "project"
    (_enrolled if settings else _an_idea)(at, value)


_REPLIES: Mapping[str, Callable[[object], object]] = MappingProxyType(
    {
        "projects": check_projects_reply,
        "enrolled": check_enrolled_reply,
        "enroll": check_settings_reply,
        "configure": check_settings_reply,
        "reconcile": check_settings_reply,
        "runs": check_runs_reply,
        "select": check_select_reply,
        "tree": check_tree_reply,
        "source": check_source_reply,
        "history": check_history_reply,
        "search": check_search_reply,
        "pin": check_idea_reply,
        "propose": check_idea_reply,
        "decide": check_idea_reply,
        "edit": check_idea_reply,
    }
)


# ── The rules ─────────────────────────────────────────────────────────────────────────────────────────────────────


def freshness(source: SourceRef) -> str:
    """Whether a source still is what was cited: `same`, `changed`, or `unknown` when nobody can tell."""
    if source["revision"] is None or source["latest"] is None:
        return "unknown"
    return "same" if source["revision"] == source["latest"] else "changed"


def idea_next(state: str, decision: str) -> str | None:
    """The state a decision leaves an idea in, or None when it does not apply (`bad_transition`)."""
    return MAP_IDEA_CHANGES[decision].get(state)


def idea_reasoned(decision: str) -> bool:
    """Whether a decision has to say why."""
    return any(state in MAP_IDEA_REASONED for state in MAP_IDEA_CHANGES[decision].values())


def can_settle(record: Record) -> bool:
    """Whether a record can close a branch: it is proven, or the operator's answer, and it says where it holds and why."""
    if record["scope"] is None or record["reason"] is None:
        return False
    if record["kind"] == "result":
        return cast(Result, record)["proof"]["kind"] != "claim"
    return record["kind"] == "decision" and cast(Decision, record)["state"] == "answered"


def goes_round(edges: Iterable[Edge]) -> bool:
    """Whether edges of one kind go round. Walked without recursion: a long chain is no reason to fail."""
    waiting: dict[str, int] = {}
    after: dict[str, list[str]] = {}
    for edge in edges:
        waiting.setdefault(edge["from_id"], 0)
        waiting[edge["to_id"]] = waiting.get(edge["to_id"], 0) + 1
        after.setdefault(edge["from_id"], []).append(edge["to_id"])
    free = [ref for ref, before in waiting.items() if before == 0]
    left = len(waiting)
    while free:
        left -= 1
        for ref in after.get(free.pop(), ()):
            waiting[ref] -= 1
            if waiting[ref] == 0:
                free.append(ref)
    return left > 0


def question_standing(question: Decision | Idea, reply: SelectReply) -> str:
    """How a decision or an idea stands in a reply: `settled`, `dropped`, `open`, or `unknown` when it has no answer here and not
    every place that could hold one was read. No link settles an idea: only the operator does."""
    state = question["state"]
    if state in ("answered", "settled"):
        return "settled"
    if state in ("dismissed", "withdrawn", "declined"):
        return "dropped"
    if question["kind"] == "decision":
        closes = {record["id"] for record in reply["records"] if can_settle(record)}
        for edge in reply["edges"]:
            if edge["relation"] == "settles" and edge["standing"] != "suggested":
                if edge["to_id"] == question["id"] and edge["from_id"] in closes:
                    return "settled"
    looked = [area["state"] for area in reply["coverage"] if area["kind"] in MAP_ANSWER_KINDS]
    every = len(looked) == len(MAP_ANSWER_KINDS) and all(state in ("covered", "missing") for state in looked)
    return "open" if every else "unknown"


def gaps(record: Record, reply: SelectReply) -> list[Absent]:
    """The evidence of a record that a reply cannot show in full, in the order it is cited, and what is known of each."""
    known: dict[str, Absent] = {absent["id"]: absent for absent in reply["absent"]}
    for source in reply["sources"]:
        coverage = source["coverage"]
        if coverage["state"] in ("missing", "unavailable"):
            known[source["id"]] = Absent(id=source["id"], state=coverage["state"], reason=coverage["reason"])
    return [known[ref] for ref in record["evidence"] if ref in known]


# ── Parts ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def _kind(at: str, value: object, kinds: tuple[str, ...]) -> str:
    """Which of several shapes an object says it is."""
    return _one_of(f"{at}.kind", _object(at, value).get("kind"), kinds)


def check_project(value: object, at: str = "project") -> ProjectRef:
    project = _fields(at, value, ProjectRef)
    _match(f"{at}.id", project["id"], MAP_PROJECT_ID_RE)
    _line(f"{at}.label", project["label"], MAP_LINE_MAX)
    return cast(ProjectRef, project)


def _enrolled(at: str, value: object) -> Enrolled:
    _kind(at, value, ("project",))
    project = _fields(at, value, Enrolled)
    _match(f"{at}.id", project["id"], MAP_PROJECT_ID_RE)
    _line(f"{at}.label", project["label"], MAP_LINE_MAX)
    _bool(f"{at}.enabled", project["enabled"])
    _rev(f"{at}.rev", project["rev"])
    _maybe(f"{at}.repository", project["repository"], _repository)
    if project["standing"] is not None:
        _one_of(f"{at}.standing", project["standing"], MAP_SCOPE_REASONS)
    _at(f"{at}.enrolled_at", project["enrolled_at"])
    return cast(Enrolled, project)


def _repository(at: str, value: object) -> None:
    _line(at, value, MAP_LINE_MAX)
    _match(at, value, MAP_REPOSITORY_RE)


def _selection(at: str, selection: dict[str, Any]) -> None:
    _match(f"{at}.project", selection["project"], MAP_PROJECT_ID_RE)
    _maybe(f"{at}.ref", selection["ref"], _ref)
    _maybe(f"{at}.known_at", selection["known_at"], _at)


def _actor(at: str, value: object) -> None:
    if _kind(at, value, MAP_ACTOR_KINDS) != "session":
        _only(at, value, ("kind",))
        return
    actor = _fields(at, value, SessionActor)
    _match(f"{at}.lineage", actor["lineage"], LINEAGE)
    _line(f"{at}.name", actor["name"], MAP_LINE_MAX)


def _operator(at: str, record: dict[str, Any]) -> None:
    if record["actor"]["kind"] != "operator":
        raise MapInvalid(f"{at}.actor", "is the operator, who alone leaves it in this state")


def _scope(at: str, value: object) -> None:
    scope = _fields(at, value, Scope)
    for place, path in _items(f"{at}.paths", scope["paths"], most=MAP_SCOPE_PATHS_MAX):
        _path(place, path)
    _distinct(f"{at}.paths", scope["paths"])
    if scope["revision"] is not None:
        _match(f"{at}.revision", scope["revision"], MAP_COMMIT_RE)
    _maybe(f"{at}.conditions", scope["conditions"], _words)
    if not scope["paths"] and scope["revision"] is None and scope["conditions"] is None:
        raise MapInvalid(at, "says something")


def _coverage(at: str, value: object) -> None:
    _explained(at, _fields(at, value, Coverage))


def _explained(at: str, said: dict[str, Any]) -> None:
    """A state of coverage, and a reason of that state."""
    _one_of(f"{at}.state", said["state"], MAP_COVERAGE_STATES)
    _reason_of(at, said["reason"], MAP_COVERAGE_REASONS[said["state"]])


def _reason_of(at: str, reason: object, reasons: tuple[str, ...]) -> None:
    if (reason not in reasons) if reasons else (reason is not None):
        raise MapInvalid(f"{at}.reason", "is a reason of its state, and none when it was covered")


def _absent(at: str, value: object) -> None:
    absent = _fields(at, value, Absent)
    _ref(f"{at}.id", absent["id"])
    _one_of(f"{at}.state", absent["state"], MAP_ABSENT_STATES)
    _reason_of(at, absent["reason"], MAP_COVERAGE_REASONS.get(absent["state"], ()))


def _was_read(coverage: Mapping[str, Any]) -> bool:
    return coverage["state"] in ("covered", "partial")


def _pins(kind: str, revision: str) -> bool:
    """Whether a revision is what a kind of source is pinned by."""
    by = MAP_PINNED_BY.get(kind)
    return by is None or (MAP_DIGEST_RE if by == "digest" else MAP_COMMIT_RE).fullmatch(revision) is not None


#: What each field of a locator is held to. `step` is a run's, but for a `plan_step`.
_LOCATED: Mapping[str, re.Pattern[str]] = MappingProxyType(
    {
        "run": RUN_ID_RE,
        "step": STEP_ID_RE,
        "decision": MAP_DECISION_KEY_RE,
        "plan": _PLAN_KEY_RE,
        "conversation": LINEAGE,
        "turn": FINDING_STAMP_RE,
    }
)


def _locator(at: str, value: object) -> None:
    kind = _kind(at, value, MAP_SOURCE_KINDS)
    locator = _only(at, value, ("kind", *MAP_LOCATOR_FIELDS[kind]))
    for name in MAP_LOCATOR_FIELDS[kind]:
        if name == "path":
            _path(f"{at}.path", locator["path"])
        else:
            _match(f"{at}.{name}", locator[name], PLAN_ID if (kind, name) == ("plan_step", "step") else _LOCATED[name])


def _proof(at: str, value: object) -> None:
    kind = _kind(at, value, MAP_PROOF_KINDS)
    proof = _fields(at, value, {"report": ReportProof, "merge": MergeProof, "claim": ClaimProof}[kind])
    if kind == "report":
        _match(f"{at}.digest", proof["digest"], MAP_DIGEST_RE)
    if kind == "merge":
        _match(f"{at}.head", proof["head"], MAP_COMMIT_RE)
        _bool(f"{at}.by_hand", proof["by_hand"])
    if proof.get("commit") is not None:
        _match(f"{at}.commit", proof["commit"], MAP_COMMIT_RE)
    if proof.get("pr") is not None and not is_link(proof["pr"]):
        raise MapInvalid(f"{at}.pr", "is a plain https link")
    if kind == "merge" and proof["pr"] is None and not proof["by_hand"]:
        raise MapInvalid(f"{at}.pr", "is there, unless it was delivered by hand")


def _idea_fields(at: str, idea: dict[str, Any]) -> None:
    _maybe(f"{at}.detail", idea["detail"], _words)
    _maybe(f"{at}.test", idea["test"], _words)
    if idea["owner"] is not None:
        _line(f"{at}.owner", idea["owner"], MAP_LINE_MAX)
    if idea["origin"] is not None:
        _match(f"{at}.origin", idea["origin"], MAP_SOURCE_ID_RE)


def _an_idea(at: str, value: object) -> None:
    _kind(at, value, ("idea",))
    check_record(value, at)


def _dates(at: str, item: dict[str, Any]) -> None:
    _at(f"{at}.observed_at", item["observed_at"])
    _maybe(f"{at}.effective_at", item["effective_at"], _at)


def _happened(at: str, item: dict[str, Any]) -> None:
    if item["effective_at"] is not None and item["effective_at"] > item["observed_at"]:
        raise MapInvalid(f"{at}.effective_at", "is not after it was known")


def _fact(at: str, record: dict[str, Any]) -> None:
    _happened(at, record)
    if record["id"] in record["evidence"]:
        raise MapInvalid(f"{at}.evidence", "is something else than the record itself")


def _evidence(at: str, value: object) -> None:
    for place, ref in _items(at, value, most=MAP_EVIDENCE_MAX):
        _ref(place, ref)
    _distinct(at, cast("list[str]", value))


def _newest_first(records: list[Record]) -> None:
    for place in range(1, len(records)):
        if records[place]["rev"] >= records[place - 1]["rev"]:
            raise MapInvalid(f"reply.records.{place}.rev", "is newest first")


def _paged(records: list[Record], next_before: int | None) -> None:
    _newest_first(records)
    if next_before is not None and (not records or next_before != records[-1]["rev"]):
        raise MapInvalid("reply.next_before", "is the revision of the last record")


def _ref(at: str, value: object) -> None:
    if not isinstance(value, str) or not (MAP_SOURCE_ID_RE.fullmatch(value) or MAP_RECORD_ID_RE.fullmatch(value)):
        raise MapInvalid(at, "is the id of a source or a record")


def _record_id(at: str, value: object, kind: str) -> None:
    _match(at, value, MAP_RECORD_ID_RE)
    if node_kind(cast(str, value)) != kind:
        raise MapInvalid(at, "is an id of its kind")


def _path(at: str, value: object) -> None:
    _line(at, value, MAP_PATH_MAX)
    _match(at, value, MAP_PATH_RE)


# ── Any value ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _number(text: str) -> int | float:
    """A number with a point or an exponent, as a browser has it: `1.0` is 1."""
    value = float(text)
    return int(value) if value.is_integer() else value


def _no_number(_name: str) -> NoReturn:
    """`NaN` and `Infinity` are Python's, and no JSON."""
    raise ValueError("not JSON")


def _maybe(at: str, value: object, check: Callable[[str, object], object]) -> None:
    if value is not None:
        check(at, value)


def _at(at: str, value: object) -> None:
    _whole(at, value, 0, MAP_REV_MAX)


def _count(at: str, value: object) -> None:
    _whole(at, value, 0, MAP_REV_MAX)


def _ok(reply: Mapping[str, Any]) -> None:
    """That a receipt is one."""
    if reply["ok"] is not True:
        raise MapInvalid("reply.ok", "is true")


def _rev(at: str, value: object) -> None:
    _whole(at, value, 1, MAP_REV_MAX)


def _text(at: str, value: object, most: int) -> str:
    text = _CHECKS.text(at, value, most)
    if not MAP_TEXT_RE.fullmatch(text):
        raise MapInvalid(at, "has no control character but a line break or a tab, and none that turns its direction around")
    return text


def _words(at: str, value: object) -> None:
    _text(at, value, MAP_TEXT_MAX)


def _line(at: str, value: object, most: int) -> None:
    text = _text(at, value, most)
    if any(mark in text for mark in "\t\n\r") or text != text.strip():
        raise MapInvalid(at, "is one line, trimmed")
