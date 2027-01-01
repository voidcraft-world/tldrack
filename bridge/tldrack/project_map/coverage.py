"""Which cases of a goal something shows, which nothing does, and what is near one without showing it.

A CASE IS WHAT THE OPERATOR WROTE DOWN (`goals.py`), and its goal's cases are the denominator. An excluded one is in sight and not in it.

NOTHING SHOWS A CASE UNTIL THE OPERATOR READ IT AGAINST THAT CASE. A reading is one record of the project, one case, a verdict (it
`supports` the case, `contradicts` it, or measured something `elsewhere`) and why, with what it was measured under. No title, condition or
number is ever compared to make one: a measurement of the processor and one of scrolling read alike, and only one of them is about
scrolling. What is near a case and was not read against it is `unread`, with why it is near, and shows nothing. That is a place to look and
no gap, and a case that nothing shows is no proof that work is needed.

EACH RECORD IS IN ONE GROUP (`MAP_CASE_GROUPS`). One that cannot be read now is `unavailable` whatever its verdict was, and is neither for
the case nor missing from it. What it held is not said again: its id is left, why it cannot be read, the way to its source, and the
operator's own reading of it.

WHAT A CASE COMES TO, the first that holds (`state_of`):

1. `excluded`: the goal asks no proof of it.
2. `contradicted`: a record that can be read is against it, also when that is stale or others are for it. Nothing outvotes one.
3. `supported`: a record that can be read is for it, and is not stale.
4. `unavailable`: what was for or against it cannot be read now. Nobody can tell.
5. `unmeasured`: none of these. All that is for it may be stale.

`conflicting` is beside that: the operator read one record for it and one against it, readable or not. Records are counted and what they
measured is never added up.

STALE (`MAP_CASE_STALE`): the `case` says something else since, the `record` does, or its source or revision does, or another `replaced` it.
The reading stays in sight until the operator makes another. Work that came after a measurement does not make it stale by itself.

THE LAST READING OF A RECORD AGAINST A CASE IS THE ONE THAT COUNTS, and those before it stay in the project's events. A mistaken one is
taken back by reading the record as `elsewhere`, also when it cannot be read any more: that is the one thing to say of such a record.

A READING IS OF THE OPERATOR ALONE, an event like a goal (`store.py` § OWN_KINDS): none is edited or removed, and a case keeps its own when it
moves to another goal. AT ANOTHER TIME the goals, the readings and the results are those of then, and what came later is not there. Whether a
source can be read is asked now, for an old date gives nobody access.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any, TypedDict, cast

from tldrack.project_map import wire
from tldrack.project_map.direction import Entry, Evidence, Mapped, Windows, body_of, evidence_of, map_record
from tldrack.project_map.features import features_for_path, features_for_record, rules_of, version_at
from tldrack.project_map.goals import Case, Goal, Roadmap, roadmap_of
from tldrack.project_map.history_sources import HistoryRecord
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import NOT_CHECKED, REMOVED, area_of
from tldrack.project_map.store import MapRefused, MapView, Own

#: Readings of one project, those that were made anew too.
MAP_CASE_CHANGES_MAX = 2000
#: Records that one case is read against.
MAP_CASE_READ_MAX = 100
MAP_CASE_KINDS = ("result", "finding", "review")
MAP_CASE_STATES = ("supported", "contradicted", "unmeasured", "unavailable", "excluded")
MAP_CASE_VERDICTS = ("supports", "contradicts", "elsewhere")
MAP_CASE_GROUPS = ("supports", "contradicts", "elsewhere", "unavailable", "unread")
MAP_CASE_STALE = ("case", "record", "replaced")
#: Why something is near a case, the strongest first: a link says that it contradicts what was read, or it is work of something the goal links.
MAP_CASE_NEAR = ("contradicts", "decision", "plan", "feature")
#: The verdicts that say something of the case.
_TELLING = ("supports", "contradicts")

KIND = "cases"


class CaseWords(TypedDict):
    title: str
    conditions: str | None


class Reading(TypedDict):
    """What the operator made of one record. `case` is what the case said then."""

    rev: int
    at: int
    verdict: str
    reason: str
    conditions: str | None
    case: CaseWords
    stale: list[str]


@dataclass(frozen=True)
class Item:
    """One record that a case can be read against, as it is at the moment that is asked about. `seen` is what of it makes a reading stale.
    `measures`: it is a look at something, and no more than a delivery."""

    ref: str
    kind: str
    title: str | None
    coverage: wire.Coverage
    state: str | None = None
    said: str | None = None
    limits: str | None = None
    scope: wire.Scope | None = None
    actor: Mapping[str, str] | None = None
    effective_at: int | None = None
    observed_at: int | None = None
    standing: str = "unknown"
    source: str | None = None
    owner: str | None = None
    link: str | None = None
    seen: Mapping[str, Any] | None = None
    measures: bool = True

    @property
    def lost(self) -> bool:
        """A claim that nothing proves is not lost: its words are there, and `state` says what it is."""
        return self.coverage["state"] == "unavailable" or self.coverage["reason"] == "removed"

    def shown(self) -> Item:
        """The record, or when it cannot be read now what may be said of it (module note)."""
        return self if not self.lost else Item(self.ref, self.kind, None, self.coverage, source=self.source, seen=self.seen)


@dataclass(frozen=True)
class Found:
    """A record beside a case, with the group that it is in."""

    item: Item
    group: str
    reading: Reading | None
    near: tuple[str, ...]


def kind_of(ref: str) -> str:
    return "finding" if ref.startswith("f-") else ref.partition("-")[0]


def readings_of(changes: Iterable[Own]) -> dict[str, dict[str, Own]]:
    """The last reading of each record against each case."""
    held: dict[str, dict[str, Own]] = defaultdict(dict)
    for change in changes:
        held[change.said["case"]][change.said["ref"]] = change
    return held


def state_of(excluded: bool, found: Iterable[Found]) -> str:
    """What a case comes to (module note)."""
    held = [each for each in found if each.reading is not None]
    if excluded:
        return "excluded"
    if any(each.group == "contradicts" for each in held):
        return "contradicted"
    if any(each.group == "supports" and not cast(Reading, each.reading)["stale"] for each in held):
        return "supported"
    gone = any(each.group == "unavailable" and cast(Reading, each.reading)["verdict"] in _TELLING for each in held)
    return "unavailable" if gone else "unmeasured"


class CaseRow(TypedDict):
    id: str
    title: str
    conditions: str | None
    state: str
    excluded: str | None
    counts: dict[str, int]
    stale: int
    conflicting: bool


def tally_of(rows: Iterable[CaseRow]) -> dict[str, int]:
    states = [row["state"] for row in rows]
    return {state: states.count(state) for state in MAP_CASE_STATES}


# ── What was read ─────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Board:
    """The goals of a project at one moment with everything that a case of them can be read against. `mapped` has the same work by what it
    was for, which is what makes something near."""

    view: MapView
    roadmap: Roadmap
    readings: Mapping[str, Mapping[str, Own]]
    items: Mapping[str, Item]
    coverage: Mapping[str, wire.Coverage]
    replaced: frozenset[str]
    against: Mapping[str, frozenset[str]]
    contrary: tuple[wire.Edge, ...]
    cites: Mapping[str, tuple[str, ...]]
    mapped: Mapped

    # ── A goal ──

    def goal(self, goal: str) -> Goal:
        if goal not in self.roadmap.goals:
            raise MapRefused("unknown_ref", "this project has no such goal")
        return self.roadmap.goals[goal]

    def cases_at(self, goal: Goal) -> list[CaseRow]:
        """Each case of a goal and what it comes to, in the goal's order."""
        near = self.near(goal)
        return [self.row(goal, case, self._found(case, near)) for case in goal["cases"]]

    def states_at(self, goal: Goal) -> dict[str, int]:
        """How many cases of a goal are in each state. What is near them does not change that, so it is not looked for."""
        return tally_of(self.row(goal, case, self._found(case, {})) for case in goal["cases"])

    def beside(self, goal: Goal, case: Case) -> list[Found]:
        """Every record beside a case: what was read against it, the last reading first, then the rest, the nearest and newest first."""
        return self._found(case, self.near(goal))

    @staticmethod
    def row(goal: Goal, case: Case, found: list[Found]) -> CaseRow:
        out = next((each["title"] for each in goal["exclusions"] if each["case"] == case["id"]), None)
        verdicts = {each.reading["verdict"] for each in found if each.reading is not None}
        groups = [each.group for each in found]
        return {
            **case,
            "state": state_of(out is not None, found),
            "excluded": out,
            "counts": {group: groups.count(group) for group in MAP_CASE_GROUPS},
            "stale": sum(each.group in _TELLING and bool(cast(Reading, each.reading)["stale"]) for each in found),
            "conflicting": verdicts >= set(_TELLING),
        }

    def _found(self, case: Case, near: Mapping[str, tuple[str, ...]]) -> list[Found]:
        held = self.readings.get(case["id"], {})
        rivals = {ref for read in held if read in self.against for ref in self.against[read]}
        found = []
        for ref, change in sorted(held.items(), key=lambda each: -each[1].rev):
            item, why = self.item(ref), self._why(ref, near, rivals)
            reading = self._reading(case, item, change)
            found.append(Found(item, "unavailable" if item.lost else reading["verdict"], reading, why))
        others = [self.items[ref] for ref in {*near, *(rivals & self.items.keys())} if ref not in held]
        whys = {item.ref: self._why(item.ref, near, rivals) for item in others}
        others.sort(key=lambda item: (MAP_CASE_NEAR.index(whys[item.ref][0]), -(item.effective_at or 0), item.ref))
        found += [Found(item, "unavailable" if item.lost else "unread", None, whys[item.ref]) for item in others]
        return [replace(each, item=each.item.shown()) for each in found]

    @staticmethod
    def _why(ref: str, near: Mapping[str, tuple[str, ...]], rivals: set[str]) -> tuple[str, ...]:
        return (*(("contradicts",) if ref in rivals else ()), *near.get(ref, ()))

    def item(self, ref: str) -> Item:
        """A record that was read, or what is left of one that is not here any more. Whether it is gone or only was not looked for."""
        if ref in self.items:
            return self.items[ref]
        kind = kind_of(ref)
        area = self.coverage[kind]
        lost = area if area["state"] == "unavailable" else NOT_CHECKED if area["state"] == "partial" else REMOVED
        return Item(ref, kind, None, lost)

    def _reading(self, case: Case, item: Item, change: Own) -> Reading:
        said = change.said
        stale = {
            "case": said["words"] != {"title": case["title"], "conditions": case["conditions"]},
            "record": not item.lost and (item.standing == "stale" or self._changed(item, said["seen"])),
            "replaced": item.ref in self.replaced,
        }
        return {
            "rev": change.rev,
            "at": change.at,
            "verdict": said["verdict"],
            "reason": said["reason"],
            "conditions": said["conditions"],
            "case": said["words"],
            "stale": [why for why in MAP_CASE_STALE if stale[why]],
        }

    def _changed(self, item: Item, seen: Mapping[str, Any]) -> bool:
        """Whether a record says something else than what was read. The map has each version of a result, with the same quotes purged."""
        if item.kind != "result" or item.seen is None:
            return item.seen != seen
        if item.seen == seen:
            return False
        then, _ = self.view.history(item.ref, limit=1, before=seen["rev"] + 1)
        now, _ = self.view.history(item.ref, limit=1)
        return not then or not now or _says(then[0]) != _says(now[0])

    # ── What is near ──

    def near(self, goal: Goal) -> dict[str, tuple[str, ...]]:
        """The records that look at something the goal links, each with why. A delivery is none: it says that something is there, and not that
        it works."""
        linked = {"decision": self._decisions(goal), "plan": self._plans(goal)}
        features, found = set(goal["features"]), {}
        for ref, item in self.items.items():
            if not item.measures:
                continue
            entries = self._entries[ref]
            asks = {question for entry in entries for question in entry.questions}
            why = [name for name, refs in linked.items() if asks & refs]
            if features & self._features(item, entries):
                why.append("feature")
            if why:
                found[ref] = tuple(why)
        return found

    @cached_property
    def _entries(self) -> Mapping[str, list[Entry]]:
        """The work that each record is of: its own, or that of a source that it cites, as a card does of its step."""
        by: dict[str, list[Entry]] = defaultdict(list)
        for entry in self.mapped.body.entries:
            for row in entry.rows:
                for ref in {row.id, map_record(self.view.project["id"], row)} - {None}:
                    by[cast(str, ref)].append(entry)
        return {
            ref: list({entry.id: entry for name in (ref, *self.cites.get(ref, ())) for entry in by.get(name, ())}.values())
            for ref in self.items
        }

    def _features(self, item: Item, entries: Iterable[Entry]) -> set[str]:
        rules = self.mapped.rules
        said = features_for_record(rules, item.ref)
        if said is not None:
            return set(said)
        placed = {
            feature for entry in entries for feature, by in self.mapped.places[entry.id].features.items() if by != "planned"
        }
        return placed | {feature for path in (item.scope or {"paths": []})["paths"] for feature in features_for_path(rules, path)}

    def _rows(self, kind: str) -> Iterator[HistoryRecord]:
        return (row for entry in self.mapped.body.entries for row in entry.rows if row.kind == kind)

    def _decisions(self, goal: Goal) -> set[str]:
        wanted = set(goal["decisions"])
        return {row.id for row in self._rows("decision") if map_record(self.view.project["id"], row) in wanted}

    def _plans(self, goal: Goal) -> set[str]:
        wanted = {(link["plan"], link["step"]) for link in goal["plans"]}
        named = ((row.id, row.locator["plan"], row.locator["step"]) for row in self._rows("plan_step"))
        return {ref for ref, plan, step in named if wanted & {(plan, None), (plan, step)}}


def _says(record: wire.Record) -> list[Any]:
    """What of a result a reading rests on. That its card was settled since changes no word of it."""
    item = cast("dict[str, Any]", record)
    scope, card = item["scope"] or {}, item.get("card") or {}
    told = (item["title"], item["outcome"], item["limits"], item["proof"], card.get("how"))
    return [*told, scope.get("revision"), scope.get("conditions")]


def board_of(call: MapCall, known_at: int | None = None) -> Board:
    """Read everything once (module note). It starts nothing and keeps nothing."""
    store, project = call.rack.store, call.project.id
    view = store.read_as_of(project, known_at=known_at)
    evidence = evidence_of(call, view)
    until = view.read_at if known_at is None else known_at
    rules, _latest = rules_of(store, project, None if known_at is None else version_at(store, project, known_at))
    told = {kind: evidence.coverage[kind] for kind in ("finding", "review")}
    told["result"] = area_of(evidence.coverage[kind] for kind in ("run", "report", "merge"))
    held = _Held(view, evidence, until, now=known_at is None)
    return Board(
        view=view,
        roadmap=roadmap_of(view.own("goals")),
        readings=readings_of(view.own(KIND)),
        items=held.items,
        coverage={kind: told[kind] for kind in MAP_CASE_KINDS},
        replaced=frozenset(held.replaced),
        against={ref: frozenset(refs) for ref, refs in held.against.items()},
        contrary=tuple(held.contrary),
        cites=held.cites,
        mapped=Mapped(body_of(evidence, until), rules, Windows(until, 1)),
    )


def case_state(board: Board, goal: Goal, case: Case) -> tuple[CaseRow, list[Found]]:
    """What a case comes to at the board's moment, and every record beside it with its group. The one answer for whoever asks what a case
    still has no proof of, or what is against it."""
    found = board.beside(goal, case)
    return board.row(goal, case, found), found


class _Held:
    """The records of a project that a case can be read against: what the map holds, and what its owners have beside it."""

    def __init__(self, view: MapView, evidence: Evidence, until: int, *, now: bool) -> None:
        self.items: dict[str, Item] = {}
        self.cites: dict[str, tuple[str, ...]] = {}
        self.replaced: set[str] = set()
        self.against: dict[str, set[str]] = defaultdict(set)
        #: The known links by which a result contradicts something.
        self.contrary: list[wire.Edge] = []
        self.coverage = evidence.coverage
        project = view.project["id"]
        live = {map_record(project, row): row for row in evidence.rows if row.kind in ("merge", "report")}
        sources: dict[str, wire.SourceRef] = {}
        results = []
        for item in view.current():
            if "locator" in item:
                sources[item["id"]] = cast(wire.SourceRef, item)
            elif "relation" in item:
                self._edge(item)
            elif item["kind"] == "result":
                results.append(item)
        for item in results:
            self._result(item, live.get(item["id"]), sources)
        for row in evidence.rows:
            if row.kind in ("finding", "review"):
                if row.effective_at is None or row.effective_at <= until:
                    self._owned(row)
            elif now and (ref := map_record(project, row)) is not None and row.kind in ("merge", "report"):
                if ref not in self.items and (row.proof or row.state == "claim"):
                    self._unopened(ref, row)

    def _edge(self, edge: Mapping[str, Any]) -> None:
        if edge["standing"] == "suggested":
            return
        if edge["relation"] == "replaces":
            self.replaced.add(edge["to_id"])
        elif edge["relation"] == "contradicts":
            self.against[edge["to_id"]].add(edge["from_id"])
            self.against[edge["from_id"]].add(edge["to_id"])
            if wire.node_kind(edge["from_id"]) == "result":
                self.contrary.append(cast(wire.Edge, edge))

    def _result(self, item: dict[str, Any], row: HistoryRecord | None, sources: Mapping[str, wire.SourceRef]) -> None:
        proof, first = item["proof"], item["evidence"][0] if item["evidence"] else None
        source = sources.get(first) if first is not None else None
        kind = source["locator"]["kind"] if source is not None else None
        if row is not None:
            coverage = row.coverage
        elif kind in ("report", "merge"):  # a run that was there and is not now
            area = self.coverage[kind]
            coverage = area if area["state"] == "unavailable" else REMOVED
        else:
            coverage = source["coverage"] if source is not None else NOT_CHECKED
        self.cites[item["id"]] = tuple(item["evidence"])
        self.items[item["id"]] = Item(
            ref=item["id"],
            kind="result",
            title=item["title"],
            coverage=coverage,
            state=proof["kind"],
            said=item["outcome"],
            limits=item["limits"],
            scope=item["scope"],
            actor=item["actor"],
            effective_at=item["effective_at"],
            observed_at=item["observed_at"],
            standing=row.standing if row is not None else "unknown",
            source=first if source is not None else None,
            link=proof.get("pr"),
            seen={"rev": item["rev"]},
            measures="card" in item or kind == "report",
        )

    def _owned(self, row: HistoryRecord) -> None:
        source = next(
            (ref for ref in row.about if wire.node_kind(ref) == "source" and wire.MAP_SOURCE_ID_RE.fullmatch(ref)), None
        )
        self.items[row.id] = Item(
            ref=row.id,
            kind=row.kind,
            title=row.title,
            coverage=row.coverage,
            state=row.state,
            said=row.detail,
            effective_at=row.effective_at,
            observed_at=row.observed_at,
            standing=row.standing,
            source=source,
            owner=str(row.locator[row.kind]),
            link=row.link,
            seen={"state": row.state, "revision": row.revision},
        )

    def _unopened(self, ref: str, row: HistoryRecord) -> None:
        """A result of a run that nobody opened. The map has no record of it yet, and it is opened when somebody reads it against a case."""
        self.items[ref] = Item(
            ref=ref,
            kind="result",
            title=row.title,
            coverage=row.coverage,
            state=row.state,
            limits=row.detail,
            effective_at=row.effective_at,
            observed_at=row.observed_at,
            standing=row.standing,
            source=row.id,
            link=row.link,
            measures=row.kind == "report",
        )


# ── What is kept ──────────────────────────────────────────────────────────────────────────────────────────────────


def read_case(
    call: MapCall,
    board: Board,
    *,
    goal: Goal,
    case: Case,
    ref: str,
    said: Mapping[str, Any],
    if_read: int,
    press: str,
    asked: object,
) -> tuple[int, bool]:
    """Keep what the operator made of a record for a case. The revision, and whether it was so before."""
    item, earlier = board.item(ref), board.readings.get(case["id"], {}).get(ref)
    if item.lost and (earlier is None or said["verdict"] in _TELLING):
        if ref not in board.items:
            raise MapRefused("unknown_ref", "this project has no such record to read, or it cannot be read now")
        raise MapRefused("bad_transition", "of what cannot be read now only an earlier reading is taken back")
    seen = earlier.said["seen"] if item.lost and earlier is not None else item.seen
    words = {"title": case["title"], "conditions": case["conditions"]}

    def made(before: list[Own]) -> Mapping[str, Any] | None:
        held = readings_of(before).get(case["id"], {})
        last = held.get(ref)
        change = {"case": case["id"], "ref": ref, **said, "words": words, "seen": seen}
        if last is not None and last.said == change:
            return None
        if (last.rev if last is not None else 0) != if_read:
            current = {"kind": KIND, "goal": goal["id"], "goal_rev": goal["rev"], "read": last.rev if last is not None else 0}
            raise MapRefused("stale_rev", "this record was read against the case since", current)
        if len(before) >= MAP_CASE_CHANGES_MAX or (last is None and len(held) >= MAP_CASE_READ_MAX):
            raise MapRefused("full", "this case, or the project, has all the readings that it may have")
        return change

    kept, replayed = call.rack.store.change_own(call.project.id, KIND, made, press=press, asked=asked)
    return next(each.rev for each in reversed(kept) if (each.said["case"], each.said["ref"]) == (case["id"], ref)), replayed
