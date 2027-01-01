"""The ops of an idea: `pin`, `edit` and `decide` are the operator's, `propose` is a session's. What each does: owned by `ideas.py`.

WHAT AN IDEA NAMES IS THERE BEFORE THE IDEA. A page can pin from the list of the runs, before anybody opened that run: owned by
`reads.py` `have_refs` — see the note there.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import FINDING_ID_RE, FINDING_STATES, FINDING_SUBMISSION_ID_RE
from tldrack.project_map import goal_routes, ideas, wire
from tldrack.project_map.goals import MAP_GOALS_MAX
from tldrack.project_map.ideas import decide_idea, edit_idea, pin_idea, propose_idea
from tldrack.project_map.ops import MapCall, Op, check_own_words, for_no_session, wire_ops
from tldrack.project_map.reads import have_refs
from tldrack.project_map.store import Kept


def _pin(call: MapCall, asked: wire.KeepRequest) -> wire.IdeaReply:
    have_refs(call, [asked["origin"], *asked["evidence"]])
    return _reply(pin_idea(call.rack.store, call.project.id, asked))


def _propose(call: MapCall, asked: wire.KeepRequest) -> wire.IdeaReply:
    actor = call.caller.actor()
    check_own_words(call.rack, actor, asked)
    have_refs(call, [asked["origin"], *asked["evidence"]])
    return _reply(propose_idea(call.rack.store, call.project.id, actor, asked))


def _edit(call: MapCall, asked: wire.EditRequest) -> wire.IdeaReply:
    have_refs(call, [asked["idea"]])
    return _reply(edit_idea(call.rack.store, call.project.id, asked))


def _decide(call: MapCall, asked: wire.DecideRequest) -> wire.IdeaReply:
    have_refs(call, [asked["idea"], *asked["evidence"]])
    return _reply(decide_idea(call.rack.store, call.project.id, asked))


def _reply(kept: Kept) -> wire.IdeaReply:
    return {"ok": True, "idea": cast(wire.Idea, kept.item), "replayed": kept.replayed}


MAP_IDEA_LINK_OPS = MappingProxyType(
    {"idea_links": "operator", "link_idea": "operator", "attach_finding": "operator", "remove_idea_link": "operator"}
)
PRIVATE = "only the operator may change an idea or inspect its goals and findings"


class LinksRequest(TypedDict):
    op: str
    project: str
    idea: str


class LinkRequest(LinksRequest):
    if_rev: int
    press: str
    goal: str
    goal_rev: int


class AttachRequest(LinksRequest):
    if_rev: int
    press: str
    finding: str


class RemoveRequest(LinksRequest):
    if_rev: int
    press: str
    link: str


def check_links_request(value: object) -> Mapping[str, Any]:
    op = wire._one_of("request.op", wire._object("request", value).get("op"), tuple(MAP_IDEA_LINK_OPS))
    shapes = {
        "idea_links": LinksRequest,
        "link_idea": LinkRequest,
        "attach_finding": AttachRequest,
        "remove_idea_link": RemoveRequest,
    }
    asked = wire._fields("request", value, shapes[op])
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    wire._record_id("request.idea", asked["idea"], "idea")
    if op != "idea_links":
        wire._rev("request.if_rev", asked["if_rev"])
        wire._match("request.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    if op == "link_idea":
        goal_routes._goal_id("request.goal", asked["goal"])
        wire._rev("request.goal_rev", asked["goal_rev"])
    if op == "attach_finding":
        wire._match("request.finding", asked["finding"], FINDING_ID_RE)
    if op == "remove_idea_link":
        wire._match("request.link", asked["link"], wire.MAP_DIGEST_RE)
    return asked


def check_links_reply(value: object) -> None:
    reply = wire._fields("reply", value, ideas.IdeaLinks)
    wire._match("reply.project", reply["project"], wire.MAP_PROJECT_ID_RE)
    wire._record_id("reply.idea", reply["idea"], "idea")
    wire._bool("reply.findings_on", reply["findings_on"])
    goals = goal_routes._versions("reply.goals", reply["goals"], MAP_GOALS_MAX)
    ids = [goal["id"] for goal in goals]
    wire._distinct("reply.goals", ids)
    for at, item in wire._items("reply.questions", reply["questions"], least=1, most=wire.MAP_REPLY_MAX):
        row = wire._fields(at, item, ideas.Question)
        wire._an_idea(f"{at}.idea", row["idea"])
        if row["idea"]["project"] != reply["project"]:
            raise wire.MapInvalid(f"{at}.idea", "is of this project")
        for link in wire._object(f"{at}.goals", row["goals"]).values():
            wire._match(f"{at}.goals", link, wire.MAP_DIGEST_RE)
        if not set(row["goals"]) <= set(ids):
            raise wire.MapInvalid(f"{at}.goals", "are of this project")
        for place, defect in wire._items(f"{at}.findings", row["findings"], most=wire.MAP_REPLY_MAX):
            entry = wire._fields(place, defect, ideas.FindingLink)
            wire._match(f"{place}.link", entry["link"], wire.MAP_DIGEST_RE)
            if entry["finding"] is None:
                continue
            if not reply["findings_on"]:
                raise wire.MapInvalid(f"{place}.finding", "is hidden while its source is off")
            place += ".finding"
            found = wire._fields(place, entry["finding"], ideas.LinkedFinding)
            wire._match(f"{place}.id", found["id"], FINDING_ID_RE)
            wire._one_of(f"{place}.state", found["state"], FINDING_STATES)
            for key in ("title", "actor"):
                wire._line(f"{place}.{key}", found[key], wire.MAP_LINE_MAX)
            wire._maybe(f"{place}.reason", found["reason"], wire._words)
        wire._distinct(f"{at}.findings", [entry["link"] for entry in row["findings"]])
        wire._distinct(f"{at}.findings", [entry["finding"]["id"] for entry in row["findings"] if entry["finding"]])
    questions = [question["idea"]["id"] for question in reply["questions"]]
    wire._distinct("reply.questions", questions)
    if questions[0] != reply["idea"]:
        raise wire.MapInvalid("reply.questions", "start with the selected idea")


def check_link_receipt(value: object) -> None:
    reply = wire._fields("reply", value, ideas.LinkReceipt)
    wire._ok(reply)
    wire._bool("reply.replayed", reply["replayed"])


OPS = MappingProxyType(
    {
        **wire_ops(
            {
                "pin": for_no_session(_pin, PRIVATE),
                "propose": _propose,
                "edit": for_no_session(_edit, PRIVATE),
                "decide": for_no_session(_decide, PRIVATE),
            }
        ),
        "idea_links": Op("operator", check_links_request, for_no_session(ideas.idea_links, PRIVATE), check_links_reply),
        "link_idea": Op("operator", check_links_request, for_no_session(ideas.link_idea, PRIVATE), check_link_receipt),
        "remove_idea_link": Op(
            "operator", check_links_request, for_no_session(ideas.remove_idea_link, PRIVATE), check_link_receipt
        ),
        "attach_finding": Op("operator", check_links_request, for_no_session(ideas.attach_finding, PRIVATE), check_link_receipt),
    }
)
