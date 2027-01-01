"""One read for MAP REVIEW. Count only open ideas in the worker's evidence window.
An answer can retire a recommendation without changing the idea. The operator's inspection
history stays private, so the review can only cite a recorded decision or say unknown.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from types import MappingProxyType
from typing import TypedDict, cast

from tldrack.project_map import digest, near, questions, wire
from tldrack.project_map.near_routes import cited_rows, pane_project
from tldrack.project_map.ops import MapCall, Op

MAP_REVIEW_OPS = MappingProxyType({"review": "reader"})
LIMITS = MappingProxyType({"result": 2, "decision": 1, "duplicate": 2, "stale": 1, "changed": 2, "check": 3, "open": 1})


class Request(TypedDict):
    op: str


class Row(TypedDict):
    kind: str
    ref: str
    source: str
    related: str | None
    text: str


class Reply(TypedDict):
    project: str
    open: int
    rows: list[Row]


def check_request(value: object) -> Request:
    asked = wire._fields("request", value, Request)
    wire._one_of("request.op", asked["op"], tuple(MAP_REVIEW_OPS))
    return cast(Request, asked)


def check_reply(value: object) -> Reply:
    reply = wire._fields("reply", value, Reply)
    wire._match("reply.project", reply["project"], wire.MAP_PROJECT_ID_RE)
    wire._whole("reply.open", reply["open"], 0, wire.MAP_SEARCH_LOOK_MAX)
    for at, row in cited_rows(reply["rows"], Row, LIMITS):
        wire._match(f"{at}.ref", row["ref"], wire.MAP_RECORD_ID_RE)
        if row["related"] is not None:
            wire._match(f"{at}.related", row["related"], wire.MAP_RECORD_ID_RE)
    return cast(Reply, reply)


def review_list(project: str, loaded: near.Loaded) -> Reply:
    items = loaded.items
    found = questions.next_questions(questions.Projected(items, loaded.edges, items.keys()), loaded.of_runs, None)
    rows: list[Row] = []
    counts: Counter[str] = Counter()

    def add(kind: str, ref: str, text: str, related: str | None = None) -> None:
        if counts[kind] >= LIMITS[kind]:
            return
        source = near._source(items[ref], items)
        line = near._clip(text, near.MAP_NEAR_TEXT_BYTES)
        if source and line:
            rows.append(Row(kind=kind, ref=ref, source=source, related=related, text=line))
            counts[kind] += 1

    titles: dict[str, str] = {}
    opened = 0
    for ref, item in items.items():
        if "kind" not in item:
            continue
        summary = near._summary(item, False)
        if summary and summary[0] in ("tried", "decided"):
            add("result" if summary[0] == "tried" else "decision", ref, summary[1])
        if item["kind"] == "idea" and item["state"] == "open":
            opened += 1
            other = titles.setdefault(digest._plain(item["title"]), ref)
            if other != ref:
                add("duplicate", ref, item["title"], other)
            elif not item["test"]:
                add("open", ref, "No check recorded · " + item["title"])
    for (ref, kind, _), by in found.answered.items():
        if ref != by and kind in ("idea", "next_decision"):
            title = items[ref]["title"] if kind == "idea" else items[ref]["card"]["next"]["decision"]
            add("stale", ref, f"{near._clip(title, 90)} · answered by {items[by]['title']}", by)
    for index, question in enumerate(found.shown):
        ref = question["id"]
        stake = question["at_stake"]
        if question["kind"] == "contrary":
            add("changed", ref, f"{near._clip(items[ref]['title'], 94)} contradicts {stake['text']}", stake["ref"])
        check = question["check"]
        if check["text"]:
            trial = near._clip(check["text"], 82)
            lead = ""
            if index + 1 < len(found.shown) and found.shown[index + 1]["check"]["text"]:
                lead = {
                    "consequence": "More at stake than the next check · ",
                    "cost": "Better known cost than the next check · ",
                    "newest": "Newer evidence than the next check · ",
                }.get(question["order"]["ahead_by"], "")
            text = f"{lead}{check['kind']} · {trial} · {near._boundary(question)}"
            add("check", check["ref"], text, ref if ref != check["ref"] else None)
    return Reply(project=project, open=opened, rows=sorted(rows, key=lambda row: list(LIMITS).index(row["kind"])))


def _answer(call: MapCall, _asked: Request) -> Reply:
    with pane_project(call) as scoped:
        return review_list(scoped.project.id, near.load_near(scoped))


OPS: Mapping[str, Op] = MappingProxyType(
    {"review": Op(MAP_REVIEW_OPS["review"], check_request, _answer, check_reply, scoped=False)}
)
