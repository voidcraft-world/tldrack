"""Playbooks, playbook runs and drafts: their shapes, the check of every request, and the rules between their states.

THE WIRE is `schemas/src/playbooks.ts`, which owns every shape, bound, state change and rule: see the notes there. This is
its Python twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both languages replay
`schemas/tests/fixtures/playbooks-exchange.json`, down to the place each refusal names. This file is held to its requests
and to the rules that need no store. A store is held to all of it.

Each `check_…` takes any JSON value and gives back a request with every default filled in, or raises `PlaybookInvalid` with
the first thing that is wrong. `body_problems` lists all of them, for whoever writes a body by hand. The functions under THE
RULES read no clock and no session: the caller brings both.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Any, NamedTuple, TypedDict, cast

from tldrack.findings import compact_json, utf8_bytes
from tldrack.lessons.wire import LESSON_LINE_RE
from tldrack.shared_memory import MEMORY_REV_MAX, query_fields
from tldrack.wire_checks import NotRequired

PLAYBOOK_FORMAT = "tldrack-playbook/1"

PLAYBOOK_STEPS_MAX = 40
PLAYBOOK_TITLE_MAX = 120
PLAYBOOK_SUMMARY_MAX = 1000
PLAYBOOK_INSTRUCTION_MAX = 4000
PLAYBOOK_DIRECTORY_MAX = 4096
PLAYBOOK_SKILLS_MAX = 6
PLAYBOOK_LINES_MAX = 20
PLAYBOOK_LINE_MAX = 500
PLAYBOOK_NOTE_MAX = 2000
PLAYBOOK_POSITION_MAX = 100_000
PLAYBOOK_COLUMN = 320
PLAYBOOK_ROW = 160
PLAYBOOK_SUB_STEPS_MAX = 40
PLAYBOOK_CAVEATS_MAX = 20
PLAYBOOK_ROUNDS_MIN = 2
PLAYBOOK_ROUNDS_MAX = 10
PLAYBOOK_SESSIONS_MAX = 3
PLAYBOOK_MAX_BYTES = 256 * 1024
PLAYBOOK_POST_MAX_BYTES = 1024 * 1024
PLAYBOOK_FOLD_SECONDS = 10 * 60
PLAYBOOKS_MAX = 200
PLAYBOOK_VERSIONS_MAX = 1000
PLAYBOOK_RUNS_MAX = 2000
PLAYBOOK_DRAFTS_MAX = 20
PLAYBOOK_STORE_MAX_BYTES = 256 * 1024 * 1024
PLAYBOOK_KEEP_MAX = 200
PLAYBOOK_ABOUT_MAX = 20_000
PLAYBOOK_RUNS_PAGE_DEFAULT = 20
PLAYBOOK_RUNS_PAGE_MAX = 50
PLAYBOOK_VERSIONS_PAGE = 50
PLAYBOOK_SKILLS_SHOWN = 500

PLAYBOOKS_ROUTE = "/playbooks"
PLAYBOOKS_SKILLS_ROUTE = "/playbooks/skills"
PLAYBOOKS_ACTION_ROUTE = "/playbooks/action"
PLAYBOOK_STEP_ROUTE = "/playbook/step"
PLAYBOOK_DRAFT_ROUTE = "/playbook/draft"
PLAYBOOKS_FEATURE = "playbooks"

PLAYBOOK_ID_RE = re.compile(r"P-[0-9a-f]{8}")
PLAYBOOK_RUN_RE = re.compile(r"RUN-[0-9a-f]{8}")
PLAYBOOK_DRAFT_RE = re.compile(r"DRAFT-[0-9a-f]{8}")
PLAYBOOK_STEP_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,15}")
PLAYBOOK_SKILL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")
PLAYBOOK_DIRECTORY_RE = re.compile(r"/[^\x00-\x1f\x7f]*")
PLAYBOOK_TEXT_RE = re.compile(r"[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]*")

PLAYBOOK_LEARNS = ("ask", "auto")
PLAYBOOK_STEP_KINDS = ("agent", "you")
PLAYBOOK_CHANGED_FIELDS = ("title", "summary", "learn", "parallel")
PLAYBOOK_CHANGED_STEP_FIELDS = (
    "kind",
    "title",
    "after",
    "position",
    "directory",
    "instruction",
    "skills",
    "ask_first",
    "caveats",
    "usual",
    "artifact",
    "again",
)
PLAYBOOK_STEP_CHANGE_KINDS = ("added", "removed", "changed")
PLAYBOOK_AUTHORS = ("operator", "run", "draft")

PLAYBOOK_RUN_STATES = ("open", "done", "stopped")
PLAYBOOK_RUN_CHANGES: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {"settle": {"open": "done"}, "stop": {"open": "stopped"}}
)
PLAYBOOK_STEP_STATES = ("waiting", "ready", "starting", "running", "done", "skipped")
PLAYBOOK_SETTLED = ("done", "skipped")
PLAYBOOK_STEP_CHANGES: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        "free": {"waiting": "ready"},
        "claim": {"ready": "starting"},
        "up": {"starting": "running"},
        "lost": {"starting": "ready"},
        "finish": {"running": "done"},
        "done": {"ready": "done", "running": "done"},
        "skip": {"waiting": "skipped", "ready": "skipped", "running": "skipped"},
        "retry": {"running": "ready"},
        "again": {"done": "waiting", "skipped": "waiting"},
    }
)
PLAYBOOK_NEEDS: Mapping[str, str] = MappingProxyType(
    {"asks": "running", "stopped": "running", "gone": "running", "held": "ready", "you": "ready"}
)
PLAYBOOK_NEEDS_OPERATOR = ("asks", "stopped", "gone", "you")
PLAYBOOK_SUB_STEP_STATES = ("todo", "doing", "done")
PLAYBOOK_SUB_STEP_MOVES = ("doing", "done")
PLAYBOOK_LOOP_ENDS = ("green", "spent", "stopped")
PLAYBOOK_LEARNED_KINDS = ("caveat", "usual")
PLAYBOOK_SKILL_SOURCES = ("directory", "account")

PLAYBOOK_ACTIONS = ("save", "archive", "delete", "undo", "run", "done", "skip", "retry", "stop", "close_sessions", "keep")
PLAYBOOK_DRAFT_ACTIONS = ("accept", "join", "discard", "describe")
PLAYBOOK_VERBS = ("brief", "sub", "caveat", "ask", "done")
PLAYBOOK_REFUSALS: Mapping[str, int] = MappingProxyType(
    {
        "invalid": 400,
        "not_operator": 403,
        "no_session": 403,
        "no_step": 403,
        "stale_rev": 409,
        "run_open": 409,
        "unknown_playbook": 422,
        "unknown_revision": 422,
        "unknown_run": 422,
        "unknown_step": 422,
        "unknown_sub_step": 422,
        "unknown_draft": 422,
        "unknown_directory": 422,
        "bad_state": 422,
        "run_over": 422,
        "session_alive": 422,
        "not_runnable": 422,
        "not_offered": 422,
        "off": 503,
        "cannot_start": 503,
        "full": 507,
    }
)

#: What the wire calls blank.
_BLANK = " \t\r\n"


# ── The shapes ────────────────────────────────────────────────────────────────────────────────────────────────────


class Position(TypedDict):
    x: int
    y: int


#: What a step that ends a loop says of it. Written so because `from` is a word of Python.
Again = TypedDict("Again", {"from": str, "rounds": int})
#: A loop of a body: `step` is its last step, `steps` every one of it.
Loop = TypedDict("Loop", {"step": str, "from": str, "rounds": int, "steps": list[str]})


class YouStep(TypedDict):
    kind: str
    id: str
    title: str
    after: list[str]
    position: Position


class AgentStep(TypedDict):
    kind: str
    id: str
    title: str
    after: list[str]
    position: Position
    directory: str
    instruction: str
    skills: list[str]
    ask_first: bool
    caveats: list[str]
    usual: list[str]
    artifact: NotRequired[str]
    again: NotRequired[Again]


class Body(TypedDict):
    """A playbook's words. Each step is a `YouStep` or an `AgentStep`, by its `kind`."""

    format: str
    title: str
    summary: str
    learn: str
    parallel: NotRequired[bool]
    steps: list[dict[str, Any]]


class StepChange(TypedDict):
    step: str
    title: str
    change: str
    fields: list[str]


class Changes(TypedDict):
    fields: list[str]
    steps: list[StepChange]


class Version(TypedDict):
    rev: int
    at: int
    by: str
    run: str | None
    back_to: int | None
    previous: int | None
    changes: Changes


class Playbook(TypedDict):
    id: str
    rev: int
    updated_at: int
    archived: bool
    open_run: str | None
    body: Body


class SubStep(TypedDict):
    n: int
    text: str
    state: str


class Caveat(TypedDict):
    text: str
    again: bool


class StepSession(TypedDict):
    lineage: str
    name: str | None


class Delivery(TypedDict):
    key: str
    id: str
    revision: str


class RunStep(TypedDict):
    observed_tasks: NotRequired[dict[str, int]]
    step: str
    delivery: NotRequired[Delivery]
    state: str
    rev: int
    attempt: int
    note: str | None
    needs: str | None
    line: str | None
    session: StepSession | None
    result: str | None
    by: str | None
    started_at: int | None
    ended_at: int | None
    sub_steps: list[SubStep]
    caveats: list[Caveat]


class RoundStep(TypedDict):
    """What one step came to in a round of its loop that is over."""

    step: str
    delivery: NotRequired[Delivery]
    state: str
    result: str | None
    started_at: int | None
    ended_at: int
    sub_steps: list[SubStep]
    caveats: list[Caveat]


class Round(TypedDict):
    round: int
    steps: list[RoundStep]


class RunLoop(TypedDict):
    """One loop of a run, by its last step. How its steps stand in this round is in the run's own `steps`."""

    step: str
    round: int
    rounds: int
    ended: str | None
    past: list[Round]


class Learned(TypedDict):
    step: str
    kind: str
    text: str
    again: bool


class Added(TypedDict):
    """A step that joined an open run, and its id in the playbook, or None when it is in this run alone."""

    step: str
    saved_as: str | None


class Run(TypedDict, total=False):
    """A playbook run, whole. `added`, `loops` and `request_id` can be missing."""

    id: str
    seq: int
    playbook: str
    playbook_rev: int
    request_id: NotRequired[str]
    state: str
    note: str | None
    started_at: int
    ended_at: int | None
    rev: int
    body: Body
    steps: list[RunStep]
    learned: list[Learned]
    taught: list[Version]
    added: list[Added]
    loops: list[RunLoop]


class RunRowStep(TypedDict):
    step: str
    title: str
    state: str
    needs: str | None
    artifact: NotRequired[str]
    delivery: NotRequired[Delivery]


class RunRowCaveat(TypedDict):
    step: str
    text: str
    again: bool


class RunRow(TypedDict):
    """A playbook run in a list."""

    id: str
    seq: int
    playbook: str
    playbook_rev: int
    request_id: NotRequired[str]
    state: str
    note: str | None
    started_at: int
    ended_at: int | None
    title: str
    steps: list[RunRowStep]
    caveats: list[RunRowCaveat]


class SessionRow(TypedDict):
    """What the snapshot says of a session that holds a step."""

    run: str
    playbook: str
    step: str
    title: str
    step_title: str


class GroupRun(TypedDict):
    """A run as the head of its sessions counts it. A step that was skipped is in neither number."""

    id: str
    done: int
    total: int


class PlaybookGroup(TypedDict):
    """What the snapshot says of every session that works for a playbook: the head they are drawn under."""

    playbook: str
    title: str
    run: NotRequired[GroupRun]


class LastRun(TypedDict):
    id: str
    state: str
    ended_at: int


class PlaybookRow(TypedDict):
    id: str
    rev: int
    updated_at: int
    archived: bool
    open_run: str | None
    title: str
    summary: str
    steps: int
    last_run: LastRun | None


class DraftAuthor(TypedDict):
    lineage: str
    name: str


class Draft(TypedDict):
    id: str
    at: int
    by: DraftAuthor
    playbook: str | None
    rev: int
    body: Body


class DraftRow(TypedDict):
    id: str
    at: int
    by: DraftAuthor
    playbook: str | None
    rev: int
    title: str


class CameTo(TypedDict):
    title: str
    state: str
    result: str | None


class Before(TypedDict):
    title: str
    state: str
    result: str | None
    spent: NotRequired[int]


class Tried(TypedDict):
    round: int
    result: str


class BriefLoop(TypedDict):
    """What the brief of a step in a loop says of its rounds."""

    round: int
    rounds: int
    last: bool
    before: list[CameTo]
    tried: list[Tried]
    met: list[Caveat]


class LoopNow(TypedDict):
    """How a loop stands, for the agent that ended a round of it."""

    round: int
    rounds: int
    ended: str | None


class Brief(TypedDict):
    """What a step's brief says. `ok` is the reply's."""

    ok: bool
    playbook: str
    step: str
    title: str
    instruction: str
    skills: list[str]
    ask_first: bool
    caveats: list[str]
    usual: list[str]
    artifact: NotRequired[str]
    run_note: str | None
    note: str | None
    before: list[Before]
    attempt: int
    sub_steps: list[SubStep]
    met: list[Caveat]
    loop: NotRequired[BriefLoop]


# What a request says, with its defaults filled in. A field that may be left out is said under the checks.


class SaveAction(TypedDict, total=False):
    action: str
    id: str
    if_rev: int
    body: Body


class ArchiveAction(TypedDict):
    """`archive`, and `delete`, which names the same."""

    action: str
    id: str
    if_rev: int


class UndoAction(TypedDict):
    action: str
    id: str
    if_rev: int
    to: int


class StepNote(TypedDict):
    step: str
    text: str


class RunAction(TypedDict, total=False):
    action: str
    id: str
    if_rev: int
    note: str
    notes: list[StepNote]
    request_id: str


class DoneAction(TypedDict, total=False):
    action: str
    run: str
    if_rev: int
    step: str
    text: str


class StepAction(TypedDict):
    """`skip` or `retry`."""

    action: str
    run: str
    if_rev: int
    step: str


class OpenRunAction(TypedDict):
    """`stop` or `close_sessions`."""

    action: str
    run: str
    if_rev: int


class KeptItem(TypedDict):
    step: str
    kind: str
    text: str


class KeepAction(TypedDict):
    action: str
    run: str
    if_rev: int
    items: list[KeptItem]


class AcceptAction(TypedDict, total=False):
    action: str
    draft: str
    if_rev: int
    body: Body


class JoinAction(TypedDict, total=False):
    action: str
    draft: str
    run: str
    if_rev: int
    waits: list[str]
    save: bool
    body: Body


class DiscardAction(TypedDict):
    action: str
    draft: str


class DescribeAction(TypedDict, total=False):
    action: str
    about: str
    directory: str
    id: str
    if_rev: int


class BriefVerb(TypedDict):
    verb: str


class SubVerb(TypedDict, total=False):
    """`text` alone, or `n` with `state`."""

    verb: str
    text: str
    n: int
    state: str


class CaveatVerb(TypedDict):
    verb: str
    text: str
    again: bool


class LineVerb(TypedDict):
    """`ask` or `done`."""

    verb: str
    text: str


class FinishVerb(TypedDict):
    verb: str
    text: str
    artifact: NotRequired[str]
    again: NotRequired[bool]


class Propose(TypedDict, total=False):
    id: str
    if_rev: int
    body: Body
    replaces: str


class ListRead(TypedDict):
    show: str


class DetailRead(TypedDict, total=False):
    id: str
    before: int


class VersionRead(TypedDict):
    id: str
    rev: int


class RunRead(TypedDict):
    run: str


class RunsRead(TypedDict, total=False):
    runs: str
    limit: int
    before: int


class DraftRead(TypedDict):
    draft: str


class SkillsRead(TypedDict):
    directory: str


Action = (
    SaveAction
    | ArchiveAction
    | UndoAction
    | RunAction
    | DoneAction
    | StepAction
    | OpenRunAction
    | KeepAction
    | AcceptAction
    | JoinAction
    | DiscardAction
    | DescribeAction
)
Verb = BriefVerb | SubVerb | CaveatVerb | LineVerb | FinishVerb
Read = ListRead | DetailRead | VersionRead | RunRead | RunsRead | DraftRead


class PlaybookInvalid(ValueError):
    """Not what the wire takes. `at` is the place, such as `action.body.steps.0.title`. The message adds the rule, and never
    quotes the value: it is somebody's text."""

    def __init__(self, at: str, rule: str) -> None:
        super().__init__(f"{at} {rule}")
        self.at = at


# ── Any value ─────────────────────────────────────────────────────────────────────────────────────────────────────
# A check adds what is wrong at a place to a list and goes on, so that one pass finds everything.

Found = list[PlaybookInvalid]
Check = Callable[[str, object, Found], None]


def _that(holds: Callable[[object], bool], rule: str) -> Check:
    def check(at: str, value: object, found: Found) -> None:
        if not holds(value):
            found.append(PlaybookInvalid(at, rule))

    return check


def _matching(shape: re.Pattern[str]) -> Check:
    return _that(lambda value: isinstance(value, str) and shape.fullmatch(value) is not None, "is malformed")


def _whole(low: int, high: int) -> Check:
    return _that(
        lambda value: isinstance(value, int) and not isinstance(value, bool) and low <= value <= high,
        f"is a whole number from {low} to {high}",
    )


def _one_of(*allowed: str) -> Check:
    return _that(lambda value: isinstance(value, str) and value in allowed, f"is one of {', '.join(allowed)}")


def _text(most: int, *, empty: bool = False, line: bool = False, shape: re.Pattern[str] | None = None) -> Check:
    def rule(value: object) -> str | None:
        if not isinstance(value, str):
            return "is text"
        if not empty and not value.strip(_BLANK):
            return "is not blank"
        if len(value) > most:
            return f"is at most {most} characters"
        if not PLAYBOOK_TEXT_RE.fullmatch(value):
            return "has no control character"
        if any("\ud800" <= character <= "\udfff" for character in value):
            return "is valid Unicode (no lone surrogates)"
        if line and (not LESSON_LINE_RE.fullmatch(value) or value != value.strip()):
            return "is one line, trimmed"
        return "is malformed" if shape is not None and not shape.fullmatch(value) else None

    def check(at: str, value: object, found: Found) -> None:
        said = rule(value)
        if said is not None:
            found.append(PlaybookInvalid(at, said))

    return check


def _listing(item: Check, most: int, *, least: int = 0, key: Callable[[Any], Hashable] | None = lambda one: one) -> Check:
    """A list of `least` to `most` items, no two of them with one `key`. With no key that is not asked here."""

    def check(at: str, value: object, found: Found) -> None:
        if not isinstance(value, list) or not least <= len(value) <= most:
            found.append(PlaybookInvalid(at, f"is a list of {least} to {most}"))
            return
        before = len(found)
        for place, one in enumerate(value):
            item(f"{at}.{place}", one, found)
        if key is not None and len(found) == before and len({key(one) for one in value}) != len(value):
            found.append(PlaybookInvalid(at, "names something twice"))

    return check


def _record(shape: type, checks: Mapping[str, Check], optional: Sequence[str] = (), rule: Check | None = None) -> Check:
    """An object with exactly the fields of `shape`, those of `optional` there or not. `rule` is asked once they all hold."""
    names = shape.__annotations__
    if names.keys() != checks.keys():
        raise TypeError(f"{shape.__name__} has a check for each of its fields")

    def check(at: str, value: object, found: Found) -> None:
        if not isinstance(value, dict):
            found.append(PlaybookInvalid(at, "is an object"))
            return
        before = len(found)
        for name in names:
            if name in value:
                checks[name](f"{at}.{name}", value[name], found)
            elif name not in optional:
                found.append(PlaybookInvalid(f"{at}.{name}", "is missing"))
        if not names.keys() >= value.keys():
            found.append(PlaybookInvalid(at, f"has no field but {', '.join(names)}"))
        if rule is not None and len(found) == before:
            rule(at, value, found)

    return check


def _by(name: str, kinds: Mapping[str, Check]) -> Check:
    """An object whose field `name` says which of `kinds` it is."""

    def check(at: str, value: object, found: Found) -> None:
        if not isinstance(value, dict):
            found.append(PlaybookInvalid(at, "is an object"))
            return
        said = value.get(name)
        if not isinstance(said, str) or said not in kinds:
            found.append(PlaybookInvalid(f"{at}.{name}", f"is one of {', '.join(kinds)}"))
            return
        kinds[said](at, value, found)

    return check


def _held(check: Check, at: str, value: object) -> dict[str, Any]:
    found: Found = []
    check(at, value, found)
    if found:
        raise found[0]
    return cast("dict[str, Any]", value)


# ── The checks of a body ──────────────────────────────────────────────────────────────────────────────────────────

_step_id = _matching(PLAYBOOK_STEP_RE)
_title = _text(PLAYBOOK_TITLE_MAX, line=True)
_agent_line = _text(PLAYBOOK_LINE_MAX, line=True)
_lines = _listing(_agent_line, PLAYBOOK_LINES_MAX)


def any_line(text: str) -> str:
    """Any text at all as an `_agent_line`, cut to its bound. Empty when nothing of it can be shown."""
    said = " ".join("".join(LESSON_LINE_RE.findall(" ".join(text.split()))).split())
    return said.encode("utf-8", "replace").decode()[:PLAYBOOK_LINE_MAX].rstrip()


_note = _text(PLAYBOOK_NOTE_MAX)
_directory = _text(PLAYBOOK_DIRECTORY_MAX, empty=True, shape=PLAYBOOK_DIRECTORY_RE)
_flag = _that(lambda value: isinstance(value, bool), "is true or false")
_coordinate = _whole(-PLAYBOOK_POSITION_MAX, PLAYBOOK_POSITION_MAX)
_rev = _whole(1, MEMORY_REV_MAX)
_from_rev = _whole(0, MEMORY_REV_MAX)

_STEP_CHECKS: Mapping[str, Check] = {
    "kind": _one_of(*PLAYBOOK_STEP_KINDS),
    "id": _step_id,
    "title": _title,
    "after": _listing(_step_id, PLAYBOOK_STEPS_MAX),
    "position": _record(Position, {"x": _coordinate, "y": _coordinate}),
}
_AGENT_CHECKS: Mapping[str, Check] = {
    **_STEP_CHECKS,
    "directory": _directory,
    "instruction": _text(PLAYBOOK_INSTRUCTION_MAX, empty=True),
    "skills": _listing(_matching(PLAYBOOK_SKILL_RE), PLAYBOOK_SKILLS_MAX),
    "ask_first": _flag,
    "caveats": _lines,
    "usual": _lines,
    "artifact": _title,
    "again": _record(Again, {"from": _step_id, "rounds": _whole(PLAYBOOK_ROUNDS_MIN, PLAYBOOK_ROUNDS_MAX)}),
}
_written_step = _by(
    "kind",
    {
        "agent": _record(
            AgentStep,
            _AGENT_CHECKS,
            optional=("after", "position", "instruction", "skills", "ask_first", "caveats", "usual", "artifact", "again"),
        ),
        "you": _record(YouStep, _STEP_CHECKS, optional=("after", "position")),
    },
)


def _ordered(at: str, value: object, found: Found) -> None:
    """The rules between the steps of a body whose parts are all well formed."""
    steps = cast("dict[str, Any]", value).get("steps", [])
    ids = {step["id"] for step in steps}
    if len(ids) != len(steps):
        found.append(PlaybookInvalid(f"{at}.steps", "have an id there twice"))
        return
    unknown = [
        PlaybookInvalid(f"{at}.steps.{place}.after.{index}", "names a step of this playbook")
        for place, step in enumerate(steps)
        for index, name in enumerate(step.get("after", []))
        if name not in ids
    ]
    found.extend(unknown)
    if unknown:
        return
    if waves(steps) is None:
        found.append(PlaybookInvalid(f"{at}.steps", "have a loop in `after`"))
    elif wrong := loop_problems(steps):
        found.extend(PlaybookInvalid(f"{at}.steps.{place}", rule) for place, rule in wrong)
    elif utf8_bytes(compact_json(_whole_body(cast("dict[str, Any]", value)))) > PLAYBOOK_MAX_BYTES:
        found.append(PlaybookInvalid(at, f"is at most {PLAYBOOK_MAX_BYTES} bytes of compact JSON"))


_written_body = _record(
    Body,
    {
        "format": _one_of(PLAYBOOK_FORMAT),
        "title": _title,
        "summary": _text(PLAYBOOK_SUMMARY_MAX, empty=True),
        "learn": _one_of(*PLAYBOOK_LEARNS),
        "parallel": _flag,
        "steps": _listing(_written_step, PLAYBOOK_STEPS_MAX, key=None),
    },
    optional=("summary", "learn", "parallel", "steps"),
    rule=_ordered,
)


def _whole_body(written: Mapping[str, Any]) -> Body:
    """A written body that holds, with its defaults, a place for each step, and its fields in the wire's order."""
    steps = []
    for step in laid_out(written.get("steps", [])):
        shape: type = YouStep
        defaults: dict[str, Any] = {"after": []}
        if step["kind"] == "agent":
            shape = AgentStep
            defaults = {"after": [], "instruction": "", "skills": [], "ask_first": False, "caveats": [], "usual": []}
        whole = {**defaults, **step, "position": {"x": step["position"]["x"], "y": step["position"]["y"]}}
        if "again" in step:
            whole["again"] = {name: step["again"][name] for name in Again.__annotations__}
        steps.append({name: whole[name] for name in shape.__annotations__ if name in whole})
    body = Body(
        format=written["format"],
        title=written["title"],
        summary=written.get("summary", ""),
        learn=written.get("learn", "ask"),
        parallel=written.get("parallel", False),
        steps=steps,
    )
    # Preserve the canonical bytes of existing versions.
    if "parallel" not in written:
        del body["parallel"]
    return body


def body_problems(value: object, at: str = "body") -> list[PlaybookInvalid]:
    """Everything that is wrong with a body as it is written. Empty: `check_body` takes it."""
    found: Found = []
    _written_body(at, value, found)
    return found


def check_body(value: object, at: str = "body") -> Body:
    """A body as a request writes it, made whole."""
    return _whole_body(_held(_written_body, at, value))


# ── The checks of a request ───────────────────────────────────────────────────────────────────────────────────────


def _names_its_rev(at: str, value: object, found: Found) -> None:
    """A request about a playbook that is there names the rev it read, and one for a new playbook names 0."""
    request = cast("dict[str, Any]", value)
    if ("id" in request) == (request["if_rev"] == 0):
        found.append(PlaybookInvalid(f"{at}.if_rev", "is 0 for a new playbook, else the rev that was read"))


def _text_or_number(at: str, value: object, found: Found) -> None:
    if cast("dict[str, Any]", value).keys() - {"verb"} not in ({"text"}, {"n", "state"}):
        found.append(PlaybookInvalid(at, "has a text, or a number and a state"))


_said = _that(lambda value: isinstance(value, str), "is text")
_playbook_id = _matching(PLAYBOOK_ID_RE)
_of_playbook: Mapping[str, Check] = {"action": _said, "id": _playbook_id, "if_rev": _rev}
_of_run: Mapping[str, Check] = {"action": _said, "run": _matching(PLAYBOOK_RUN_RE), "if_rev": _rev}
_of_step: Mapping[str, Check] = {**_of_run, "step": _step_id}
_draft_id = _matching(PLAYBOOK_DRAFT_RE)
_step_note = _record(StepNote, {"step": _step_id, "text": _note})
_kept_item = _record(KeptItem, {"step": _step_id, "kind": _one_of(*PLAYBOOK_LEARNED_KINDS), "text": _agent_line})
_step_action = _record(StepAction, _of_step)
_open_run_action = _record(OpenRunAction, _of_run)

_ACTION_CHECKS: Mapping[str, Check] = {
    "save": _record(
        SaveAction,
        {**_of_playbook, "if_rev": _from_rev, "body": _written_body},
        optional=("id",),
        rule=_names_its_rev,
    ),
    "archive": _record(ArchiveAction, _of_playbook),
    "delete": _record(ArchiveAction, _of_playbook),
    "undo": _record(UndoAction, {**_of_playbook, "to": _rev}),
    "run": _record(
        RunAction,
        {
            **_of_playbook,
            "request_id": _step_id,
            "note": _note,
            "notes": _listing(_step_note, PLAYBOOK_STEPS_MAX, key=lambda note: note["step"]),
        },
        optional=("note", "notes", "request_id"),
    ),
    "done": _record(DoneAction, {**_of_step, "text": _agent_line}, optional=("text",)),
    "skip": _step_action,
    "retry": _step_action,
    "stop": _open_run_action,
    "close_sessions": _open_run_action,
    "keep": _record(
        KeepAction,
        {
            **_of_run,
            "items": _listing(
                _kept_item, PLAYBOOK_KEEP_MAX, least=1, key=lambda item: (item["step"], item["kind"], item["text"])
            ),
        },
    ),
    "accept": _record(
        AcceptAction,
        {"action": _said, "draft": _draft_id, "if_rev": _from_rev, "body": _written_body},
        optional=("body",),
    ),
    "join": _record(
        JoinAction,
        {
            **_of_run,
            "draft": _draft_id,
            "waits": _listing(_step_id, PLAYBOOK_STEPS_MAX),
            "save": _flag,
            "body": _written_body,
        },
        optional=("body",),
    ),
    "discard": _record(DiscardAction, {"action": _said, "draft": _draft_id}),
    "describe": _record(
        DescribeAction,
        {
            "action": _said,
            "about": _text(PLAYBOOK_ABOUT_MAX),
            "directory": _directory,
            "id": _playbook_id,
            "if_rev": _from_rev,
        },
        optional=("id",),
        rule=_names_its_rev,
    ),
}
_line_verb = _record(LineVerb, {"verb": _said, "text": _agent_line})
_VERB_CHECKS: Mapping[str, Check] = {
    "brief": _record(BriefVerb, {"verb": _said}),
    "sub": _record(
        SubVerb,
        {
            "verb": _said,
            "text": _agent_line,
            "n": _whole(1, PLAYBOOK_SUB_STEPS_MAX),
            "state": _one_of(*PLAYBOOK_SUB_STEP_MOVES),
        },
        optional=("text", "n", "state"),
        rule=_text_or_number,
    ),
    "caveat": _record(CaveatVerb, {"verb": _said, "text": _agent_line, "again": _flag}, optional=("again",)),
    "ask": _line_verb,
    "done": _record(
        FinishVerb,
        {
            "verb": _said,
            "text": _agent_line,
            "artifact": _text(PLAYBOOK_DIRECTORY_MAX, shape=PLAYBOOK_DIRECTORY_RE),
            "again": _flag,
        },
        optional=("artifact", "again"),
    ),
}
_action = _by("action", _ACTION_CHECKS)
_verb = _by("verb", _VERB_CHECKS)
_propose = _record(
    Propose,
    {"id": _playbook_id, "if_rev": _from_rev, "body": _written_body, "replaces": _draft_id},
    optional=("id", "replaces"),
    rule=_names_its_rev,
)


def _with_whole_body(request: dict[str, Any]) -> dict[str, Any]:
    return {**request, "body": _whole_body(request["body"])} if "body" in request else request


def check_action(value: object) -> Action:
    """What the operator's page asks for. Whether its playbook or run is there, and at that rev, is the store's to ask."""
    return cast(Action, _with_whole_body(_held(_action, "action", value)))


def check_verb(value: object) -> Verb:
    """What a step's agent says. Which step it is is its pane's to tell, never the request's."""
    verb = _held(_verb, "verb", value)
    return cast(Verb, {**verb, "again": verb.get("again", False)} if verb["verb"] == "caveat" else verb)


def propose_problems(value: object, at: str = "draft") -> list[PlaybookInvalid]:
    """Everything that is wrong with a draft's request as it is written. Empty: `check_propose` takes it."""
    found: Found = []
    _propose(at, value, found)
    return found


def check_propose(value: object) -> Propose:
    """A draft from a session. Who wrote it is its pane's to tell."""
    return cast(Propose, _with_whole_body(_held(_propose, "draft", value)))


# ── Reads ─────────────────────────────────────────────────────────────────────────────────────────────────────────

_READ_CHECKS: Mapping[str, Check] = {
    "version": _record(VersionRead, {"id": _playbook_id, "rev": _rev}),
    "id": _record(DetailRead, {"id": _playbook_id, "before": _rev}, optional=("before",)),
    "run": _record(RunRead, {"run": _matching(PLAYBOOK_RUN_RE)}),
    "runs": _record(
        RunsRead,
        {"runs": _playbook_id, "limit": _whole(1, PLAYBOOK_RUNS_PAGE_MAX), "before": _rev},
        optional=("before",),
    ),
    "draft": _record(DraftRead, {"draft": _draft_id}),
    "list": _record(ListRead, {"show": _one_of("live", "archived")}),
    "skills": _record(SkillsRead, {"directory": _directory}),
}


def _query(query: str, ints: Iterable[str] = ()) -> dict[str, Any]:
    try:
        return dict(query_fields(query, tuple(ints)))
    except ValueError:
        raise PlaybookInvalid("read", "names each parameter once") from None


def read_request(query: str) -> Read:
    """A `GET /playbooks` from its query string (no `?`): one of the six reads, with its defaults."""
    raw = _query(query, ("limit", "before", "rev"))
    kind = next((name for name in ("id", "run", "runs", "draft") if name in raw), "list")
    if kind == "id" and "rev" in raw:
        kind = "version"
    elif kind == "runs":
        raw.setdefault("limit", PLAYBOOK_RUNS_PAGE_DEFAULT)
    elif kind == "list":
        raw.setdefault("show", "live")
    return cast(Read, _held(_READ_CHECKS[kind], "read", raw))


def skills_request(query: str) -> SkillsRead:
    """A `GET /playbooks/skills` from its query string. Whether the directory is a saved one is the route's to ask."""
    return cast(SkillsRead, _held(_READ_CHECKS["skills"], "read", _query(query)))


# ── The rules ─────────────────────────────────────────────────────────────────────────────────────────────────────


def waves(steps: Sequence[Mapping[str, Any]]) -> dict[str, int] | None:
    """Each step's wave: 1 with nothing before it, else one past the latest step it follows. None when there is a loop.
    Like a plan's (`plan_doc.py` `waves`), whose steps were checked for a loop before."""
    found: dict[str, int] = {}
    wave = 0
    while len(found) < len(steps):
        wave += 1
        ready = [step["id"] for step in steps if step["id"] not in found and all(name in found for name in step.get("after", []))]
        if not ready:
            return None
        found.update(dict.fromkeys(ready, wave))
    return found


def _up_to(name: str, after: Mapping[str, Sequence[str]]) -> set[str]:
    """A step and all that comes before it."""
    found, left = {name}, [name]
    while left:
        more = [one for one in after.get(left.pop(), ()) if one not in found]
        found.update(more)
        left.extend(more)
    return found


def loops(steps: Sequence[Mapping[str, Any]]) -> list[Loop]:
    """The loops of a body, by their last steps: owned by `playbooks.ts` `playbook_loops`, see the note there. A loop has no
    `steps` when its `from` does not come before its last step."""
    after = {step["id"]: step.get("after", []) for step in steps}
    found = []
    for step in steps:
        if "again" not in step:
            continue
        start, reached = step["again"]["from"], _up_to(step["id"], after)
        inside = [name for name in after if name in reached and start in _up_to(name, after)]
        found.append(Loop(**{"step": step["id"], "from": start, "rounds": step["again"]["rounds"], "steps": inside}))
    return found


def loop_problems(steps: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """What is wrong with the loops of a body whose `after` holds, each as its place under `steps` and the rule: owned by
    `playbooks.ts` `loop_problems`, see the note there."""
    found: list[tuple[str, str]] = []
    place = {step["id"]: at for at, step in enumerate(steps)}
    loop_of: dict[str, Loop] = {}
    shared: set[str] = set()
    for loop in loops(steps):
        at = place[loop["step"]]
        if not loop["steps"]:
            known = loop["from"] in place
            rule = "names this step or one that comes before it" if known else "names a step of this playbook"
            found.append((f"{at}.again.from", rule))
            continue
        others = {loop_of[name]["step"] for name in loop["steps"] if name in loop_of}
        if others:
            found.append((f"{at}.again", "shares a step with another loop"))
            shared |= {loop["step"], *others}
        loop_of.update(dict.fromkeys(loop["steps"], loop))
    for at, step in enumerate(steps):
        for index, name in enumerate(step.get("after", [])):
            inside = loop_of.get(name)
            if inside is None or inside["step"] in {name, *shared} or step["id"] in inside["steps"]:
                continue
            found.append((f"{at}.after.{index}", "names a step inside a loop: a step outside it follows the last one"))
    return found


def laid_out(steps: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Every step with a position: owned by `playbooks.ts` `playbook_laid_out`, see the note there. `after` has no loop."""
    column = waves(steps) or {}
    taken = [step["position"] for step in steps if "position" in step]
    placed = []
    for step in steps:
        if "position" in step:
            placed.append(dict(step))
            continue
        x, y = (column[step["id"]] - 1) * PLAYBOOK_COLUMN, 0
        while any(abs(at["x"] - x) < PLAYBOOK_COLUMN and abs(at["y"] - y) < PLAYBOOK_ROW for at in taken):
            y += PLAYBOOK_ROW
        taken.append({"x": x, "y": y})
        placed.append({**step, "position": {"x": x, "y": y}})
    return placed


def unready(body: Body) -> list[str]:
    """The agent steps that say nothing yet. A playbook with one, or with no step, cannot run (`not_runnable`)."""
    return [
        step["id"]
        for step in body["steps"]
        if step["kind"] == "agent" and not step["instruction"].strip(_BLANK) and not step["skills"]
    ]


def changes(before: Body | None, after: Body) -> Changes:
    """What `after` changed: its own steps in their order, then the ones that are gone. With no `before`, all were added."""
    old = {step["id"]: step for step in before["steps"]} if before is not None else {}
    steps = []
    for step in after["steps"]:
        was = old.pop(step["id"], None)
        fields = [name for name in PLAYBOOK_CHANGED_STEP_FIELDS if was is not None and was.get(name) != step.get(name)]
        if was is None or fields:
            steps.append(
                StepChange(step=step["id"], title=step["title"], change="added" if was is None else "changed", fields=fields)
            )
    steps.extend(StepChange(step=step["id"], title=step["title"], change="removed", fields=[]) for step in old.values())
    now: Mapping[str, Any] = after
    was_said: Mapping[str, Any] = before if before is not None else after
    return Changes(
        fields=[name for name in PLAYBOOK_CHANGED_FIELDS if was_said.get(name, False) != now.get(name, False)], steps=steps
    )


def folds(last: Mapping[str, Any], pinned: bool, at: int) -> bool:
    """Whether a save at `at` takes the place of `last`, the newest version. `pinned`: a run has used that one."""
    plain = last["by"] == "operator" and last["run"] is None and last["back_to"] is None
    return plain and not pinned and at - last["at"] < PLAYBOOK_FOLD_SECONDS


def next_state(state: str, event: str) -> str | None:
    """The state an event of PLAYBOOK_STEP_CHANGES leaves a step in. None when it does not apply to `state`."""
    return PLAYBOOK_STEP_CHANGES[event].get(state)


def freed(steps: Sequence[Mapping[str, Any]], states: Mapping[str, str]) -> list[str]:
    """The steps that wait for nothing more: each `waiting` one whose `after` is all settled."""
    return [
        step["id"]
        for step in steps
        if states[step["id"]] == "waiting" and all(states[name] in PLAYBOOK_SETTLED for name in step["after"])
    ]


class Joined(NamedTuple):
    """What JOIN makes of an open run: its body, the ids of the new steps in it, the steps that now wait for one of them, and by
    its id in the draft the id in the run of each step that is there now."""

    body: Body
    added: list[str]
    waits: list[str]
    ids: dict[str, str]


def _loops_from(step: Mapping[str, Any]) -> list[str]:
    return [step["again"]["from"]] if "again" in step else []


def _same_work(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    return all(one.get(name) == other.get(name) for name in ("kind", "title", "directory", "instruction", "artifact"))


def clear_place(position: Position, there: list[Position]) -> Position:
    """A free place for a card: owned by `playbooks.ts` `playbook_clear_place`, see the note there."""
    if any(abs(at["x"] - position["x"]) < 260 and abs(at["y"] - position["y"]) < 140 for at in there):
        position = {"x": position["x"], "y": min(PLAYBOOK_POSITION_MAX, max(at["y"] for at in there) + 140)}
    there.append(position)
    return position


def _run_ids(there: Mapping[str, Mapping[str, Any]], added: Iterable[Added], known: Iterable[str], draft: Body) -> dict[str, str]:
    """Which step of the run each one of the draft is, of those that the run has."""
    joined, saved = {one["step"] for one in added}, {one["saved_as"]: one["step"] for one in added if one["saved_as"]}
    ids: dict[str, str] = {}
    for step in draft["steps"]:
        name = step["id"]
        if name in known and name in there and name not in joined:
            ids[name] = name
        elif name in known and name in saved:
            ids[name] = saved[name]
        elif name in joined and _same_work(there[name], step):
            ids[name] = name
    return ids


def _begun(loop: Loop, states: Mapping[str, str], rounds: Mapping[str, int]) -> bool:
    return rounds.get(loop["step"], 1) > 1 or any(states[name] not in ("waiting", "ready") for name in loop["steps"])


def joined(
    run: Body, added: Sequence[Added], states: Mapping[str, str], base: Body, draft: Body, rounds: Mapping[str, int]
) -> Joined | None:
    """The new steps of a draft added to an open run: owned by `playbooks.ts` `playbook_joined`, see the note there. `rounds`:
    the round that each loop of the run is in, by its last step."""
    known, there = {step["id"] for step in base["steps"]}, {step["id"]: step for step in run["steps"]}
    ids = _run_ids(there, added, known, draft)
    fresh = [step for step in draft["steps"] if step["id"] not in known and step["id"] not in ids]
    taken, called = there.keys() | {step["id"] for step in draft["steps"]}, {}
    for step in fresh:
        name, n = step["id"], 2
        while step["id"] in there and name in taken:
            name, n = f"{step['id'][:13]}-{n}", n + 1
        taken.add(name)
        called[step["id"]] = name
    ids.update(called)
    if not fresh or len(there) + len(fresh) > PLAYBOOK_STEPS_MAX:
        return None
    if any(name not in ids for step in fresh for name in (*step["after"], *_loops_from(step))):
        return None
    before: dict[str, list[str]] = {}
    for step in draft["steps"]:
        if step["id"] in ids and step["id"] not in called:
            before.setdefault(ids[step["id"]], [called[name] for name in step["after"] if name in called])
    waits = [name for name in there if states[name] == "waiting" and before.get(name)]
    if any(_begun(loop, states, rounds) for loop in loops(run["steps"]) if not set(waits).isdisjoint(loop["steps"])):
        return None
    steps = [{**step, "after": [*step["after"], *before[step["id"]]]} if step["id"] in waits else step for step in run["steps"]]
    places = [step["position"] for step in run["steps"]]
    steps += [
        {
            **step,
            "id": ids[step["id"]],
            "after": [ids[name] for name in step["after"]],
            "position": clear_place(step["position"], places),
            **({"again": {**step["again"], "from": ids[step["again"]["from"]]}} if "again" in step else {}),
        }
        for step in fresh
    ]
    if waves(steps) is None or loop_problems(steps):
        return None
    return Joined(cast(Body, {**run, "steps": steps}), [called[step["id"]] for step in fresh], waits, ids)
