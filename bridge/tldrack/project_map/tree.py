"""The path through one result, the alternatives set aside and the questions still out.

The caller supplies the visible page as of the selection. Checking it here refuses a later observation even when the
event itself is old. Filtering today's page would lose the earlier state of a question that has since been answered.

Each record appears once. The edges and citations are references by id, even when two paths meet or a path comes back
to itself. A contrary result stays on the path alongside what it challenges. It cannot undo an operator's decision.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import cast

from tldrack.project_map import wire


@dataclass(frozen=True)
class Branch:
    """Each id in `grounds` names a record with the reason, scope and condition for revisiting the choice. A question
    may carry its own grounds. A parked or declined idea keeps that label, distinct from a settlement."""

    question: wire.Decision | wire.Idea
    status: str
    grounds: tuple[str, ...]


@dataclass(frozen=True)
class DecisionTree:
    anchor: str
    center: tuple[wire.Record, ...]
    left: tuple[Branch, ...]
    right: tuple[Branch, ...]
    edges: tuple[wire.Edge, ...]
    sources: tuple[wire.SourceRef, ...]
    absent: tuple[wire.Absent, ...]
    coverage: tuple[wire.Area, ...]


def _settlements(question: wire.Decision | wire.Idea, reply: wire.SelectReply) -> set[str]:
    return {
        edge["from_id"]
        for edge in reply["edges"]
        if edge["to_id"] == question["id"] and edge["relation"] == "settles" and edge["standing"] != "suggested"
    }


def branch_status(question: wire.Decision | wire.Idea, reply: wire.SelectReply) -> str:
    """How a question on the checked page can be shown. An inbox answer can be a fact on the path without closing a branch."""
    state = question["state"]
    if state == "answered" and not wire.can_settle(question):
        return "answered"
    if state in ("parked", "declined"):
        return state
    standing = wire.question_standing(question, reply)
    if standing == "open" and question["kind"] == "decision":
        # An explicit answer off this page cannot be checked here.
        closing = _settlements(question, reply)
        if any(item["id"] in closing for item in reply["absent"]):
            return "unknown"
    return standing


def _time(record: wire.Record) -> tuple[bool, int, int]:
    when = record["effective_at"]
    return when is None, when or 0, record["rev"]


def _path(anchor: str, reply: wire.SelectReply) -> set[str]:
    """Walk explicit links in both directions. A step joins its proofs and shared decisions. Stop at its run and plan:
    belonging to one run or mentioning one file says nothing about which result led to which other one."""
    near: dict[str, set[str]] = defaultdict(set)
    joins = {record["id"] for record in reply["records"]}
    joins.update(
        source["id"]
        for source in reply["sources"]
        if source["locator"]["kind"] in ("step", "decision", "report", "merge", "turn")
    )
    for record in reply["records"]:
        ref = record["id"]
        for cited in record["evidence"]:
            near[ref].add(cited)
            if cited in joins:
                near[cited].add(ref)
        if record["kind"] == "idea":
            origin = cast(wire.Idea, record)["origin"]
            if origin is not None:
                near[origin].add(ref)
                near[ref].add(origin)
    citations: dict[str, list[wire.Edge]] = defaultdict(list)
    for edge in reply["edges"]:
        start, end = edge["from_id"], edge["to_id"]
        if edge["standing"] != "suggested":
            near[start].add(end)
            if end in joins:
                near[end].add(start)
        if edge["evidence"]:
            citations[start].append(edge)
            citations[end].append(edge)

    seen: set[str] = set()
    todo = [anchor]
    absent = {item["id"] for item in reply["absent"]}
    while todo:
        ref = todo.pop()
        if ref not in seen:
            seen.add(ref)
            if ref not in absent:
                todo.extend(near[ref] - seen)
            # An edge's evidence belongs here only once both ends do.
            for edge in citations[ref]:
                if edge["from_id"] in seen and edge["to_id"] in seen:
                    todo.extend(edge["evidence"])
    return seen


def decision_tree(reply: wire.SelectReply) -> DecisionTree | None:
    """Project the selected result. None means that no such result is on this page. Show a suggested link only when
    both ends are already on the path."""
    wire.check_select_reply(reply)
    anchor = reply["selection"]["ref"]
    if anchor is None or not any(record["id"] == anchor and record["kind"] == "result" for record in reply["records"]):
        return None

    seen = _path(anchor, reply)
    center: list[wire.Record] = []
    left: list[Branch] = []
    right: list[Branch] = []
    records = sorted((record for record in reply["records"] if record["id"] in seen), key=_time)
    for record in records:
        if record["kind"] == "result":
            center.append(record)
            continue
        question = cast(wire.Decision | wire.Idea, record)
        status = branch_status(question, reply)
        if status in ("open", "unknown"):
            right.append(Branch(question, status, ()))
        elif status == "settled" and question["state"] == "asked":
            closing = _settlements(question, reply)
            left.append(Branch(question, status, tuple(item["id"] for item in records if item["id"] in closing)))
        elif status in ("settled", "parked", "declined"):
            left.append(Branch(question, status, (question["id"],)))
        else:
            center.append(record)

    edges = [edge for edge in reply["edges"] if edge["from_id"] in seen and edge["to_id"] in seen]
    return DecisionTree(
        anchor=anchor,
        center=tuple(center),
        left=tuple(left),
        right=tuple(right),
        edges=tuple(sorted(edges, key=lambda edge: (edge["rev"], edge["id"]))),
        sources=tuple(sorted((source for source in reply["sources"] if source["id"] in seen), key=lambda source: source["id"])),
        absent=tuple(sorted((item for item in reply["absent"] if item["id"] in seen), key=lambda item: item["id"])),
        coverage=tuple(sorted(reply["coverage"], key=lambda area: area["kind"])),
    )
