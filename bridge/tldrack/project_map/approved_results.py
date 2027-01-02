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
from tldrack.project_map.goals import roadmap_of
from tldrack.project_map.ops import MapCall
from tldrack.project_map.store import MapView


def approved_checks(call: MapCall, view: MapView) -> Mapping[str, Sequence[Approved]]:
    """By the map's record of a result, each approved check that it came of. The versions of one proposal are one check."""
    approvals = followup.approvals_of(view)
    proven = exact_results(call, view, approvals) if approvals else {}
    kept = {each["proposal"]: each for each in approvals if proven.get(each["proposal"])}
    if not kept:
        return {}
    goals = roadmap_of(view.own("goals")).goals
    asking = cast("dict[str, dict[str, Any]]", view.items([each["question"]["id"] for each in kept.values()]))
    found: dict[str, list[Approved]] = defaultdict(list)
    for name, each in kept.items():
        ref, goal = each["question"]["id"], goals.get(each["goal"])
        check = Approved((ref, *asking.get(ref, {}).get("evidence", ())), tuple(goal["features"]) if goal is not None else ())
        for result in proven[name]:
            found[result].append(check)
    return found


# ── A stand-in until `followup.exact_results` is there, with the same contract ────────────────────────────────────


def exact_results(
    call: MapCall, view: MapView, approvals: Sequence[proposals.Proposal] | None = None
) -> Mapping[str, tuple[str, ...]]:
    """By the id of a proposal, the results that the trail calls proven, in the order in which they came. It reads once for all and writes nothing."""
    kept = followup.approvals_of(view) if approvals is None else approvals
    books = bool(kept) and followup._store_of(call) is not None
    now = [cast(proposals.Proposal, {**each, "there": proposals._there(call, each)}) for each in kept]
    sent = [each for each in now if each["there"] or books]
    board = coverage.board_of(call) if sent else None
    came: dict[str, dict[str, int]] = defaultdict(dict)
    for each in sent if board is not None else ():
        call.check_on()
        for result in _Links(call, each, kept, cast(coverage.Board, board)).results:
            if result["by"] is not None and result["by"]["standing"] == "exact" and result["role"] != "apart":
                came[each["proposal"]][result["ref"]] = result["at"] or 0
    return {name: tuple(sorted(refs, key=lambda ref: (refs[ref], ref))) for name, refs in came.items()}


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
