"""The ops of an idea: `pin` and `decide` are the operator's, `propose` is a session's. What each does: owned by `ideas.py`.

WHAT AN IDEA NAMES IS THERE BEFORE THE IDEA. A page can pin from the list of the runs, before anybody opened that run: owned by
`reads.py` `have_refs` — see the note there.
"""

from __future__ import annotations

from typing import cast

from tldrack.project_map import wire
from tldrack.project_map.ideas import decide_idea, pin_idea, propose_idea
from tldrack.project_map.ops import MapCall, wire_ops
from tldrack.project_map.reads import have_refs
from tldrack.project_map.store import Kept


def _pin(call: MapCall, asked: wire.KeepRequest) -> wire.IdeaReply:
    have_refs(call, [asked["origin"], *asked["evidence"]])
    return _reply(pin_idea(call.rack.store, call.project.id, asked))


def _propose(call: MapCall, asked: wire.KeepRequest) -> wire.IdeaReply:
    have_refs(call, [asked["origin"], *asked["evidence"]])
    return _reply(propose_idea(call.rack.store, call.project.id, call.caller.actor(), asked))


def _decide(call: MapCall, asked: wire.DecideRequest) -> wire.IdeaReply:
    have_refs(call, [asked["idea"], *asked["evidence"]])
    return _reply(decide_idea(call.rack.store, call.project.id, asked))


def _reply(kept: Kept) -> wire.IdeaReply:
    return {"ok": True, "idea": cast(wire.Idea, kept.item), "replayed": kept.replayed}


OPS = wire_ops({"pin": _pin, "propose": _propose, "decide": _decide})
