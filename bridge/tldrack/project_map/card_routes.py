"""`POST /turn/result`, with which a turn leaves its card, and the `card` op of `/map`, which reads one.

A WRITE IS NOT AN OP OF `/map`, because what is asked there names its project, and a turn may not. Everything that a card is
attributed by is proved here, in this order, and the first thing that is wrong is the answer:

1. the request parses (`invalid`), and it has no field that says who asks;
2. the switch is on (`off`). Up to here nothing of the rack was read;
3. its pane is of a live session with a lineage (`no_session`);
4. that session works in the repository of a project that is on, and where it was (`unknown_project`, `off`, `unplaced`);
5. the LEAD run of the session, when it has one, is that project's too (`unknown_project`). A worker that stands in another repository
   than its step's would leave its card there;
6. its hooks show that the turn it is in ran the command, and not a subagent (`turn_witness.py`: `no_turn`, `not_main`, `unproven_turn`);
7. what it cites is this project's (`reads.py` `have_refs`: `unknown_ref`).

It touches nothing but the project's store: not the session's row, not whether its turn is quiet, not what Laya says of it.

A run that recorded no repository is nobody's, so its worker's card is of the turn alone.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, cast

from tldrack.lead.runs import LeadError
from tldrack.project_map import cards, wire
from tldrack.project_map.access import NO_REF, Caller, own_project
from tldrack.project_map.ops import MapCall, MapRack, Op
from tldrack.project_map.reads import have_refs
from tldrack.project_map.scope import ScopeRefused
from tldrack.project_map.store import MapRefused
from tldrack.turn_witness import NoTurn, RunningTurn

FAULT = "the card could not be kept right now"
NOT_HERE = "this session works in no project whose map is on"
OTHER_PROJECT = "the run of this session is of another project than the directory it works in"


class CardRoutes:
    """What `/turn/result` answers. `log` takes no words of anybody's."""

    def __init__(self, rack: MapRack, *, log: Callable[[str], None]) -> None:
        self.rack = rack
        self.log = log

    def post(
        self, body: bytes, caller: Callable[[], Caller], turn_of: Callable[[str], RunningTurn]
    ) -> tuple[int, Mapping[str, Any]]:
        """`turn_of` gives the turn that a press comes from, or raises NoTurn."""
        try:
            asked = cards.check_write(wire.read_body(body))
            self.rack.check_on()
            return 200, self._keep(asked, caller(), turn_of)
        except wire.MapInvalid as wrong:
            return _refused("invalid", str(wrong))
        except (MapRefused, NoTurn) as refused:
            return _refused(refused.code, str(refused))
        except ScopeRefused as refused:
            return _refused("unplaced", str(refused), refused.reason)
        except (sqlite3.Error, OSError, ValueError, LeadError) as fault:
            self.log(f"  map: turn result: {type(fault).__name__}")
            return 500, {"ok": False, "error": FAULT}

    def _keep(self, asked: cards.CardWrite, caller: Caller, turn_of: Callable[[str], RunningTurn]) -> cards.CardReceipt:
        actor = caller.actor()
        own = own_project(self.rack.store, caller)
        if own is None:
            raise MapRefused("unknown_project", NOT_HERE)
        project = self.rack.store.opened(own.id)
        work = self._work(project.id, actor)
        turn = turn_of(asked["press"])
        have_refs(MapCall(self.rack, caller, project), asked["evidence"])
        kept = cards.save_card(self.rack.store, project.id, actor=actor, turn=turn, work=work, asked=asked)
        return cards.check_receipt(
            {"ok": True, "project": project.wire(), "card": kept.item["id"], "rev": kept.rev, "replayed": kept.replayed}
        )

    def _work(self, project: str, actor: Mapping[str, str]) -> cards.Work | None:
        """What of an open LEAD run the session does, by its lineage: a name is used again."""
        runs, lineage = self.rack.runs, actor["lineage"]
        step = runs.worker_step(actor["name"], lineage)
        if step is not None and step["worker_lineage"] != lineage:
            step = None  # nothing recorded yet whose step it is
        run = runs.run(step["run_id"]) if step is not None else runs.run_for_lead(lineage)
        if run is None or not run["repo"]:
            return None
        if self.rack.store.project_of_record(run["repo"], int(run["created_at"])) != project:
            raise MapRefused("unknown_project", OTHER_PROJECT)
        return cards.Work(run, step)


def _refused(code: str, message: str, reason: str | None = None) -> tuple[int, Mapping[str, Any]]:
    reply = {"ok": False, "code": code, "error": message[: wire.FINDING_ERROR_MAX]}
    return cards.REFUSALS[code], reply if reason is None else {**reply, "reason": reason}


# ── One card is read ──────────────────────────────────────────────────────────────────────────────────────────────


def _card(call: MapCall, asked: cards.CardRequest) -> cards.CardReply:
    view = call.rack.store.read_as_of(call.project.id)
    card = cast("wire.Result | None", view.items([asked["card"]]).get(asked["card"]))
    if card is None:
        raise MapRefused("unknown_ref", NO_REF)
    named = [ref for ref in card["evidence"] if wire.node_kind(ref) == "source"]
    sources = cast("dict[str, wire.SourceRef]", view.items(named))
    return {
        "project": view.project,
        "card": card,
        "sources": [sources[ref] for ref in named if ref in sources],
        "absent": [wire.Absent(id=ref, state="elsewhere", reason=None) for ref in card["evidence"] if ref not in sources],
    }


OPS: Mapping[str, Op] = MappingProxyType({"card": Op("reader", cards.check_request, _card, cards.check_reply)})
