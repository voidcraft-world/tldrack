"""Which results came of a check that the operator approved, for whoever says where work belongs (`direction.py`).

WHAT PROVES IT IS THE TRAIL'S TO SAY: owned by `exact_results` of `followup.py`, see the note there. This only asks it, of every approved text at
once, and adds what each text was for. A merge can be among them. What is made of one: owned by `direction.py`, see the note there.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, cast

from tldrack.project_map import followup
from tldrack.project_map.direction import Approved
from tldrack.project_map.goals import roadmap_of
from tldrack.project_map.ops import MapCall
from tldrack.project_map.store import MapView


def approved_checks(call: MapCall, view: MapView) -> Mapping[str, Sequence[Approved]]:
    """By the map's record of a result, each approved check that it came of. The versions of one proposal are one check."""
    approvals = followup.approvals_of(view)
    proven = followup.exact_results(call, view, approvals) if approvals else {}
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
