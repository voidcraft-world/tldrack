"""The packet of one run or problem, the reflector's answer to it, and what is stored, asked and answered of the lessons in those
answers: their shapes, and the checks of what comes from outside.

THE WIRE is `schemas/src/lessons.ts`, which owns every shape, bound, state change and rule: see the notes there. This is
its Python twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both languages replay
`schemas/tests/fixtures/lesson-drafts.json`, down to the place each refusal names. What is stored and asked is
`schemas/tests/fixtures/lessons-exchange.json`: this file is held to its requests, a store to all of it.

Each `check_…` takes any JSON value and gives it back typed, unchanged, or raises `LessonInvalid`. `read_request` does the
same for a query string. The functions under THE RULES read no clock: the caller brings `now`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Any, NotRequired, TypedDict, cast

from tldrack.findings import FINDING_ID_RE, FINDING_STANDINGS, compact_json, is_link, utf8_bytes
from tldrack.lead.runs import KINDS, RUN_ID_RE, STATES, STEP_ID_RE
from tldrack.review_wire import REVIEW_DIGEST_RE, digest_of
from tldrack.shared_memory import MEMORY_REV_MAX, query_fields

LESSON_PACKET_MAX_BYTES = 256 * 1024
LESSON_TITLE_MAX = 200
LESSON_TRIED_MAX = 40
LESSON_CITED_MAX = 8
LESSON_TEXT_MAX = 1000
LESSON_DRAFT_MAX = 400
LESSON_PATHS_MAX = 6
LESSON_PATH_MAX = 200
LESSON_TERMS_MAX = 8
LESSON_TERM_MAX = 60

LESSON_KEEP_SECONDS = 60 * 24 * 60 * 60
LESSON_ASSIGNED_MAX = 2
LESSON_EXCERPT_MAX = 1000
LESSON_HISTORY_MAX = 500
LESSON_WRONG_MAX = 100
LESSON_CLAIMS_MAX = 50
LESSON_RECURRING_RUNS = 3
LESSON_RECURRING_AGAIN = 2
LESSON_PROBLEM_REPORTS = 3
LESSON_STORE_MAX = 2000
LESSON_STORE_MAX_BYTES = 32 * 1024 * 1024
LESSON_STORE_DECISION_BYTES = 2 * 1024 * 1024
LESSON_BODY_MAX_BYTES = 32 * 1024
LESSON_ANSWER_MAX_BYTES = 256 * 1024
LESSONS_PAGE_DEFAULT = 25
LESSONS_PAGE_MAX = 100
LESSON_HISTORY_PAGE = 50
LESSON_ASSIGNMENTS_SHOWN = 50
LESSON_PREVIEW_STEPS = 500
LESSON_PREVIEW_SHOWN = 20

LESSONS_ROUTE = "/lessons"
LESSONS_COUNTS_ROUTE = "/lessons/counts"
LESSONS_COMPARISON_ROUTE = "/lessons/comparison"
LESSONS_ACTION_ROUTE = "/lessons/action"
LESSON_WRONG_ROUTE = "/lead/lesson"
LESSON_SESSION_ROUTE = "/lessons/session"
LESSONS_FEATURE = "lead_lessons"

LESSON_REPOSITORY_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{8}")
LESSON_ID_RE = re.compile(r"L-[0-9a-f]{8}")
LESSON_EVIDENCE_ID_RE = re.compile(r"e[1-9][0-9]{0,3}")
LESSON_LINE_RE = re.compile(r"[^\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff]+")
LESSON_PATH_RE = re.compile(r"(?!~|[A-Za-z]:)(?!.*\\)(?!(?:.*/)?\.{0,2}(?:/|$)).+")

LESSON_EVIDENCE_KINDS = ("brief", "question", "answer", "decision", "tell", "event", "ci", "pr", "report", "finding")
LESSON_OMISSION_REASONS = ("missing", "truncated", "too_large", "secret", "unreadable")
LESSON_VERDICTS = ("helped", "hurt", "no_effect", "confounded")
LESSON_CONFIDENCES = ("high", "medium", "low")
LESSON_OUTCOMES = ("lesson", "same_as", "none")

LESSON_REFLECTION_STATES = ("running", "lesson", "same_as", "none", "failed")
LESSON_REFLECTION_CHANGES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "new": ("running",),
        "running": ("lesson", "same_as", "none", "failed"),
        "lesson": (),
        "same_as": (),
        "none": (),
        "failed": ("running",),
    }
)
LESSON_NONE_REASONS = ("no_friction", "nothing_new")
LESSON_FAILED_REASONS: Mapping[str, str] = MappingProxyType(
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
        "no_steps": "before",
        "too_large": "before",
        "invalid_packet": "before",
        "no_session": "before",
        "session_closed": "after",
        "cancelled": "either",
        "interrupted": "either",
        "timeout": "after",
        "limit_reached": "after",
        "output_too_large": "after",
        "client_error": "after",
        "no_answer": "after",
        "invalid_answer": "after",
        "bridge_error": "either",
    }
)
LESSON_NO_PACKET_REASONS = ("no_steps", "too_large")

LESSON_STATES = ("draft", "kept", "paused", "dropped", "retired")
LESSON_STANDINGS = ("draft", "kept", "paused", "dropped", "retired", "expired")
LESSON_DECISIONS = ("keep", "drop", "renew", "retire")
LESSON_DECIDED = ("keep", "drop", "renew", "retire", "applied")
LESSON_PAGE_STATES = ("draft", "kept", "paused", "dropped", "retired", "expired", "applied")
LESSON_TRANSITIONS: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        "keep": {"draft": "kept", "paused": "kept"},
        "drop": {"draft": "dropped"},
        "renew": {"kept": "kept"},
        "retire": {"kept": "retired", "paused": "retired"},
        "applied": {"kept": "retired", "paused": "retired"},
        "wrong": {"kept": "paused", "paused": "paused", "retired": "retired"},
    }
)
LESSON_BACKS = ("applied_came_back", "applied_fix_waits")
LESSON_ARMS = ("given", "held_out", "no_match")
#: What a comparison is at. What each one means, and what may be said at it: owned by `compare.py`, see the note there.
LESSON_COMPARISON_STATES = ("not_started", "too_few", "out_of_reach", "reached")
LESSON_REFUSALS: Mapping[str, int] = MappingProxyType(
    {
        "invalid": 400,
        "not_operator": 403,
        "no_worker": 403,
        "no_reflection": 403,
        "stale_rev": 409,
        "unknown_run": 422,
        "unknown_problem": 422,
        "unknown_repository": 422,
        "too_few_reports": 422,
        "unknown_lesson": 422,
        "not_assigned": 422,
        "bad_transition": 422,
        "off": 503,
        "full": 507,
    }
)

#: What the wire calls blank.
_BLANK = " \t\r\n"


# ── The shapes ────────────────────────────────────────────────────────────────────────────────────────────────────


class Step(TypedDict):
    id: str
    title: str
    kind: str
    state: str


class Evidence(TypedDict):
    id: str
    kind: str
    step: str | None
    at: int
    text: str
    digest: str


class Omission(TypedDict):
    kind: str
    step: str | None
    reason: str


class Known(TypedDict):
    id: str
    cue: str
    lesson: str


class Packet(TypedDict):
    run: str
    steps: list[Step]
    repository: str
    evidence: list[Evidence]
    omissions: list[Omission]
    known: list[Known]


class ProblemFacts(TypedDict):
    id: str
    reports: int
    sessions: int
    standing: str
    first_at: int
    last_at: int


class ProblemPacket(TypedDict):
    problem: ProblemFacts
    repository: str
    evidence: list[Evidence]
    omissions: list[Omission]
    known: list[Known]


#: What a reader is given, of a run or of a problem.
AnyPacket = Packet | ProblemPacket


class Tried(TypedDict):
    what: str
    verdict: str
    why: str
    evidence: list[str]


class Scope(TypedDict):
    paths: list[str]
    terms: list[str]


class Lesson(TypedDict):
    cue: str
    lesson: str
    evidence: list[str]
    confidence: str
    why: str
    scope: Scope


class NoLesson(TypedDict):
    reason: str


class Answer(TypedDict, total=False):
    """`tried`, and exactly one of the other three."""

    tried: list[Tried]
    lesson: Lesson
    same_as: str
    none: NoLesson


# What is stored. An entry of a history has no class here: two of its fields are named `from` and `to`.


class Words(TypedDict):
    cue: str
    lesson: str
    scope: Scope


class Reflection(TypedDict):
    run: str | None
    problem: NotRequired[str]
    attempt: int
    state: str
    reason: str | None
    said: str | None
    lesson: str | None
    packet_digest: str | None
    started_at: int
    sent_at: int | None
    ended_at: int | None
    usage: dict[str, Any] | None


class RunContext(TypedDict):
    lead_name: NotRequired[str]
    lead_session: NotRequired[str]
    inferred: NotRequired[bool]
    report: NotRequired[str]
    first_step: NotRequired[str]
    merged_pr: NotRequired[str]
    steps: int
    merges: int
    questions: int
    failed_checks: int


class Run(TypedDict):
    run: str
    title: str
    repository: str
    ended_at: int
    friction: bool
    rev: int
    reflection: Reflection | None
    session: NotRequired[str]
    context: NotRequired[RunContext]


class Problem(TypedDict):
    problem: str
    reports: int
    rev: int
    reflection: Reflection | None
    repository: str | None
    session: NotRequired[str]


class WrongReport(TypedDict):
    run: str
    step: str
    reason: str
    at: int


class NamedChange(TypedDict):
    """What took a lesson's place, and when it was named."""

    link: str
    at: int


class CameBack(TypedDict):
    runs: int
    run: str
    at: int


class OfProblems(TypedDict):
    problems: int
    problem: str
    at: int


class Stored(TypedDict):
    id: str
    seq: int
    rev: int
    repository: str
    run: str | None
    problem: NotRequired[str]
    at: int
    updated_at: int
    state: str
    expires_at: int | None
    cue: str
    lesson: str
    scope: Scope
    evidence: list[str]
    confidence: str
    why: str
    again: int
    reports: int
    wrong: WrongReport | None
    runs: NotRequired[int]
    claim: NotRequired[NamedChange | None]
    applied: NotRequired[NamedChange | None]
    came_back: NotRequired[CameBack | None]
    again_problems: NotRequired[OfProblems | None]
    came_back_problems: NotRequired[OfProblems | None]
    back: NotRequired[str | None]


class Cited(TypedDict):
    id: str
    kind: str
    step: str | None
    at: int
    text: str
    cut: bool


class Source(TypedDict):
    attempt: int
    tried: list[Tried]
    cited: list[Cited]


class MatchedPath(TypedDict):
    glob: str
    path: str


class Matched(TypedDict):
    paths: list[MatchedPath]
    terms: list[str]


class AssignedLesson(TypedDict):
    id: str
    rev: int
    match: Matched


class Assignment(TypedDict):
    run: str
    step: str
    title: str
    repository: str
    at: int
    arm: str
    lessons: list[AssignedLesson]
    read_at: int | None


class Counts(TypedDict):
    waiting: int
    oldest_waiting_at: int | None
    drafts: int
    paused: int
    expired: int
    stopped: int
    queued: int
    reading: int


# What a request says. An action is one of the first five.


class ReflectAction(TypedDict):
    action: str
    run: str
    if_rev: int


class ReflectProblemAction(TypedDict):
    action: str
    problem: str
    repository: str
    if_rev: int


class KeepAction(TypedDict, total=False):
    """`action`, `id` and `if_rev`, and what was edited."""

    action: str
    id: str
    if_rev: int
    cue: str
    lesson: str
    scope: Scope


class DecideAction(TypedDict, total=False):
    """`action`, `id` and `if_rev`, with or without a reason."""

    action: str
    id: str
    if_rev: int
    reason: str


class AppliedAction(TypedDict, total=False):
    """`action`, `id`, `if_rev` and the `link` of what took the lesson's place, with or without a reason."""

    action: str
    id: str
    if_rev: int
    link: str
    reason: str


class Wrong(TypedDict):
    lesson: str
    reason: str


class PageRead(TypedDict, total=False):
    state: str
    limit: int
    before: int


class RunsRead(TypedDict, total=False):
    runs: str
    limit: int
    before_run: str


class DetailRead(TypedDict, total=False):
    id: str
    before: int


class PreviewRead(TypedDict, total=False):
    preview: str
    scope: Scope


class ProblemRead(TypedDict):
    problem: str


class ComparisonRead(TypedDict, total=False):
    repo: str


class LessonInvalid(ValueError):
    """Not what the wire takes. `at` is the place, such as `answer.lesson.cue`. The message adds the rule, and never
    quotes the value: it is a run's text, or a model's."""

    def __init__(self, at: str, rule: str) -> None:
        super().__init__(f"{at} {rule}")
        self.at = at


# ── The checks ────────────────────────────────────────────────────────────────────────────────────────────────────


def check_packet(value: object) -> Packet:
    """A packet the reflector may be sent. The one check the browser's schema cannot make is here: each digest is of its text."""
    packet = _fields("packet", value, Packet)
    _match("packet.run", packet["run"], RUN_ID_RE)
    steps = [_step(at, item) for at, item in _items("packet.steps", packet["steps"], least=1)]
    _distinct("packet.steps", (step["id"] for step in steps))
    _record(packet, {step["id"] for step in steps})
    return cast(Packet, packet)


def check_problem_packet(value: object) -> ProblemPacket:
    """The same of a problem's, which has no steps."""
    packet = _fields("packet", value, ProblemPacket)
    at, facts = "packet.problem", _fields("packet.problem", packet["problem"], ProblemFacts)
    _match(f"{at}.id", facts["id"], FINDING_ID_RE)
    _whole(f"{at}.reports", facts["reports"], 1, MEMORY_REV_MAX)
    _whole(f"{at}.sessions", facts["sessions"], 1, facts["reports"])
    _one_of(f"{at}.standing", facts["standing"], FINDING_STANDINGS)
    _whole(f"{at}.first_at", facts["first_at"], 0, MEMORY_REV_MAX)
    _whole(f"{at}.last_at", facts["last_at"], facts["first_at"], MEMORY_REV_MAX)
    _record(packet, set())
    return cast(ProblemPacket, packet)


def check_any_packet(value: AnyPacket) -> AnyPacket:
    return check_problem_packet(value) if "problem" in value else check_packet(value)


def subject_of(packet: AnyPacket) -> str:
    """What a packet is about: the id of its run, or of its problem's head."""
    return cast(ProblemPacket, packet)["problem"]["id"] if "problem" in packet else cast(Packet, packet)["run"]


def check_answer(value: object, packet: AnyPacket) -> Answer:
    """An answer to `packet`: its shape, then that everything it cites is in there."""
    answer = _fields("answer", value, Answer, optional=LESSON_OUTCOMES)
    supplied = {item["id"] for item in packet["evidence"]}
    for at, item in _items("answer.tried", answer["tried"], least=1, most=LESSON_TRIED_MAX):
        _tried(at, item)
        _supplied(at, item["evidence"], supplied)
    if sum(name in answer for name in LESSON_OUTCOMES) != 1:
        raise LessonInvalid("answer", f"has exactly one of {', '.join(LESSON_OUTCOMES)}")
    if "lesson" in answer:
        _supplied("answer.lesson", check_lesson(answer["lesson"], "answer.lesson")["evidence"], supplied)
    elif "same_as" in answer:
        _match("answer.same_as", answer["same_as"], LESSON_ID_RE)
        if answer["same_as"] not in {lesson["id"] for lesson in packet["known"]}:
            raise LessonInvalid("answer.same_as", "is no known lesson of the packet")
    else:
        _text("answer.none.reason", _fields("answer.none", answer["none"], NoLesson)["reason"], LESSON_TEXT_MAX)
    return cast(Answer, answer)


def check_lesson(value: object, at: str = "lesson") -> Lesson:
    """A lesson's shape alone. Whether a packet holds the evidence it cites is `check_answer`'s to ask."""
    lesson = _fields(at, value, Lesson)
    _words(at, lesson)
    _cited(f"{at}.evidence", lesson["evidence"])
    _one_of(f"{at}.confidence", lesson["confidence"], LESSON_CONFIDENCES)
    _text(f"{at}.why", lesson["why"], LESSON_TEXT_MAX)
    _scope(f"{at}.scope", lesson["scope"])
    return cast(Lesson, lesson)


def check_action(value: object) -> ReflectAction | ReflectProblemAction | KeepAction | DecideAction | AppliedAction:
    """What the operator's page asks for. Whether what it names is there, and at that rev, is the store's to ask."""
    said = value.get("action") if isinstance(value, dict) else None
    if said == "reflect":
        action = _fields("action", value, ReflectAction)
        _match("action.run", action["run"], RUN_ID_RE)
        _whole("action.if_rev", action["if_rev"], 0, MEMORY_REV_MAX)
        return cast(ReflectAction, action)
    if said == "reflect_problem":
        action = _fields("action", value, ReflectProblemAction)
        _match("action.problem", action["problem"], FINDING_ID_RE)
        _match("action.repository", action["repository"], LESSON_REPOSITORY_RE)
        _whole("action.if_rev", action["if_rev"], 0, MEMORY_REV_MAX)
        return cast(ReflectProblemAction, action)
    if said == "keep":
        action = _fields("action", value, KeepAction, optional=("cue", "lesson", "scope"))
        for name in ("cue", "lesson"):
            if name in action:
                _line(f"action.{name}", action[name], LESSON_DRAFT_MAX)
        _fit("action", action.get("cue", ""), action.get("lesson", ""))
        if "scope" in action:
            _scope("action.scope", action["scope"])
    else:
        if said == "applied":
            action = _fields("action", value, AppliedAction, optional=("reason",))
            if not is_link(action["link"]):
                raise LessonInvalid("action.link", "is a plain https link")
        else:
            action = _fields("action", value, DecideAction, optional=("reason",))
            _one_of("action.action", said, LESSON_DECISIONS)
        if "reason" in action:
            _text("action.reason", action["reason"], LESSON_TEXT_MAX)
    _match("action.id", action["id"], LESSON_ID_RE)
    _whole("action.if_rev", action["if_rev"], 1, LESSON_HISTORY_MAX)
    return cast("KeepAction | DecideAction | AppliedAction", action)


def check_wrong(value: object) -> Wrong:
    """A worker's report that a lesson is wrong. Its run and step are its pane's, never the request's."""
    said = _fields("wrong", value, Wrong)
    _match("wrong.lesson", said["lesson"], LESSON_ID_RE)
    _text("wrong.reason", said["reason"], LESSON_TEXT_MAX)
    return cast(Wrong, said)


def check_said(value: object) -> tuple[str, object]:
    """What the session of a reflection says: the verb, and with `answer` the answer as it came, which `check_answer` checks."""
    verb = value.get("verb") if isinstance(value, dict) else None
    _one_of("said.verb", verb, ("brief", "answer"))
    said = cast("dict[str, object]", value)
    if said.keys() != ({"verb"} if verb == "brief" else {"verb", "answer"}):
        raise LessonInvalid("said", "has the fields of its verb and no other")
    return cast(str, verb), said.get("answer")


def read_request(query: str) -> PageRead | RunsRead | DetailRead | PreviewRead | ProblemRead:
    """A `GET /lessons` from its query string (no `?`): one of the five reads, with its default limit."""
    try:
        raw: dict[str, Any] = query_fields(query, ("limit", "before"))
    except ValueError:
        raise LessonInvalid("read", "names each parameter once") from None
    if "id" in raw:
        read = _fields("read", raw, DetailRead, optional=("before",))
        _match("read.id", read["id"], LESSON_ID_RE)
        if "before" in read:
            _whole("read.before", read["before"], 1, LESSON_HISTORY_MAX)
        return cast(DetailRead, read)
    if "preview" in raw:
        read = _fields("read", raw, PreviewRead, optional=("scope",))
        _match("read.preview", read["preview"], LESSON_ID_RE)
        if "scope" in read:
            try:
                read["scope"] = json.loads(read["scope"])
            except (ValueError, RecursionError):
                raise LessonInvalid("read.scope", "is a scope written as JSON") from None
            _scope("read.scope", read["scope"])
        return cast(PreviewRead, read)
    if "problem" in raw:
        read = _fields("read", raw, ProblemRead)
        _match("read.problem", read["problem"], FINDING_ID_RE)
        return cast(ProblemRead, read)
    raw.setdefault("limit", LESSONS_PAGE_DEFAULT)
    if "runs" in raw:
        read = _fields("read", raw, RunsRead, optional=("before_run",))
        _one_of("read.runs", read["runs"], ("waiting", "all"))
        if "before_run" in read:
            _match("read.before_run", read["before_run"], RUN_ID_RE)
    else:
        read = _fields("read", raw, PageRead, optional=("state", "before"))
        if "state" in read:
            _one_of("read.state", read["state"], LESSON_PAGE_STATES)
        if "before" in read:
            _whole("read.before", read["before"], 1, MEMORY_REV_MAX)
    _whole("read.limit", read["limit"], 1, LESSONS_PAGE_MAX)
    return cast("PageRead | RunsRead", read)


def comparison_request(query: str) -> ComparisonRead:
    """A `GET /lessons/comparison` from its query string (no `?`)."""
    try:
        raw = query_fields(query)
    except ValueError:
        raise LessonInvalid("read", "names each parameter once") from None
    read = _fields("read", raw, ComparisonRead, optional=("repo",))
    if "repo" in read:
        _match("read.repo", read["repo"], LESSON_REPOSITORY_RE)
    return cast(ComparisonRead, read)


# ── The rules ─────────────────────────────────────────────────────────────────────────────────────────────────────


def can_reflect(reflection: Reflection | None) -> bool:
    """Whether a press starts an attempt, given the run's newest one."""
    return "running" in LESSON_REFLECTION_CHANGES["new" if reflection is None else reflection["state"]]


def run_waits(reflection: Reflection | None) -> bool:
    """Whether a run counts as waiting, given its newest attempt."""
    return can_reflect(reflection) and (reflection is None or reflection["reason"] not in LESSON_NO_PACKET_REASONS)


def run_listed(reflection: Reflection | None) -> bool:
    """Whether `?runs=waiting` lists a run: owned by `lessons.ts` `lesson_run_listed`, see the note there."""
    return run_waits(reflection) or (reflection is not None and reflection["state"] == "running")


def run_stopped(reflection: Reflection | None) -> bool:
    """Whether a run's newest attempt stopped at its cap: owned by `lessons.ts` `lesson_run_stopped`, see the note there."""
    return reflection is not None and reflection["reason"] == "limit_reached"


def next_state(state: str, event: str) -> str | None:
    """The state a decision, or `wrong`, leaves a lesson in. None when it does not apply to `state`."""
    return LESSON_TRANSITIONS[event].get(state)


def applied_again(lesson: Stored, decision: str) -> bool:
    """Whether `applied` can be said of this lesson again: owned by `lessons.ts` `lesson_applied_again`, see the note there."""
    return decision == "applied" and lesson.get("back") is not None


def standing(state: str, expires_at: int | None, now: int) -> str:
    """`state`, or `expired` for a kept lesson from the second of its date on."""
    return "expired" if state == "kept" and expires_at is not None and expires_at <= now else state


def date_after(state: str, expires_at: int | None, decision: str, now: int) -> int | None:
    """A lesson's date after a decision about it in `state`: KEEP dates a draft, RENEW counts from now, else it stays."""
    return now + LESSON_KEEP_SECONDS if decision == "renew" or (decision == "keep" and state == "draft") else expires_at


def edited(words: Words, action: KeepAction) -> Words:
    """What a lesson says after a KEEP. `LessonInvalid` when what was edited does not fit with what was left."""
    after = Words(
        cue=action.get("cue", words["cue"]),
        lesson=action.get("lesson", words["lesson"]),
        scope=action.get("scope", words["scope"]),
    )
    _fit("action", after["cue"], after["lesson"])
    return after


def cited(item: Evidence) -> Cited:
    """A piece of evidence as it stays with the lesson that cites it: the start of its text."""
    text = item["text"].lstrip(_BLANK)
    return Cited(
        id=item["id"],
        kind=item["kind"],
        step=item["step"],
        at=item["at"],
        text=text[:LESSON_EXCERPT_MAX],
        cut=len(text) > LESSON_EXCERPT_MAX,
    )


# ── Parts ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def _record(packet: dict[str, Any], steps: set[str]) -> None:
    """What a packet of either kind holds beside what it is about."""
    _match("packet.repository", packet["repository"], LESSON_REPOSITORY_RE)
    evidence = [_evidence(at, item) for at, item in _items("packet.evidence", packet["evidence"], least=1)]
    omissions = [_omission(at, item) for at, item in _items("packet.omissions", packet["omissions"])]
    known = [_known(at, item) for at, item in _items("packet.known", packet["known"])]
    _distinct("packet.evidence", (item["id"] for item in evidence))
    _distinct("packet.known", (lesson["id"] for lesson in known))
    for name, belongs in (("evidence", [item["step"] for item in evidence]), ("omissions", [item["step"] for item in omissions])):
        for place, step in enumerate(belongs):
            if step is not None and step not in steps:
                raise LessonInvalid(f"packet.{name}.{place}.step", "is a step of the packet, or null")
    if utf8_bytes(compact_json(packet)) > LESSON_PACKET_MAX_BYTES:
        raise LessonInvalid("packet", f"is at most {LESSON_PACKET_MAX_BYTES} bytes of compact JSON")


def _step(at: str, value: object) -> Step:
    step = _fields(at, value, Step)
    _match(f"{at}.id", step["id"], STEP_ID_RE)
    _line(f"{at}.title", step["title"], LESSON_TITLE_MAX)
    _one_of(f"{at}.kind", step["kind"], KINDS)
    _one_of(f"{at}.state", step["state"], STATES)
    return cast(Step, step)


def _evidence(at: str, value: object) -> Evidence:
    item = _fields(at, value, Evidence)
    _match(f"{at}.id", item["id"], LESSON_EVIDENCE_ID_RE)
    _one_of(f"{at}.kind", item["kind"], LESSON_EVIDENCE_KINDS)
    _of_step(f"{at}.step", item["step"])
    _whole(f"{at}.at", item["at"], 0, MEMORY_REV_MAX)
    _text(f"{at}.text", item["text"], LESSON_PACKET_MAX_BYTES)
    _match(f"{at}.digest", item["digest"], REVIEW_DIGEST_RE)
    if digest_of(item["text"]) != item["digest"]:
        raise LessonInvalid(f"{at}.digest", "is not of its text")
    return cast(Evidence, item)


def _omission(at: str, value: object) -> Omission:
    left = _fields(at, value, Omission)
    _one_of(f"{at}.kind", left["kind"], LESSON_EVIDENCE_KINDS)
    _of_step(f"{at}.step", left["step"])
    _one_of(f"{at}.reason", left["reason"], LESSON_OMISSION_REASONS)
    return cast(Omission, left)


def _known(at: str, value: object) -> Known:
    known = _fields(at, value, Known)
    _match(f"{at}.id", known["id"], LESSON_ID_RE)
    _words(at, known)
    return cast(Known, known)


def _tried(at: str, value: object) -> None:
    row = _fields(at, value, Tried)
    _text(f"{at}.what", row["what"], LESSON_TEXT_MAX)
    _one_of(f"{at}.verdict", row["verdict"], LESSON_VERDICTS)
    _text(f"{at}.why", row["why"], LESSON_TEXT_MAX)
    _cited(f"{at}.evidence", row["evidence"])


def _scope(at: str, value: object) -> None:
    scope = _fields(at, value, Scope)
    for place, path in _items(f"{at}.paths", scope["paths"], most=LESSON_PATHS_MAX):
        _line(place, path, LESSON_PATH_MAX)
        _match(place, path, LESSON_PATH_RE)
    for place, term in _items(f"{at}.terms", scope["terms"], most=LESSON_TERMS_MAX):
        _line(place, term, LESSON_TERM_MAX)
    _distinct(f"{at}.paths", scope["paths"])
    _distinct(f"{at}.terms", scope["terms"])
    if not scope["paths"] and not scope["terms"]:
        raise LessonInvalid(at, "has a path or a term")


def _words(at: str, entry: dict[str, Any]) -> None:
    """The cue and the lesson: two lines that fit one entry of a brief."""
    _line(f"{at}.cue", entry["cue"], LESSON_DRAFT_MAX)
    _line(f"{at}.lesson", entry["lesson"], LESSON_DRAFT_MAX)
    _fit(at, entry["cue"], entry["lesson"])


def _fit(at: str, cue: str, lesson: str) -> None:
    if len(cue) + len(lesson) > LESSON_DRAFT_MAX:
        raise LessonInvalid(at, f"has a cue and a lesson of at most {LESSON_DRAFT_MAX} characters together")


def _cited(at: str, value: object) -> None:
    for place, name in _items(at, value, least=1, most=LESSON_CITED_MAX):
        _match(place, name, LESSON_EVIDENCE_ID_RE)
    _distinct(at, cast("list[str]", value))


def _supplied(at: str, cited: list[str], supplied: set[str]) -> None:
    if not supplied.issuperset(cited):
        raise LessonInvalid(f"{at}.evidence", "cites evidence that is not in the packet")


def _of_step(at: str, value: object) -> None:
    if value is not None:
        _match(at, value, STEP_ID_RE)


# ── Any value ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _fields(at: str, value: object, shape: type, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    """`value` as an object with exactly the fields of `shape`, those of `optional` present or not."""
    if not isinstance(value, dict):
        raise LessonInvalid(at, "is an object")
    names = shape.__annotations__
    for name in names:
        if name not in value and name not in optional:
            raise LessonInvalid(f"{at}.{name}", "is missing")
    if not names.keys() >= value.keys():
        raise LessonInvalid(at, f"has no field but {', '.join(names)}")
    return value


def _items(at: str, value: object, *, least: int = 0, most: int | None = None) -> list[tuple[str, Any]]:
    """A list's items, each with its place."""
    if not isinstance(value, list) or len(value) < least or (most is not None and len(value) > most):
        raise LessonInvalid(at, f"is a list of {least} or more" if most is None else f"is a list of {least} to {most}")
    return [(f"{at}.{place}", item) for place, item in enumerate(value)]


def _distinct(at: str, values: Iterable[str]) -> None:
    seen = list(values)
    if len(set(seen)) != len(seen):
        raise LessonInvalid(at, "names something twice")


def _match(at: str, value: object, shape: re.Pattern[str]) -> None:
    if not isinstance(value, str) or not shape.fullmatch(value):
        raise LessonInvalid(at, "is malformed")


def _whole(at: str, value: object, low: int, high: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise LessonInvalid(at, f"is a whole number from {low} to {high}")


def _one_of(at: str, value: object, allowed: tuple[str, ...]) -> None:
    if not isinstance(value, str) or value not in allowed:
        raise LessonInvalid(at, f"is one of {', '.join(allowed)}")


def _text(at: str, value: object, most: int) -> None:
    if not isinstance(value, str) or not value.strip(_BLANK):
        raise LessonInvalid(at, "is text, and not blank")
    if len(value) > most:
        raise LessonInvalid(at, f"is at most {most} characters")
    try:
        utf8_bytes(value)
    except UnicodeEncodeError:
        raise LessonInvalid(at, "is valid Unicode (no lone surrogates)") from None


def _line(at: str, value: object, most: int) -> None:
    _text(at, value, most)
    if not isinstance(value, str) or not LESSON_LINE_RE.fullmatch(value) or value != value.strip():
        raise LessonInvalid(at, "is one line, trimmed")
