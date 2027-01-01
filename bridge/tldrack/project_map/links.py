"""How the sources of one run join, and how each link is known.

`exact_links` is pure: it takes what `run_sources.py` read. A link is `exact` when an id, a digest or a verified merge that was stored
with the work says so. The others are guesses, `suggested`, and stay guesses until the operator confirms one.

A RUN'S STEP AND THE PLAN'S are two things with ids of their own, `S5` and `1.5`. What joins them:

- the `plan_step` that was stored when the step was registered: `exact`. It stays so when the plan no longer has that step, since a
  plan can be reset or written anew: then the plan step is `missing`, and what was stored is not dropped for a guess;
- else the id that the step's title opens with, as leads titled steps before one was stored: `title_id`, a guess. `plan_step_of`
  (lead/plan_link.py) answers either and does not say which, so what is stored is read here first. A step that was
  registered as outside the plan is not guessed about;
- a run names its plan by a path. When several plans were imported from that path, each of them is `ambiguous`, a stored id too: the run did
  not say which it meant.

With no mirror of the plan nothing is known of its steps: `unavailable`, not `missing`. A stored id is still a link. A title is not
compared with anything.

A DECISION THAT NAMES SEVERAL STEPS has a link to each: parallel work that waited on one answer keeps every source it came from. One that
names no step is the run's.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from tldrack.lead.plan_link import leading_tokens, plan_step_of
from tldrack.plans import plan_key
from tldrack.project_map.run_sources import (
    COVERED,
    NONE_RECORDED,
    REMOVED,
    UNPROVEN_SCOPE,
    UNREADABLE,
    RunRead,
    area_of,
    plan_step_source,
    unstored,
)
from tldrack.project_map.wire import MAP_SOURCE_KINDS, Area, Coverage, Edge, Record, SourceRef, check_edge, edge_id

if TYPE_CHECKING:
    from tldrack.project_map.history_sources import HistoryRecord


FROM_TITLE = "No plan step was stored. The title of the run's step opens with this id."
STALE_AND_TITLE = "The stored plan step is not in the plan. The title of the run's step opens with this id."
SEVERAL_IDS = "No plan step was stored. The title of the run's step fits more than one id of the plan."
SEVERAL_PLANS = "More than one plan was imported from the path this run names."


@dataclass(frozen=True)
class Links:
    """`sources` are the plan's steps that something links to. `unplanned` is each step of the run that nothing joins to a plan step, by
    its source's id, and why. `coverage` is of the plan's steps."""

    edges: Sequence[Edge]
    sources: Mapping[str, SourceRef]
    unplanned: Mapping[str, Coverage]
    coverage: Coverage


@dataclass(frozen=True)
class StepView:
    """What one step leads to: `sources`, `records` and `edges`, each whole. A decision comes with every step it names."""

    sources: Sequence[SourceRef]
    records: Sequence[Record]
    edges: Sequence[Edge]


def exact_links(read: RunRead) -> Links:
    """Every link between the sources of `read`."""
    if read.run is None:
        return Links((), {}, {}, UNPROVEN_SCOPE)
    joiner = _Joiner(read)
    joiner.join(read.run)
    return Links(
        edges=joiner.edges,
        sources=joiner.planned,
        unplanned=joiner.unplanned,
        coverage=area_of(source["coverage"] for source in joiner.planned.values()) if read.plans else UNREADABLE,
    )


def to_store(read: RunRead, links: Links) -> list[SourceRef | Record | Edge]:
    """All of it in the order a store can take it: what an item names comes before it. Nothing of a run whose project is unproven."""
    if read.run is None:
        return []
    return [*read.sources.values(), *links.sources.values(), *read.records, *links.edges]


def step_view(read: RunRead, links: Links, step_id: str) -> StepView | None:
    """What the step `step_id` of the run leads to, or None when the run has no such step."""
    step = read.ref("step", step=step_id)
    if step not in read.sources:
        return None
    # A proof that was looked for and is not there has no link, and its result says that it is missing.
    proofs = {read.ref(kind, step=step_id) for kind in ("report", "merge")} & read.sources.keys()
    near = {step} | proofs | {edge["from_id"] for edge in links.edges if edge["to_id"] == step}
    edges = [edge for edge in links.edges if edge["from_id"] in near]
    ends = near | {edge["to_id"] for edge in edges}
    every = {**read.sources, **links.sources}
    # A record's first evidence is its own source, which is near only when it is of this step.
    return StepView(
        sources=[source for ref, source in every.items() if ref in ends],
        records=[record for record in read.records if record["evidence"][0] in near],
        edges=edges,
    )


def areas(read: RunRead, links: Links) -> list[Area]:
    """What was looked at for this run, every kind of source once."""
    looked = {**read.coverage, "plan_step": links.coverage}
    return [Area(kind=kind, **looked[kind]) for kind in MAP_SOURCE_KINDS]


class _Joiner:
    def __init__(self, read: RunRead) -> None:
        self.read = read
        self.edges: list[Edge] = []
        self.planned: dict[str, SourceRef] = {}
        self.unplanned: dict[str, Coverage] = {}

    def join(self, run: Mapping[str, Any]) -> None:
        whole = self.read.ref("run")
        for step in self.read.steps:
            ref = self.read.ref("step", step=step["step_id"])
            self._edge("part_of", ref, whole, "stored_id")
            self._to_plan(run, step, ref)
            self._proof(step["step_id"], ref)
        for decision in self.read.decisions:
            ref = self.read.ref("decision", decision=decision["key"])
            for step_id in decision["steps"]:
                self._edge("part_of", ref, self.read.ref("step", step=step_id), "stored_id")
            if not decision["steps"]:
                self._edge("part_of", ref, whole, "stored_id")

    def _proof(self, step_id: str, step: str) -> None:
        """A report or a merge that is only looked for, and not there, is a gap of its result and no link."""
        report = self.read.sources.get(self.read.ref("report", step=step_id))
        if report is not None and report["revision"] is not None:
            verified = report["revision"] == report["latest"]
            self._edge("part_of", report["id"], step, "report_digest" if verified else "stored_id")
        merge = self.read.sources.get(self.read.ref("merge", step=step_id))
        if merge is not None and merge["coverage"] == COVERED:
            self._edge("part_of", merge["id"], step, "verified_merge")

    def _to_plan(self, run: Mapping[str, Any], step: Mapping[str, Any], ref: str) -> None:
        stored = step["plan_step"]
        held = [(plan["key"], {row["id"]: row for row in plan["plan"]["steps"]}) for plan in self.read.plans]
        having = [(key, rows) for key, rows in held if stored in rows]
        if stored is not None and not having and (held or run["plan_path"]):
            # Not in the plan, or there is no mirror to look in.
            was_there = stored in (run["plan_waves"] or {})
            gone = (REMOVED if was_there else NONE_RECORDED) if held else UNREADABLE
            for key in [key for key, _ in held] or [plan_key(run["plan_path"])]:
                self._deliver(ref, key, stored, None, gone, "stored_id", None, several=len(held) > 1)
        for key, rows in having:
            self._deliver(ref, key, stored, rows[stored], COVERED, "stored_id", None, several=len(held) > 1)
        if not having and not step["outside_plan"]:
            self._guess(step, ref, stale=stored is not None)
        if not any(edge["relation"] == "delivers" and edge["from_id"] == ref for edge in self.edges):
            self.unplanned[ref] = NONE_RECORDED if held else UNREADABLE

    def _guess(self, step: Mapping[str, Any], ref: str, *, stale: bool) -> None:
        """The plan steps that the title alone points at."""
        for plan in self.read.plans:
            rows = {row["id"]: row for row in plan["plan"]["steps"]}
            if plan_step_of({"title": step["title"]}, plan["plan"]) is None:
                continue
            fits = [token for token in dict.fromkeys(leading_tokens(step["title"])) if token in rows]
            basis, reason = "title_id", STALE_AND_TITLE if stale else FROM_TITLE
            if len(fits) > 1:
                basis, reason = "ambiguous", SEVERAL_IDS
            for token in fits:
                self._deliver(ref, plan["key"], token, rows[token], COVERED, basis, reason, several=len(self.read.plans) > 1)

    def _deliver(
        self,
        ref: str,
        plan: str,
        step: str,
        row: Mapping[str, Any] | None,
        coverage: Coverage,
        basis: str,
        reason: str | None,
        *,
        several: bool,
    ) -> None:
        title = row["title"] if row is not None else None
        source = plan_step_source(self.read, plan, step, title, coverage)
        self.planned[source["id"]] = source
        self._edge("delivers", ref, source["id"], "ambiguous" if several else basis, SEVERAL_PLANS if several else reason)

    def _edge(self, relation: str, start: str, end: str, basis: str, reason: str | None = None) -> None:
        edge: dict[str, Any] = {
            "id": edge_id(self.read.project, relation, start, end),
            "project": self.read.project,
            "from_id": start,
            "to_id": end,
            "relation": relation,
            "standing": "suggested" if basis in ("title_id", "ambiguous") else "exact",
            "basis": basis,
            "effective_at": None,
            "actor": {"kind": "bridge"},
            "reason": reason,
            "evidence": [],
        }
        place = len(self.read.records) + len(self.edges) + 1
        self.edges.append(check_edge(unstored(edge, self.read.read_at, place)))


def delivery_links(rows: Sequence[HistoryRecord]) -> dict[str, tuple[str, ...]]:
    """Join visible imports to every citation of that delivery in the same repository. A PR head is compared
    with a tested head, never with a squash commit. A branch name alone proves nothing."""
    commits: dict[tuple[str, str], set[str]] = defaultdict(set)
    pulls: dict[tuple[str, str], list[HistoryRecord]] = defaultdict(list)
    for row in rows:
        if row.kind in ("step", "merge", "pr"):
            if row.link:
                pulls[row.repo, row.link].append(row)
            if row.revision:
                commits[row.repo, row.revision].add(row.id)
    links = {}
    for row in rows:
        if row.kind not in ("pr", "fix"):
            continue
        cited = set(row.about)
        if row.kind == "fix" and row.revision:
            cited.update(commits[row.repo, row.revision])
        if row.link:
            for other in pulls[row.repo, row.link]:
                if row.kind == "fix" or (other.kind == "step" and row.revision and row.revision == other.revision):
                    cited.add(other.id)
        links[row.id] = tuple(sorted(cited))
    return links
