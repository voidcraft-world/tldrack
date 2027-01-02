"""The op of `/map` that follows an approved text back to its question: owned by `followup.py`, see the note there.

`schemas/src/map-followup.ts` owns the shapes. This is its Python twin, and both replay `schemas/tests/fixtures/map-followup.json`. The op
changes nothing: what the operator does next is an op of whoever owns it. It is the operator's alone, and never a session's, whatever secret that
session sends, because a trail has the operator's readings in it and what no worker may be told of a case.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, NotRequired, TypedDict, cast

from tldrack.project_map import case_routes, followup, goal_routes, handoff, proposal_routes, proposals, question_routes, wire
from tldrack.project_map.coverage import MAP_CASE_STATES
from tldrack.project_map.direction_routes import MAP_EVIDENCE_STANDINGS
from tldrack.project_map.followup import (
    MAP_BOOK_STATES,
    MAP_FOLLOWED_MAX,
    MAP_TRAIL_BOOKS_MAX,
    MAP_TRAIL_LEFT,
    MAP_TRAIL_LEFT_MAX,
    MAP_TRAIL_RESULTS_MAX,
    MAP_TRAIL_ROLES,
    MAP_TRAIL_RUNS_MAX,
    MAP_TRAIL_STANDINGS,
    MAP_TRAIL_STATES,
    MAP_TRAIL_WORK_MAX,
    Followed,
    Trail,
    TrailName,
)
from tldrack.project_map.goal_routes import MAP_GOAL_STATES
from tldrack.project_map.hint_routes import MAP_LINK_RE
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.questions import MAP_GOAL_CHECKS

MAP_FOLLOWUP_OPS: Mapping[str, str] = MappingProxyType({"trace_followup": "operator"})
MAP_QUESTION_ID_RE = re.compile(r"question-[0-9a-f]{12}")
NOT_A_SESSION = "what came of an approved text is the operator's alone to look at"

_CHECKS = proposal_routes._CHECKS
_boolean, _count, _digest = proposal_routes._boolean, proposal_routes._count, proposal_routes._digest
_fields, _items, _line, _match = proposal_routes._fields, proposal_routes._items, proposal_routes._line, proposal_routes._match
_maybe, _one_of, _rev, _words = proposal_routes._maybe, proposal_routes._one_of, proposal_routes._rev, proposal_routes._words


class FollowupRequest(TypedDict):
    """`follow`: without it the newest."""

    op: str
    project: str
    follow: NotRequired[TrailName]


class FollowupReply(TypedDict):
    """`followed`: every approved version, the newest first. `trail` null: nothing was approved yet."""

    project: wire.ProjectRef
    rev: int
    read_at: int
    followed: list[Followed]
    more: int
    trail: Trail | None


# ── The checks ────────────────────────────────────────────────────────────────────────────────────────────────────


def check_followup_request(value: object) -> Mapping[str, Any]:
    asked = _fields("request", value, FollowupRequest, optional=("follow",))
    _one_of("request.op", asked["op"], tuple(MAP_FOLLOWUP_OPS))
    _match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if "follow" in asked:
        _name("request.follow", _fields("request.follow", asked["follow"], TrailName))
    return asked


def _name(at: str, said: Mapping[str, Any]) -> None:
    _match(f"{at}.question", said["question"], MAP_QUESTION_ID_RE)
    proposal_routes._proposal_id(f"{at}.proposal", said["proposal"])
    _rev(f"{at}.version", said["version"])


def check_followup_reply(value: object) -> FollowupReply:
    reply = _fields("reply", value, FollowupReply)
    wire.check_project(reply["project"], "reply.project")
    for name in ("rev", "read_at", "more"):
        _count(f"reply.{name}", reply[name])
    listed = []
    for at, each in _items("reply.followed", reply["followed"], most=MAP_FOLLOWED_MAX):
        said = _fields(at, each, Followed)
        _name(at, said)
        _count(f"{at}.at", said["at"])
        _maybe(f"{at}.asks", said["asks"], _words)
        goal_routes._goal_id(f"{at}.goal", said["goal"])
        _maybe(f"{at}.target", said["target"], proposal_routes._target_ref)
        listed.append((said["proposal"], said["version"]))
    _CHECKS.distinct("reply.followed", [f"{proposal} {version}" for proposal, version in listed])
    _maybe("reply.trail", reply["trail"], _trail)
    if (reply["trail"] is None) != (not listed):
        raise wire.MapInvalid("reply.trail", "is there once a text was approved")
    return cast(FollowupReply, reply)


def _trail(at: str, value: object) -> None:
    said = _fields(at, value, Trail)
    _match(f"{at}.question", said["question"], MAP_QUESTION_ID_RE)
    proposal_routes._proposal(f"{at}.approval", said["approval"])
    if said["approval"]["act"] != "approve":
        raise wire.MapInvalid(f"{at}.approval.act", "is an approval")
    _maybe(f"{at}.goal", said["goal"], _goal)
    _maybe(f"{at}.step", said["step"], handoff._step)
    _maybe(f"{at}.record", said["record"], _record)
    for place, each in _items(f"{at}.before", said["before"], most=proposals.MAP_PROPOSAL_EVIDENCE_MAX):
        row = _fields(place, each, followup.Before)
        _evidence_ref(f"{place}.ref", row["ref"])
        _one_of(f"{place}.side", row["side"], proposals.MAP_PROPOSAL_SIDES)
        _maybe(f"{place}.title", row["title"], _line)
    for place, each in _items(f"{at}.work", said["work"], most=MAP_TRAIL_WORK_MAX):
        _work(place, each)
    if said["books"] is not None:
        for place, each in _items(f"{at}.books", said["books"], most=MAP_TRAIL_BOOKS_MAX):
            _book(place, each)
    results = [_came(place, each) for place, each in _items(f"{at}.results", said["results"], most=MAP_TRAIL_RESULTS_MAX)]
    _CHECKS.distinct(f"{at}.results", [each["ref"] for each in results])
    places = [MAP_TRAIL_ROLES.index(each["role"]) for each in results]
    if places != sorted(places):
        raise wire.MapInvalid(f"{at}.results", "has the answers first")
    for name in ("more", "nearby"):
        _count(f"{at}.{name}", said[name])
    _answers(f"{at}.answer", said["answer"], results)
    _maybe(f"{at}.case", said["case"], _case)
    for place, each in _items(f"{at}.left", said["left"], most=MAP_TRAIL_LEFT_MAX):
        row = _fields(place, each, followup.Left)
        _one_of(f"{place}.why", row["why"], MAP_TRAIL_LEFT)
        _evidence_ref(f"{place}.ref", row["ref"])
    _maybe(f"{at}.next", said["next"], _next)
    for name in ("stop", "gap"):
        _boolean(f"{at}.{name}", said[name])
    if said["stop"] and said["next"] is not None:
        raise wire.MapInvalid(f"{at}.stop", "leaves no next check")


def _answers(at: str, value: object, results: list[dict[str, Any]]) -> None:
    """An answer needs a result that the operator read, and no receipt, merge or finished run stands in for one."""
    said = _fields(at, value, followup.Answer)
    state = _one_of(f"{at}.state", said["state"], MAP_TRAIL_STATES)
    _count(f"{at}.sessions", said["sessions"])
    fresh = {each["reading"]["verdict"] for each in results if each["role"] == "answer" and not each["reading"]["stale"]}
    if (state in ("answered", "contested")) != bool(fresh) or (state == "contested") != (len(fresh) > 1):
        raise wire.MapInvalid(f"{at}.state", "is what the operator read since, and nothing else answers")


def _goal(at: str, value: object) -> None:
    said = _fields(at, value, followup.TrailGoal)
    goal_routes._goal_id(f"{at}.id", said["id"])
    _rev(f"{at}.rev", said["rev"])
    _line(f"{at}.title", said["title"])
    _one_of(f"{at}.state", said["state"], MAP_GOAL_STATES)


def _record(at: str, value: object) -> None:
    said = _fields(at, value, followup.AskedRecord)
    _match(f"{at}.ref", said["ref"], wire.MAP_RECORD_ID_RE)
    _one_of(f"{at}.kind", said["kind"], wire.MAP_NODE_KINDS[1:])
    _line(f"{at}.title", said["title"])
    _maybe(f"{at}.state", said["state"], _line)


def _evidence_ref(at: str, ref: object) -> None:
    if isinstance(ref, str) and ref.startswith(("f-", "review-")):
        case_routes._ref(at, ref)
    else:
        wire._ref(at, ref)


def _work(at: str, value: object) -> None:
    said = _fields(at, value, followup.Work)
    _match(f"{at}.source", said["source"], wire.MAP_SOURCE_ID_RE)
    for name in ("run", "step", "title", "state"):
        _line(f"{at}.{name}", said[name])
    standing = _one_of(f"{at}.standing", said["standing"], MAP_TRAIL_STANDINGS)
    if said["link"] is not None:
        link = _fields(f"{at}.link", said["link"], followup.LinkToSay)
        _match(f"{at}.link.record", link["record"], wire.MAP_RECORD_ID_RE)
        _match(f"{at}.link.link", link["link"], MAP_LINK_RE)
        _count(f"{at}.link.event", link["event"])
    if (standing in ("confirmed", "rejected") and said["link"] is None) or (standing == "exact" and said["link"] is not None):
        raise wire.MapInvalid(f"{at}.link", "is there for what the operator said, and not for what an id proves")


def _book(at: str, value: object) -> None:
    said = _fields(at, value, followup.Book)
    for name in ("id", "draft"):
        _maybe(f"{at}.{name}", said[name], _line)
    _line(f"{at}.title", said["title"])
    _maybe(f"{at}.rev", said["rev"], _rev)
    state = _one_of(f"{at}.state", said["state"], MAP_BOOK_STATES)
    _one_of(f"{at}.standing", said["standing"], ("exact", "suggested"))
    for place, each in _items(f"{at}.runs", said["runs"], most=MAP_TRAIL_RUNS_MAX):
        run = _fields(place, each, followup.BookRun)
        for name in ("run", "state", "step"):
            _line(f"{place}.{name}", run[name])
        _rev(f"{place}.rev", run["rev"])
        _count(f"{place}.at", run["at"])
        _maybe(f"{place}.ended_at", run["ended_at"], _count)
    if (said["draft"] is not None) != (state == "draft") or (said["id"] is None and state != "draft"):
        raise wire.MapInvalid(f"{at}.draft", "is there for a draft")


def _came(at: str, value: object) -> dict[str, Any]:
    said = _fields(at, value, followup.Came)
    case_routes._ref(f"{at}.ref", said["ref"])
    role = _one_of(f"{at}.role", said["role"], MAP_TRAIL_ROLES)
    for name in ("title", "conditions", "maker"):
        _maybe(f"{at}.{name}", said[name], _line)
    for name in ("said", "limits"):
        _maybe(f"{at}.{name}", said[name], _words)
    _maybe(f"{at}.at", said["at"], _count)
    _one_of(f"{at}.standing", said["standing"], MAP_EVIDENCE_STANDINGS)
    wire._coverage(f"{at}.coverage", said["coverage"])
    if said["source"] is not None:
        _match(f"{at}.source", said["source"], wire.MAP_SOURCE_ID_RE)
    if said["link"] is not None and not case_routes.is_link(said["link"]):
        raise wire.MapInvalid(f"{at}.link", "is a plain https link")
    _maybe(f"{at}.reading", said["reading"], case_routes._reading)
    others = question_routes.check_case_reads(f"{at}.others", said["others"])
    if any(each["reading"]["verdict"] == "elsewhere" for each in others):
        raise wire.MapInvalid(f"{at}.others", "are for a case or against it")
    if said["by"] is not None:
        by = _fields(f"{at}.by", said["by"], followup.CameBy)
        _line(f"{at}.by.ref", by["ref"])
        _one_of(f"{at}.by.standing", by["standing"], MAP_TRAIL_STANDINGS[:3])
    if (said["title"] is None) != (role == "lost"):
        raise wire.MapInvalid(f"{at}.title", "is there when it can be read, and not when it cannot")
    if role == "lost" and any(said[name] is not None for name in ("said", "limits", "conditions", "maker", "at", "link")):
        raise wire.MapInvalid(f"{at}.title", "goes with all that the record said")
    if role in ("unread", "other_case", "delivery") and bool(others) != (role == "other_case"):
        raise wire.MapInvalid(f"{at}.role", "is what the operator made of it")
    if role != "lost" and (said["reading"] is None) != (role in ("unread", "other_case", "delivery")):
        raise wire.MapInvalid(f"{at}.reading", "is what makes a result an answer")
    if role != "lost" and said["reading"] is not None and (said["reading"]["verdict"] == "elsewhere") != (role == "elsewhere"):
        raise wire.MapInvalid(f"{at}.role", "is what the operator made of it")
    return said


def _case(at: str, value: object) -> None:
    said = _fields(at, value, followup.CaseThen)
    _case_words(at, said, "id")
    if said["was"] is not None:
        _one_of(f"{at}.was", said["was"], MAP_CASE_STATES)
    _one_of(f"{at}.now", said["now"], MAP_CASE_STATES)


def _case_words(at: str, said: Mapping[str, Any], name: str) -> None:
    case_routes._case_id(f"{at}.{name}", said[name])
    _line(f"{at}.title", said["title"])
    _maybe(f"{at}.conditions", said["conditions"], _line)


def _next(at: str, value: object) -> None:
    said = _fields(at, value, followup.NextCheck)
    _case_words(at, said, "case")
    _one_of(f"{at}.kind", said["kind"], MAP_GOAL_CHECKS)
    _boolean(f"{at}.same", said["same"])
    if said["asks"] is not None:
        asks = _fields(f"{at}.asks", said["asks"], followup.NextAsk)
        proposal_routes._question(f"{at}.asks.question", asks["question"])
        _words(f"{at}.asks.text", asks["text"])
        for name in ("check", "stop"):
            _maybe(f"{at}.asks.{name}", asks[name], _words)
        _boolean(f"{at}.asks.came_back", asks["came_back"])
    elif said["same"]:
        raise wire.MapInvalid(f"{at}.same", "is of a question")
    for place, ref in _items(f"{at}.cites", said["cites"], least=1, most=2):
        case_routes._ref(place, ref)


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _trace(call: MapCall, asked: FollowupRequest) -> FollowupReply:
    view, listed, trail = followup.trace_followup(call, asked.get("follow"))
    return {
        "project": view.project,
        "rev": view.rev,
        "read_at": view.read_at,
        "followed": listed[:MAP_FOLLOWED_MAX],
        "more": max(0, len(listed) - MAP_FOLLOWED_MAX),
        "trail": trail,
    }


OPS: Mapping[str, Op] = MappingProxyType(
    {"trace_followup": Op("operator", check_followup_request, for_no_session(_trace, NOT_A_SESSION), check_followup_reply)}
)
