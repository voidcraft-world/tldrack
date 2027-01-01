"""The goals of a project: the ops, what answers them, and the checks of both.

THE WIRE is `schemas/src/map-goals.ts`, which owns every shape and what a page may send: see the notes there. This is its Python twin.
`schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-goals.json`. What a goal is and
how a change of one is kept: owned by `goals.py`, see the note there.

THE OPERATOR'S ALONE, TO READ TOO. Every op needs the decision secret, and a request that names a pane is a session's, whatever else it
carries. So no session learns what the operator wants of a project, and none can say that it wants something else.

WHAT A GOAL LINKS IS THE PROJECT'S. A feature is one that the project has or had, a decision is one that its map holds, and a plan is one that
the rack mirrors out of the project's repository. Any other is `unknown_ref`, with no word of whether another project has it. The plan is
only read.

WHEN A DECISION WAS MADE is the time it has, and never the time that the map read it. One that is still asked was not made, and one
without a time is not guessed at: both are refused, and not answered with the goals of today.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import FINDING_SUBMISSION_ID_RE
from tldrack.plan_doc import PLAN_ID
from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.feature_routes import MAP_FEATURE_ID_RE
from tldrack.project_map.features import slots_of
from tldrack.project_map.goals import (
    MAP_GOALS_MAX,
    MAP_GOALS_OPEN,
    Case,
    Changed,
    Conflict,
    Exclusion,
    Goal,
    Goals,
    Part,
    PlanLink,
    Roadmap,
    Says,
    conflicts,
    roadmap_of,
)
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.store import MapRefused, MapView
from tldrack.wire_checks import Checks, NotRequired

MAP_GOAL_CASES_MAX = 30
MAP_GOAL_EXCLUSIONS_MAX = 20
MAP_GOAL_LINKS_MAX = 50
MAP_GOAL_PARTS_MAX = 10
MAP_GOAL_ID_RE = re.compile(r"goal-[0-9a-f]{12}")
MAP_CASE_ID_RE = re.compile(r"case-[0-9a-f]{12}")
MAP_NEW_CASE_RE = re.compile(r"new-[1-9][0-9]{0,2}")
MAP_GOAL_STATES = ("draft", "active", "parked", "ended", "split")
MAP_GOALS_REASONED = ("parked", "ended")
MAP_GOAL_ACTS = ("create", "revise", "split", "order", "undo")
MAP_GOAL_OPS: Mapping[str, str] = MappingProxyType(
    {
        "goals": "operator",
        "goal_history": "operator",
        "create_goal": "operator",
        "revise_goal": "operator",
        "split_goal": "operator",
        "order_goals": "operator",
        "undo_goals": "operator",
    }
)
NOT_A_SESSION = "the goals of a project are the operator's alone: no session reads, drafts, accepts, changes or orders one"
NOT_MADE = "nobody knows when that decision was made, or it is still to be made: what was meant then cannot be said"


class GoalsRequest(TypedDict):
    op: str
    project: str
    rev: NotRequired[int]
    known_at: NotRequired[int]
    decision: NotRequired[str]


class HistoryRequest(TypedDict):
    op: str
    project: str
    goal: str
    limit: int
    before: NotRequired[int]


class CreateRequest(TypedDict):
    op: str
    press: str
    project: str
    state: str
    reason: str | None
    says: Says


class ReviseRequest(TypedDict):
    op: str
    press: str
    project: str
    goal: str
    if_rev: int
    state: str
    reason: str | None
    says: Says


class SplitRequest(TypedDict):
    op: str
    press: str
    project: str
    goal: str
    if_rev: int
    reason: str | None
    parts: list[Part]


class OrderRequest(TypedDict):
    op: str
    press: str
    project: str
    if_rev: int
    goals: list[str]


class UndoRequest(TypedDict):
    op: str
    press: str
    project: str
    if_rev: int


class Order(TypedDict):
    rev: int
    goals: list[str]


class Change(TypedDict):
    rev: int
    at: int
    act: str
    reason: str | None
    goals: list[str]


class GoalsReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    as_of: int | None
    last: Change | None
    order: Order
    goals: list[Goal]
    conflicts: list[Conflict]


class HistoryReply(TypedDict):
    project: wire.ProjectRef
    goal: str
    versions: list[Goal]
    next_before: int | None


class Receipt(TypedDict):
    ok: bool
    rev: int
    goals: list[Goal]
    order: Order
    replayed: bool


class Current(TypedDict):
    kind: str
    goal: str | None
    rev: int


_CHECKS = Checks(wire.MapInvalid)
_fields, _items, _match, _whole, _one_of = _CHECKS.fields, _CHECKS.items, _CHECKS.match, _CHECKS.whole, _CHECKS.one_of
_count, _rev, _words, _maybe = wire._count, wire._rev, wire._words, wire._maybe


# ── A goal ────────────────────────────────────────────────────────────────────────────────────────────────────────


def _goal_id(at: str, value: object) -> None:
    _match(at, value, MAP_GOAL_ID_RE)


def _goal_ids(at: str, value: object, *, least: int = 0) -> None:
    for each, item in _items(at, value, least=least, most=MAP_GOALS_MAX):
        _goal_id(each, item)
    _CHECKS.distinct(at, cast("list[str]", value))


def _case_id(at: str, value: object, *, new: bool) -> None:
    """The id of a case, or with `new` also the name of one that is not kept yet."""
    if not (new and isinstance(value, str) and MAP_NEW_CASE_RE.fullmatch(value)):
        _match(at, value, MAP_CASE_ID_RE)


def _line(at: str, value: object) -> None:
    wire._line(at, value, wire.MAP_LINE_MAX)


def _feature(at: str, value: object) -> None:
    _match(at, value, MAP_FEATURE_ID_RE)


def _decision(at: str, value: object) -> None:
    wire._record_id(at, value, "decision")


def _said(at: str, goal: Mapping[str, Any], *, new: bool) -> None:
    """Each field of a goal, alone."""
    _line(f"{at}.title", goal["title"])
    _maybe(f"{at}.owner", goal["owner"], _line)
    _maybe(f"{at}.intent", goal["intent"], _words)
    for each, item in _items(f"{at}.cases", goal["cases"], most=MAP_GOAL_CASES_MAX):
        case = _fields(each, item, Case)
        _case_id(f"{each}.id", case["id"], new=new)
        _line(f"{each}.title", case["title"])
        _maybe(f"{each}.conditions", case["conditions"], _line)
    for each, item in _items(f"{at}.exclusions", goal["exclusions"], most=MAP_GOAL_EXCLUSIONS_MAX):
        exclusion = _fields(each, item, Exclusion)
        _line(f"{each}.title", exclusion["title"])
        _maybe(f"{each}.feature", exclusion["feature"], _feature)
        if exclusion["case"] is not None:
            _case_id(f"{each}.case", exclusion["case"], new=new)
            if exclusion["feature"] is not None:
                raise wire.MapInvalid(f"{each}.case", "is of a feature or of a case, or of neither")
    _maybe(f"{at}.revisit", goal["revisit"], _words)
    _links(f"{at}.features", goal["features"], _feature)
    for each, item in _items(f"{at}.plans", goal["plans"], most=MAP_GOAL_LINKS_MAX):
        link = _fields(each, item, PlanLink)
        _match(f"{each}.plan", link["plan"], wire._PLAN_KEY_RE)
        if link["step"] is not None:
            _match(f"{each}.step", link["step"], PLAN_ID)
    _CHECKS.distinct(f"{at}.plans", [f"{link['plan']}/{link['step'] or ''}" for link in goal["plans"]])
    _links(f"{at}.decisions", goal["decisions"], _decision)


def _links(at: str, value: object, check: Callable[[str, object], None]) -> None:
    for each, item in _items(at, value, most=MAP_GOAL_LINKS_MAX):
        check(each, item)
    _CHECKS.distinct(at, cast("list[str]", value))


def _says(at: str, value: object) -> None:
    _said(at, _fields(at, value, Says), new=True)


def _together(at: str, state: str, goal: Mapping[str, Any]) -> None:
    """What the parts of a goal may not say together."""
    cases, exclusions = goal["cases"], goal["exclusions"]
    ids = {case["id"] for case in cases}
    _CHECKS.distinct(f"{at}.cases", [case["id"] for case in cases])
    if len({(case["title"], case["conditions"]) for case in cases}) != len(cases):
        raise wire.MapInvalid(f"{at}.cases", "say two things when they are two")
    for number, exclusion in enumerate(exclusions):
        if exclusion["feature"] in goal["features"]:
            raise wire.MapInvalid(f"{at}.exclusions.{number}.feature", "is not one that the goal is about")
        if exclusion["case"] is not None and exclusion["case"] not in ids:
            raise wire.MapInvalid(f"{at}.exclusions.{number}.case", "is a case of this goal")
    for name in ("title", "feature", "case"):
        _CHECKS.distinct(f"{at}.exclusions", [each[name] for each in exclusions if each[name] is not None])
    if state == "active":
        if goal["intent"] is None:
            raise wire.MapInvalid(f"{at}.intent", "is there when a goal is active")
        if ids <= {each["case"] for each in exclusions}:
            raise wire.MapInvalid(f"{at}.cases", "have one to prove when a goal is active")


def _version(at: str, value: object) -> Goal:
    goal = _fields(at, value, Goal)
    _goal_id(f"{at}.id", goal["id"])
    _rev(f"{at}.rev", goal["rev"])
    _count(f"{at}.at", goal["at"])
    _one_of(f"{at}.act", goal["act"], tuple(act for act in MAP_GOAL_ACTS if act != "order"))
    _maybe(f"{at}.reason", goal["reason"], _words)
    _one_of(f"{at}.state", goal["state"], MAP_GOAL_STATES)
    _maybe(f"{at}.split_from", goal["split_from"], _goal_id)
    _said(at, goal, new=False)
    return cast(Goal, goal)


def _versions(at: str, value: object, most: int) -> list[Goal]:
    """Each version alone, and then what the parts of each say together: the browser's schema goes in that order too."""
    goals = [_version(each, item) for each, item in _items(at, value, most=most)]
    for number, goal in enumerate(goals):
        _together(f"{at}.{number}", goal["state"], goal)
        if goal["split_from"] == goal["id"]:
            raise wire.MapInvalid(f"{at}.{number}.split_from", "is another goal")
    return goals


def _order(at: str, value: object) -> Order:
    order = _fields(at, value, Order)
    _count(f"{at}.rev", order["rev"])
    _goal_ids(f"{at}.goals", order["goals"])
    return cast(Order, order)


# ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────────

_WRITES: Mapping[str, type] = MappingProxyType(
    {
        "create_goal": CreateRequest,
        "revise_goal": ReviseRequest,
        "split_goal": SplitRequest,
        "order_goals": OrderRequest,
        "undo_goals": UndoRequest,
    }
)


def check_goal_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _CHECKS.mapping(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_GOAL_OPS))
    if op == "goals":
        return _moment(at, _fields(at, said, GoalsRequest, optional=("rev", "known_at", "decision")))
    if op == "goal_history":
        asked = _fields(at, {"limit": wire.MAP_PAGE_DEFAULT, **said}, HistoryRequest, optional=("before",))
        _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
        _goal_id(f"{at}.goal", asked["goal"])
        _whole(f"{at}.limit", asked["limit"], 1, wire.MAP_PAGE_MAX)
        if "before" in asked:
            _rev(f"{at}.before", asked["before"])
        return asked
    asked = _fields(at, said, _WRITES[op])
    _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if "goal" in asked:
        _goal_id(f"{at}.goal", asked["goal"])
    if "if_rev" in asked:
        _rev(f"{at}.if_rev", asked["if_rev"])
    if "state" in asked:
        _one_of(f"{at}.state", asked["state"], MAP_GOALS_OPEN if op == "create_goal" else (*MAP_GOALS_OPEN, "ended"))
    if "reason" in asked:
        _maybe(f"{at}.reason", asked["reason"], _words)
    if "says" in asked:
        _says(f"{at}.says", asked["says"])
        _together(f"{at}.says", asked["state"], asked["says"])
        if asked["reason"] is None and asked["state"] in MAP_GOALS_REASONED:
            raise wire.MapInvalid(f"{at}.reason", "is there when a goal is set aside or ended")
    if "parts" in asked:
        _parts(f"{at}.parts", asked["parts"])
    if "goals" in asked:
        _goal_ids(f"{at}.goals", asked["goals"])
    return asked


def _moment(at: str, asked: dict[str, Any]) -> Mapping[str, Any]:
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    for name, check in (("rev", _count), ("known_at", _count), ("decision", _decision)):
        if name in asked:
            check(f"{at}.{name}", asked[name])
    if len(asked.keys() & {"rev", "known_at", "decision"}) > 1:
        raise wire.MapInvalid(f"{at}.rev", "is one moment at a time")
    return asked


def _parts(at: str, value: object) -> None:
    parts = []
    for each, item in _items(at, value, least=2, most=MAP_GOAL_PARTS_MAX):
        part = _fields(each, item, Part)
        _one_of(f"{each}.state", part["state"], ("draft", "active"))
        _says(f"{each}.says", part["says"])
        parts.append((each, part))
    for each, part in parts:
        _together(f"{each}.says", part["state"], part["says"])


# ── The replies ───────────────────────────────────────────────────────────────────────────────────────────────────


def check_goals_reply(value: object) -> GoalsReply:
    reply = _fields("reply", value, GoalsReply)
    wire.check_project(reply["project"], "reply.project")
    _count("reply.rev", reply["rev"])
    _maybe("reply.as_of", reply["as_of"], _count)
    if reply["last"] is not None:
        last = _fields("reply.last", reply["last"], Change)
        _rev("reply.last.rev", last["rev"])
        _count("reply.last.at", last["at"])
        _one_of("reply.last.act", last["act"], MAP_GOAL_ACTS)
        _maybe("reply.last.reason", last["reason"], _words)
        _goal_ids("reply.last.goals", last["goals"])
    order = _order("reply.order", reply["order"])
    goals = _versions("reply.goals", reply["goals"], MAP_GOALS_MAX)
    for at, item in _items("reply.conflicts", reply["conflicts"], most=MAP_GOALS_MAX * MAP_GOAL_EXCLUSIONS_MAX):
        conflict = _fields(at, item, Conflict)
        _feature(f"{at}.feature", conflict["feature"])
        _goal_ids(f"{at}.linked_by", conflict["linked_by"], least=1)
        _goal_ids(f"{at}.excluded_by", conflict["excluded_by"], least=1)
    _roadmap(cast(GoalsReply, reply), order, goals)
    return cast(GoalsReply, reply)


def _roadmap(reply: GoalsReply, order: Order, goals: list[Goal]) -> None:
    """What the parts of a reply may not say together."""
    last, ids = reply["last"], [goal["id"] for goal in goals]
    _CHECKS.distinct("reply.goals", ids)
    if (last is None) != (not goals):
        raise wire.MapInvalid("reply.last", "is there once a goal was written down")
    if last is not None and last["rev"] > reply["rev"]:
        raise wire.MapInvalid("reply.last.rev", "is not newer than the view")
    if last is not None and reply["as_of"] is not None and last["at"] > reply["as_of"]:
        raise wire.MapInvalid("reply.last.at", "is not newer than the view")
    newest = last["rev"] if last is not None else 0
    if order["rev"] > newest:
        raise wire.MapInvalid("reply.order.rev", "is not newer than the last change")
    opened = [goal["id"] for goal in goals if goal["state"] in MAP_GOALS_OPEN]
    if not order["goals"] == opened == ids[: len(opened)]:
        raise wire.MapInvalid("reply.order.goals", "are the open ones, and come first")
    for number, goal in enumerate(goals):
        if goal["rev"] > newest:
            raise wire.MapInvalid(f"reply.goals.{number}.rev", "is not newer than the last change")
        if number > len(opened) and goal["rev"] > goals[number - 1]["rev"]:
            raise wire.MapInvalid(f"reply.goals.{number}.rev", "comes with the last one first")
        if goal["split_from"] is not None and goal["split_from"] not in ids:
            raise wire.MapInvalid(f"reply.goals.{number}.split_from", "is a goal that there is")
    _CHECKS.distinct("reply.conflicts", [conflict["feature"] for conflict in reply["conflicts"]])
    for number, conflict in enumerate(reply["conflicts"]):
        linked, excluded = set(conflict["linked_by"]), set(conflict["excluded_by"])
        if not linked <= set(opened):
            raise wire.MapInvalid(f"reply.conflicts.{number}.linked_by", "are open")
        if not excluded <= set(opened) - linked:
            raise wire.MapInvalid(f"reply.conflicts.{number}.excluded_by", "are open, and others")


def check_history_reply(value: object) -> HistoryReply:
    reply = _fields("reply", value, HistoryReply)
    wire.check_project(reply["project"], "reply.project")
    _goal_id("reply.goal", reply["goal"])
    versions = _versions("reply.versions", reply["versions"], wire.MAP_PAGE_MAX)
    _maybe("reply.next_before", reply["next_before"], _rev)
    for number, version in enumerate(versions):
        if version["id"] != reply["goal"]:
            raise wire.MapInvalid(f"reply.versions.{number}.id", "is the goal that was asked for")
        if number and version["rev"] >= versions[number - 1]["rev"]:
            raise wire.MapInvalid(f"reply.versions.{number}.rev", "is newest first")
    if reply["next_before"] is not None and (not versions or versions[-1]["rev"] != reply["next_before"]):
        raise wire.MapInvalid("reply.next_before", "is the last of the page")
    return cast(HistoryReply, reply)


def check_receipt(value: object) -> Receipt:
    reply = _fields("reply", value, Receipt)
    wire._ok(reply)
    _rev("reply.rev", reply["rev"])
    goals = _versions("reply.goals", reply["goals"], MAP_GOALS_MAX)
    order = _order("reply.order", reply["order"])
    _CHECKS.boolean("reply.replayed", reply["replayed"])
    _CHECKS.distinct("reply.goals", [goal["id"] for goal in goals])
    if order["rev"] > reply["rev"]:
        raise wire.MapInvalid("reply.order.rev", "is not newer than the change")
    for number, goal in enumerate(goals):
        if goal["rev"] > reply["rev"]:
            raise wire.MapInvalid(f"reply.goals.{number}.rev", "is not newer than the change")
        if (goal["state"] in MAP_GOALS_OPEN) != (goal["id"] in order["goals"]):
            raise wire.MapInvalid("reply.order.goals", "are the open ones")
    return cast(Receipt, reply)


def check_goals_error(value: object) -> wire.ErrorReply:
    return wire.check_part_refusal(value, "goals", Current, _current)


def _current(at: str, current: Mapping[str, Any]) -> None:
    _maybe(f"{at}.goal", current["goal"], _goal_id)
    _count(f"{at}.rev", current["rev"])


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _goals(call: MapCall, asked: GoalsRequest) -> GoalsReply:
    store, project = call.rack.store, call.project.id
    as_of = asked.get("known_at")
    if "decision" in asked:
        as_of = _made_at(store.read_as_of(project), asked["decision"])
    view = store.read_as_of(project, known_at=as_of, rev=asked.get("rev"))
    roadmap = roadmap_of(view.own("goals"))
    call.check_on()
    last = roadmap.last
    return {
        "project": view.project,
        "rev": view.rev,
        "as_of": as_of,
        "last": None
        if last is None
        else {
            "rev": last.rev,
            "at": last.at,
            "act": last.said["act"],
            "reason": last.said["reason"],
            "goals": [goal["id"] for goal in roadmap.touched(last.rev)],
        },
        "order": _order_of(roadmap),
        "goals": roadmap.listed(),
        "conflicts": conflicts(roadmap),
    }


def _made_at(view: MapView, decision: str) -> int:
    """When a decision was made (module note)."""
    held = view.items([decision]).get(decision)
    if held is None:
        raise MapRefused("unknown_ref", NO_REF)
    made = held["effective_at"]
    if made is None or cast(wire.Decision, held)["state"] == "asked":
        raise MapRefused("bad_transition", NOT_MADE)
    return made


def _goal_history(call: MapCall, asked: HistoryRequest) -> HistoryReply:
    view = call.rack.store.read_as_of(call.project.id)
    versions = [goal for goal in reversed(roadmap_of(view.own("goals")).versions) if goal["id"] == asked["goal"]]
    call.check_on()
    if not versions:
        raise MapRefused("unknown_ref", NO_REF)
    left = [goal for goal in versions if "before" not in asked or goal["rev"] < asked["before"]]
    page = left[: asked["limit"]]
    return {
        "project": view.project,
        "goal": asked["goal"],
        "versions": page,
        "next_before": page[-1]["rev"] if len(left) > len(page) else None,
    }


def _create_goal(call: MapCall, asked: CreateRequest) -> Receipt:
    _check_links(call, [asked["says"]])
    return _receipt(
        _of(call).create_goal(asked["says"], asked["state"], asked["reason"], press=asked["press"], asked=asked),
    )


def _revise_goal(call: MapCall, asked: ReviseRequest) -> Receipt:
    _check_links(call, [asked["says"]])
    changed = _of(call).revise_goal(
        *(asked["goal"], asked["says"], asked["state"], asked["reason"]),
        if_rev=asked["if_rev"],
        press=asked["press"],
        asked=asked,
    )
    return _receipt(changed)


def _split_goal(call: MapCall, asked: SplitRequest) -> Receipt:
    _check_links(call, [part["says"] for part in asked["parts"]])
    changed = _of(call).split_goal(
        asked["goal"], asked["parts"], asked["reason"], if_rev=asked["if_rev"], press=asked["press"], asked=asked
    )
    return _receipt(changed)


def _order_goals(call: MapCall, asked: OrderRequest) -> Receipt:
    return _receipt(_of(call).order_goals(asked["goals"], if_rev=asked["if_rev"], press=asked["press"], asked=asked))


def _undo_goals(call: MapCall, asked: UndoRequest) -> Receipt:
    return _receipt(_of(call).undo_goals(if_rev=asked["if_rev"], press=asked["press"], asked=asked))


def _of(call: MapCall) -> Goals:
    return Goals(call.rack.store, call.project.id)


def _receipt(changed: Changed) -> Receipt:
    return {
        "ok": True,
        "rev": changed.rev,
        "goals": changed.goals,
        "order": _order_of(changed.roadmap),
        "replayed": changed.replayed,
    }


def _order_of(roadmap: Roadmap) -> Order:
    return {"rev": roadmap.order_rev, "goals": roadmap.order}


def _check_links(call: MapCall, goals: Sequence[Says]) -> None:
    """Refuse a link to what is not the project's (module note). One that a goal of the project had before is not asked about again."""
    store, project = call.rack.store, call.project.id
    view = store.read_as_of(project)
    had = _linked(roadmap_of(view.own("goals")).versions)
    now = _linked(goals)
    features, decisions, plans = now[0] - had[0], now[1] - had[1], now[2] - had[2]
    if features - slots_of(store, project).keys() or decisions - view.items(decisions).keys():
        raise MapRefused("unknown_ref", NO_REF)
    for plan in {plan for plan, _step in plans}:
        call.check_on()
        held = call.rack.plans.get(plan)
        home = store.project_at(held["directory"]) if held is not None else None
        steps = {step["id"] for step in held["plan"]["steps"]} if held is not None else set()
        if home is None or home.id != project or {step for key, step in plans if key == plan} - steps - {None}:
            raise MapRefused("unknown_ref", "this project has no such plan, or the plan has no such step")


def _linked(goals: Sequence[Says | Goal]) -> tuple[set[str], set[str], set[tuple[str, str | None]]]:
    """The features, the decisions and the plans that these goals name."""
    return (
        {
            *(feature for goal in goals for feature in goal["features"]),
            *(each["feature"] for goal in goals for each in goal["exclusions"] if each["feature"] is not None),
        },
        {decision for goal in goals for decision in goal["decisions"]},
        {(link["plan"], link["step"]) for goal in goals for link in goal["plans"]},
    )


_ANSWERS: Mapping[str, tuple[Callable[[MapCall, Any], object], Callable[[object], object]]] = MappingProxyType(
    {
        "goals": (_goals, check_goals_reply),
        "goal_history": (_goal_history, check_history_reply),
        "create_goal": (_create_goal, check_receipt),
        "revise_goal": (_revise_goal, check_receipt),
        "split_goal": (_split_goal, check_receipt),
        "order_goals": (_order_goals, check_receipt),
        "undo_goals": (_undo_goals, check_receipt),
    }
)
OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(MAP_GOAL_OPS[name], check_goal_request, for_no_session(answer, NOT_A_SESSION), check)
        for name, (answer, check) in _ANSWERS.items()
    }
)
