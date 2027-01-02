"""Which closed branch of a project is worth another look, because something came that is against what it was closed for.

A BRANCH is a decision that the operator answered, or an idea that the operator settled, parked or declined. This module invites the operator to
reconsider one. It reopens, closes, edits and starts nothing: the reason that closed a branch and the state it is in stay as they are until the
operator changes them where that is done (`ideas.py`, the inbox).

WHAT IT TAKES, all of it (`changed_premise`):

- an ACTIVE goal names the branch: the goal links the decision, or the operator linked the idea to the goal. A goal that was split has the
  parts that are active in its place. With no such goal nobody said that the branch still matters, and nothing is looked for.
- a CONTRARY record that can be read now: one that the operator read against a case of that goal and found against it (`coverage.py`
  `case_state`, which alone says what counts for a case), or a result that a known link says contradicts the branch or a result that it
  rests on, and that says where it holds. A suggested link, a draft and a record that only is near are none.
- it came AFTER the branch was closed. What the operator knew then is no change. The moment of a decision is when it was made, for the map
  may have read it long after (`goals.py`); of all else it is the order in which the map took them.

So support that went stale, a source that changed and a case that nothing shows are no reason alone. They are in the notice as what is still
missing, once something contrary is there.

ONE CHANGED PREMISE IS ONE INVITATION. A record that is found by two cases and a link is one fact with three `paths`. One test that was run
twice, at the same revision, under the same conditions, on the same paths and against the same thing, is one fact, and so is a card that only
retells the result that it cites. A fact that is against several branches is of the one that it is nearest to (`MAP_REVISIT_RELEVANCE`), or
of these the one that was closed last, and the others are in `also`. Once the operator decided that branch anew with the fact there, the fact is
spent for those that it is no nearer to.

WHAT THE OPERATOR SAW IS NOT SAID AGAIN. A dismissal is of a branch and of each test behind its facts (`Test.names`): what was looked at, at
which revision and under which conditions, or the saved report when it does not say. So the same record by another way, or the same again after
a head moved and came back, stays dismissed. Another test, or the operator's reading of the same record at another revision, is new. When in
doubt it is new: an invitation too many is dismissed again, and one that is lost is not missed by anybody. A dismissal is an event of the
operator alone (`store.py` § OWN_KINDS), and is taken back the same way.

THE ORDER IS THREE FACTS: how near the evidence is to the branch, whether it still is what the operator read, and what the next check costs as far
as anybody said. Then the newest. A contradiction that went stale still stands, for only the operator takes one back.

A NOTICE IS A CUE, so it shares the slots of a day with the reading digest: owned by `digest.py`, see the note there. What found no slot, or
had one on an earlier day, is in the whole list, which opens on a press.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import compact_json
from tldrack.project_map import wire
from tldrack.project_map.coverage import Board, CaseRow, Found, Item, board_of, case_state
from tldrack.project_map.coverage import KIND as CASES
from tldrack.project_map.digest import DigestSlots, local_day
from tldrack.project_map.goals import Case, Goal, Roadmap, roadmap_of
from tldrack.project_map.ideas import goals_of_ideas
from tldrack.project_map.ops import MapCall
from tldrack.project_map.return_point import still_open
from tldrack.project_map.store import MapRefused, MapView, Own

KIND = "revisits"
MAP_REVISIT_RELEVANCE = ("link", "evidence", "goal")
MAP_REVISIT_FRESH = ("fresh", "stale")
MAP_REVISIT_COST = ("read", "stated", "unknown")
MAP_REVISIT_CHECKS = ("compare", "repeat", "test", "weakest")
MAP_REVISIT_PATHS = ("link", "evidence", "case")
MAP_REVISIT_TURNS = ("replace", "reopen")
#: Facts, missing cases and other branches that one notice names. `more` counts the rest.
MAP_REVISIT_PARTS_MAX = 10
#: Presses of one project that dismiss a notice or bring one back.
MAP_REVISIT_CHANGES_MAX = 2000

#: The states of a branch that is closed, by the kind of its record.
MAP_REVISIT_STATES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {"decision": ("answered",), "idea": ("settled", "parked", "declined")}
)


class RevisitBranch(TypedDict):
    """The branch as it was closed. `rev` and `at` are of that, and `answer` is there for a decision alone."""

    id: str
    kind: str
    state: str
    title: str
    answer: str | None
    reason: str | None
    revisit: str | None
    rev: int
    at: int


class OtherBranch(TypedDict):
    id: str
    kind: str
    state: str
    title: str


class RevisitGoal(TypedDict):
    id: str
    rev: int
    title: str


class Path(TypedDict):
    """One way by which a fact is against the branch. `reason`: what the operator, or the link, says of it there."""

    by: str
    goal: str | None
    case: str | None
    title: str | None
    reason: str | None


class RevisitFact(TypedDict):
    """`repeats`: how many other records are of the same test. `known`: the operator dismissed the notice with this in it before."""

    ref: str
    kind: str
    title: str
    said: str | None
    conditions: str | None
    revision: str | None
    at: int
    stale: list[str]
    paths: list[Path]
    repeats: int
    source: str | None
    owner: str | None
    known: bool


class MissingCase(TypedDict):
    """A case of a goal of the branch that nothing supports now. `stale`: how many records for it or against it are."""

    goal: str
    case: str
    title: str
    conditions: str | None
    state: str
    stale: int


class RevisitCheck(TypedDict):
    kind: str
    text: str | None
    ref: str


class RevisitOrder(TypedDict):
    relevance: str
    fresh: str
    cost: str


class More(TypedDict):
    also: int
    facts: int
    missing: int


class Notice(TypedDict):
    """`key` is of the branch and of all its evidence. `shown_on`: the day on which it had a slot last."""

    key: str
    branch: RevisitBranch
    also: list[OtherBranch]
    goals: list[RevisitGoal]
    facts: list[RevisitFact]
    missing: list[MissingCase]
    more: More
    check: RevisitCheck
    turn: str
    order: RevisitOrder
    dismissed: bool
    shown_on: str | None


# ── A branch ──────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Came:
    """When something came: its place in the project, and the time."""

    rev: int
    at: int


@dataclass(frozen=True)
class Stance:
    """What the operator held of a branch, from one revision on. `made`: when a decision was made, if its owner says."""

    closed: bool
    said: tuple[str | None, ...]
    since: Came
    made: int | None

    def before(self, came: Came) -> bool:
        return self.made < came.at if self.made is not None else self.since.rev < came.rev


@dataclass(frozen=True)
class Branch:
    """`stances` has the last one first. `goals`: the active ones that name it."""

    item: dict[str, Any]
    goals: tuple[str, ...]
    stances: tuple[Stance, ...]

    @property
    def ref(self) -> str:
        return cast(str, self.item["id"])

    @property
    def now(self) -> Stance:
        return self.stances[0]

    @cached_property
    def rests_on(self) -> frozenset[str]:
        return frozenset(self.item["evidence"])

    def then(self, came: Came) -> Stance | None:
        """What was held when something came."""
        return next((stance for stance in self.stances if stance.before(came)), None)


def _stances(view: MapView, ref: str) -> tuple[Stance, ...]:
    """An edit that leaves the state and the reason as they were is no other stance."""
    versions, _ = view.history(ref, limit=wire.MAP_PAGE_MAX)
    found: list[Stance] = []
    for version in cast("list[dict[str, Any]]", versions[::-1]):
        said = (version["state"], version["reason"], version.get("answer"))
        if found and found[-1].said == said:
            continue
        closed = version["state"] in MAP_REVISIT_STATES[version["kind"]]
        made = version["effective_at"] if version["kind"] == "decision" else None
        found.append(Stance(closed, said, Came(version["rev"], version["observed_at"]), made))
    return tuple(found[::-1])


def _active(roadmap: Roadmap, goal: str) -> list[str]:
    """A goal when it is active, or the active ones that took its place."""
    held = roadmap.goals.get(goal)
    if held is None or held["state"] != "split":
        return [goal] if held is not None and held["state"] == "active" else []
    return [each for part in roadmap.goals.values() if part["split_from"] == goal for each in _active(roadmap, part["id"])]


def branches_of(call: MapCall, view: MapView, roadmap: Roadmap) -> list[Branch]:
    """Every branch that an active goal names and that was closed at some time, which an open one may have been."""
    named: dict[str, dict[str, None]] = defaultdict(dict)
    for goal in roadmap.goals.values():
        if goal["state"] == "active":
            for decision in goal["decisions"]:
                named[decision][goal["id"]] = None
    for idea, goals in goals_of_ideas(call.rack.store, view.project["id"]).items():
        for each in (heir for goal in goals for heir in _active(roadmap, goal)):
            named[idea][each] = None
    held: dict[str, Any] = {}
    refs = sorted(named)
    for start in range(0, len(refs), wire.MAP_REPLY_MAX):
        held.update(view.items(refs[start : start + wire.MAP_REPLY_MAX]))
    found = []
    for ref, item in held.items():
        if item.get("kind") in MAP_REVISIT_STATES and still_open(view, call.rack.index, ref):
            stances = _stances(view, ref)
            if any(stance.closed for stance in stances):
                found.append(Branch(item, tuple(named[ref]), stances))
    return found


# ── What is against one ───────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Test:
    """One record that is against something, by one way. `names`: what makes another one the same test (module note)."""

    __test__ = False  # no case of pytest, whatever module has it in sight

    item: Item
    came: Came
    path: Path
    names: frozenset[str]
    conditions: str | None
    revision: str | None
    stale: tuple[str, ...]
    lost: bool


@dataclass(frozen=True)
class Fact:
    """What is one changed premise: every test of it, the newest first."""

    tests: tuple[Test, ...]

    @cached_property
    def first(self) -> Test:
        """The one that speaks for it: one that still is what was read, or else the newest."""
        return next((test for test in self.tests if not test.stale), self.tests[0])

    def seen_in(self, names: Collection[str]) -> bool:
        return all(not test.names.isdisjoint(names) for test in self.tests)


def _named(*parts: object) -> str:
    return hashlib.sha256(compact_json(list(parts)).encode("utf-8")).hexdigest()


def _plain(text: str | None) -> str | None:
    return " ".join(text.casefold().split()) if text is not None else None


class Against:
    """What the board of a project has against the branches that its goals name."""

    def __init__(self, board: Board) -> None:
        self.board = board
        self.view = board.view
        self.cases: dict[str, list[tuple[Case, CaseRow, list[Found]]]] = {}
        self.versions: dict[tuple[str, int], Mapping[str, Any] | None] = {}
        self.changes: dict[tuple[str, str], list[Own]] = defaultdict(list)
        for change in self.view.own(CASES):
            self.changes[change.said["case"], change.said["ref"]].append(change)
        self.tests: dict[str, list[tuple[Case, list[Test]]]] = {}
        #: What is against something by itself, so that a card with no test of its own can only retell it.
        self.contrary = {edge["from_id"] for edge in board.contrary} | {
            ref for held in board.readings.values() for ref, last in held.items() if last.said["verdict"] == "contradicts"
        }

    def cases_of(self, goal: Goal) -> list[tuple[Case, CaseRow, list[Found]]]:
        if goal["id"] not in self.cases:
            self.cases[goal["id"]] = [(case, *case_state(self.board, goal, case)) for case in goal["cases"]]
        return self.cases[goal["id"]]

    def _tests_of(self, goal: Goal) -> list[tuple[Case, list[Test]]]:
        """The records that the operator found against each case that the goal asks proof of."""
        if goal["id"] not in self.tests:
            self.tests[goal["id"]] = [
                (
                    case,
                    [
                        self._read_as(goal, case, each)
                        for each in found
                        if each.reading is not None and each.reading["verdict"] == "contradicts"
                    ],
                )
                for case, row, found in self.cases_of(goal)
                if row["state"] != "excluded"
            ]
        return self.tests[goal["id"]]

    def against(self, branch: Branch) -> dict[str, list[Test]]:
        """Each test that is against a branch, by how near it is, whenever it came."""
        found: dict[str, list[Test]] = defaultdict(list)
        for edge in self.board.contrary:
            near = "link" if edge["to_id"] == branch.ref else "evidence" if edge["to_id"] in branch.rests_on else None
            if near is not None and (test := self._linked(edge, near)) is not None:
                found[near].append(test)
        for goal in (self.board.roadmap.goals[each] for each in branch.goals):
            for case, tests in self._tests_of(goal):
                held = self.board.readings.get(case["id"], {})
                rests = any(held[ref].said["verdict"] == "supports" for ref in branch.rests_on & held.keys())
                found["evidence" if rests else "goal"].extend(tests)
        return found

    def _read_as(self, goal: Goal, case: Case, found: Found) -> Test:
        item, changes = found.item, self.changes[case["id"], found.item.ref]
        names = self._names(item, changes[-1].said["seen"], case["id"])
        first = changes[-1]
        for change in reversed(changes):  # it was against the case since the first of those that said so of the same test
            if change.said["verdict"] != "contradicts" or self._names(item, change.said["seen"], case["id"]) != names:
                break
            first = change
        reading = cast("dict[str, Any]", found.reading)
        then = self._version(item, changes[-1].said["seen"])
        scope = (then or {}).get("scope") or {}
        return Test(
            item=item,
            came=Came(first.rev, first.at),
            path=Path(by="case", goal=goal["id"], case=case["id"], title=case["title"], reason=reading["reason"]),
            names=names,
            conditions=reading["conditions"] or scope.get("conditions") or case["conditions"],
            revision=scope.get("revision"),
            stale=tuple(reading["stale"]),
            lost=found.group == "unavailable",
        )

    def _linked(self, edge: wire.Edge, near: str) -> Test | None:
        item = self.board.item(edge["from_id"])
        then = self._version(item, {"rev": edge["rev"]})
        scope = (then or {}).get("scope")
        if scope is None or item.ref in self.board.replaced:
            return None
        proofs = self.view.items(edge["evidence"]).values()
        shut = any(cast("dict[str, Any]", each).get("coverage", {}).get("state") in ("missing", "unavailable") for each in proofs)
        return Test(
            item=item,
            came=Came(edge["rev"], edge["observed_at"]),
            path=Path(by=near, goal=None, case=None, title=None, reason=edge["reason"]),
            names=self._names(item, {"rev": edge["rev"]}, edge["to_id"]),
            conditions=scope["conditions"],
            revision=scope["revision"],
            stale=("record",) if item.standing == "stale" else (),
            lost=item.lost or shut,
        )

    def _version(self, item: Item, seen: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
        """A result as it was when it was read. A finding and a review have no versions here."""
        if item.kind != "result" or not seen:
            return None
        key = item.ref, seen["rev"]
        if key not in self.versions:
            held, _ = self.view.history(item.ref, limit=1, before=seen["rev"] + 1)
            self.versions[key] = cast("Mapping[str, Any]", held[0]) if held else None
        return self.versions[key]

    def _names(self, item: Item, seen: Mapping[str, Any] | None, of: str) -> frozenset[str]:
        then = self._version(item, seen)
        if then is None:
            return frozenset([_named(item.ref, (seen or {}).get("revision"))])
        pinned = _pinned(then)
        if pinned is not None:
            return frozenset([_own_name(then), _named("same", pinned, of)])
        retold = [ref for ref in self.board.cites.get(item.ref, ()) if ref in self.contrary]
        told = self.view.items(retold).values() if retold else ()
        return frozenset([_own_name(then), *(_own_name(cast("Mapping[str, Any]", each)) for each in told)])


def _own_name(result: Mapping[str, Any]) -> str:
    """One result as it was measured, or when it does not say, as it was saved."""
    pinned, proof = _pinned(result), result["proof"]
    saved = proof.get("digest") or proof.get("head") or proof.get("commit")
    return _named(result["id"], pinned) if pinned is not None else _named(result["id"], saved, _plain(result["title"]))


def names_of(result: Mapping[str, Any], against: Iterable[str]) -> list[str]:
    """Every name that one version of a result can have as evidence against one of these (`Against._names`)."""
    pinned = _pinned(result)
    return [_own_name(result), *(_named("same", pinned, of) for of in sorted(against) if pinned is not None)]


def outcome_of(branch: str, name: str) -> str:
    """What a receipt is of: one test, for one branch."""
    return _named(KIND, branch, name)


def _pinned(result: Mapping[str, Any]) -> list[Any] | None:
    """What a result was measured on and under, when it says both. An unknown is never the same as another one."""
    scope = result["scope"]
    if scope is None or scope["revision"] is None or scope["conditions"] is None:
        return None
    return [scope["revision"], _plain(scope["conditions"]), sorted(scope["paths"])]


def _as_facts(tests: Iterable[Test]) -> list[Fact]:
    """The same premise once (module note)."""
    groups: list[tuple[set[str], list[Test]]] = []
    for test in tests:
        keys = {test.item.ref, *test.names}
        same = [group for group in groups if group[0] & keys]
        for group in same:
            groups.remove(group)
        held = [each for group in same for each in group[1]]
        groups.append((keys.union(*(group[0] for group in same)), held if test in held else [test, *held]))
    return [
        Fact(tuple(sorted(held, key=lambda test: (-test.came.rev, test.item.ref, test.path["by"])))) for _keys, held in groups
    ]


@dataclass
class Premise:
    """A branch with each fact that changed it and how near that is."""

    branch: Branch
    facts: list[tuple[Fact, str]] = field(default_factory=list)
    also: dict[str, Branch] = field(default_factory=dict)


def changed_premise(against: Against, branches: Collection[Branch]) -> tuple[list[Premise], int]:
    """Each closed branch with what came against it since, every fact with one branch, and how many facts cannot be read now."""
    open_to: list[tuple[Branch, str, Test]] = []
    spent: list[tuple[str, Test]] = []
    for branch in branches:
        if branch.ref in against.board.replaced:
            continue
        found = against.against(branch)
        every = [test for tests in found.values() for test in tests]
        for how in MAP_REVISIT_RELEVANCE:
            for test in found.get(how, ()):
                then = branch.then(test.came)
                if then is None or not then.closed or test.item.ref in branch.rests_on:
                    continue
                if any(not then.before(other.came) and test.names & other.names for other in every):
                    continue  # by another way the operator knew of it when the branch was closed
                if then is branch.now:
                    open_to.append((branch, how, test))
                else:
                    spent.append((how, test))
    premises: dict[str, Premise] = {}
    lost = 0
    for fact in _as_facts([test for _branch, _how, test in open_to]):
        of: dict[str, Branch] = {}
        near: dict[str, str] = {}
        for branch, how, test in open_to:
            if test in fact.tests:
                of[branch.ref] = branch
                near[branch.ref] = min(near.get(branch.ref, how), how, key=MAP_REVISIT_RELEVANCE.index)
        lead = min(of.values(), key=lambda each: (MAP_REVISIT_RELEVANCE.index(near[each.ref]), -each.now.since.rev, each.ref))
        names = {name for test in fact.tests for name in test.names}
        if any(
            test.names & names and MAP_REVISIT_RELEVANCE.index(how) <= MAP_REVISIT_RELEVANCE.index(near[lead.ref])
            for how, test in spent
        ):
            continue
        seen = tuple(test for test in fact.tests if not test.lost)
        if not seen:
            lost += 1
            continue
        premise = premises.setdefault(lead.ref, Premise(lead))
        premise.facts.append((Fact(seen), near[lead.ref]))
        premise.also.update({ref: branch for ref, branch in of.items() if ref != lead.ref})
    return list(premises.values()), lost


# ── What the operator is told ─────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Candidate:
    """A notice with what is kept when it is shown or dismissed. `pairs`: each branch and record that it speaks of, and `known_pairs` those
    that the operator dismissed before."""

    notice: Notice
    branches: tuple[str, ...]
    names: tuple[str, ...]
    fresh_names: tuple[str, ...]
    pairs: frozenset[tuple[str, str]]
    known_pairs: frozenset[tuple[str, str]]

    @property
    def ref(self) -> str:
        return self.notice["branch"]["id"]

    @property
    def outcomes(self) -> tuple[str, ...]:
        """What a receipt of it is of: each test that was not dismissed, for each branch."""
        return tuple(outcome_of(branch, name) for branch in self.branches for name in self.fresh_names)


@dataclass(frozen=True)
class Candidates:
    """`standing` in their order, `dismissed` with the newest first, and how many facts cannot be read now."""

    standing: list[Candidate]
    dismissed: list[Candidate]
    unavailable: int


def dismissed_of(changes: Iterable[Own]) -> set[tuple[str, str]]:
    """The branches and tests that the operator does not want to hear of together."""
    held: set[tuple[str, str]] = set()
    for change in changes:
        pairs = {(branch, name) for branch in change.said["branches"] for name in change.said["names"]}
        held = held | pairs if change.said["dismissed"] else held - pairs
    return held


def revisit_candidates(call: MapCall, against: Against | None = None) -> Candidates:
    """Each branch to reconsider now, in order. It starts nothing and keeps nothing. A project where no active goal names a closed branch
    has none, and nothing else of it is opened for that."""
    store, project = call.rack.store, call.project.id
    view = against.view if against else store.read_as_of(project)
    branches = branches_of(call, view, against.board.roadmap if against else roadmap_of(view.own("goals")))
    if not any(branch.now.closed for branch in branches):
        return Candidates([], [], 0)
    against = against or Against(board_of(call))
    premises, lost = changed_premise(against, branches)
    held = dismissed_of(against.view.own(KIND))
    shown = DigestSlots(store).days_of(project)
    found = [_candidate(against, premise, held, shown) for premise in premises]
    found.sort(key=_place)
    return Candidates(
        [each for each in found if not each.notice["dismissed"]], [each for each in found if each.notice["dismissed"]], lost
    )


def _place(each: Candidate) -> tuple[Any, ...]:
    order, facts = each.notice["order"], each.notice["facts"]
    ranks = (
        MAP_REVISIT_RELEVANCE.index(order["relevance"]),
        MAP_REVISIT_FRESH.index(order["fresh"]),
        MAP_REVISIT_COST.index(order["cost"]),
    )
    return *ranks, -max(fact["at"] for fact in facts), each.ref


def _candidate(
    against: Against, premise: Premise, held: Collection[tuple[str, str]], shown: Mapping[str, str | None]
) -> Candidate:
    branch, goals = premise.branch, against.board.roadmap.goals
    dropped = {name for ref, name in held if ref == branch.ref}
    marked = [(fact, how, fact.seen_in(dropped)) for fact, how in premise.facts]
    gone = all(known for _fact, _how, known in marked)
    # What is new leads, then what is nearest, then what still is what was read, then the newest.
    marked.sort(
        key=lambda each: (each[2], MAP_REVISIT_RELEVANCE.index(each[1]), bool(each[0].first.stale), -each[0].first.came.rev)
    )
    told = [each for each in marked if gone or not each[2]]
    lead = marked[0][0].first
    check = _check(branch, lead)
    names = sorted({name for fact, _how, _known in marked for test in fact.tests for name in test.names})
    fresh = sorted({name for fact, _how, _known in told for test in fact.tests for name in test.names})
    missing = _missing(against, branch, {test.path["case"] for fact, _how, _known in told for test in fact.tests})
    also = sorted(premise.also.values(), key=lambda each: -each.now.since.rev)
    most = MAP_REVISIT_PARTS_MAX
    notice: Notice = {
        "key": "sha256:" + _named(branch.ref, branch.now.since.rev, names),
        "branch": _branch(branch),
        "also": [_other(each) for each in also[:most]],
        "goals": [_goal(goals[each]) for each in branch.goals],
        "facts": [_fact(fact, known) for fact, _how, known in marked[:most]],
        "missing": missing[:most],
        "more": {"also": max(len(also) - most, 0), "facts": max(len(marked) - most, 0), "missing": max(len(missing) - most, 0)},
        "check": check,
        "turn": "replace" if branch.item["kind"] == "decision" else "reopen",
        "order": {
            "relevance": min((how for _fact, how, _known in told), key=MAP_REVISIT_RELEVANCE.index),
            "fresh": "stale" if all(fact.first.stale for fact, _how, _known in told) else "fresh",
            "cost": "read" if check["kind"] == "compare" else "unknown" if check["kind"] == "weakest" else "stated",
        },
        "dismissed": gone,
        "shown_on": None,
    }
    refs = (branch.ref, *(each.ref for each in also))
    pairs, known_pairs = (
        frozenset((ref, test.item.ref) for ref in refs for fact, _how, known in marked if known or every for test in fact.tests)
        for every in (True, False)
    )
    made = Candidate(notice, refs, tuple(names), tuple(fresh), pairs, known_pairs)
    days = [shown[outcome] for outcome in made.outcomes if outcome in shown]
    notice["shown_on"] = max((day for day in days if day is not None), default=None)
    return made


def _other(branch: Branch) -> OtherBranch:
    item = branch.item
    return {"id": branch.ref, "kind": item["kind"], "state": item["state"], "title": item["title"]}


def _branch(branch: Branch) -> RevisitBranch:
    item, now = branch.item, branch.now
    return {
        **_other(branch),
        "answer": item.get("answer"),
        "reason": item["reason"],
        "revisit": item["revisit"],
        "rev": now.since.rev,
        "at": now.made if now.made is not None else now.since.at,
    }


def _goal(goal: Goal) -> RevisitGoal:
    return {"id": goal["id"], "rev": goal["rev"], "title": goal["title"]}


def _fact(fact: Fact, known: bool) -> RevisitFact:
    first, item = fact.first, fact.first.item
    paths: list[Path] = []
    for test in fact.tests:
        if test.item.ref == item.ref and test.path not in paths:
            paths.append(test.path)
    return {
        "ref": item.ref,
        "kind": item.kind,
        "title": cast(str, item.title),
        "said": item.said,
        "conditions": first.conditions,
        "revision": first.revision,
        "at": first.came.at,
        "stale": list(first.stale),
        "paths": paths[:MAP_REVISIT_PARTS_MAX],
        "repeats": len({test.item.ref for test in fact.tests}) - 1,
        "source": item.source,
        "owner": item.owner,
        "known": known,
    }


def _missing(against: Against, branch: Branch, first: Collection[str | None]) -> list[MissingCase]:
    """What nothing supports now, those that the facts are against first. One that is left out of its goal needs no proof."""
    found: dict[str, MissingCase] = {}
    for goal in (against.board.roadmap.goals[each] for each in branch.goals):
        for case, row, _ in against.cases_of(goal):
            if row["state"] in ("supported", "excluded") or case["id"] in found:
                continue
            found[case["id"]] = {
                "goal": goal["id"],
                "case": case["id"],
                "title": case["title"],
                "conditions": case["conditions"],
                "state": row["state"],
                "stale": row["stale"],
            }
    return sorted(found.values(), key=lambda each: each["case"] not in first)


def _check(branch: Branch, lead: Test) -> RevisitCheck:
    """The smallest check that could come out either way, in words that somebody wrote. None of them is a guess: with none, `text` is null."""
    case = lead.path["title"]
    if lead.stale:  # it says something else now, so reading it again is enough
        return {"kind": "compare", "text": case or branch.item["title"], "ref": lead.item.ref}
    if lead.conditions is not None:
        return {"kind": "repeat", "text": lead.conditions, "ref": lead.item.ref}
    if branch.item.get("test") is not None:
        return {"kind": "test", "text": branch.item["test"], "ref": branch.ref}
    return {"kind": "weakest", "text": case or lead.item.limits, "ref": lead.item.ref}


# ── A day's slots, and a dismissal ────────────────────────────────────────────────────────────────────────────────


class Cues:
    """Which notices may be shown today. `take` keeps that one was, which only a press of the operator's comes to."""

    def __init__(self, call: MapCall) -> None:
        self.slots = DigestSlots(call.rack.store)
        self.project = call.project.id
        self.now = int(call.rack.store.clock())
        self.day = local_day(self.now)
        self.refused: set[str] = set()

    def may_show(self, standing: Iterable[Candidate]) -> list[Candidate]:
        """Those that have a slot of today, and as many of the new ones as there are slots left, in their order."""
        room, today = self.slots.room(self.project, self.day)
        had = self.slots.days_of(self.project).keys()
        found = []
        for each in standing:
            if each.ref in today:
                found.append(each)
            elif room > 0 and each.ref not in self.refused and not had >= set(each.outcomes):
                room -= 1
                found.append(each)
        return found

    def take(self, shown: Iterable[Candidate]) -> bool:
        """Keep that these are shown. False: another tab, or another project, took the last slot meanwhile."""
        for each in shown:
            if not self.slots.take(self.project, self.day, self.now, each.ref, each.outcomes):
                self.refused.add(each.ref)
        return not self.refused.intersection(each.ref for each in shown)


def dismiss(call: MapCall, asked: Mapping[str, Any]) -> tuple[int, bool]:
    """Keep that the operator does not want to hear of a notice again, or does. The revision, and whether it was so before."""
    found = revisit_candidates(call)
    held = next((each for each in (*found.standing, *found.dismissed) if each.ref == asked["branch"]), None)

    def made(before: list[Own]) -> Mapping[str, Any] | None:
        if held is None:
            raise MapRefused("unknown_ref", "there is nothing to reconsider about that now")
        if held.notice["key"] != asked["key"]:
            raise MapRefused("bad_transition", "its evidence changed since: read it again")
        pairs = {(branch, name) for branch in held.branches for name in held.names}
        so = dismissed_of(before)
        if asked["dismissed"] and pairs <= so:
            return None
        if not asked["dismissed"] and not pairs & so:
            raise MapRefused("bad_transition", "that was not dismissed")
        if len(before) >= MAP_REVISIT_CHANGES_MAX:
            raise MapRefused("full", "this project has all the dismissals that it may have")
        return {"branches": list(held.branches), "names": list(held.names), "dismissed": asked["dismissed"]}

    call.check_on()
    kept, replayed = call.rack.store.change_own(call.project.id, KIND, made, press=asked["press"], asked=asked)
    return kept[-1].rev, replayed
