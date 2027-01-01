"""What one result was tried against, for the operator: what is asked, what answers it, and the checks of both.

THE WIRE is `schemas/src/map-tried.ts`, which owns every shape and the why: see the notes there. This is its Python twin.
`schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-tried.json`. Where the rows
are read: owned by `review_sources.py`, see the note there.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import TypedDict, cast

from tldrack.findings import FINDING_ID_RE, FINDING_REVISION_RE, FINDING_STATES, is_link
from tldrack.lessons.wire import LESSON_ID_RE, LESSON_VERDICTS
from tldrack.project_map import wire
from tldrack.project_map.wire import MapInvalid
from tldrack.review_wire import REVIEW_ID_RE
from tldrack.reviewer import REVIEW_VERDICTS

MAP_TRIED_OPS: Mapping[str, str] = MappingProxyType({"tried": "operator"})
MAP_TRIED_KINDS = ("finding", "review", "lesson")
MAP_TRIED_STANDINGS = ("current", "stale", "unknown")
MAP_TRIED_MAX = 50
MAP_TRIED_CITED_MAX = 10
MAP_TRIED_EXCERPT_MAX = 1000

#: The words that each kind judges with, and the ids it has.
VERDICTS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {"finding": FINDING_STATES, "review": REVIEW_VERDICTS, "lesson": LESSON_VERDICTS}
)
_IDS: Mapping[str, re.Pattern[str]] = MappingProxyType({"finding": FINDING_ID_RE, "review": REVIEW_ID_RE, "lesson": LESSON_ID_RE})


class TriedRequest(TypedDict):
    op: str
    project: str
    ref: str
    known_at: int | None
    rev: int


class TriedCitation(TypedDict):
    source: str | None
    label: str
    text: str | None
    cut: bool
    link: str | None


class TriedRow(TypedDict):
    kind: str
    id: str
    about: str
    what: str
    verdict: str
    reason: str | None
    at: int
    revision: str | None
    standing: str
    citations: list[TriedCitation]


class TriedArea(TypedDict):
    kind: str
    state: str
    reason: str | None


class TriedReply(TypedDict):
    project: wire.ProjectRef
    selection: wire.Selection
    rev: int
    read_at: int
    rows: list[TriedRow]
    coverage: list[TriedArea]
    cut: bool


def check_tried_request(value: object) -> TriedRequest:
    asked = wire._fields("request", value, TriedRequest)
    wire._one_of("request.op", asked["op"], tuple(MAP_TRIED_OPS))
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    wire._record_id("request.ref", asked["ref"], "result")
    wire._maybe("request.known_at", asked["known_at"], wire._at)
    wire._rev("request.rev", asked["rev"])
    return cast(TriedRequest, asked)


def check_tried_reply(value: object) -> TriedReply:
    reply = wire._fields("reply", value, TriedReply)
    project = wire.check_project(reply["project"], "reply.project")
    selection = wire._fields("reply.selection", reply["selection"], wire.Selection)
    wire._selection("reply.selection", selection)
    wire._rev("reply.rev", reply["rev"])
    wire._at("reply.read_at", reply["read_at"])
    rows = [_row(at, row) for at, row in wire._items("reply.rows", reply["rows"], most=MAP_TRIED_MAX)]
    areas = [_area(at, area) for at, area in wire._items("reply.coverage", reply["coverage"], most=len(MAP_TRIED_KINDS))]
    wire._bool("reply.cut", reply["cut"])
    if selection["project"] != project["id"]:
        raise MapInvalid("reply.selection.project", "is the project that was asked about")
    if selection["ref"] is None or wire.node_kind(selection["ref"]) != "result":
        raise MapInvalid("reply.selection.ref", "is a result")
    if [area["kind"] for area in areas] != list(MAP_TRIED_KINDS):
        raise MapInvalid("reply.coverage", "has each kind once, in their order")
    states = {area["kind"]: area["state"] for area in areas}
    for place, row in enumerate(rows):
        if selection["known_at"] is not None and row["at"] > selection["known_at"]:
            raise MapInvalid(f"reply.rows.{place}.at", "is not after what was known")
        if place and row["at"] > rows[place - 1]["at"]:
            raise MapInvalid(f"reply.rows.{place}.at", "is newest first")
        if states[row["kind"]] not in ("covered", "partial"):
            raise MapInvalid(f"reply.rows.{place}.kind", "is of a kind that was looked at")
    return cast(TriedReply, reply)


def _row(at: str, value: object) -> TriedRow:
    kind = wire._kind(at, value, MAP_TRIED_KINDS)
    row = wire._fields(at, value, TriedRow)
    wire._match(f"{at}.id", row["id"], _IDS[kind])
    wire._match(f"{at}.about", row["about"], wire.MAP_SOURCE_ID_RE)
    wire._words(f"{at}.what", row["what"])
    wire._one_of(f"{at}.verdict", row["verdict"], VERDICTS[kind])
    wire._maybe(f"{at}.reason", row["reason"], wire._words)
    wire._at(f"{at}.at", row["at"])
    if row["revision"] is not None:
        wire._match(f"{at}.revision", row["revision"], FINDING_REVISION_RE)
    wire._one_of(f"{at}.standing", row["standing"], MAP_TRIED_STANDINGS)
    for place, cited in wire._items(f"{at}.citations", row["citations"], most=MAP_TRIED_CITED_MAX):
        _citation(place, cited)
    if row["standing"] == "current" and row["revision"] is None:
        raise MapInvalid(f"{at}.standing", "is current only of a revision")
    return cast(TriedRow, row)


def _citation(at: str, value: object) -> None:
    cited = wire._fields(at, value, TriedCitation)
    if cited["source"] is not None:
        wire._match(f"{at}.source", cited["source"], wire.MAP_SOURCE_ID_RE)
    wire._line(f"{at}.label", cited["label"], wire.MAP_LINE_MAX)
    if cited["text"] is not None:
        wire._text(f"{at}.text", cited["text"], MAP_TRIED_EXCERPT_MAX)
    wire._bool(f"{at}.cut", cited["cut"])
    if cited["link"] is not None and not is_link(cited["link"]):
        raise MapInvalid(f"{at}.link", "is a plain https link")


def _area(at: str, value: object) -> TriedArea:
    area = wire._fields(at, value, TriedArea)
    wire._one_of(f"{at}.kind", area["kind"], MAP_TRIED_KINDS)
    wire._explained(at, area)
    return cast(TriedArea, area)
