"""The operator's changes_since op. Wire and paging rules owned by schemas/src/map-catch-up.ts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.lead.runs import STATES
from tldrack.project_map import wire
from tldrack.project_map.catch_up import DIGEST_LIMIT, changes_since
from tldrack.project_map.ops import MapCall, Op
from tldrack.project_map.store import MapRefused
from tldrack.project_map.visibility import audience_of

MAP_CATCH_UP_OPS: Mapping[str, str] = MappingProxyType({"changes_since": "operator"})
MAP_CHANGE_KINDS = (
    "verified",
    "missing",
    "contrary",
    "reversal",
    "decision",
    "idea",
    "question",
    "attempt",
    "active",
    "source",
    "link",
    "activity",
)
MAP_CHANGE_ID_RE = re.compile(r"(?:(?:map|lead)-[1-9][0-9]*|work-[1-9][0-9]*-[A-Za-z][A-Za-z0-9_-]{0,15})")


class ChangesRequest(TypedDict, total=False):
    op: str
    project: str
    limit: int
    since: int
    rev: int
    after: str


class Change(TypedDict):
    id: str
    rev: int
    previous: int | None
    group: str | None
    line: str | None
    state: str | None
    kind: str
    activity: str | None
    question: str | None
    effective_at: int | None
    observed_at: int
    item: wire.SourceRef | wire.Record | wire.Edge


class ChangesReply(TypedDict):
    project: wire.ProjectRef
    since: int
    rev: int
    read_at: int
    reviewed_rev: int
    gap: bool
    total: int
    digest: list[Change]
    latest_investigation: Change | None
    latest_recorded: Change | None
    changes: list[Change]
    next_after: str | None


def check_changes_request(value: object) -> ChangesRequest:
    said = wire._object("request", value)
    asked = wire._fields("request", {"limit": wire.MAP_PAGE_DEFAULT, **said}, ChangesRequest, optional=("since", "rev", "after"))
    wire._one_of("request.op", asked["op"], tuple(MAP_CATCH_UP_OPS))
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    wire._whole("request.limit", asked["limit"], 1, wire.MAP_PAGE_MAX)
    if "rev" in asked or "since" in asked or "after" in asked:
        wire._at("request.rev", asked.get("rev"))
        wire._whole("request.since", asked.get("since"), 0, asked["rev"])
    if "after" in asked:
        wire._match("request.after", asked["after"], MAP_CHANGE_ID_RE)
    return cast(ChangesRequest, asked)


def _change(at: str, value: object, reply: Mapping[str, Any], lower: int) -> Change:
    row = wire._fields(at, value, Change)
    wire._match(f"{at}.id", row["id"], MAP_CHANGE_ID_RE)
    wire._whole(f"{at}.rev", row["rev"], lower + 1, reply["rev"])
    if row["previous"] is not None:
        wire._whole(f"{at}.previous", row["previous"], 1, row["rev"] - 1)
    wire._maybe(f"{at}.group", row["group"], wire._ref)
    if row["line"] is not None:
        wire._match(f"{at}.line", row["line"], wire.MAP_SOURCE_ID_RE)
    if row["state"] is not None:
        wire._one_of(f"{at}.state", row["state"], STATES)
    wire._one_of(f"{at}.kind", row["kind"], MAP_CHANGE_KINDS)
    if row["activity"] is not None:
        wire._line(f"{at}.activity", row["activity"], wire.MAP_LINE_MAX)
    wire._maybe(f"{at}.question", row["question"], wire._words)
    wire._whole(f"{at}.observed_at", row["observed_at"], 0, reply["read_at"])
    if row["effective_at"] is not None:
        wire._whole(f"{at}.effective_at", row["effective_at"], 0, row["observed_at"])
    item = wire._object(f"{at}.item", row["item"])
    if "locator" in item:
        wire.check_source(item, f"{at}.item")
        if item["latest"] is not None:
            raise wire.MapInvalid(f"{at}.item.latest", "is unknown in a frozen batch")
    elif "relation" in item:
        wire.check_edge(item, f"{at}.item")
    else:
        wire.check_record(item, f"{at}.item")
    if item["project"] != reply["project"]["id"] or item.get("rev", row["rev"]) != row["rev"]:
        raise wire.MapInvalid(f"{at}.item", "is from this project at this revision")
    if (row["kind"] == "verified") != (item.get("proof", {}).get("kind") in ("report", "merge")):
        raise wire.MapInvalid(f"{at}.kind", "only a report or merge is verified")
    return cast(Change, row)


def check_changes_reply(value: object) -> ChangesReply:
    reply = wire._fields("reply", value, ChangesReply)
    wire.check_project(reply["project"], "reply.project")
    for key in ("rev", "read_at", "reviewed_rev", "total"):
        wire._at(f"reply.{key}", reply[key])
    wire._whole("reply.since", reply["since"], 0, reply["rev"])
    wire._bool("reply.gap", reply["gap"])
    for key in ("latest_investigation", "latest_recorded"):
        if reply[key] is not None:
            _change(f"reply.{key}", reply[key], reply, 0)
    for key, limit in (("digest", DIGEST_LIMIT), ("changes", wire.MAP_PAGE_MAX)):
        rows = [
            _change(at, row, reply, reply["since"])
            for at, row in wire._items(f"reply.{key}", reply[key], most=min(reply["total"], limit))
        ]
        wire._distinct(f"reply.{key}", (row["id"] for row in rows))
    if reply["next_after"] is not None and (not reply["changes"] or reply["next_after"] != reply["changes"][-1]["id"]):
        raise wire.MapInvalid("reply.next_after", "names the last change on the page")
    return cast(ChangesReply, reply)


def _answer(call: MapCall, asked: ChangesRequest) -> Mapping[str, Any]:
    if not audience_of(call.caller, lambda _: False).operator:
        raise MapRefused("not_operator", "the review boundary belongs to the operator")
    return changes_since(call, asked)


OPS: Mapping[str, Op] = MappingProxyType(
    {"changes_since": Op(MAP_CATCH_UP_OPS["changes_since"], check_changes_request, _answer, check_changes_reply)}
)
