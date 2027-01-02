"""`/map`: one door to the project map, for every op of it.

`POST /map` takes each op as its JSON body. `GET /map` is `projects`, which has nothing to say. What is asked of every request is asked
here and in this order, and the first thing that is wrong is the answer:

1. it parses, by the op's own check (`invalid`);
2. the switch is on (`off`). Up to here nothing of the rack was read;
3. this bridge answers that op (`unsupported`);
4. who asks may ask it (`not_operator`, `no_session`): `access.py`;
5. its project is enrolled, the caller's to read, on, and where it was (`unknown_project`, `off`, `unplaced`).

Then the op's own handler answers, and what was erased from the map is taken out of the answer wherever it came from. A read is given only if the switch and the project are still on after it, and no answer leaves
that its own check refuses. A fault says that it is one, with nothing of what was read or sent: the log has the op and the kind of
fault.

THE REGISTRY IS THE TABLE BELOW, written out by hand. A name from a request is looked up in it and is never used to find or to import
anything. A part of the map that is still to come has its line, with no op, and takes it with a module of its own: see `ops.py`. This
dispatcher is not edited for it.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from tldrack.lead.runs import LeadError
from tldrack.lessons.own_words import CannotTell
from tldrack.project_map import (
    card_routes,
    case_routes,
    catch_up_routes,
    digest_routes,
    direction_routes,
    enrollment,
    erase_routes,
    feature_routes,
    followup_routes,
    goal_routes,
    handoff,
    hint_routes,
    idea_routes,
    near_routes,
    older,
    playbook_handoff,
    proposal_routes,
    question_routes,
    recall,
    reads,
    return_routes,
    review,
    revisit_routes,
    timeline,
    tree_routes,
    trial_routes,
    wire,
)
from tldrack.project_map.access import Caller, check_caller, open_project
from tldrack.project_map.brief import count_lookup
from tldrack.project_map.enrollment import enrolled
from tldrack.project_map.ops import UNCHECKED, MapCall, MapRack, Op
from tldrack.project_map.scope import ScopeRefused
from tldrack.project_map.store import MapProject, MapRefused

FAULT = "the project map cannot answer that right now"
NOT_YET = "this bridge does not answer that yet"

#: The parts of the map, each with its ops. A line of its own for each, with its words above it, so that two parts that are built at
#: the same time do not touch the same lines.
_NONE: Mapping[str, Op] = MappingProxyType({})
MODULES: Mapping[str, Mapping[str, Op]] = MappingProxyType(
    {
        # The projects, and what the operator does with them.
        "enrollment": enrollment.OPS,
        # Erasing a text for good (erase.py).
        "erase": erase_routes.OPS,
        # The texts of earlier versions, to choose one of them to erase (older.py).
        "older": older.OPS,
        # The runs, a selection, a source, a history and a search.
        "reads": reads.OPS,
        # A selection as a tree of decisions (tree.py).
        "tree": tree_routes.OPS,
        # One thing on a card. A turn writes its own by a route of its own (card_routes.py).
        "card": card_routes.OPS,
        # Pinning, proposing and deciding ideas.
        "idea": idea_routes.OPS,
        # What is worth reading today (digest.py).
        "digest": digest_routes.OPS,
        # What changed since a review, in short, and the history of each run (catch_up.py).
        "catch_up": catch_up_routes.OPS,
        # Where the operator left a project.
        "return_point": return_routes.OPS,
        # What was done in one batch, and before it.
        "batch_history": _NONE,
        # Which question is worth answering next (questions.py).
        "questions": question_routes.OPS,
        # What is near a selection.
        "near": near_routes.OPS,
        "recall": recall.OPS,
        # An on-demand review for one pane.
        "review": review.OPS,
        # The trial of the map in one project (trial.py), and what the operator lets it collect.
        "trial": trial_routes.OPS,
        # The features of a project, and what belongs to each (features.py).
        "features": feature_routes.OPS,
        # Which records might be related, and what the operator made of each link.
        "links": hint_routes.OPS,
        # What a project's work was, over all its runs: how wide and how deep it went, by feature (direction.py).
        "history": direction_routes.OPS,
        # The same by time.
        "timeline": timeline.OPS,
        # What a project is for, as only the operator says and sees it (goals.py).
        "goals": goal_routes.OPS,
        # Which of their cases something shows, and what the operator made of it (coverage.py).
        "cases": case_routes.OPS,
        # Which closed branches are worth another look, and which of these notices the operator dismissed (revisit.py).
        "revisits": revisit_routes.OPS,
        # One follow-up of a goal as a text to hand on, and what the operator approved or declined of them (proposals.py).
        "proposals": proposal_routes.OPS,
        # One approved text on its way to a step of a plan, by the operator's own command (handoff.py).
        "notes": handoff.OPS,
        # One approved check offered to PLAYBOOKS.
        "playbook_handoff": playbook_handoff.OPS,
        # What came of an approved text, back beside its question (followup.py). Its question is one of `questions`, and its module rests on
        # `proposals.py`, which rests on that part: so the op has a line of its own.
        "followups": followup_routes.OPS,
    }
)


def registry(modules: Mapping[str, Mapping[str, Op]]) -> Mapping[str, Op]:
    """Every op by its name. Two parts that have the same one, or an op nobody may ask, stop the bridge from being built."""
    ops: dict[str, Op] = {}
    for part, held in modules.items():
        for name, op in held.items():
            if name in ops:
                raise ValueError(f"{part}: the map has two ops {name!r}")
            if op.who not in ("reader", "operator", "session"):
                raise ValueError(f"{part}: nobody may ask {name!r}")
            if wire.MAP_OPS.get(name, op.who) != op.who:
                raise ValueError(f"{part}: the wire says who asks {name!r}")
            ops[name] = op
    return MappingProxyType(ops)


OPS = registry(MODULES)


class MapRoutes:
    """What `/map` answers. `caller` is asked for only once a request parsed and the switch is on. `log` takes no words of anybody's."""

    def __init__(self, rack: MapRack, *, log: Callable[[str], None], ops: Mapping[str, Op] = OPS) -> None:
        self.rack = rack
        self.log = log
        self.ops = ops

    def get(self, query: str, caller: Callable[[], Caller]) -> tuple[int, Mapping[str, Any]]:
        if query:
            return self._refused(MapRefused("invalid", "GET /map takes no query: ask with a POST"))
        return self.answer({"op": "projects"}, caller)

    def post(self, body: bytes, caller: Callable[[], Caller]) -> tuple[int, Mapping[str, Any]]:
        try:
            said = wire.read_body(body)
        except wire.MapInvalid as wrong:
            return self._refused(MapRefused("invalid", str(wrong)))
        return self.answer(said, caller)

    def answer(self, said: object, caller: Callable[[], Caller]) -> tuple[int, Mapping[str, Any]]:
        name = said.get("op") if isinstance(said, dict) else None
        op = self.ops.get(name) if isinstance(name, str) else None
        try:
            try:
                asked = (op.parse if op is not None else wire.check_request)(said)
            except wire.MapInvalid as wrong:
                raise MapRefused("invalid", str(wrong)) from None
            self.rack.check_on()
            if op is None:
                raise MapRefused("unsupported", NOT_YET)
            return 200, self._asked(op, asked, caller())
        except MapRefused as refused:
            return self._refused(refused)
        except ScopeRefused as refused:
            return self._refused(MapRefused("unplaced", str(refused)), reason=refused.reason)
        except CannotTell:
            return 500, {"ok": False, "error": UNCHECKED}
        except (sqlite3.Error, OSError, ValueError, LeadError) as fault:
            self.log(f"  map: {name if op is not None else 'request'}: {type(fault).__name__}")
            return 500, {"ok": False, "error": FAULT}

    def _asked(self, op: Op, asked: Mapping[str, Any], caller: Caller) -> Mapping[str, Any]:
        check_caller(op.who, caller)
        opened = open_project(self.rack.store, caller, op.who, asked["project"]) if op.scoped else None
        call = MapCall(self.rack, caller, opened)
        try:
            reply: Any = op.answer(call, asked)
        except wire.MapInvalid as wrong:
            if op.who == "reader":
                raise  # a read says nothing that can be wrong, so what is wrong is what was read
            raise MapRefused("invalid", str(wrong)) from None
        if op.who == "reader":
            call.check_on()
        reply = self._without_erased(call, reply)
        op.check(reply)
        if asked["op"] == "near":
            count_lookup(call, reply["project"])
        return reply

    def _without_erased(self, call: MapCall, reply: Any) -> Any:
        """An answer can also have words of the rack's other stores, which keep what was erased from the map: see `erased.py`. An answer
        that is of no one project has none of any."""
        named = reply.get("project") if isinstance(reply, dict) else None
        project = call.opened.id if call.opened is not None else named["id"] if isinstance(named, dict) else named
        return self.rack.store.cover_of(project).reply(reply) if isinstance(project, str) else reply

    def _refused(self, refused: MapRefused, *, reason: str | None = None) -> tuple[int, Mapping[str, Any]]:
        reply: dict[str, Any] = {"ok": False, "code": refused.code, "error": str(refused)[: wire.FINDING_ERROR_MAX]}
        if refused.current is not None:
            now = refused.current
            reply["current"] = enrolled(self.rack.store, now) if isinstance(now, MapProject) else now
        if reason is not None:
            reply["reason"] = reason
        return wire.MAP_REFUSALS[refused.code], reply
