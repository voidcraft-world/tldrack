"""Which results came of a check that the operator approved, for whoever says where work belongs (`direction.py`).

WHAT PROVES IT IS THE TRAIL'S TO SAY: owned by `followup.py`, see the note there. This only asks it, of every approved text at once and over one
reading of the project. A trail that is opened reads its runs again and keeps them. This keeps nothing, so it knows a run as the map last read it.

ONLY `exact` COUNTS. A suggested link is a guess, and one that the operator confirmed says that two records are related. Neither does a result
count that the trail sets apart, because it is of work from before the approval.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, cast

from tldrack.project_map import coverage, followup, proposals, wire
from tldrack.project_map.direction import Approved
from tldrack.project_map.ops import MapCall
from tldrack.project_map.store import MapView


def approved_checks(call: MapCall, view: MapView) -> Mapping[str, Sequence[Approved]]:
    """By the map's record of a result, each approved check that it came of. Nothing more of the project is read while no text can prove anything."""
    kept = followup.approvals_of(view)
    books = bool(kept) and followup._store_of(call) is not None
    now = [cast(proposals.Proposal, {**each, "there": proposals._there(call, each)}) for each in kept]
    sent = [each for each in now if each["there"] or books]
    if not sent:
        return {}
    board = coverage.board_of(call)
    asking = cast("dict[str, dict[str, Any]]", view.items([each["question"]["id"] for each in sent]))
    found: dict[str, list[Approved]] = defaultdict(list)
    for each in sent:
        call.check_on()
        ref, goal = each["question"]["id"], board.roadmap.goals.get(each["goal"])
        check = Approved((ref, *asking.get(ref, {}).get("evidence", ())), tuple(goal["features"]) if goal is not None else ())
        for came in _Links(call, each, kept, board).results:
            if came["by"] is not None and came["by"]["standing"] == "exact" and came["role"] != "apart":
                found[came["ref"]].append(check)
    return found


class _Links(followup._Trace):
    """The trail of one text as far as its links and results, on a board that all of them share."""

    def __init__(
        self, call: MapCall, kept: proposals.Proposal, others: Sequence[proposals.Proposal], board: coverage.Board
    ) -> None:
        self.call, self.project, self.board = call, call.project.id, board
        self.kept, self.others, self.since = kept, others, kept["at"]
        self.question = followup.question_id(self.project, kept["question"])
        target = kept["target"]
        locator = {"kind": "plan_step", "plan": target["plan"], "step": target["step"]} if target is not None else None
        self.plan_step = wire.source_id(self.project, locator) if locator is not None else None
