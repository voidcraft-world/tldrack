"""The goals of a project: what the operator wants of it, in which order, and what was wanted at another time.

A CHANGE IS ONE EVENT of the project, whatever it is: a goal that is written down, revised or split, another order, or an undo. It has each
goal that it touched, whole, and the order if that changed. Nothing removes one, and only an erase (`erase.py`) edits its words, so nothing is kept of a goal but its changes:
`roadmap_of` makes all of it out of them, and the same events always come to the same goals. There is no index to rebuild.

WHAT WAS MEANT THEN. An event has a revision of the project and the time it came, so `roadmap_of` the events up to a moment is what was
meant at it. Of a decision the moment is when it was made (`goal_routes.py`). The map may have read it long after, when the goal was
another one already. Times are whole seconds: a goal that was changed in the second of a decision counts as what was meant.

A GOAL IS AN INTENT. None says that a case holds or that it was reached, and nothing that the map reads changes one: no result, no
merge, no tick of a plan. It names features, plans and decisions by their ids. What those hold stays where it is, and any number of
goals may name the same. A link is looked at once, when it is made: a goal that has it keeps it when what it names is gone.

A CASE KEEPS ITS ID for as long as the project is there, when it is reworded, when its goal is split, and when it moves to another goal. So
what was measured of it can still be found.

A SPLIT LOSES NOTHING. The goal stays as it was, `split`, and its parts take its place in the order. Each case, exclusion and link that it had
is in one of them at least. What should go is taken out of the goal first, which is a change of its own.

AN UNDO IS A CHANGE that brings back what was before the last one, all of it at once: each goal that it touched, and the order. A goal
that was not there before is `ended`, because nothing is removed. An older version than that is brought back by sending it again.

ONE PROJECT'S GOALS ARE ITS OWN. Every statement names the project, and an id of another one is refused as one that never was. They are the
operator's alone (`store.py` § OWN_KINDS).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypedDict, cast

from tldrack.project_map.store import MapRefused, MapStore, Own
from tldrack.project_map.wire import MapInvalid

MAP_GOALS_MAX = 200
#: Changes of one project.
MAP_GOAL_CHANGES_MAX = 1000
MAP_GOALS_OPEN = ("draft", "active", "parked")
#: What the id of a case that is not kept yet starts with. A kept goal has none.
NEW = "new-"

_KIND = "goals"
_NO_GOAL = "this project has no such goal"


class Case(TypedDict):
    id: str
    title: str
    conditions: str | None


class Exclusion(TypedDict):
    """What is not meant: words, and the feature or the case that they are of, if any."""

    title: str
    feature: str | None
    case: str | None


class PlanLink(TypedDict):
    plan: str
    step: str | None


class Says(TypedDict):
    """A goal as the operator sends it."""

    title: str
    owner: str | None
    intent: str | None
    cases: list[Case]
    exclusions: list[Exclusion]
    revisit: str | None
    features: list[str]
    plans: list[PlanLink]
    decisions: list[str]


class Part(TypedDict):
    state: str
    says: Says


class Goal(TypedDict):
    """One version of a goal. The change that made it says the first five but `id`."""

    id: str
    rev: int
    at: int
    act: str
    reason: str | None
    state: str
    split_from: str | None
    title: str
    owner: str | None
    intent: str | None
    cases: list[Case]
    exclusions: list[Exclusion]
    revisit: str | None
    features: list[str]
    plans: list[PlanLink]
    decisions: list[str]


#: What a version has of the change that made it. An event has it once, for all its goals.
_OF_THE_CHANGE = ("rev", "at", "act", "reason")


@dataclass
class Roadmap:
    """The goals of a project after some of its changes (module note). `order` has the open ones, the most important first, and `order_rev`
    is the last change that touched it. `versions` has every goal at each change, the first one first."""

    changes: list[Own] = field(default_factory=list)
    goals: dict[str, Goal] = field(default_factory=dict)
    versions: list[Goal] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    order_rev: int = 0

    @property
    def last(self) -> Own | None:
        return self.changes[-1] if self.changes else None

    def listed(self) -> list[Goal]:
        """Every goal: the open ones in their order, then those that are over, the last one first."""
        over = [goal for goal in self.goals.values() if goal["state"] not in MAP_GOALS_OPEN]
        return [*(self.goals[each] for each in self.order), *sorted(over, key=lambda goal: -goal["rev"])]

    def touched(self, rev: int) -> list[Goal]:
        """The goals that the change at `rev` touched, as it left them."""
        return [goal for goal in self.versions if goal["rev"] == rev]


def roadmap_of(changes: Iterable[Own]) -> Roadmap:
    """What these changes come to. They are all there are up to some moment, the first one first."""
    made = Roadmap()
    for change in changes:
        said = change.said
        made.changes.append(change)
        for each in said["goals"]:
            stamp = {"rev": change.rev, "at": change.at, "act": said["act"], "reason": said["reason"]}
            goal = cast(Goal, {**stamp, **each})
            made.goals[goal["id"]] = goal
            made.versions.append(goal)
        if said["order"] is not None:
            made.order, made.order_rev = list(said["order"]), change.rev
    return made


class Conflict(TypedDict):
    feature: str
    linked_by: list[str]
    excluded_by: list[str]


def conflicts(roadmap: Roadmap) -> list[Conflict]:
    """Each feature that some open goals are about and others leave out. Neither is wrong, and the operator sees both."""
    linked: dict[str, list[str]] = {}
    excluded: dict[str, list[str]] = {}
    for goal in (roadmap.goals[each] for each in roadmap.order):
        for feature in goal["features"]:
            linked.setdefault(feature, []).append(goal["id"])
        for exclusion in goal["exclusions"]:
            if exclusion["feature"] is not None:
                excluded.setdefault(exclusion["feature"], []).append(goal["id"])
    return [
        {"feature": feature, "linked_by": linked[feature], "excluded_by": goals}
        for feature, goals in excluded.items()
        if feature in linked
    ]


# ── The changes ───────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Changed:
    """What a change came to: the goals as it left them, and the order then. `replayed`: it was so before."""

    rev: int
    goals: list[Goal]
    roadmap: Roadmap
    replayed: bool


class Goals:
    """The goals of one project, for the operator. Who asks, and whether the project has what a goal links: `goal_routes.py`."""

    def __init__(self, store: MapStore, project: str) -> None:
        self.store = store
        self.project = project

    def create_goal(self, says: Says, state: str, reason: str | None, *, press: str, asked: object) -> Changed:
        def created(now: Roadmap) -> dict[str, Any]:
            goal = self._new_goal(now, says, state, None)
            return _change("create", reason, [goal], [*now.order, goal["id"]])

        return self._changed(created, press, asked)

    def revise_goal(
        self, goal: str, says: Says, state: str, reason: str | None, *, if_rev: int, press: str, asked: object
    ) -> Changed:
        """Make a goal what it should be, and put it where it should stand."""

        def revised(now: Roadmap) -> dict[str, Any] | None:
            before = _goal(now, goal)
            after = {**before, **self._said(now, says), "state": state}
            if after == before and reason in (None, before["reason"]):
                return None
            _at_rev(goal, before["rev"], if_rev)
            if before["state"] == "split":
                raise MapRefused("bad_transition", "other goals took the place of this one: change those, or undo the split")
            return _change("revise", reason, [after], _placed(now, goal, [goal] if state in MAP_GOALS_OPEN else []))

        return self._changed(revised, press, asked, of=[goal])

    def split_goal(
        self, goal: str, parts: Sequence[Part], reason: str | None, *, if_rev: int, press: str, asked: object
    ) -> Changed:
        def split(now: Roadmap) -> dict[str, Any]:
            before = _goal(now, goal)
            _at_rev(goal, before["rev"], if_rev)
            if before["state"] not in MAP_GOALS_OPEN:
                raise MapRefused("bad_transition", f"a goal that is {before['state']} has nothing to split")
            _check_whole(before, [part["says"] for part in parts])
            made: list[dict[str, Any]] = []
            for part in parts:
                made.append(self._new_goal(now, part["says"], part["state"], goal, beside=made))
            return _change(
                "split", reason, [{**before, "state": "split"}, *made], _placed(now, goal, [each["id"] for each in made])
            )

        return self._changed(split, press, asked)

    def order_goals(self, goals: Sequence[str], *, if_rev: int, press: str, asked: object) -> Changed:
        def ordered(now: Roadmap) -> dict[str, Any] | None:
            if any(goal not in now.goals for goal in goals):
                raise MapRefused("unknown_ref", _NO_GOAL)
            if now.last is None:  # an empty list is what there is, and no change has a revision to answer with
                raise MapRefused("bad_transition", "there is no goal to order")
            if list(goals) == now.order:
                return None
            _at_rev(None, now.order_rev, if_rev)
            if set(goals) != set(now.order):
                raise MapInvalid("request.goals", "are all the open ones, each once")
            return _change("order", None, [], list(goals))

        return self._changed(ordered, press, asked)

    def undo_goals(self, *, if_rev: int, press: str, asked: object) -> Changed:
        """Bring back what was before the last change (module note)."""

        def undone(now: Roadmap) -> dict[str, Any]:
            last = now.last
            if last is None:
                raise MapRefused("bad_transition", "there is nothing to undo")
            _at_rev(None, last.rev, if_rev)
            before = roadmap_of(now.changes[:-1])
            goals = [before.goals.get(each["id"]) or {**each, "state": "ended"} for each in now.touched(last.rev)]
            return _change("undo", None, goals, before.order)

        return self._changed(undone, press, asked)

    # ── Inside ──

    def _changed(
        self, change: Callable[[Roadmap], dict[str, Any] | None], press: str, asked: object, *, of: Sequence[str] = ()
    ) -> Changed:
        """Keep a change. `of`: the goals to answer with when it changes nothing."""
        same = False

        def made(before: list[Own]) -> Mapping[str, Any] | None:
            nonlocal same
            now = roadmap_of(before)
            said = change(now)
            if said is None:
                same = True
                return None
            if len(before) >= MAP_GOAL_CHANGES_MAX:
                raise MapRefused("full", f"the goals of a project have at most {MAP_GOAL_CHANGES_MAX} changes")
            if len(now.goals.keys() | {goal["id"] for goal in said["goals"]}) > MAP_GOALS_MAX:
                raise MapRefused("full", f"a project has at most {MAP_GOALS_MAX} goals, those that are over too")
            if said["order"] == now.order:
                said["order"] = None
            return said

        said, replayed = self.store.change_own(self.project, _KIND, made, press=press, asked=asked)
        roadmap, rev = roadmap_of(said), said[-1].rev
        return Changed(rev, [roadmap.goals[each] for each in of] if same else roadmap.touched(rev), roadmap, replayed)

    def _new_goal(
        self, now: Roadmap, says: Says, state: str, split_from: str | None, *, beside: Collection[Mapping[str, Any]] = ()
    ) -> dict[str, Any]:
        made = self._new_id("goal", now.goals.keys() | {each["id"] for each in beside})
        return {"id": made, "state": state, "split_from": split_from, **self._said(now, says, beside=beside)}

    def _said(self, now: Roadmap, says: Says, *, beside: Collection[Mapping[str, Any]] = ()) -> Says:
        """A goal with an id for each of its cases that is new. Any other has to be one that the project has or had."""
        known = {case["id"] for goal in now.versions for case in goal["cases"]}
        taken = known | {case["id"] for goal in beside for case in goal["cases"]}
        ids: dict[str | None, str | None] = {None: None}
        for case in says["cases"]:
            ids[case["id"]] = case["id"]
            if case["id"].startswith(NEW):
                made = self._new_id("case", taken)
                taken.add(made)
                ids[case["id"]] = made
            elif case["id"] not in known:
                raise MapRefused("unknown_ref", "this project never had such a case")
        said = {
            **says,
            "cases": [{**case, "id": ids[case["id"]]} for case in says["cases"]],
            "exclusions": [{**each, "case": ids[each["case"]]} for each in says["exclusions"]],
        }
        return cast(Says, said)

    def _new_id(self, kind: str, taken: Collection[str]) -> str:
        made = self.store.new_id(kind)
        while made in taken:
            made = self.store.new_id(kind)
        return made


def _change(act: str, reason: str | None, goals: Iterable[Mapping[str, Any]], order: list[str] | None) -> dict[str, Any]:
    kept = [{name: value for name, value in goal.items() if name not in _OF_THE_CHANGE} for goal in goals]
    return {"act": act, "reason": reason, "goals": kept, "order": order}


def _goal(now: Roadmap, goal: str) -> Goal:
    if goal not in now.goals:
        raise MapRefused("unknown_ref", _NO_GOAL)
    return now.goals[goal]


def _at_rev(goal: str | None, rev: int, if_rev: int) -> None:
    if rev != if_rev:
        what = "the goals have" if goal is None else "this goal has"
        raise MapRefused("stale_rev", f"{what} changed since that revision", {"kind": "goals", "goal": goal, "rev": rev})


def _placed(now: Roadmap, goal: str, by: list[str]) -> list[str]:
    """The order with `by` where `goal` is, or at the end when that has no place."""
    if goal not in now.order:
        return [*now.order, *by]
    at = now.order.index(goal)
    return [*now.order[:at], *by, *now.order[at + 1 :]]


def _check_whole(goal: Goal, parts: Sequence[Says]) -> None:
    """Refuse parts that leave out something that the goal has (module note)."""
    had, have = _holds(goal), set().union(*(_holds(part) for part in parts))
    lost = Counter(name for name, _value in had - have)
    if lost:
        raise MapInvalid(
            "request.parts",
            f"have all of the goal between them, and leave out {', '.join(f'{lost[name]} of its {name}' for name in lost)}",
        )


def _holds(says: Goal | Says) -> set[tuple[str, Any]]:
    return {
        *(("cases", case["id"]) for case in says["cases"]),
        *(("exclusions", (each["title"], each["feature"], each["case"])) for each in says["exclusions"]),
        *(("features", each) for each in says["features"]),
        *(("plans", (each["plan"], each["step"])) for each in says["plans"]),
        *(("decisions", each) for each in says["decisions"]),
    }
