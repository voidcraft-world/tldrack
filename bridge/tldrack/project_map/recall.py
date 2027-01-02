"""Rank the same rechecked, pane-visible evidence as map near. No query, snippet or derived index survives the call."""

from __future__ import annotations

from types import MappingProxyType
from typing import TypedDict, cast

from tldrack import retrieval
from tldrack.wire_checks import NotRequired
from tldrack.project_map import near, near_routes, wire
from tldrack.project_map.ops import MapCall, Op

MAP_RECALL_OPS = MappingProxyType({"recall": "reader"})
KINDS = ("all", "result", "decision", "idea")
MAX_ROWS = 20


class Request(TypedDict):
    op: str
    text: str
    kind: str
    related: bool
    semantic: NotRequired[bool]


class Reply(TypedDict):
    project: str
    matches: int
    rows: list[near.NearRow]
    embedded: NotRequired[int]


def check_request(value: object) -> Request:
    asked = wire._fields("request", value, Request, optional=("semantic",))
    wire._one_of("request.op", asked["op"], tuple(MAP_RECALL_OPS))
    wire._line("request.text", asked["text"], wire.MAP_LINE_MAX)
    wire._one_of("request.kind", asked["kind"], KINDS)
    wire._bool("request.related", asked["related"])
    if "semantic" in asked:
        wire._bool("request.semantic", asked["semantic"])
        if asked["semantic"] and not asked["related"]:
            raise wire.MapInvalid("request.semantic", "requires related search")
    return cast(Request, asked)


def check_reply(value: object) -> Reply:
    reply = near_routes.pane_reply(value, Reply, "matches", optional=("embedded",))
    if "embedded" in reply:
        wire._whole("reply.embedded", reply["embedded"], 0, retrieval.MAX_PASSAGES)
    seen = set()
    for at, row in wire._items("reply.rows", reply["rows"], most=min(reply["matches"], MAX_ROWS)):
        wire._fields(at, row, near.NearRow)
        wire._match(f"{at}.ref", row["ref"], wire.MAP_RECORD_ID_RE)
        wire._match(f"{at}.source", row["source"], wire.MAP_SOURCE_ID_RE)
        wire._one_of(f"{at}.kind", row["kind"], KINDS[1:])
        if not row["ref"].startswith(row["kind"] + "-") or row["ref"] in seen:
            raise wire.MapInvalid(at, "each row cites its own record once")
        seen.add(row["ref"])
        near_routes._line(f"{at}.text", row["text"], near.MAP_NEAR_TEXT_BYTES)
        near_routes._line(f"{at}.why", row["why"], near.MAP_NEAR_WHY_BYTES)
    if len(seen) != min(reply["matches"], MAX_ROWS):
        raise wire.MapInvalid("reply.rows", "missing matches")
    return cast(Reply, reply)


def _passage(item: near.Row) -> retrieval.Passage:
    scope = item.get("scope") or {}
    card = item.get("card") or {}
    parts = [item.get(key) for key in ("answer", "outcome", "reason", "detail", "limits", "test", "revisit")]
    parts.extend([card.get("how"), scope.get("conditions"), *scope.get("paths", [])])
    return retrieval.Passage(item["id"], item["title"], " · ".join(part for part in parts if part))


def recall(project: str, loaded: near.Loaded, asked: Request) -> Reply:
    docs = []
    sources = {}
    for ref, item in loaded.items.items():
        if item.get("kind") not in KINDS[1:] or asked["kind"] not in ("all", item["kind"]):
            continue
        source = near._source(item, loaded.items)
        if source:
            sources[ref] = source
            docs.append(_passage(item))
    result = retrieval.retrieve(asked["text"], docs, asked["related"], asked.get("semantic", False))
    hits = result.hits
    disputes = {}
    for edge in loaded.edges.values():
        if edge["standing"] != "suggested" and edge["relation"] == "contradicts":
            start, end = edge["from_id"], edge["to_id"]
            disputes[start] = " · contradicts " + end
            disputes.setdefault(end, " · disputed by " + start)
    rows = []
    for hit in hits[:MAX_ROWS]:
        ref = hit.doc.ref
        item = loaded.items[ref]
        state = item["proof"]["kind"] if item["kind"] == "result" else item["state"]
        state += disputes.get(ref, "")
        title = near._clip(hit.doc.title, 84)
        text = f"{state} · {title}" + (f" — {hit.excerpt}" if hit.excerpt else "")
        rows.append(
            near.NearRow(
                kind=item["kind"],
                ref=ref,
                source=sources[ref],
                why=near._clip(hit.why, near.MAP_NEAR_WHY_BYTES),
                text=near._clip(text, near.MAP_NEAR_TEXT_BYTES),
            )
        )
    reply: Reply = {"project": project, "matches": len(hits), "rows": rows}
    if result.embedded is not None:
        reply["embedded"] = result.embedded
    return reply


def _answer(call: MapCall, asked: Request) -> Reply:
    with near_routes.pane_project(call) as scoped:
        visible = near.load_near(scoped)
        reply = recall(scoped.project.id, visible, asked)
        if "embedded" in reply:
            # A report can disappear during inference without a map revision change.
            current = near.load_near(scoped)
            if current != visible:
                reply = recall(scoped.project.id, current, {**asked, "semantic": False})
                reply["embedded"] = 0
        return reply


OPS = MappingProxyType({"recall": Op(MAP_RECALL_OPS["recall"], check_request, _answer, check_reply, scoped=False)})
