"""The closed branches of a project that are worth another look: the ops, what answers them, and the checks of both.

THE WIRE is `schemas/src/map-revisit.ts`, which owns every shape and what a page may send: see the notes there. This is its Python twin.
`schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-revisit.json`. Which branch, why
now, and what a dismissal is of: owned by `revisit.py`, see the note there. Where a notice comes unasked: `question_routes.py`.

THE OPERATOR'S ALONE, TO READ TOO, as the goals and their cases are (`case_routes.py`): each op needs the decision secret, and one that names a
pane is a session's. So no session learns that a decision is in doubt, or what the operator thinks of it.

`revisits` IS THE WHOLE LIST, for a press that asks for it. It takes no slot of a day and keeps nothing. `dismiss_revisit` names the notice by its
`key`, so that nobody dismisses evidence that they did not see. Neither opens a branch again: that is `decide` (`idea_routes.py`), or the inbox.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import FINDING_ID_RE, FINDING_SUBMISSION_ID_RE
from tldrack.project_map import case_routes, goal_routes, revisit, wire
from tldrack.project_map.coverage import MAP_CASE_KINDS, MAP_CASE_STALE, kind_of
from tldrack.project_map.digest_routes import MAP_DAY_RE
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.revisit import (
    MAP_REVISIT_CHECKS,
    MAP_REVISIT_COST,
    MAP_REVISIT_FRESH,
    MAP_REVISIT_PARTS_MAX,
    MAP_REVISIT_PATHS,
    MAP_REVISIT_RELEVANCE,
    MAP_REVISIT_STATES,
    MAP_REVISIT_TURNS,
    Notice,
    dismiss,
    revisit_candidates,
)
from tldrack.review_wire import REVIEW_ID_RE
from tldrack.wire_checks import Checks

MAP_REVISIT_OPS: Mapping[str, str] = MappingProxyType({"revisits": "operator", "dismiss_revisit": "operator"})
#: Notices of one reply. It says how many more there are.
MAP_REVISITS_MAX = 50
#: What a case is that a notice names as missing.
MAP_REVISIT_MISSING = ("contradicted", "unmeasured", "unavailable")
NOT_A_SESSION = "what the operator might decide anew is the operator's alone: no session reads it or dismisses it"

_CHECKS = Checks(wire.MapInvalid)
_goal_id, _line, _maybe, _words = goal_routes._goal_id, goal_routes._line, wire._maybe, wire._words
_count, _rev = wire._count, wire._rev
_match, _one_of, _fields, _items = _CHECKS.match, _CHECKS.one_of, _CHECKS.fields, _CHECKS.items


class RevisitsRequest(TypedDict):
    op: str
    project: str


class DismissRequest(TypedDict):
    op: str
    press: str
    project: str
    branch: str
    key: str
    dismissed: bool


class RevisitsReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    read_at: int
    notices: list[Notice]
    more: int
    unavailable: int


class Receipt(TypedDict):
    ok: bool
    rev: int
    branch: str
    dismissed: bool
    replayed: bool


# ── The checks ────────────────────────────────────────────────────────────────────────────────────────────────────


def check_revisit_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _CHECKS.mapping(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_REVISIT_OPS))
    asked = _fields(at, said, RevisitsRequest if op == "revisits" else DismissRequest)
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if op == "dismiss_revisit":
        _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
        _branch_id(f"{at}.branch", asked["branch"])
        _match(f"{at}.key", asked["key"], wire.MAP_DIGEST_RE)
        _CHECKS.boolean(f"{at}.dismissed", asked["dismissed"])
    return asked


def _branch_id(at: str, value: object) -> None:
    kind = value.partition("-")[0] if isinstance(value, str) else ""
    wire._record_id(at, value, kind if kind in MAP_REVISIT_STATES else "idea")


def check_revisits_reply(value: object) -> RevisitsReply:
    reply = _fields("reply", value, RevisitsReply)
    wire.check_project(reply["project"], "reply.project")
    for name in ("rev", "read_at", "more", "unavailable"):
        _count(f"reply.{name}", reply[name])
    notices = [check_notice(at, item) for at, item in _items("reply.notices", reply["notices"], most=MAP_REVISITS_MAX)]
    _CHECKS.distinct("reply.notices", [each["branch"]["id"] for each in notices])
    for place, notice in enumerate(notices):
        if notice["branch"]["rev"] > reply["rev"]:
            raise wire.MapInvalid(f"reply.notices.{place}.branch.rev", "is not newer than the view")
        if place and notices[place - 1]["dismissed"] and not notice["dismissed"]:
            raise wire.MapInvalid("reply.notices", "have the dismissed ones last")
    return cast(RevisitsReply, reply)


def check_notice(at: str, value: object) -> Notice:
    notice = _fields(at, value, Notice)
    _match(f"{at}.key", notice["key"], wire.MAP_DIGEST_RE)
    branch = _fields(f"{at}.branch", notice["branch"], revisit.RevisitBranch)
    _stated(f"{at}.branch", branch)
    for name in ("answer", "reason", "revisit"):
        _maybe(f"{at}.branch.{name}", branch[name], _words)
    _rev(f"{at}.branch.rev", branch["rev"])
    _count(f"{at}.branch.at", branch["at"])
    also = _items(f"{at}.also", notice["also"], most=MAP_REVISIT_PARTS_MAX)
    for place, other in also:
        _stated(place, _fields(place, other, revisit.OtherBranch))
    for place, goal in _items(f"{at}.goals", notice["goals"], least=1, most=goal_routes.MAP_GOALS_MAX):
        said = _fields(place, goal, revisit.RevisitGoal)
        _goal_id(f"{place}.id", said["id"])
        _rev(f"{place}.rev", said["rev"])
        _line(f"{place}.title", said["title"])
    facts = [_fact(place, fact) for place, fact in _items(f"{at}.facts", notice["facts"], least=1, most=MAP_REVISIT_PARTS_MAX)]
    missing = _items(f"{at}.missing", notice["missing"], most=MAP_REVISIT_PARTS_MAX)
    for place, case in missing:
        _missing(place, case)
    more = _fields(f"{at}.more", notice["more"], revisit.More)
    for name in ("also", "facts", "missing"):
        _count(f"{at}.more.{name}", more[name])
        if more[name] and len(notice[name]) < MAP_REVISIT_PARTS_MAX:
            raise wire.MapInvalid(f"{at}.more.{name}", "is how many found no room")
    check = _fields(f"{at}.check", notice["check"], revisit.RevisitCheck)
    _one_of(f"{at}.check.kind", check["kind"], MAP_REVISIT_CHECKS)
    _maybe(f"{at}.check.text", check["text"], _words)
    _one_of(f"{at}.turn", notice["turn"], MAP_REVISIT_TURNS)
    order = _fields(f"{at}.order", notice["order"], revisit.RevisitOrder)
    _one_of(f"{at}.order.relevance", order["relevance"], MAP_REVISIT_RELEVANCE)
    _one_of(f"{at}.order.fresh", order["fresh"], MAP_REVISIT_FRESH)
    _one_of(f"{at}.order.cost", order["cost"], MAP_REVISIT_COST)
    _CHECKS.boolean(f"{at}.dismissed", notice["dismissed"])
    _maybe(f"{at}.shown_on", notice["shown_on"], _day)
    _CHECKS.distinct(f"{at}.also", [branch["id"], *(other["id"] for _place, other in also)])
    _CHECKS.distinct(f"{at}.facts", [fact["ref"] for fact in facts])
    _CHECKS.distinct(f"{at}.missing", [case["case"] for _place, case in missing])
    _stands(at, notice)
    return cast(Notice, notice)


def _stands(at: str, notice: Mapping[str, Any]) -> None:
    """What the parts of a notice may not say together."""
    branch, check, facts = notice["branch"], notice["check"], notice["facts"]
    if check["ref"] != (branch["id"] if check["kind"] == "test" else facts[0]["ref"]):
        raise wire.MapInvalid(f"{at}.check.ref", "is the first fact, or the idea whose test it is")
    if check["text"] is None and check["kind"] != "weakest":
        raise wire.MapInvalid(f"{at}.check.text", "is there when somebody wrote the check down")
    if (notice["turn"] == "replace") != (branch["kind"] == "decision"):
        raise wire.MapInvalid(f"{at}.turn", "is what can be done with a branch of its kind")
    if notice["order"]["cost"] != {"compare": "read", "weakest": "unknown"}.get(check["kind"], "stated"):
        raise wire.MapInvalid(f"{at}.order.cost", "is that of the check")
    if facts[0]["known"] != notice["dismissed"]:
        raise wire.MapInvalid(f"{at}.dismissed", "is so when nothing in it is new, and what is new comes first")
    if (branch["kind"] == "decision") != (branch["answer"] is not None):
        raise wire.MapInvalid(f"{at}.branch.answer", "is that of a decision")


def _stated(at: str, branch: Mapping[str, Any]) -> None:
    _one_of(f"{at}.kind", branch["kind"], tuple(MAP_REVISIT_STATES))
    wire._record_id(f"{at}.id", branch["id"], branch["kind"])
    _one_of(f"{at}.state", branch["state"], MAP_REVISIT_STATES[branch["kind"]])
    _line(f"{at}.title", branch["title"])


def _fact(at: str, value: object) -> Mapping[str, Any]:
    fact = _fields(at, value, revisit.RevisitFact)
    case_routes._ref(f"{at}.ref", fact["ref"])
    _one_of(f"{at}.kind", fact["kind"], MAP_CASE_KINDS)
    _line(f"{at}.title", fact["title"])
    for name in ("said", "conditions"):
        _maybe(f"{at}.{name}", fact[name], _words)
    _maybe(f"{at}.revision", fact["revision"], _line)
    for name in ("at", "repeats"):
        _count(f"{at}.{name}", fact[name])
    for where, why in _items(f"{at}.stale", fact["stale"], most=len(MAP_CASE_STALE)):
        _one_of(where, why, MAP_CASE_STALE)
    _CHECKS.distinct(f"{at}.stale", fact["stale"])
    for where, path in _items(f"{at}.paths", fact["paths"], least=1, most=MAP_REVISIT_PARTS_MAX):
        _path(where, path)
    if fact["source"] is not None:
        _match(f"{at}.source", fact["source"], wire.MAP_SOURCE_ID_RE)
    if fact["owner"] is not None:
        _match(f"{at}.owner", fact["owner"], FINDING_ID_RE if kind_of(str(fact["owner"])) == "finding" else REVIEW_ID_RE)
    _CHECKS.boolean(f"{at}.known", fact["known"])
    if fact["kind"] != kind_of(fact["ref"]):
        raise wire.MapInvalid(f"{at}.kind", "is that of its id")
    return fact


def _path(at: str, value: object) -> None:
    path = _fields(at, value, revisit.Path)
    _one_of(f"{at}.by", path["by"], MAP_REVISIT_PATHS)
    _maybe(f"{at}.goal", path["goal"], _goal_id)
    _maybe(f"{at}.case", path["case"], case_routes._case_id)
    _maybe(f"{at}.title", path["title"], _line)
    _maybe(f"{at}.reason", path["reason"], _words)
    for name in ("goal", "case", "title"):
        if (path[name] is not None) != (path["by"] == "case"):
            raise wire.MapInvalid(f"{at}.{name}", "is there for what was read against a case")


def _missing(at: str, value: object) -> None:
    case = _fields(at, value, revisit.MissingCase)
    _goal_id(f"{at}.goal", case["goal"])
    case_routes._case_id(f"{at}.case", case["case"])
    _line(f"{at}.title", case["title"])
    _maybe(f"{at}.conditions", case["conditions"], _line)
    _one_of(f"{at}.state", case["state"], MAP_REVISIT_MISSING)
    _count(f"{at}.stale", case["stale"])


def _day(at: str, value: object) -> None:
    _match(at, value, MAP_DAY_RE)


def check_receipt(value: object) -> Receipt:
    reply = _fields("reply", value, Receipt)
    wire._ok(reply)
    _rev("reply.rev", reply["rev"])
    _branch_id("reply.branch", reply["branch"])
    for name in ("dismissed", "replayed"):
        _CHECKS.boolean(f"reply.{name}", reply[name])
    return cast(Receipt, reply)


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _revisits(call: MapCall, _asked: RevisitsRequest) -> RevisitsReply:
    found = revisit_candidates(call)
    every = [each.notice for each in (*found.standing, *found.dismissed)]
    view = call.rack.store.read_as_of(call.project.id)
    call.check_on()
    return {
        "project": view.project,
        "rev": view.rev,
        "read_at": view.read_at,
        "notices": every[:MAP_REVISITS_MAX],
        "more": max(len(every) - MAP_REVISITS_MAX, 0),
        "unavailable": found.unavailable,
    }


def _dismiss(call: MapCall, asked: DismissRequest) -> Receipt:
    rev, replayed = dismiss(call, asked)
    return {"ok": True, "rev": rev, "branch": asked["branch"], "dismissed": asked["dismissed"], "replayed": replayed}


OPS: Mapping[str, Op] = MappingProxyType(
    {
        "revisits": Op(
            MAP_REVISIT_OPS["revisits"], check_revisit_request, for_no_session(_revisits, NOT_A_SESSION), check_revisits_reply
        ),
        "dismiss_revisit": Op(
            MAP_REVISIT_OPS["dismiss_revisit"], check_revisit_request, for_no_session(_dismiss, NOT_A_SESSION), check_receipt
        ),
    }
)
