"""The ops of an idea: `pin` and `decide` are the operator's, `propose` is a session's. What each does: owned by `ideas.py`.

WHAT AN IDEA NAMES IS THERE BEFORE THE IDEA. A page can pin from the list of the runs, before anybody opened that run. So a run that an
origin or a piece of evidence is of is read then, like one that somebody opens (`reads.py`). What no run of the project has is
`unknown_ref`, and nothing is kept.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from functools import partial
from types import MappingProxyType
from typing import Any, cast

from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.ideas import decide_idea, pin_idea, propose_idea
from tldrack.project_map.ops import MapCall, Op
from tldrack.project_map.reads import open_run
from tldrack.project_map.store import Kept, MapRefused


def _pin(call: MapCall, asked: wire.KeepRequest) -> wire.IdeaReply:
    _have(call, [asked["origin"], *asked["evidence"]])
    return _reply(pin_idea(call.rack.store, call.project.id, asked))


def _propose(call: MapCall, asked: wire.KeepRequest) -> wire.IdeaReply:
    _have(call, [asked["origin"], *asked["evidence"]])
    return _reply(propose_idea(call.rack.store, call.project.id, call.caller.actor(), asked))


def _decide(call: MapCall, asked: wire.DecideRequest) -> wire.IdeaReply:
    _have(call, [asked["idea"], *asked["evidence"]])
    return _reply(decide_idea(call.rack.store, call.project.id, asked))


def _reply(kept: Kept) -> wire.IdeaReply:
    return {"ok": True, "idea": cast(wire.Idea, kept.item), "replayed": kept.replayed}


def _have(call: MapCall, refs: Iterable[str | None]) -> None:
    """Have each of `refs` in the project's store, or refuse (module note). The switch is asked again after the last read."""
    store, project = call.rack.store, call.project.id
    wanted = [ref for ref in refs if ref is not None]
    held = store.read_as_of(project).items(wanted)
    for ref in wanted:
        if ref in held:
            continue
        opened = open_run(call, ref)
        if ref not in store.read_as_of(project).items([ref]):
            raise opened.full if opened is not None and opened.full is not None else MapRefused("unknown_ref", NO_REF)
    call.check_on()


_ANSWERS: Mapping[str, Callable[[MapCall, Any], object]] = MappingProxyType({"pin": _pin, "propose": _propose, "decide": _decide})
OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(wire.MAP_OPS[name], wire.check_request, answer, partial(wire.check_reply, name))
        for name, answer in _ANSWERS.items()
    }
)
