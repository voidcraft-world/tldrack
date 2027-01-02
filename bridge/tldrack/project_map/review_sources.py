"""What the operator has on the branches of one result: the findings, the reviews and the lessons of the runs on its tree, as rows.

A ROW IS ONE THING THAT WAS TRIED OR CHECKED, with the verdict on it, the reason for that, and what both rest on:

- a **finding** that somebody working on the run reported, with where the operator left it and why;
- one task of a **review**, held, refuted or unproven, with what the reviewer looked for;
- one thing that a **lesson** says was tried in the run, with whether it helped and why.

Each store is asked for one thing at a time, by the `detail` that its own page is made of, so a row has the id that opens it there. This
only reads. It starts no review, sends nothing anywhere, writes nothing in any store and never opens a run: the tree is one that was
drawn already, at its `rev` (`map-tried.ts`).

WHOSE A THING IS IS RECORDED, NEVER GUESSED. A run is the project's as `run_index.py` says. A finding is of the run and the step that
its own report names, and it was made by the session of that step or by the lead. A review is one that the run asked for, or one of a
session of the run at the very revision that its step delivered. A lesson is one that was read out of this run, or out of a problem that
one of these findings is a report of, and only when it names the run's own repository. Nothing is joined because it reads alike.

A thing of a step that is not on the tree is not on it either. A lesson that the operator dropped is not evidence any more.

THE REVISION THAT IT IS OF is on each row, beside what the step delivered (`standing`). A review of an earlier head stays there, as
`stale`: it says nothing of what was merged.

WHAT WAS KNOWN THEN. A view of the past has only what was there by then, and a finding as it stood.

WHAT IS LEFT OUT is said by kind (`coverage`), once `visibility.py` left out what is not the reader's. Which steps a lesson was given to
or held back from is in no row and in no reason: that is the comparison's (lessons/compare.py).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from tldrack.findings import FINDING_TRANSITIONS, FindingDetail, FindingDetailRead, FindingPageRead, FindingProblems
from tldrack.lessons.evidence import select
from tldrack.project_map import wire
from tldrack.project_map.erased import Cut
from tldrack.project_map.ops import MapCall, TriedStores
from tldrack.project_map.run_index import IndexedRun
from tldrack.project_map.reads import LIMITED
from tldrack.project_map.run_sources import (
    COVERED,
    NONE_RECORDED,
    NOT_CHECKED,
    NOTHING_SHOWN,
    UNPROVEN_SCOPE,
    cleaned,
    shown_line,
    shown_words,
)
from tldrack.project_map.tried_wire import (
    MAP_TRIED_CITED_MAX,
    MAP_TRIED_EXCERPT_MAX,
    MAP_TRIED_KINDS,
    MAP_TRIED_MAX,
    TriedArea,
    TriedCitation,
    TriedReply,
    TriedRow,
)
from tldrack.project_map.visibility import Traced, audience_of, audience_projection
from tldrack.review_store import ReviewDetail

OFF = wire.Coverage(state="unavailable", reason="off")

#: How much of one session's findings and reviews is looked through.
FINDINGS_LOOKED = 100
REVIEWS_LOOKED = 100
_FINAL = "final"
_STEP = "step:"
#: A kind that is reached through another one too: with that one off, there may be more than was looked at.
_THROUGH: Mapping[str, str] = {"finding": "review", "lesson": "finding"}


@dataclass(frozen=True)
class _Step:
    """A step of a run that is on the tree. `delivered`: the revision that the tree has it at, or None."""

    source: str
    lineage: str | None
    plan_step: str | None
    delivered: str | None


@dataclass(frozen=True)
class _Run:
    run: IndexedRun
    lead: str
    steps: Mapping[str, _Step]


@dataclass
class _Found:
    """What the stores had, before anybody's view of it. `unproven` and `cut` are kinds, each with what it was reached through."""

    traced: list[Traced]
    unproven: set[str] = field(default_factory=set)
    cut: set[str] = field(default_factory=set)


def tried_reply(call: MapCall, stores: TriedStores, page: wire.SelectReply) -> TriedReply:
    """The rows beside the tree that `page` is of, the newest first. The switches are asked again before the answer is made."""
    known_at = page["selection"]["known_at"]
    runs, foreign = _runs(call, page)
    found = _Reader(call, stores, page, known_at).read(runs)
    call.check_on()
    audience = audience_of(call.caller, stores.on)
    rows: dict[tuple[str, str, int], TriedRow] = {}
    for each in audience_projection(found.traced, audience):
        for place, row in enumerate(each.item or ()):
            rows.setdefault((row["kind"], row["id"], place), row)
    ranked = [row for _key, row in sorted(rows.items(), key=lambda held: (-held[1]["at"], held[0]))]
    shown = ranked[:MAP_TRIED_MAX]
    return {
        "project": page["project"],
        "selection": page["selection"],
        "rev": page["rev"],
        "read_at": page["read_at"],
        "rows": shown,
        "coverage": [
            _area(kind, audience.kinds, ranked, shown, found, runs=bool(runs), foreign=foreign) for kind in MAP_TRIED_KINDS
        ],
        "cut": len(shown) < len(ranked),
    }


def _area(
    kind: str,
    open_kinds: frozenset[str],
    ranked: list[TriedRow],
    shown: list[TriedRow],
    found: _Found,
    *,
    runs: bool,
    foreign: bool,
) -> TriedArea:
    held, there = (sum(row["kind"] == kind for row in rows) for rows in (ranked, shown))
    if kind not in open_kinds:
        said = OFF
    elif held > there or kind in found.cut:
        said = LIMITED
    elif held:
        said = COVERED
    elif foreign or kind in found.unproven:
        said = UNPROVEN_SCOPE
    elif not runs or (kind in _THROUGH and _THROUGH[kind] not in open_kinds):
        said = NOT_CHECKED
    else:
        said = NONE_RECORDED
    return TriedArea(kind=kind, **said)


def _runs(call: MapCall, page: wire.SelectReply) -> tuple[list[_Run], bool]:
    """The runs on the tree that are the project's, and whether it names one that is not, or no longer."""
    named = dict.fromkeys(source["locator"]["run"] for source in page["sources"] if "run" in source["locator"])
    own = {run.id: run for run in call.rack.index.runs_of(call.project.id)} if named else {}
    sources = {
        (source["locator"]["kind"], source["locator"].get("run"), source["locator"].get("step")): source
        for source in page["sources"]
    }
    found = []
    for run_id in named:
        if run_id not in own:
            continue
        steps = {}
        for step in call.rack.runs.steps(run_id):
            source = sources.get(("step", run_id, step["step_id"]))
            if source is None:
                continue
            made = sources.get(("report" if step["kind"] == "report" else "merge", run_id, step["step_id"]))
            steps[step["step_id"]] = _Step(
                source["id"], step["worker_lineage"], step["plan_step"], made["revision"] if made is not None else None
            )
        found.append(_Run(own[run_id], call.rack.runs.run(run_id)["lead_identity"], steps))
    return found, len(found) < len(named)


class _Reader:
    """Reads one tree's runs. A store is asked only while its own switch is on."""

    def __init__(self, call: MapCall, stores: TriedStores, page: wire.SelectReply, known_at: int | None) -> None:
        self.call = call
        self.stores = stores
        self.known_at = known_at
        self.on_page = {source["id"]: source for source in page["sources"]}
        self.found = _Found([Traced(ref, frozenset({source["locator"]["kind"]})) for ref, source in self.on_page.items()])

    def read(self, runs: Iterable[_Run]) -> _Found:
        for run in runs:
            findings = [*self._reported(run), *self._reviewed(run)]
            self._learned(run, findings)
        return self.found

    def _may(self, kind: str) -> bool:
        self.call.check_on()
        return self.stores.on(kind)

    def _known(self, at: float) -> bool:
        return self.known_at is None or int(at) <= self.known_at

    def _about(self, run: _Run, step: str | None) -> str | None:
        """The source on the tree that a thing of this step is about, or of the run with None."""
        if step is not None:
            return run.steps[step].source if step in run.steps else None
        return run.run.source if run.run.source in self.on_page else None

    def _keep(self, name: str, kind: str, names: Iterable[str], rows: list[TriedRow]) -> None:
        cited = {each["source"] for row in rows for each in row["citations"] if each["source"] is not None}
        self.found.traced.append(Traced(name, frozenset({kind}), frozenset({*names, *cited}), rows))

    # ── Findings ──

    def _reported(self, run: _Run) -> Iterator[tuple[str, str]]:
        """The findings that sessions of the run reported, each with what on the tree it is about."""
        if not self._may("finding"):
            return
        for lineage in dict.fromkeys([run.lead, *(step.lineage for step in run.steps.values())]):
            if lineage is None:
                continue
            page = self.stores.findings.page(FindingPageRead(lineage=lineage, limit=FINDINGS_LOOKED))
            if page.next_before is not None:
                self.found.cut.add("finding")
            for listed in page.findings:
                made = listed.made["run"]
                if made is None or made["id"] != run.run.id:
                    continue
                about = self._about(run, made["step"])
                if about is not None and self._finding(run, listed.id, about, made["step"], ()):
                    yield listed.id, about

    def _finding(self, run: _Run, ref: str, about: str, step: str | None, through: tuple[str, ...]) -> bool:
        """Keep one finding, as it stood. False when it was not there yet."""
        detail = self.stores.findings.detail(FindingDetailRead(ref))
        if detail.finding is None or not self._known(detail.finding.created_at):
            return False
        verdict, reason = self._decided(ref, detail)
        made, delivered = detail.finding.made, run.steps[step].delivered if step is not None else None
        row = _row(
            "finding",
            ref,
            about,
            made["description"],
            verdict,
            reason,
            detail.finding.created_at,
            made["revision"],
            _standing(made["revision"], delivered),
            [_citation("What was seen", said["text"], link=said.get("link")) for said in made["evidence"]],
        )
        self._keep(ref, "finding", (about, *through), [row])
        return True

    def _decided(self, ref: str, detail: FindingDetail) -> tuple[str, str | None]:
        """Where the newest decision that was known left it, and why. With none, it is open."""
        while True:
            for entry in detail.history:
                if entry["kind"] == "decided" and self._known(entry["at"]):
                    return FINDING_TRANSITIONS[entry["decision"]][1], entry["reason"]
            if detail.next_before is None:
                return "open", None
            detail = self.stores.findings.detail(FindingDetailRead(ref, detail.next_before))

    # ── Reviews ──

    def _reviewed(self, run: _Run) -> Iterator[tuple[str, str]]:
        """Keep the reviews of the run. The findings that they were saved as, each with what on the tree it is about."""
        if not self._may("review"):
            return
        for audit, step in self._audits(run).items():
            about = self._about(run, step)
            detail = self.stores.reviews.detail(audit) if about is not None else None
            if about is None or detail is None or detail.review is None or detail.report is None:
                continue
            if detail.review.ended_at is None or not self._known(detail.review.ended_at):
                continue
            delivered = run.steps[step].delivered if step is not None else None
            moved = detail.review.freshness["state"] == "stale" and self._known(detail.review.freshness["checked_at"])
            standing = "stale" if moved else _standing(detail.review.target["revision"], delivered)
            self._keep(audit, "review", (about,), _review_rows(detail, about, standing))
            if not self._may("finding"):
                continue
            for save in detail.review.saves:
                saved = save.get("finding")
                if saved is not None and self._finding(run, saved, about, step, (audit,)):
                    yield saved, about

    def _audits(self, run: _Run) -> dict[str, str | None]:
        """The reviews that are the run's (module note), each with its step, or None for the whole run."""
        found: dict[str, str | None] = {}
        with self.call.rack.runs.db.read() as conn:
            asked = select(
                conn, "SELECT target, audit FROM lead_reviews WHERE run_id = ? AND audit IS NOT NULL ORDER BY seq", run.run.id
            )
        for target, audit in asked:
            if target == _FINAL:
                found[audit] = None
                continue
            review = self.stores.reviews.status(audit)
            of = [name for name, step in run.steps.items() if review is not None and step.lineage == review.target["lineage"]]
            named = [name for name in of if run.steps[name].plan_step in (None, target.removeprefix(_STEP))]
            if named:
                found[audit] = named[0]
        for name, step in run.steps.items():
            if step.lineage is None or step.delivered is None:
                continue
            page = self.stores.reviews.history(step.lineage, limit=REVIEWS_LOOKED)
            if page.next_before is not None:
                self.found.cut.add("review")
            for review in page.reviews:
                if review.target["revision"] == step.delivered:
                    found.setdefault(review.id, name)
        return found

    # ── Lessons ──

    def _learned(self, run: _Run, findings: Iterable[tuple[str, str]]) -> None:
        if not self._may("lesson"):
            return
        whole = self._about(run, None)
        with self.call.rack.runs.db.read() as conn:
            of_run = select(conn, "SELECT id FROM lessons WHERE run_id = ?", run.run.id)
            problems = FindingProblems(conn)
            of_problems = [
                (row["id"], ref, about)
                for ref, about in findings
                for one in problems.ids(ref)
                for row in select(conn, "SELECT id FROM lessons WHERE problem = ?", one)
            ]
        for row in of_run:
            if whole is not None:
                self._lesson(run, row["id"], whole, ())
        for lesson, finding, about in of_problems:
            self._lesson(run, lesson, about, (finding,))

    def _lesson(self, run: _Run, ref: str, about: str, through: tuple[str, ...]) -> None:
        detail = self.stores.lessons.detail({"id": ref})
        lesson, source = detail["lesson"], detail["source"]
        if lesson is None or source is None or lesson["state"] == "dropped" or not self._known(lesson["at"]):
            return
        if lesson["repository"] != run.run.repo:
            self.found.unproven.add("lesson")
            return
        cited = {item["id"]: item for item in source["cited"]}
        rows = []
        for tried in source["tried"]:
            rests = [cited[name] for name in tried["evidence"] if name in cited]
            of = {item["step"] for item in rests}
            step = next(iter(of)) if len(of) == 1 and not through else None
            place = about if step is None else self._about(run, step)
            if place is None:
                continue  # all of it is of a step that is on another tree
            citations = [
                _citation(item["kind"], item["text"], source=self._cited(run, item, through), cut=item["cut"]) for item in rests
            ]
            rows.append(
                _row(
                    "lesson", ref, place, tried["what"], tried["verdict"], tried["why"], lesson["at"], None, "unknown", citations
                )
            )
        self._keep(ref, "lesson", (about, *(row["about"] for row in rows), *through), rows)

    def _cited(self, run: _Run, item: Mapping[str, Any], through: tuple[str, ...]) -> str | None:
        """The source on the tree that a lesson's evidence is, when it is one. What a problem's lesson cites can be of any run."""
        if through or item["step"] is None:
            return None
        kind = "report" if item["kind"] == "report" else "step"
        ref = wire.source_id(self.call.project.id, {"kind": kind, "run": run.run.id, "step": item["step"]})
        return ref if ref in self.on_page else None


def _review_rows(detail: ReviewDetail, about: str, standing: str) -> list[TriedRow]:
    review, report = detail.review, cast("Mapping[str, Any]", detail.report)
    assert review is not None and review.ended_at is not None
    tasks = {task["id"]: task["text"] for task in report["tasks"]}
    evidence = {item["id"]: item for item in report["evidence"]}
    return [
        _row(
            "review",
            review.id,
            about,
            tasks[said["task"]],
            said["verdict"],
            said["checked"],
            review.ended_at,
            review.target["revision"],
            standing,
            [_citation(evidence[name]["label"], evidence[name]["excerpt"]) for name in said["evidence"] if name in evidence],
        )
        for said in report["coverage"]
    ]


def _standing(revision: str | None, delivered: str | None) -> str:
    if revision is None or delivered is None:
        return "unknown"
    return "current" if revision == delivered else "stale"


def _row(
    kind: str,
    ref: str,
    about: str,
    what: object,
    verdict: str,
    reason: object,
    at: float,
    revision: str | None,
    standing: str,
    citations: list[TriedCitation],
) -> TriedRow:
    return {
        "kind": kind,
        "id": ref,
        "about": about,
        "what": shown_words(what) or NOTHING_SHOWN,
        "verdict": verdict,
        "reason": shown_words(reason),
        "at": int(at),
        "revision": revision,
        "standing": standing,
        "citations": citations[:MAP_TRIED_CITED_MAX],
    }


def _citation(
    label: object, text: object, *, source: str | None = None, link: str | None = None, cut: bool = False
) -> TriedCitation:
    words = cleaned(text)
    shown = words[:MAP_TRIED_EXCERPT_MAX].strip()
    return {
        "source": source,
        "label": shown_line(label, "Evidence"),
        "text": Cut.of(shown, words) or None,
        "cut": cut or len(words) > MAP_TRIED_EXCERPT_MAX,
        "link": link,
    }
