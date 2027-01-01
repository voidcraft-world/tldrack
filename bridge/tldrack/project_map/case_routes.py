"""The cases of a goal with what shows each: the ops, what answers them, and the checks of both.

THE WIRE is `schemas/src/map-cases.ts`, which owns every shape and what a page may send: see the notes there. This is its Python twin.
`schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-cases.json`. What a case comes to
and when a record counts for it: owned by `coverage.py`, see the note there.

THE OPERATOR'S ALONE, TO READ TOO, as the goals are (`goal_routes.py`): each op needs the decision secret, and one that names a pane is a
session's. So no session learns which cases there are, which of them nothing shows, or what the operator made of its work.

A CHECK OF A REPLY COUNTS AGAIN. What a case comes to, and each number of it, is worked out of the records beside it in both languages.

THE REVISION OF THE GOAL IS IN THE REQUEST of what opens or reads one case, so that nobody reads a record against words that they did not see.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import FINDING_ID_RE, FINDING_SUBMISSION_ID_RE, is_link
from tldrack.project_map import goal_routes, wire
from tldrack.project_map.coverage import (
    MAP_CASE_GROUPS,
    MAP_CASE_KINDS,
    MAP_CASE_NEAR,
    MAP_CASE_READ_MAX,
    MAP_CASE_STALE,
    MAP_CASE_STATES,
    MAP_CASE_VERDICTS,
    Board,
    CaseRow,
    CaseWords,
    Found,
    Reading,
    board_of,
    kind_of,
    read_case,
    tally_of,
)
from tldrack.project_map.direction_routes import MAP_EVIDENCE_STANDINGS
from tldrack.project_map.goals import MAP_GOALS_MAX, MAP_GOALS_OPEN, Case, Goal, roadmap_of
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.reads import have_refs
from tldrack.project_map.run_sources import NOT_CHECKED
from tldrack.project_map.store import MapRefused
from tldrack.review_wire import REVIEW_ID_RE
from tldrack.wire_checks import Checks, NotRequired

#: Records that were not read against a case, as far as one reply shows them. It says how many more there are.
MAP_CASE_NEAR_MAX = 50
MAP_CASE_OPS: Mapping[str, str] = MappingProxyType({"cases_at": "operator", "case_evidence": "operator", "read_case": "operator"})
#: One thing that a review looked at, as `history_sources.py` names it.
MAP_REVIEWED_RE = re.compile(r"review-[0-9a-f]{12}")
NOT_A_SESSION = "what shows the goals of a project is the operator's alone: no session reads it, or reads a record against a case"


class CasesRequest(TypedDict):
    op: str
    project: str
    goal: NotRequired[str]
    known_at: NotRequired[int]


class EvidenceRequest(TypedDict):
    op: str
    project: str
    goal: str
    goal_rev: int
    case: str
    known_at: NotRequired[int]


class ReadRequest(TypedDict):
    op: str
    press: str
    project: str
    goal: str
    goal_rev: int
    case: str
    ref: str
    if_read: int
    verdict: str | None
    reason: str | None
    conditions: str | None


class CaseArea(TypedDict):
    kind: str
    state: str
    reason: str | None


class GoalRow(TypedDict):
    id: str
    rev: int
    title: str
    state: str
    of: int
    tally: dict[str, int]


class CaseEvidence(TypedDict):
    ref: str
    kind: str
    group: str
    near: list[str]
    title: str | None
    state: str | None
    said: str | None
    limits: str | None
    scope: wire.Scope | None
    actor: Mapping[str, str] | None
    effective_at: int | None
    observed_at: int | None
    standing: str
    coverage: wire.Coverage
    source: str | None
    owner: str | None
    link: str | None
    reading: Reading | None


class CasesReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    read_at: int
    as_of: int | None
    goals: list[GoalRow]
    goal: str | None
    cases: list[CaseRow]
    coverage: list[CaseArea]


class EvidenceReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    read_at: int
    as_of: int | None
    goal: str
    goal_rev: int
    case: CaseRow
    evidence: list[CaseEvidence]
    more: int
    coverage: list[CaseArea]


class Receipt(TypedDict):
    ok: bool
    rev: int
    case: str
    ref: str
    replayed: bool


class Current(TypedDict):
    kind: str
    goal: str
    goal_rev: int
    read: int


_CHECKS = Checks(wire.MapInvalid)
_fields, _items, _match, _one_of = _CHECKS.fields, _CHECKS.items, _CHECKS.match, _CHECKS.one_of
_count, _rev, _words, _maybe = wire._count, wire._rev, wire._words, wire._maybe
_goal_id, _line = goal_routes._goal_id, goal_routes._line


# ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────────


def check_case_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _CHECKS.mapping(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_CASE_OPS))
    if op == "cases_at":
        asked = _fields(at, said, CasesRequest, optional=("goal", "known_at"))
    elif op == "case_evidence":
        asked = _fields(at, said, EvidenceRequest, optional=("known_at",))
    else:
        asked = _fields(at, said, ReadRequest)
        _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if "goal" in asked:
        _goal_id(f"{at}.goal", asked["goal"])
    if "case" in asked:
        _rev(f"{at}.goal_rev", asked["goal_rev"])
        _case_id(f"{at}.case", asked["case"])
    if "known_at" in asked:
        _count(f"{at}.known_at", asked["known_at"])
    if "ref" in asked:
        _reading_asked(at, asked)
    return asked


def _reading_asked(at: str, asked: Mapping[str, Any]) -> None:
    _ref(f"{at}.ref", asked["ref"])
    _count(f"{at}.if_read", asked["if_read"])
    _maybe(f"{at}.verdict", asked["verdict"], lambda where, said: _one_of(where, said, MAP_CASE_VERDICTS))
    for name in ("reason", "conditions"):
        _maybe(f"{at}.{name}", asked[name], _line)
    if (asked["verdict"] is None) != (asked["reason"] is None):
        raise wire.MapInvalid(f"{at}.reason", "says why a record is read so, and goes with the reading that is taken back")
    if asked["verdict"] is None and asked["conditions"] is not None:
        raise wire.MapInvalid(f"{at}.conditions", "are of a reading")


def _case_id(at: str, value: object) -> None:
    _match(at, value, goal_routes.MAP_CASE_ID_RE)


def _ref(at: str, value: object) -> None:
    """The id of a result, of a finding, or of one thing that a review looked at."""
    kind = kind_of(value) if isinstance(value, str) else None
    if kind == "result":
        wire._record_id(at, value, "result")
    else:
        _match(at, value, FINDING_ID_RE if kind == "finding" else MAP_REVIEWED_RE)


# ── The replies ───────────────────────────────────────────────────────────────────────────────────────────────────


def _about(reply: Mapping[str, Any]) -> None:
    """What both reads open with."""
    wire.check_project(reply["project"], "reply.project")
    for name in ("rev", "read_at"):
        _count(f"reply.{name}", reply[name])
    _maybe("reply.as_of", reply["as_of"], _count)
    areas = _items("reply.coverage", reply["coverage"], most=len(MAP_CASE_KINDS))
    for at, area in areas:
        _one_of(f"{at}.kind", _fields(at, area, CaseArea)["kind"], MAP_CASE_KINDS)
        wire._explained(at, area)
    if [area["kind"] for _at, area in areas] != list(MAP_CASE_KINDS):
        raise wire.MapInvalid("reply.coverage", "has each kind once, in their order")


def _counts(at: str, value: object, names: Sequence[str]) -> dict[str, int]:
    counts = _CHECKS.mapping(at, value)
    _CHECKS.only(at, counts, names)
    for name in names:
        _count(f"{at}.{name}", counts.get(name))
    return counts


def _case(at: str, value: object) -> CaseRow:
    row = _fields(at, value, CaseRow)
    _case_id(f"{at}.id", row["id"])
    _line(f"{at}.title", row["title"])
    _maybe(f"{at}.conditions", row["conditions"], _line)
    _one_of(f"{at}.state", row["state"], MAP_CASE_STATES)
    _maybe(f"{at}.excluded", row["excluded"], _line)
    counts = _counts(f"{at}.counts", row["counts"], MAP_CASE_GROUPS)
    _count(f"{at}.stale", row["stale"])
    _CHECKS.boolean(f"{at}.conflicting", row["conflicting"])
    return cast(CaseRow, {**row, "counts": counts})


def _adds_up(at: str, row: CaseRow) -> None:
    """What the parts of a case may not say together, as far as they say it without the records."""
    counts, stale = row["counts"], row["stale"]
    if stale > counts["supports"] + counts["contradicts"]:
        raise wire.MapInvalid(f"{at}.stale", "is of what is for the case or against it")
    if row["excluded"] is not None:
        can = ("excluded",)
    elif counts["contradicts"]:
        can = ("contradicted",)
    elif counts["supports"] > stale:
        can = ("supported",)
    else:
        can = ("unmeasured", "unavailable") if counts["unavailable"] else ("unmeasured",)
    if row["state"] not in can:
        raise wire.MapInvalid(f"{at}.state", "is what its records come to")
    if row["conflicting"] and counts["supports"] + counts["contradicts"] + counts["unavailable"] < 2:
        raise wire.MapInvalid(f"{at}.conflicting", "takes two records")


def check_cases_reply(value: object) -> CasesReply:
    reply = _fields("reply", value, CasesReply)
    _about(reply)
    goals = []
    for at, item in _items("reply.goals", reply["goals"], most=MAP_GOALS_MAX):
        goal = _fields(at, item, GoalRow)
        _goal_id(f"{at}.id", goal["id"])
        _rev(f"{at}.rev", goal["rev"])
        _line(f"{at}.title", goal["title"])
        _one_of(f"{at}.state", goal["state"], goal_routes.MAP_GOAL_STATES)
        _count(f"{at}.of", goal["of"])
        _counts(f"{at}.tally", goal["tally"], MAP_CASE_STATES)
        goals.append(goal)
    _maybe("reply.goal", reply["goal"], _goal_id)
    cases = [_case(at, item) for at, item in _items("reply.cases", reply["cases"], most=goal_routes.MAP_GOAL_CASES_MAX)]
    _CHECKS.distinct("reply.goals", [goal["id"] for goal in goals])
    for place, goal in enumerate(goals):
        if goal["rev"] > reply["rev"]:
            raise wire.MapInvalid(f"reply.goals.{place}.rev", "is not newer than the view")
        if goal["of"] != sum(goal["tally"].values()) - goal["tally"]["excluded"]:
            raise wire.MapInvalid(f"reply.goals.{place}.of", "is every case that the goal asks proof of")
    shown = next((goal for goal in goals if goal["id"] == reply["goal"]), None)
    if (shown is None) != (not goals):
        raise wire.MapInvalid("reply.goal", "is one of the goals, once there is one")
    _CHECKS.distinct("reply.cases", [case["id"] for case in cases])
    for place, case in enumerate(cases):
        _adds_up(f"reply.cases.{place}", case)
    if tally_of(cases) != (shown["tally"] if shown is not None else tally_of([])):
        raise wire.MapInvalid("reply.cases", "are those that the goal counts")
    return cast(CasesReply, reply)


def check_evidence_reply(value: object) -> EvidenceReply:
    reply = _fields("reply", value, EvidenceReply)
    _about(reply)
    _goal_id("reply.goal", reply["goal"])
    _rev("reply.goal_rev", reply["goal_rev"])
    case = _case("reply.case", reply["case"])
    most = MAP_CASE_READ_MAX + MAP_CASE_NEAR_MAX
    evidence = [_evidence(at, item) for at, item in _items("reply.evidence", reply["evidence"], most=most)]
    _count("reply.more", reply["more"])
    if reply["goal_rev"] > reply["rev"]:
        raise wire.MapInvalid("reply.goal_rev", "is not newer than the view")
    _adds_up("reply.case", case)
    _CHECKS.distinct("reply.evidence", [each["ref"] for each in evidence])
    groups = [each["group"] for each in evidence]
    for group in MAP_CASE_GROUPS:
        cut = reply["more"] if group in ("unavailable", "unread") else 0
        if not 0 <= case["counts"][group] - groups.count(group) <= cut:
            raise wire.MapInvalid(f"reply.case.counts.{group}", "counts the records of its group")
    if sum(case["counts"].values()) != len(evidence) + reply["more"]:
        raise wire.MapInvalid("reply.more", "is how many are left out")
    held = [each for each in evidence if each["reading"] is not None]
    readings = [(each["group"], cast(Reading, each["reading"])) for each in held]
    if case["stale"] != sum(group in ("supports", "contradicts") and bool(reading["stale"]) for group, reading in readings):
        raise wire.MapInvalid("reply.case.stale", "counts the stale ones")
    verdicts = {reading["verdict"] for _group, reading in readings}
    if case["conflicting"] != (verdicts >= {"supports", "contradicts"}):
        raise wire.MapInvalid("reply.case.conflicting", "is one for the case and one against it")
    gone = any(group == "unavailable" and reading["verdict"] != "elsewhere" for group, reading in readings)
    if case["state"] in ("unmeasured", "unavailable") and (case["state"] == "unavailable") != gone:
        raise wire.MapInvalid("reply.case.state", "is what its records come to")
    for place, (_group, reading) in enumerate(readings):
        if reading["rev"] > reply["rev"] or (place and reading["rev"] >= readings[place - 1][1]["rev"]):
            raise wire.MapInvalid(f"reply.evidence.{place}.reading.rev", "is the last one first, and not newer than the view")
    if any(each["reading"] is None for each in evidence[: len(held)]):
        raise wire.MapInvalid("reply.evidence", "has what was read first")
    return cast(EvidenceReply, reply)


def _evidence(at: str, value: object) -> CaseEvidence:
    row = _fields(at, value, CaseEvidence)
    _ref(f"{at}.ref", row["ref"])
    _one_of(f"{at}.kind", row["kind"], MAP_CASE_KINDS)
    _one_of(f"{at}.group", row["group"], MAP_CASE_GROUPS)
    for where, why in _items(f"{at}.near", row["near"], most=len(MAP_CASE_NEAR)):
        _one_of(where, why, MAP_CASE_NEAR)
    for name in ("title", "state"):
        _maybe(f"{at}.{name}", row[name], _line)
    for name in ("said", "limits"):
        _maybe(f"{at}.{name}", row[name], _words)
    _maybe(f"{at}.scope", row["scope"], wire._scope)
    _maybe(f"{at}.actor", row["actor"], wire._actor)
    for name in ("effective_at", "observed_at"):
        _maybe(f"{at}.{name}", row[name], _count)
    _one_of(f"{at}.standing", row["standing"], MAP_EVIDENCE_STANDINGS)
    wire._coverage(f"{at}.coverage", row["coverage"])
    if row["source"] is not None:
        _match(f"{at}.source", row["source"], wire.MAP_SOURCE_ID_RE)
    if row["owner"] is not None:
        _match(f"{at}.owner", row["owner"], FINDING_ID_RE if kind_of(str(row["owner"])) == "finding" else REVIEW_ID_RE)
    if row["link"] is not None and not is_link(row["link"]):
        raise wire.MapInvalid(f"{at}.link", "is a plain https link")
    _maybe(f"{at}.reading", row["reading"], _reading)
    _CHECKS.distinct(f"{at}.near", row["near"])
    _stands(at, row)
    return cast(CaseEvidence, row)


def _reading(at: str, value: object) -> None:
    reading = _fields(at, value, Reading)
    _rev(f"{at}.rev", reading["rev"])
    _count(f"{at}.at", reading["at"])
    _one_of(f"{at}.verdict", reading["verdict"], MAP_CASE_VERDICTS)
    _line(f"{at}.reason", reading["reason"])
    _maybe(f"{at}.conditions", reading["conditions"], _line)
    words = _fields(f"{at}.case", reading["case"], CaseWords)
    _line(f"{at}.case.title", words["title"])
    _maybe(f"{at}.case.conditions", words["conditions"], _line)
    for where, why in _items(f"{at}.stale", reading["stale"], most=len(MAP_CASE_STALE)):
        _one_of(where, why, MAP_CASE_STALE)
    _CHECKS.distinct(f"{at}.stale", reading["stale"])


def _stands(at: str, row: Mapping[str, Any]) -> None:
    """What the parts of one record may not say together."""
    if row["kind"] != kind_of(row["ref"]):
        raise wire.MapInvalid(f"{at}.kind", "is that of its id")
    lost = row["coverage"]["state"] == "unavailable" or row["coverage"]["reason"] == "removed"
    reading = row["reading"]
    if row["group"] != ("unavailable" if lost else reading["verdict"] if reading is not None else "unread"):
        raise wire.MapInvalid(f"{at}.group", "is what was made of it, when it can be read")
    if reading is None and not row["near"]:
        raise wire.MapInvalid(f"{at}.near", "says why it is here when nobody read it")
    if row["title"] is None and not lost:
        raise wire.MapInvalid(f"{at}.title", "is there when it can be read")
    if row["owner"] is not None and row["kind"] != {"finding": "finding", "audit": "review"}[kind_of(row["owner"])]:
        raise wire.MapInvalid(f"{at}.owner", "is of its kind")


def check_receipt(value: object) -> Receipt:
    reply = _fields("reply", value, Receipt)
    wire._ok(reply)
    _rev("reply.rev", reply["rev"])
    _case_id("reply.case", reply["case"])
    _ref("reply.ref", reply["ref"])
    _CHECKS.boolean("reply.replayed", reply["replayed"])
    return cast(Receipt, reply)


def check_cases_error(value: object) -> wire.ErrorReply:
    return wire.check_part_refusal(value, "cases", Current, _current)


def _current(at: str, current: Mapping[str, Any]) -> None:
    _goal_id(f"{at}.goal", current["goal"])
    _rev(f"{at}.goal_rev", current["goal_rev"])
    _count(f"{at}.read", current["read"])


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _cases_at(call: MapCall, asked: CasesRequest) -> CasesReply:
    known_at = asked.get("known_at")
    view = call.rack.store.read_as_of(call.project.id, known_at=known_at)
    if not roadmap_of(view.own("goals")).goals:  # so nothing else of the project is opened for it
        if "goal" in asked:
            raise MapRefused("unknown_ref", "this project has no such goal")
        areas = [CaseArea(kind=kind, **NOT_CHECKED) for kind in MAP_CASE_KINDS]
        call.check_on()
        return {
            **_opens(view.project, view.rev, view.read_at, known_at),
            "goals": [],
            "goal": None,
            "cases": [],
            "coverage": areas,
        }
    board = board_of(call, known_at)
    roadmap = board.roadmap
    listed = [roadmap.goals[each] for each in roadmap.order]
    chosen = board.goal(asked["goal"]) if "goal" in asked else _first(listed or roadmap.listed())
    if chosen not in listed:  # one that is over is shown when it is asked for
        listed.append(chosen)
    reply: CasesReply = {
        **_opens(board.view.project, board.view.rev, board.view.read_at, known_at),
        "goals": [_goal_row(board, goal) for goal in listed],
        "goal": chosen["id"],
        "cases": board.cases_at(chosen),
        "coverage": _areas(board),
    }
    call.check_on()
    return reply


def _first(goals: Sequence[Goal]) -> Goal:
    """What the project is for now, or else whatever goal comes first."""
    return next((goal for goal in goals if goal["state"] == MAP_GOALS_OPEN[1]), goals[0])


def _opens(project: wire.ProjectRef, rev: int, read_at: int, known_at: int | None) -> Any:
    return {"project": project, "rev": rev, "read_at": read_at, "as_of": known_at}


def _areas(board: Board) -> list[CaseArea]:
    return [CaseArea(kind=kind, **board.coverage[kind]) for kind in MAP_CASE_KINDS]


def _goal_row(board: Board, goal: Goal) -> GoalRow:
    tally = board.states_at(goal)
    return {
        "id": goal["id"],
        "rev": goal["rev"],
        "title": goal["title"],
        "state": goal["state"],
        "of": len(goal["cases"]) - tally["excluded"],
        "tally": tally,
    }


def _case_evidence(call: MapCall, asked: EvidenceRequest) -> EvidenceReply:
    known_at = asked.get("known_at")
    board = board_of(call, known_at)
    goal, case = _case_of(board, asked)
    found = board.case_evidence(goal, case)
    read = sum(each.reading is not None for each in found)
    shown = found[: read + MAP_CASE_NEAR_MAX]
    reply: EvidenceReply = {
        **_opens(board.view.project, board.view.rev, board.view.read_at, known_at),
        "goal": goal["id"],
        "goal_rev": goal["rev"],
        "case": board.row(goal, case, found),
        "evidence": [_shown(each) for each in shown],
        "more": len(found) - len(shown),
        "coverage": _areas(board),
    }
    call.check_on()
    return reply


def _case_of(board: Board, asked: EvidenceRequest | ReadRequest) -> tuple[Goal, Case]:
    """The goal and the case that a request names, when the goal still is what was seen."""
    goal = board.goal(asked["goal"])
    case = next((each for each in goal["cases"] if each["id"] == asked["case"]), None)
    if goal["rev"] != asked["goal_rev"]:
        reading = board.readings.get(asked["case"], {}).get(asked["ref"]) if "ref" in asked else None
        current = {
            "kind": "cases",
            "goal": goal["id"],
            "goal_rev": goal["rev"],
            "read": reading.rev if reading is not None else 0,
        }
        raise MapRefused("stale_rev", "this goal is not at that revision", current)
    if case is None:
        raise MapRefused("unknown_ref", "this goal has no such case")
    return goal, case


def _shown(found: Found) -> CaseEvidence:
    item = found.item
    return {
        "ref": item.ref,
        "kind": item.kind,
        "group": found.group,
        "near": list(found.near),
        "title": item.title,
        "state": item.state,
        "said": item.said,
        "limits": item.limits,
        "scope": item.scope,
        "actor": item.actor,
        "effective_at": item.effective_at,
        "observed_at": item.observed_at,
        "standing": item.standing,
        "coverage": item.coverage,
        "source": item.source,
        "owner": item.owner,
        "link": item.link,
        "reading": found.reading,
    }


def _read_case(call: MapCall, asked: ReadRequest) -> Receipt:
    ref = asked["ref"]
    if asked["verdict"] is not None and kind_of(ref) == "result":
        have_refs(call, [ref])
    board = board_of(call)
    goal, case = _case_of(board, asked)
    said = {name: asked[name] for name in ("verdict", "reason", "conditions")}  # type: ignore[literal-required]
    rev, replayed = read_case(
        call, board, goal=goal, case=case, ref=ref, said=said, if_read=asked["if_read"], press=asked["press"], asked=asked
    )
    return {"ok": True, "rev": rev, "case": case["id"], "ref": ref, "replayed": replayed}


_ANSWERS: Mapping[str, tuple[Callable[[MapCall, Any], object], Callable[[object], object]]] = MappingProxyType(
    {
        "cases_at": (_cases_at, check_cases_reply),
        "case_evidence": (_case_evidence, check_evidence_reply),
        "read_case": (_read_case, check_receipt),
    }
)
OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(MAP_CASE_OPS[name], check_case_request, for_no_session(answer, NOT_A_SESSION), check)
        for name, (answer, check) in _ANSWERS.items()
    }
)
