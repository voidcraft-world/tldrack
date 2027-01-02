"""Where the work of a project went: into how many of its features (breadth), and how far into each question (depth).

TWO MEASURES, NEVER ONE SCORE. Both are counts, with every record behind them, over two windows of the same length that end at one cutoff:

- **breadth** is how many features a change or a recorded decision belongs to, out of all that something could belong to;
- **depth** is the decisions, the experiments and the verifications of a feature in their order, and which of them are FURTHER evidence:
  they came after something else that is known of the same question.

AN ENTRY IS ONE PIECE OF WORK, however many records cite it. A change is a verified merge or a fix that is known to have landed, and one
that two steps, a pull request and a fix all name is one entry. So is a report with the same bytes. An experiment is a saved report that
still is what was recorded. A verification is a review that held or refuted something, at the revision that was delivered. A decision is
the operator's: an answer, a dismissal, a dated line of a decision record, or what was decided about an idea.

WHAT DOES NOT COUNT IS SAID, WITH WHY (`MAP_DIRECTION_EXCEPTIONS`), and stays in the history of its feature. A plan's step is not work
that was done, also when the plan has it ticked. Neither is a claim, a pull request that no proof names, or a suggestion.

MERGES THAT NOTHING PROVES are counted beside that, and never in it. Where most work is not led by a run, nearly every merged pull request
is one, so that a busy project would read as a quiet one. `unproven_merges` is how many the saved index has as merged in a window, for each
feature, and `unproven_only` how many features have nothing else there. They are in no breadth, depth or `touch`. This number is not effort,
and not quality either: one pull request can be a word or a year. It says how much is there that could not be looked at. It is None, not 0,
where there was no index to read.

WHEN. Only `effective_at` puts an entry in a window: the earliest time that anything says it happened. A merge that nobody stamped has
the time of its pull request in the saved index. With neither it is `undated`, never given the day on which the map learned of it. An
entry after the cutoff is counted as `later` and nothing is made of it. What is known of the rest is what is known now.

WHERE. An override of a record, else its observed paths (`features.py`). An entry that has neither, and is no change, is placed by what
else is on its question, an open one too, and says so (`linked`): a report names no file, while the change that it led to does. A change is never placed
that way, and nothing that counts is placed by what a plan proposed. What is left is unassigned, a row like any other, and says whether its
paths are unknown or are no feature's.

A FEATURE HAS TWO FIGURES, and each names itself (`MAP_WORK`). `own` is what belongs to the feature itself, and is all that breadth, depth
and `touch` ever are: no work below a feature touches it. `own_and_below` is that together with what belongs to any feature below it in the
tree. That one is counted from the entries and never added up from figures: each entry goes up from where it belongs, and is in a branch
once, however many features of the branch have it (`Mapped.branches`). So it is never more than the project has, and in a list with no
parents the two are the same.

WHAT IS UNKNOWN BELOW A FEATURE IS UNKNOWN IN ITS BRANCH. With no index the merges of both figures are None. `partial` says that a record
which counts here, or could, was lost, cut or unreadable, and a branch is partial when anything in it is. A source that was not read is
of no feature, so the reply says that for all of them (`Evidence.partial`).

ONE VERSION OF THE FEATURES FOR BOTH WINDOWS, so that a difference between them is a difference in the work. What another version would
say of the same entries is beside it (`remapping`): that is how much of a change is only borders that were moved. `groups` does the same for
the top-level path groups that the page drew before there were features (`ui/src/project-map/preview-areas.ts`).

A QUESTION is what a stored link says the work was for: each decision that names the step, each idea that cites its result or has a
confirmed link from it, the plan's step and the finding that it fixed. With none it is the step's own, so that a review of it still is
further evidence. Titles are never compared.
What the operator said of a suggested match (`hints.py`) is not read: it says that two records are related, not that one is evidence on
the other.

THE RESULT OF A CHECK THAT THE OPERATOR APPROVED is on the question that it was approved for too (`Approved`), when a stored id proves that it
came of the approved text. Which one does: owned by `followup.py`, see the note there. Only a saved report is one: a merge says that
something is there, and not what was measured. It always is FURTHER evidence: no check can be approved before the operator read something against
its case. That may be a card, which is no entry here, so this result is never in the first place. Where nothing says in which feature the
question is, the operator did: in those of the goal that the check was approved for. That holds for this result alone. It adds no change and no
decision, so it is never breadth.

Everything below `evidence_of` is a pure function of what was read.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Any, NamedTuple

from tldrack.findings import compact_json
from tldrack.project_map import wire
from tldrack.project_map.features import FeatureRules, branches_of, features_for_path, features_for_record
from tldrack.project_map.history_sources import HistoryOwners, HistoryRecord, history_records
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import COVERED, NONE_RECORDED, area_of, record_id, shown_line
from tldrack.project_map.store import MapView

DAY_SECONDS = 86_400
MAP_ENTRY_KINDS = ("change", "decision", "experiment", "verification", "activity")
MAP_BREADTH_KINDS = ("change", "decision")
MAP_DEPTH_KINDS = ("decision", "experiment", "verification")
MAP_DIRECTION_EXCEPTIONS = (
    "undated",
    "unproven",
    "unsettled",
    "stale",
    "planned",
    "observation",
    "advice",
    "unscoped",
)
MAP_WINDOWS = ("current", "prior")
#: Which of the two figures of a feature a number is (module note).
MAP_WORK = ("own", "own_and_below")
MAP_PLACED_BY = ("override", "path", "linked", "planned")
MAP_UNPLACED = ("unknown", "unmatched", "nowhere")
MAP_TOUCHES = ("new", "returning", "continuing", "unknown")
#: The kinds of source that an entry can rest on, `history_sources.py`'s and the map's own ideas.
MAP_EVIDENCE_KINDS = (
    "run",
    "step",
    "merge",
    "report",
    "decision",
    "plan_step",
    "pr",
    "finding",
    "review",
    "lesson",
    "fix",
    "ledger",
    "playbook",
    "coordinator",
    "idea",
)

#: What each kind of row is when nothing proves that it is more: an entry's kind, and why it does not count.
_ONLY: Mapping[str, tuple[str, str]] = {
    "step": ("activity", "unproven"),
    "merge": ("change", "unproven"),
    "report": ("experiment", "unproven"),
    "pr": ("change", "unproven"),
    "fix": ("change", "unproven"),
    "playbook": ("activity", "unproven"),
    "plan_step": ("activity", "planned"),
    "finding": ("activity", "observation"),
    "lesson": ("activity", "observation"),
    "coordinator": ("activity", "advice"),
}
_CHECKED = ("refuted", "held")
#: The kinds that can give an entry that counts, or its time.
_TELLING = ("run", "merge", "report", "decision", "pr", "review", "fix", "ledger", "idea")


class Approved(NamedTuple):
    """What an approved check was for: the record that asks and what that cites, the surest first, and the features of its goal."""

    asks: tuple[str, ...]
    features: tuple[str, ...]


@dataclass(frozen=True)
class Evidence:
    """All that was read of one project. An idea is here once for each decision about it, and once more while it is open. `approved`: by the
    map's record of a result, each approved check that it is proven to have come of."""

    project: str
    read_at: int
    rows: Sequence[HistoryRecord]
    coverage: Mapping[str, wire.Coverage]
    approved: Mapping[str, Sequence[Approved]] = field(default_factory=dict)

    @property
    def merges_read(self) -> bool:
        """Whether there was a saved list of pull requests to read, also one that is cut or old."""
        return self.coverage["pr"]["state"] != "unavailable" or any(row.kind == "pr" for row in self.rows)

    @property
    def partial(self) -> bool:
        """Whether what could count, or its time, was lost, cut or unreadable. What the operator has off is no loss: `coverage` says it."""
        return any(_is_lost(self.coverage[kind]) for kind in _TELLING if kind in self.coverage)


def _is_lost(said: wire.Coverage) -> bool:
    return said["reason"] != "off" and (said["state"] in ("partial", "unavailable") or said["reason"] == "removed")


@dataclass(frozen=True)
class Entry:
    """One piece of work (module note). `exception`: why it does not count, or None. `questions` are ids of what it is evidence on. `goals`:
    the features of the goal that it was approved for, by the question that was approved."""

    id: str
    kind: str
    title: str
    state: str
    at: int | None
    exception: str | None
    rows: tuple[HistoryRecord, ...]
    questions: tuple[str, ...] = ()
    goals: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def order(self) -> tuple[bool, int, str]:
        return self.at is None, self.at or 0, self.id

    @property
    def is_unproven_merge(self) -> bool:
        """Whether the saved index has it as merged, with the time of that, and nothing proves it."""
        return self.exception == "unproven" and any(_is_dated_merge(row) for row in self.rows)

    def cited(self, cutoff: int) -> list[HistoryRecord]:
        """Its records as far as they were there by the cutoff. What proves it is, whenever that was looked at."""
        return [row for row in self.rows if row.work is not None or row.effective_at is None or row.effective_at <= cutoff]

    def is_partial(self, cutoff: int) -> bool:
        """Whether a record of it that can count, or can give it its time, was lost, cut or unreadable."""
        return any(row.kind in _TELLING and _is_lost(row.coverage) for row in self.cited(cutoff))


def _is_dated_merge(row: HistoryRecord) -> bool:
    return row.kind == "pr" and row.state == "merged" and row.effective_at is not None


class Place(NamedTuple):
    """The features of one entry with what put it in each, or why it is in none."""

    features: Mapping[str, str]
    unplaced: str | None


class Question(NamedTuple):
    kind: str
    title: str


@dataclass(frozen=True)
class Windows:
    """Two windows of `days` that end at `cutoff`. Each is open at its start and has its end."""

    cutoff: int
    days: int

    @property
    def split(self) -> int:
        return self.cutoff - self.days * DAY_SECONDS

    @property
    def start(self) -> int:
        return self.split - self.days * DAY_SECONDS

    def of(self, at: int | None) -> str | None:
        """`current`, `prior`, `earlier`, or None: nobody knows."""
        if at is None:
            return None
        return "current" if at > self.split else "prior" if at > self.start else "earlier"


# ── What was read ─────────────────────────────────────────────────────────────────────────────────────────────────


def evidence_of(call: MapCall, view: MapView, until: int | None = None) -> Evidence:
    """Everything that the operator may see of the project now. It starts nothing and keeps nothing. `until`: each idea as it stood then."""
    history = history_records(call, call.rack.owners() if call.rack.owners is not None else HistoryOwners())
    repository = call.project.repository
    ideas = _ideas(view, history.records, repository.key if repository is not None else "", until)
    idea = area_of(row.coverage for row in ideas) if ideas else NONE_RECORDED
    return Evidence(history.project, history.read_at, (*history.records, *ideas), {**history.coverage, "idea": idea})


def map_record(project: str, row: HistoryRecord) -> str | None:
    """The record of the map that a row is, which is what an override of the operator names. None: the map has none of it."""
    if row.kind in ("merge", "report"):
        return record_id("result", project, str(row.locator["run"]), str(row.locator["step"]))
    if row.kind == "decision":
        return record_id("decision", project, str(row.locator["decision"]))
    return str(row.locator["idea"]) if row.kind == "idea" else None


def _ideas(view: MapView, rows: Iterable[HistoryRecord], repo: str, until: int | None) -> list[HistoryRecord]:
    """A row for each decision about an idea, and for the newest version of one that is open. What an idea was decided by is a press on
    the map, so the time that the map took it is when it happened. A version after `until` is as if nobody had said it."""
    project = view.project["id"]
    known = {ref: row.id for row in rows for ref in (row.id, map_record(project, row)) if ref is not None}
    versions: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for _rev, kind, item in view.observations():
        if kind == "idea" and (until is None or _said_at(item) <= until):
            versions[item["id"]].append(item)
    cited: dict[str, set[str]] = defaultdict(set)
    for item in view.current() if versions else ():
        if item.get("to_id") in versions and item["standing"] != "suggested":
            cited[item["to_id"]].add(item["from_id"])
    found = []
    for idea, held in versions.items():
        about = tuple(sorted({known[ref] for ref in (*held[-1]["evidence"], *cited[idea]) if ref in known}))
        before = None
        for item in held:
            decided = item["state"] in wire.MAP_IDEA_REASONED
            if (decided and item["state"] != before) or (not decided and item is held[-1]):
                found.append(
                    HistoryRecord(
                        id=f"{idea}@{item['rev']}",
                        kind="idea",
                        repo=repo,
                        locator={"idea": idea, "rev": item["rev"]},
                        title=shown_line(item["title"], "An idea"),
                        state=item["state"],
                        effective_at=_said_at(item),
                        observed_at=item["observed_at"],
                        coverage=COVERED,
                        about=about,
                        detail=item["reason"],
                        paths=tuple((item["scope"] or {}).get("paths", ())),
                    )
                )
            before = item["state"]
    return found


def _said_at(idea: Mapping[str, Any]) -> int:
    return int(idea["observed_at"] if idea["effective_at"] is None else idea["effective_at"])


# ── Entries ───────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Body:
    """The entries of one project up to a cutoff, the oldest first, with the questions that they are on. `later` is how many are after
    it. `places` has the number of each counted entry among those of a question."""

    project: str
    entries: tuple[Entry, ...]
    questions: Mapping[str, Question]
    later: int
    merges_read: bool

    @cached_property
    def places(self) -> Mapping[tuple[str, str], int]:
        """Of an entry and a question of it. What is undated has no place, and the result of an approved check is never first."""
        held: Counter[str] = Counter()
        found = {}
        for entry in self.entries:
            if entry.exception is None:
                for question in entry.questions:
                    held[question] = max(held[question], question in entry.goals) + 1
                    found[entry.id, question] = held[question]
        return found

    def is_further(self, entry: Entry) -> bool:
        """Whether a decision or a check adds to a question of which something was known before."""
        return entry.kind in MAP_DEPTH_KINDS and any(self.places.get((entry.id, each), 0) > 1 for each in entry.questions)


def body_of(evidence: Evidence, cutoff: int) -> Body:
    made = _Gatherer(evidence).entries()
    kept = [entry for entry in made if entry.at is None or entry.at <= cutoff]
    names = {_question(row): Question(row.kind, row.title) for row in evidence.rows}
    entries = _approved(evidence, _asked(kept), names)
    questions = {ref: names[ref] for entry in entries for ref in entry.questions}
    return Body(
        evidence.project,
        tuple(sorted(entries, key=lambda entry: entry.order)),
        questions,
        len(made) - len(kept),
        evidence.merges_read,
    )


class _Gatherer:
    """Puts the rows that are of one piece of work together."""

    def __init__(self, evidence: Evidence) -> None:
        self.project, self.rows = evidence.project, evidence.rows
        #: What a delivery is named by, to the first of its names.
        self.same: dict[tuple[str, ...], tuple[str, ...]] = {}

    def entries(self) -> list[Entry]:
        groups = self._deliveries()
        steps = {ref: key for key, rows in groups.items() for row in rows for ref in row.about if row.kind in ("merge", "report")}
        for row in self.rows:
            if row.kind == "run" or row.work is not None:
                continue  # a run is where work happened, and what is proven is there
            groups[self._group(row, steps)].append(row)
        return [self._entry(key, rows) for key, rows in groups.items()]

    def _deliveries(self) -> dict[tuple[str, ...], list[HistoryRecord]]:
        """The proven rows, with those together that share a commit, a pull request or the bytes of a report."""
        for row in self.rows:
            if row.work is not None:
                names = [self._first(name) for name in self._names(row)]
                self.same.update(dict.fromkeys(names, min(names)))
        groups: dict[tuple[str, ...], list[HistoryRecord]] = defaultdict(list)
        for row in self.rows:
            if row.work is not None:
                groups[self._first(self._names(row)[0])].append(row)
        return groups

    def _names(self, row: HistoryRecord) -> list[tuple[str, ...]]:
        """A report is never one with a change. The head of a pull request is no name of it: what was merged is another commit."""
        what = "report" if row.kind == "report" else "change"
        revision = None if row.kind == "pr" else row.revision
        return [(what, row.repo, name) for name in (revision, row.link) if name is not None]

    def _first(self, name: tuple[str, ...]) -> tuple[str, ...]:
        while self.same.setdefault(name, name) != name:
            name = self.same[name]
        return name

    def _group(self, row: HistoryRecord, steps: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
        if row.kind in ("pr", "fix"):
            named = next((self._first(name) for name in self._names(row) if name in self.same), None)
            if named is not None:
                return named
        if row.kind in ("review", "lesson", "fix"):  # its rows are of several tasks, or of one job
            return row.kind, compact_json(row.locator)
        if row.kind == "step":
            return steps.get(row.id, ("step", row.id))
        if row.kind in ("merge", "report"):  # a claim has no link to its step
            return "step", wire.source_id(
                self.project, {"kind": "step", "run": str(row.locator["run"]), "step": str(row.locator["step"])}
            )
        if row.kind == "pr" and row.about:  # the steps that have this very pull request, at the head that they tested
            return next((steps[ref] for ref in row.about if ref in steps), ("step", row.about[0]))
        return row.kind, row.id

    def _entry(self, key: tuple[str, ...], rows: list[HistoryRecord]) -> Entry:
        rows = sorted(rows, key=lambda row: (row.work is None, MAP_EVIDENCE_KINDS.index(row.kind), row.id))
        first, at = rows[0], None
        if first.work is not None:
            kind, exception = "experiment" if first.kind == "report" else "change", None
            dated = [row for row in rows if row.work is not None or _is_dated_merge(row)]
        else:
            merged = [row for row in rows if _is_dated_merge(row)]
            first = next((row for row in rows if row.kind in ("merge", "report")), next(iter(merged), first))
            kind, exception = self._unproven(first, rows)
            dated = [*merged, first, *rows]
        times = [row.effective_at for row in dated if row.effective_at is not None]
        if times:
            at = min(times) if first.work is not None else times[0]
        elif exception is None:
            exception = "undated"
        elif first.kind == "pr":
            exception = "unscoped"  # nothing says which project had the repository then
        state = first.state if first.kind != "review" else _verdict(rows)
        return Entry(record_id("entry", self.project, *key), kind, first.title, state, at, exception, tuple(rows))

    @staticmethod
    def _unproven(first: HistoryRecord, rows: Sequence[HistoryRecord]) -> tuple[str, str | None]:
        """What rows with no proof of a delivery are. Nobody has to prove a decision of the operator."""
        if first.kind == "ledger":
            return "decision", None
        if first.kind == "decision":
            return "decision", None if first.state in wire.MAP_OPERATOR_DECIDED else "unsettled"
        if first.kind == "idea":
            return "decision", None if first.state in wire.MAP_IDEA_REASONED else "unsettled"
        if first.kind == "review":
            if all(row.standing == "stale" for row in rows):
                return "verification", "stale"
            current = [row for row in rows if row.standing == "current"]
            return "verification", None if _verdict(current) in _CHECKED else "unproven"
        return _ONLY[first.kind]


def _verdict(rows: Iterable[HistoryRecord]) -> str:
    """The word for a whole review: something it refuted comes before what held."""
    said = {row.state for row in rows}
    return next((verdict for verdict in _CHECKED if verdict in said), "unproven")


def _asked(entries: Sequence[Entry]) -> list[Entry]:
    """The entries with the questions that each is evidence on (module note)."""
    rows = {row.id: row for entry in entries for row in entry.rows}
    on: dict[str, dict[str, None]] = defaultdict(dict)
    for row in rows.values():
        for ref in row.about:
            about = rows.get(ref)
            if about is None:
                continue
            if row.kind in ("decision", "idea"):
                steps = about.about if about.kind in ("merge", "report") else ()
                for each in (ref, *steps):
                    on[each][_question(row)] = None
            elif row.kind == "step" and about.kind == "plan_step":
                on[row.id][ref] = None
    found = []
    for entry in entries:
        asks: dict[str, None] = {}
        for row in entry.rows:
            if row.kind in ("decision", "idea", "ledger", "finding", "plan_step"):
                asks[_question(row)] = None
            asks.update(on[row.id])
            if row.kind in ("decision", "idea"):
                continue
            for ref in row.about:
                kind = rows[ref].kind if ref in rows else None
                if kind == "finding":
                    asks[ref] = None
                elif kind == "step":
                    asks.update(on[ref] or {ref: None})
        if not asks:
            own = next((row for row in entry.rows if row.kind == "step"), entry.rows[0])
            asks = dict.fromkeys(own.about if own.kind == "review" and own.about else (own.id,))  # a review of a whole run
        found.append(replace(entry, questions=tuple(asks)))
    return found


def _approved(evidence: Evidence, entries: list[Entry], names: Mapping[str, Question]) -> list[Entry]:
    """The entries, where the result of an approved check is on the question that it was approved for too (module note)."""
    if not evidence.approved:
        return entries
    asking: dict[str, tuple[str, ...]] = {}
    for entry in entries:
        for row in entry.rows:
            on = (_question(row),) if row.kind in ("decision", "idea") else entry.questions
            asking.update(dict.fromkeys((ref for ref in (row.id, map_record(evidence.project, row)) if ref is not None), on))
    found = []
    for entry in entries:
        goals: dict[str, tuple[str, ...]] = {}
        for row in entry.rows:
            ref = map_record(evidence.project, row) if row.kind == "report" and row.work is not None else None
            for check in evidence.approved.get(ref, ()) if ref is not None else ():
                # An idea that was settled after the cutoff has no entry, and is what this was for all the same.
                known = (asking.get(each, (each,) if each in names else ()) for each in check.asks)
                for question in next(filter(None, known), ()):
                    goals[question] = tuple(dict.fromkeys((*goals.get(question, ()), *check.features)))
        found.append(replace(entry, questions=tuple(dict.fromkeys((*goals, *entry.questions))), goals=goals) if goals else entry)
    return found


def _question(row: HistoryRecord) -> str:
    return str(row.locator["idea"]) if row.kind == "idea" else row.id


# ── Where ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def paths_of(entry: Entry) -> tuple[str, ...]:
    """What is known to have changed, or the scope that an idea was given. Of a plan's step: what it means to change."""
    planned = entry.exception == "planned"
    return tuple(sorted({path for row in _speaking(entry) for path in (row.planned if planned else row.paths)}))


def _speaking(entry: Entry) -> list[HistoryRecord]:
    """The rows that say where an entry is: once it is proven, only what proves it. The commit that a step tested is only the last one of
    its branch, so it says nothing beside the merge."""
    proven = [row for row in entry.rows if row.work is not None]
    return proven or [row for row in entry.rows if row.kind != "step" or not entry.is_unproven_merge]


def places_of(body: Body, rules: FeatureRules) -> dict[str, Place]:
    """Where each entry belongs under one version (module note)."""
    order = {feature["id"]: at for at, feature in enumerate(rules.features)}
    known: dict[str, tuple[str, ...]] = {}
    found = {}
    near: dict[str, set[str]] = defaultdict(set)
    for entry in body.entries:
        by: dict[str, str] = {}
        nowhere, planned = False, entry.exception == "planned"
        for row in _speaking(entry):
            record = map_record(body.project, row)
            said = features_for_record(rules, record) if record is not None else None
            if said is not None:
                nowhere = nowhere or not said
                by.update(dict.fromkeys(said, "override"))
                continue
            for path in row.planned if planned else row.paths:
                if path not in known:
                    known[path] = features_for_path(rules, path)
                for feature in known[path]:
                    by.setdefault(feature, "planned" if planned else "path")
        why = None if by else "nowhere" if nowhere else "unmatched" if paths_of(entry) else "unknown"
        found[entry.id] = Place(by, why)
        if by and entry.exception in (None, "undated", "unsettled"):
            for question in entry.questions:
                near[question].update(by)
    for entry in body.entries:
        if found[entry.id].unplaced == "unknown" and entry.kind != "change" and entry.exception != "planned":
            linked = {feature for question in entry.questions for feature in near.get(question, ())}
            linked |= {each for question, of in entry.goals.items() if question not in near for each in of if each in order}
            if linked:
                found[entry.id] = Place(dict.fromkeys(linked, "linked"), None)
    return {
        ref: place._replace(
            features={feature: place.features[feature] for feature in sorted(place.features, key=order.__getitem__)}
        )
        for ref, place in found.items()
    }


def is_mapped(rules: FeatureRules, feature: str) -> bool:
    """Whether anything can belong to it. One with no glob that no override names is in no denominator."""
    globs = next(each["globs"] for each in rules.features if each["id"] == feature)
    return bool(globs) or any(feature in override["features"] for override in rules.overrides)


# ── The two measures ──────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Mapped:
    """The entries of a project under one version of its features."""

    body: Body
    rules: FeatureRules
    windows: Windows

    @cached_property
    def places(self) -> Mapping[str, Place]:
        return places_of(self.body, self.rules)

    @cached_property
    def active(self) -> tuple[str, ...]:
        return tuple(each["id"] for each in self.rules.features if is_mapped(self.rules, each["id"]))

    @cached_property
    def _own(self) -> Mapping[str | None, list[Entry]]:
        found: dict[str | None, list[Entry]] = defaultdict(list)
        for entry in self.body.entries:
            for feature in self.places[entry.id].features or (None,):
                found[feature].append(entry)
        return found

    @cached_property
    def branches(self) -> Mapping[str, list[Entry]]:
        """Everything of each feature and of what is below it, each entry once (module note)."""
        above = branches_of(self.rules.features)
        found: dict[str, list[Entry]] = {feature: [] for feature in above}
        for entry in self.body.entries:
            for branch in {branch for feature in self.places[entry.id].features for branch in above[feature]}:
                found[branch].append(entry)
        return found

    def within(self, feature: str | None) -> list[Entry]:
        """Everything of a feature itself, or of none, that does not count too."""
        return list(self._own.get(feature, ()))

    def counted(self, window: str) -> list[Entry]:
        return self._counting(self.body.entries, window)

    def touched(self, window: str) -> int:
        """How many features have a change or a decision in a window."""
        return len(self._features(entry for entry in self.counted(window) if entry.kind in MAP_BREADTH_KINDS))

    def breadth(self) -> dict[str, Any]:
        """`unproven_only`: the features of each window in which nothing counts, and something was merged that nothing proves."""
        only: dict[str, int | None] = {}
        for window in MAP_WINDOWS:
            bare = self._features(self.unproven_merges(window)) - self._features(self.counted(window))
            only[window] = len(bare) if self.body.merges_read else None
        return {**{window: self.touched(window) for window in MAP_WINDOWS}, "of": len(self.active), "unproven_only": only}

    def unproven_merges(self, window: str) -> list[Entry]:
        return [entry for entry in self.body.entries if entry.is_unproven_merge and self.windows.of(entry.at) == window]

    def _features(self, entries: Iterable[Entry]) -> set[str]:
        return {feature for entry in entries for feature in self.places[entry.id].features}

    def tally(self, entries: Iterable[Entry]) -> dict[str, int]:
        held = list(entries)
        kinds = Counter(entry.kind for entry in held)
        return {
            "changes": kinds["change"],
            "decisions": kinds["decision"],
            "experiments": kinds["experiment"],
            "verifications": kinds["verification"],
            "further": sum(self.body.is_further(entry) for entry in held),
        }

    def cells(self, entries: Iterable[Entry]) -> dict[str, Any]:
        """The own work of a feature in both windows, with what is in each in its order, and how many of its entries do not count."""
        held = list(entries)
        cells = self._figures("own", held)
        for window in MAP_WINDOWS:
            cells[window]["entries"] = [entry.id for entry in self._counting(held, window)]
        return cells

    def own_and_below(self, feature: str) -> dict[str, Any]:
        """The same numbers of its whole branch. Which entries they are: those beside them that are in a feature of the branch."""
        return self._figures("own_and_below", self.branches[feature])

    def _counting(self, entries: Iterable[Entry], window: str) -> list[Entry]:
        return [entry for entry in entries if entry.exception is None and self.windows.of(entry.at) == window]

    def _figures(self, work: str, held: Sequence[Entry]) -> dict[str, Any]:
        cells: dict[str, Any] = {}
        for window in MAP_WINDOWS:
            merges = [entry for entry in held if entry.is_unproven_merge and self.windows.of(entry.at) == window]
            cells[window] = {
                "work": work,
                **self.tally(self._counting(held, window)),
                "unproven_merges": len(merges) if self.body.merges_read else None,
            }
        return {
            **cells,
            "exceptions": sum(entry.exception is not None for entry in held),
            "partial": any(entry.is_partial(self.windows.cutoff) for entry in held),
        }

    def touch(self, entries: Iterable[Entry]) -> str | None:
        """How the work of this window came to a feature, or None: none did. It is `unknown` when an undated one may be the first."""
        of = [entry for entry in entries if entry.kind in MAP_BREADTH_KINDS and entry.exception in (None, "undated")]
        seen = {self.windows.of(entry.at) for entry in of}
        if "current" not in seen:
            return None
        return "continuing" if "prior" in seen else "returning" if "earlier" in seen else "unknown" if None in seen else "new"


def project_direction(mapped: Mapped, slots: Mapping[str, int]) -> dict[str, Any]:
    """Every feature with both windows, and what the two come to. Each entry is in the totals once."""
    features = []
    for each in mapped.rules.features:
        held = mapped.within(each["id"])
        dated = [entry.at for entry in held if entry.exception is None]
        features.append(
            {
                "id": each["id"],
                "slot": slots[each["id"]],
                "name": each["name"],
                "parent": each.get("parent"),
                "mapped": each["id"] in mapped.active,
                "touch": mapped.touch(held),
                "first_at": dated[0] if dated else None,
                "last_at": dated[-1] if dated else None,
                **mapped.cells(held),
                "own_and_below": mapped.own_and_below(each["id"]),
            }
        )
    left = Counter(entry.exception for entry in mapped.body.entries)
    return {
        "breadth": mapped.breadth(),
        "totals": {window: mapped.tally(mapped.counted(window)) for window in MAP_WINDOWS},
        "features": features,
        "unassigned": mapped.cells(mapped.within(None)),
        "exceptions": [{"reason": reason, "entries": left[reason]} for reason in MAP_DIRECTION_EXCEPTIONS if left[reason]],
        "later": mapped.body.later,
        "groups": groups_of(mapped),
    }


def feature_history(mapped: Mapped, feature: str | None) -> list[Entry]:
    """All of one feature, or of none, the newest first and what nobody dated after that."""
    held = mapped.within(feature)
    return [entry for entry in reversed(held) if entry.at is not None] + [entry for entry in held if entry.at is None]


def groups_of(mapped: Mapped) -> list[dict[str, Any]]:
    """Each top-level group of paths of both windows, and the features that have its entries now. With no path: what has none."""
    order = [feature["id"] for feature in mapped.rules.features]
    seen: Counter[str | None] = Counter()
    loose: Counter[str | None] = Counter()
    into: dict[str | None, Counter[str]] = defaultdict(Counter)
    for window in MAP_WINDOWS:
        for entry in mapped.counted(window):
            by: dict[str | None, set[str]] = defaultdict(set)
            for path in paths_of(entry):
                by[_top(path)].update(features_for_path(mapped.rules, path))
            place = mapped.places[entry.id].features
            said = {feature for feature, how in place.items() if how == "override"}
            for group, features in (by or {None: set()}).items():
                # What an override took out of a feature is not in it, and what it put in one is there from every path.
                now = (features & place.keys()) | said if by else set(place)
                seen[group] += 1
                loose[group] += not now
                into[group].update(now)
    return [
        {
            "path": group,
            "entries": seen[group],
            "features": [{"feature": feature, "entries": into[group][feature]} for feature in order if into[group][feature]],
            "unassigned": loose[group],
        }
        for group in sorted(seen, key=lambda group: (group is None, group or ""))
    ]


def _top(path: str) -> str:
    head, below, _rest = path.partition("/")
    return f"{head}/" if below else f"./{path}"


def remapping(mapped: Mapped, before: FeatureRules, slots: Mapping[str, int]) -> dict[str, Any]:
    """What another version says of the same entries in the same windows. The work is the same, so each difference is a border's."""
    was = replace(mapped, rules=before)
    moved = []
    for window in reversed(MAP_WINDOWS):
        for entry in mapped.counted(window):
            then, now = (list(each.places[entry.id].features) for each in (was, mapped))
            if set(then) != set(now):
                moved.append({"entry": entry.id, "before": then, "after": now})
    return {
        "version": before.version,
        "accepted_at": before.at,
        "features": [{"id": each["id"], "slot": slots[each["id"]], "name": each["name"]} for each in before.features],
        "breadth": was.breadth(),
        "moved": moved,
    }
