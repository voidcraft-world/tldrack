"""The trial of the map in one project: which finished work the operator can judge it by, fixed before anybody compares anything.

`begin_pilot` starts it, on the operator's press, and fixes the RULES. `batch_ready` takes the inventory: each decision, what of a
case it has and what it lacks. The first inventory that meets the rules is the BATCH, and is kept as it is. `docs/PROJECT_MAP_TRIAL.md` has
the rules in plain words, how the cases are read, and what such a batch cannot show.

A DECISION COUNTS with three things on record, all of them reached from the decision itself by an id, never by a title:

- a choice that was the operator's to make: a question of the inbox, or an idea. One still waiting counts, for it is what the operator
  comes back to. One that was withdrawn or dismissed was never chosen. Nobody reads an answer to tell where it leads;
- an investigation before it: a report, or the card of a turn. Of a choice still waiting, each one that is there came before. The report of
  a step that the decision's own step came `after` is one too, over any number of steps: a question is opened while its step is at work, so
  the report of that same step never comes before it. A merge of such a step is none, for a change is no investigation;
- an outcome that can be checked: a saved report whose bytes are the recorded ones, or a verified merge.

ONE OUTCOME SPEAKS FOR ONE DECISION. The newest decision that is whole takes every outcome it reaches, so nine reports on one question are one
case. The same bytes, the same pull request, and a result that replaces another are one outcome, whoever said it. A question in the
same words as another, or that replaces it, is the same decision. That can only count too few. An investigation may serve several.

WORK FROM BEFORE THE MAP WAS ON has no cards, so most of its decisions lack an investigation. A batch comes from work that was done with
the map on, where a worker's card is on its step before the question is.

A QUIET CASE is finished work that asks nothing: no question, no idea and no card's next step is on its line, and no question came after
its report. A view that recommends
something there shows no restraint.

NO CLOCK. Nothing here asks the time or counts days. Two stamps of the record are compared, to tell what came before what, and that is
all. One busy night can be enough, and a quiet year is not. A project is judged by its own record, and no other is looked at.

WHAT IS FIXED STAYS. A batch names each record at the revision that was read. What comes later, a correction too, never changes it, adds
to it or takes it back: `later` says what became of the records it names. The file holds that as well (rack_db.py, `map_pilots`).
Until there is a batch each look takes the inventory anew, so proof that comes in late still counts.

`withdraw_pilot` removes the rules and the batch at once, also in a project that is off or that moved, and the file removes with them all
that was collected (rack_db.py V44). How often a trial was begun stays: whoever begins again after seeing a batch has begun twice, and
that shows.

Ids, revisions and numbers are all that is kept. The table is no part of the project's events: no reader of the map is told of a trial.
WHO MAY ASK is not here. A route proves the operator, and no session gets any of this. Each look reads every run of the project
first, as `catch_up.py` does, so it is for a press and not for a poll.
"""

from __future__ import annotations

import json
import random
import re
import secrets
import sqlite3
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from tldrack.findings import compact_json
from tldrack.project_map.catch_up import Batch, refresh
from tldrack.project_map.ops import MapCall
from tldrack.project_map.store import MapRefused, MapStore, writing
from tldrack.project_map.wire import source_id

Row = dict[str, Any]

#: The view that shows how other cases ended too: the project's return view, which the page calls the recap.
RECAP = "return"
#: The three ways a case is read: the ordinary close of the work, its card, and the recap.
VIEWS = ("close", "card", "return")
#: Those that a quiet case is read in: see `reading_order`.
QUIET_VIEWS = tuple(view for view in VIEWS if view != RECAP)
#: What is fixed when a trial begins. Another meaning of any of it is another `version`. There is one decision for each view at least, or a view
#: would have none. `seconds` is how long each case may be read, in every view. Version 1 mixed the recap in with the other readings.
RULES: Mapping[str, Any] = MappingProxyType({"version": 2, "decisions": len(VIEWS), "quiet": 1, "views": VIEWS, "seconds": 300})
#: Decisions that an inventory lists, those that count first. `left_out` says how many more there are.
LISTED_MAX = 200
#: Quiet cases in an inventory: one for each view that they are read in.
QUIET_MAX = len(QUIET_VIEWS)

NO_TRIAL = "no trial is on for this project"
OTHER_RULES = "this trial began under other rules: withdraw it and begin again"

#: Sources that much unrelated work shares: to name one of them joins nothing.
_SHARED = ("run", "plan_step", "file")
#: What the operator can choose about, by the state of the question. A state that is not here is no choice.
_CHOICES: Mapping[str, str] = MappingProxyType(
    {
        "asked": "waiting",
        "answered": "answered",
        "proposed": "waiting",
        "open": "waiting",
        "parked": "deferred",
        "declined": "stopped",
        "settled": "answered",
    }
)


@dataclass(frozen=True)
class Pilot:
    """A trial as it is kept. `began_rev` is the project's revision at the start: what is older was done before anybody agreed to a
    trial. `batch` is None until the rules are met."""

    begun: int
    began_rev: int
    rules: Mapping[str, Any]
    batch: Row | None


# ── What is kept ──────────────────────────────────────────────────────────────────────────────────────────────────


def pilot_of(store: MapStore, project: str) -> Pilot | None:
    """The trial that is on in a project, or None."""
    with store.db.read() as conn:
        return pilot_in(conn, project)


def begun_in(conn: sqlite3.Connection, project: str) -> int:
    """How often a trial of a project was begun, also when none is on."""
    row = conn.execute("SELECT begun FROM map_pilots WHERE project = ?", (project,)).fetchone()
    return row["begun"] if row is not None else 0


def expect_begun(conn: sqlite3.Connection, project: str, begun: int | None) -> None:
    """Bind a settings press to the start count its page saw, inside the write."""
    if begun is not None and begun_in(conn, project) != begun:
        raise MapRefused("off", "the project has begun another trial")


def begin_pilot(call: MapCall, *, begun: int | None = None) -> Row:
    """Start a trial under the RULES as they are now, and take the first inventory. One that is on already goes on as it is."""
    store, project = call.rack.store, call.project.id
    if pilot_of(store, project) is None:
        refresh(call, call.rack.index.runs_of(project))
        rev = store.read_as_of(project).rev
        with writing(store.db) as conn:
            expect_begun(conn, project, begun)
            conn.execute(
                "INSERT INTO map_pilots (project, begun, began_rev, rules) VALUES (?, 1, ?, ?) ON CONFLICT (project) DO UPDATE"
                " SET begun = begun + 1, began_rev = excluded.began_rev, rules = excluded.rules WHERE rules IS NULL",
                (project, rev, compact_json(dict(RULES))),
            )
            begun = begun_in(conn, project)
    return batch_ready(call, begun=begun)


def batch_ready(call: MapCall, *, begun: int | None = None, chance: random.Random | None = None) -> Row:
    """Whether the project has a batch, with the inventory that says so, or exactly what is missing. The first one that meets the rules is
    kept, and is what every later call answers. `chance` orders the reading."""
    store, project = call.rack.store, call.project.id
    pilot = _on(pilot_of(store, project))
    if begun is not None and pilot.begun != begun:
        raise MapRefused("off", NO_TRIAL)
    if pilot.batch is None and pilot.rules["version"] != RULES["version"]:
        raise MapRefused("unsupported", OTHER_RULES)
    refresh(call, call.rack.index.runs_of(project))
    view = store.read_as_of(project)
    record = _Record(Batch(call, view))
    call.check_on()
    if pilot.batch is None:
        taken = {"rev": view.rev, **record.inventory(pilot.rules)}
        if taken["missing"]:
            return _answer(pilot, taken, [])
        taken["reading"] = reading_order(taken, pilot.rules["views"], chance or secrets.SystemRandom())
        pilot, batch = _freeze(store, project, pilot, taken)
        return _answer(pilot, batch, record.later(batch))
    return _answer(pilot, pilot.batch, record.later(pilot.batch))


def withdraw_pilot(store: MapStore, project: str, *, begun: int | None = None) -> None:
    """End the trial of a project and remove all that it kept but how often one was begun."""
    store.known(project)
    with writing(store.db) as conn:
        expect_begun(conn, project, begun)
        conn.execute("UPDATE map_pilots SET began_rev = NULL, rules = NULL, batch = NULL WHERE project = ?", (project,))


def _answer(pilot: Pilot, inventory: Row, later: list[Row]) -> Row:
    return {
        "begun": pilot.begun,
        "began_rev": pilot.began_rev,
        "rules": dict(pilot.rules),
        "ready": pilot.batch is not None,
        "inventory": inventory,
        "later": later,
    }


def _freeze(store: MapStore, project: str, seen: Pilot, taken: Row) -> tuple[Pilot, Row]:
    """Keep `taken` as the batch, unless another call was first. A trial that was withdrawn meanwhile gets none."""
    with writing(store.db) as conn:
        conn.execute(
            "UPDATE map_pilots SET batch = ? WHERE project = ? AND begun = ? AND rules IS NOT NULL AND batch IS NULL",
            (compact_json(taken), project, seen.begun),
        )
        now = pilot_in(conn, project)
    if now is None or now.batch is None or now.begun != seen.begun:
        raise MapRefused("off", NO_TRIAL)
    return now, now.batch


def _on(pilot: Pilot | None) -> Pilot:
    if pilot is None:
        raise MapRefused("off", NO_TRIAL)
    return pilot


def pilot_in(conn: sqlite3.Connection, project: str) -> Pilot | None:
    """The same inside a transaction, for a write that needs the trial to be on."""
    row = conn.execute("SELECT * FROM map_pilots WHERE project = ? AND rules IS NOT NULL", (project,)).fetchone()
    if row is None:
        return None
    return Pilot(
        row["begun"], row["began_rev"], json.loads(row["rules"]), json.loads(row["batch"]) if row["batch"] is not None else None
    )


# ── The inventory ─────────────────────────────────────────────────────────────────────────────────────────────────


class _Same:
    """Which ids stand for one thing."""

    def __init__(self) -> None:
        self.to: dict[str, str] = {}

    def of(self, ref: str) -> str:
        while ref in self.to:
            ref = self.to[ref]
        return ref

    def join(self, one: str, other: str) -> None:
        one, other = self.of(one), self.of(other)
        if one != other:
            self.to[one] = other


class _Record:
    """A project at one revision, as decisions with what each of them reaches. `batch` is what of it is the project's to show."""

    def __init__(self, batch: Batch) -> None:
        self.batch = batch
        self.items = batch.items
        records = [item for item in self.items.values() if "kind" in item]
        self.questions = sorted((each for each in records if each["kind"] in ("decision", "idea")), key=_when, reverse=True)
        self.results = sorted((each for each in records if each["kind"] == "result"), key=_when, reverse=True)
        self.edges = [item for item in self.items.values() if item.get("standing") in ("exact", "confirmed")]
        self.names = {each["id"]: self._cited(each) for each in records}
        for edge in self.edges:
            self._joins(edge["from_id"], edge["to_id"])
        self.names = {ref: {each for each in named if not self._is_shared(each)} for ref, named in self.names.items()}
        self.same = _Same()
        self._find_the_same()
        self.after = _steps_after(batch)

    def _cited(self, record: Row) -> set[str]:
        return {record["id"], *record["evidence"], *([record["origin"]] if record.get("origin") else [])}

    def _joins(self, start: str, end: str) -> None:
        """A link of a question is one of its own source too: that is where the steps that it names are."""
        for one, other in ((start, end), (end, start)):
            if one in self.names:
                self.names[one].add(other)
            elif self._source_kind(one) == "decision":
                for question in self.questions:
                    if one in question["evidence"]:
                        self.names[question["id"]].add(other)

    def _source_kind(self, ref: str) -> str | None:
        kind = self.items.get(ref, {}).get("locator", {}).get("kind")
        return str(kind) if kind is not None else None

    def _is_shared(self, ref: str) -> bool:
        return self._source_kind(ref) in _SHARED

    def _find_the_same(self) -> None:
        for edge in self.edges:
            if edge["relation"] == "replaces":
                self.same.join(edge["from_id"], edge["to_id"])
        for result in self.results:
            proof = result["proof"]
            if proof["kind"] == "report":
                self.same.join(result["id"], proof["digest"])
            elif proof["kind"] == "merge":
                self.same.join(result["id"], proof["pr"] or proof["head"])
        for question in self.questions:
            words = " ".join(re.findall(r"\w+", question["title"].casefold()))
            if words:
                self.same.join(question["id"], f"asks {words}")

    def _reached(self, question: Row) -> list[Row]:
        named = self.names[question["id"]]
        return [result for result in self.results if named & self.names[result["id"]]]

    def _earlier_reports(self, question: Row) -> list[Row]:
        """The reports of the steps that the question's own steps came after, over any number of steps."""
        own = self.names[question["id"]] & self.after.keys()
        earlier, todo = set[str](), [step for each in own for step in self.after[each]]
        while todo:
            step = todo.pop()
            if step not in earlier:
                earlier.add(step)
                todo.extend(self.after.get(step, ()))
        # What a step proved is the first thing that its result rests on (`run_sources.py`).
        return [
            result
            for result in self.results
            if [self._source_kind(ref) for ref in result["evidence"][:1]] == ["report"] and self.names[result["id"]] & earlier
        ]

    def _is_investigation(self, result: Row) -> bool:
        return result.get("card") is not None or any(self._source_kind(ref) == "report" for ref in result["evidence"])

    def inventory(self, rules: Mapping[str, Any]) -> Row:
        decisions, taken = self._decisions()
        quiet = self._quiet(taken)
        counted = [row for row in decisions if row["counts"]]
        listed = (counted + [row for row in decisions if not row["counts"]])[:LISTED_MAX]
        found = {"decisions": len(counted), "quiet": len(quiet)}
        deque(self.batch.changes(), maxlen=0)  # only the walk through every run finds what is missing of its history
        return {
            "gap": self.batch.gap,
            "found": found,
            "missing": [{"what": what, "have": have, "need": rules[what]} for what, have in found.items() if have < rules[what]],
            "workers": {
                "counted": len(self._workers(ref for row in counted for ref, _ in (*row["investigations"], *row["outcomes"]))),
                "recorded": len(self._workers(result["id"] for result in self.results)),
            },
            "decisions": listed,
            "left_out": len(decisions) - len(listed),
            "quiet": quiet[:QUIET_MAX],
        }

    def _decisions(self) -> tuple[list[Row], set[str]]:
        """Every question, newest first, and the outcomes that were taken."""
        rows, taken, counted = [], set[str](), dict[str, str]()
        for question in self.questions:
            choice = _CHOICES.get(question["state"])
            reached = self._reached(question)
            looks = {each["id"]: each for each in reached if self._is_investigation(each)}
            looks.update({each["id"]: each for each in self._earlier_reports(question)})
            before = [each for each in looks.values() if _came_before(each, question, choice)]
            checked = [each for each in reached if each["proof"]["kind"] != "claim"]
            own = [each for each in checked if self.same.of(each["id"]) not in taken]
            same_as = counted.get(self.same.of(question["id"]))
            missing = [
                *(["choice"] if choice is None else []),
                *(["investigation"] if not before else []),
                *(["outcome"] if not checked else ["own_outcome"] if not own else []),
            ]
            counts = not missing and same_as is None
            if counts:
                taken.update(self.same.of(each["id"]) for each in own)
                counted[self.same.of(question["id"])] = question["id"]
            rows.append(
                {
                    "id": question["id"],
                    "rev": question["rev"],
                    "counts": counts,
                    "choice": choice,
                    "investigations": _pinned(before),
                    "outcomes": _pinned(own),
                    "missing": missing,
                    "same_as": same_as,
                }
            )
        return rows, taken

    def _asking(self) -> set[str]:
        """All that a question names or came after, or that a card names which says what to decide next."""
        cards = (each for each in self.results if (each.get("card") or {}).get("next") is not None)
        named = {ref for each in (*self.questions, *cards) for ref in self.names[each["id"]]}
        return named | {report["id"] for each in self.questions for report in self._earlier_reports(each)}

    def _quiet(self, taken: set[str]) -> list[list[Any]]:
        asking, seen, quiet = self._asking(), set(taken), []
        for result in self.results:
            finished = result["proof"]["kind"] != "claim" or (result.get("card") or {}).get("standing") == "settled"
            # One piece of work is one case, also when its turn left a card beside it.
            lines = {self.same.of(result["id"]), *(ref for ref in self.names[result["id"]])}
            if finished and not lines & seen and not self.names[result["id"]] & asking:
                seen |= lines
                quiet.append(result)
        return _pinned(quiet)

    def _workers(self, refs: Iterable[str]) -> set[str]:
        actors = [self.items[ref]["actor"] for ref in refs]
        return {actor["lineage"] for actor in actors if actor["kind"] == "session"}

    def later(self, batch: Row) -> list[Row]:
        """What became of each record that `batch` names since it was taken. `decided`: the operator has chosen. `asked`: a quiet case has a
        question now. `gone`: the project no longer shows it."""
        counted = [row for row in batch["decisions"] if row["counts"]]
        waiting = {row["id"] for row in counted if row["choice"] == "waiting"}
        quiet = {ref for ref, _ in batch["quiet"]}
        pinned = {
            **{row["id"]: row["rev"] for row in counted},
            **{ref: rev for row in counted for ref, rev in (*row["investigations"], *row["outcomes"])},
            **{ref: rev for ref, rev in batch["quiet"]},
        }
        asking = self._asking()
        found: list[Row] = []
        for ref, rev in pinned.items():
            item = self.items.get(ref)
            if item is None:
                found.append({"id": ref, "what": "gone", "rev": None})
                continue
            if item["rev"] != rev:
                chosen = ref in waiting and _CHOICES.get(item["state"]) not in (None, "waiting")
                found.append({"id": ref, "what": "decided" if chosen else "changed", "rev": item["rev"]})
            if ref in quiet and self.names[ref] & asking:
                found.append({"id": ref, "what": "asked", "rev": None})
        for edge in self.edges:
            if edge["rev"] > batch["rev"] and edge["to_id"] in pinned and edge["relation"] in ("contradicts", "replaces"):
                what = "contradicted" if edge["relation"] == "contradicts" else "replaced"
                found.append({"id": edge["to_id"], "what": what, "rev": edge["rev"]})
        return found


def _steps_after(batch: Batch) -> dict[str, list[str]]:
    """Each step of the project's runs with those that its lead said it comes after, by the ids that the map gives them."""
    runs = {run: {"kind": "step", "run": run} for run in batch.runs.values()}
    with batch.call.rack.runs.db.read() as conn:
        rows = conn.execute(
            "SELECT run_id, step_id, after FROM lead_steps WHERE run_id IN (SELECT value FROM json_each(?))",
            (compact_json(list(runs)),),
        ).fetchall()
    return {
        source_id(batch.project, {**runs[row["run_id"]], "step": row["step_id"]}): [
            source_id(batch.project, {**runs[row["run_id"]], "step": step}) for step in json.loads(row["after"] or "[]")
        ]
        for row in rows
    }


def _when(record: Row) -> tuple[int, int, str]:
    """An idea has no time of its own, so it has the one at which the map learned of it."""
    at = record["effective_at"]
    return at if at is not None else record["observed_at"], record["rev"], record["id"]


def _came_before(result: Row, question: Row, choice: str | None) -> bool:
    """Whether a result was there when the operator chose, or is there for the operator who has yet to. Of two things in one second nobody
    can tell, so that is no."""
    return choice == "waiting" or (result["effective_at"] is not None and result["effective_at"] < _when(question)[0])


def _pinned(records: Iterable[Row]) -> list[list[Any]]:
    return [[record["id"], record["rev"]] for record in records]


# ── The order of reading ──────────────────────────────────────────────────────────────────────────────────────────


def reading_order(inventory: Mapping[str, Any], views: Sequence[str], chance: random.Random) -> list[Row]:
    """Which case is read in which view, and when. Every case once: who has read one knows how it ends.

    The cases go in blocks of as many as there are views, the newest first, and each view has one case of a block. So whoever stops after
    a block has read as many in each. The quiet cases are mixed into the first block.

    THE RECAP COMES LAST IN ITS BLOCK, for it shows how other cases ended, also those still to be read. Which case gets it stays chance,
    and so does the order of the rest. So the first block is decided unseen, and a later one may have been given away by the recap before.
    The price is an order effect: practice or tiredness can count for or against the recap, and no reading tells that from the view.

    A QUIET CASE IS NEVER READ IN THE RECAP, or it would come after one or give the decisions away. What that gives up: how quiet the recap
    itself is, is not measured by a reading."""
    counted = [row["id"] for row in inventory["decisions"] if row["counts"]]
    order: list[Row] = []
    for start in range(0, len(counted), len(views)):
        groups = [(counted[start : start + len(views)], list(views))]
        if start == 0:
            groups.append(([ref for ref, _ in inventory["quiet"]], [view for view in views if view != RECAP]))
        block = [
            {"case": case, "view": view}
            for cases, among in groups
            for case, view in zip(cases, chance.sample(among, len(among)), strict=False)
        ]
        chance.shuffle(block)
        order += sorted(block, key=lambda turn: turn["view"] == RECAP)
    return order
