"""The operator's link inspector on POST /map. Python twin of schemas/src/map-links.ts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import TypedDict, cast

from tldrack.findings import FINDING_SUBMISSION_ID_RE
from tldrack.project_map import hints, wire
from tldrack.project_map.ops import MapCall, Op, for_no_session

MAP_LINK_OPS = MappingProxyType({"links": "operator", "correct_link": "operator"})
MAP_LINK_RE = re.compile(r"[0-9a-f]{64}")
PRIVATE = "only the operator inspects and corrects links"


class LinksRequest(TypedDict):
    op: str
    project: str
    record: str
    dismissed: bool


class LinksReply(TypedDict):
    project: str
    record: str
    rev: int
    links: list[hints.Link]
    more: bool


class Receipt(TypedDict):
    ok: bool
    event: int


def check_request(value: object) -> LinksRequest | hints.Correction:
    op = wire._one_of("request.op", wire._object("request", value).get("op"), tuple(MAP_LINK_OPS))
    asked = wire._fields("request", value, LinksRequest if op == "links" else hints.Correction)
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    wire._match("request.record", asked["record"], wire.MAP_RECORD_ID_RE)
    if op == "links":
        wire._bool("request.dismissed", asked["dismissed"])
        return cast(LinksRequest, asked)
    wire._match("request.link", asked["link"], MAP_LINK_RE)
    wire._one_of("request.action", asked["action"], hints.MAP_LINK_ACTIONS)
    wire._count("request.if_event", asked["if_event"])
    wire._match("request.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    return cast(hints.Correction, asked)


def check_links_reply(value: object) -> LinksReply:
    reply = wire._fields("reply", value, LinksReply)
    wire._match("reply.project", reply["project"], wire.MAP_PROJECT_ID_RE)
    wire._match("reply.record", reply["record"], wire.MAP_RECORD_ID_RE)
    wire._rev("reply.rev", reply["rev"])
    wire._bool("reply.more", reply["more"])
    for at, item in wire._items("reply.links", reply["links"], most=wire.MAP_PAGE_MAX):
        row = wire._fields(at, item, hints.Link)
        wire._match(f"{at}.link", row["link"], MAP_LINK_RE)
        for key in ("from_id", "to_id"):
            wire._ref(f"{at}.{key}", row[key])
        wire._line(f"{at}.title", row["title"], wire.MAP_LINE_MAX)
        wire._line(f"{at}.why", row["why"], wire.MAP_TEXT_MAX)
        wire._count(f"{at}.event", row["event"])
        standing = wire._one_of(f"{at}.standing", row["standing"], hints.MAP_LINK_STATES)
        bases = wire.MAP_BASES["exact"] if standing == "exact" else wire.MAP_BASES["suggested"]
        if standing == "confirmed" and not row["event"]:
            bases = wire.MAP_BASES["confirmed"]
        wire._one_of(f"{at}.basis", row["basis"], bases)
        for place, term in wire._items(f"{at}.terms", row["terms"], most=hints.MAP_LINK_TERMS_MAX):
            wire._line(place, term, wire.MAP_LINE_MAX)
        for place, ref in wire._items(f"{at}.sources", row["sources"], least=1, most=wire.MAP_EVIDENCE_MAX):
            wire._match(place, ref, wire.MAP_SOURCE_ID_RE)
        wire._distinct(f"{at}.sources", row["sources"])
        if row["from_id"] == row["to_id"] or (standing in ("rejected", "hidden") and not row["event"]):
            raise wire.MapInvalid(at, "joins distinct ends and names its correction")
    wire._distinct("reply.links", [row["link"] for row in reply["links"]])
    return cast(LinksReply, reply)


def check_receipt(value: object) -> Receipt:
    reply = wire._fields("reply", value, Receipt)
    wire._ok(reply)
    wire._rev("reply.event", reply["event"])
    return cast(Receipt, reply)


def _links(call: MapCall, asked: LinksRequest) -> LinksReply:
    rev, rows = hints.suggest_links(call, asked["record"], asked["dismissed"])
    return {
        "project": call.project.id,
        "record": asked["record"],
        "rev": rev,
        "links": rows[: wire.MAP_PAGE_MAX],
        "more": len(rows) > wire.MAP_PAGE_MAX,
    }


def _correct(call: MapCall, asked: hints.Correction) -> Receipt:
    return {"ok": True, "event": hints.correct_link(call, asked)}


OPS: Mapping[str, Op] = MappingProxyType(
    {
        "links": Op(MAP_LINK_OPS["links"], check_request, for_no_session(_links, PRIVATE), check_links_reply),
        "correct_link": Op(MAP_LINK_OPS["correct_link"], check_request, for_no_session(_correct, PRIVATE), check_receipt),
    }
)
