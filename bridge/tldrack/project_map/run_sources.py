"""One LEAD run as the project map has it: its sources and its records, read from what the rack stored about the run.

ONLY WHAT IS STORED. Nothing here asks GitHub or git, and no plan file is opened: a plan is the bridge's mirror of it. The one
kind of file read is a saved report, the bridge's own copy, because its digest proves nothing until the bytes are hashed again.

THE PROJECT FIRST. The run's repository is read before anything else of it. A run of another repository is answered as one that
does not exist. A run that recorded none, from before runs did, is `unproven_scope`: nobody can tell whose it is, so not even
its title is given.

WHAT IS A RESULT. A closed step, or one whose merge was verified:

- a `report` step whose saved bytes still are the recorded ones;
- a `change` step with a merge proof (lead/close.py § MERGE EVIDENCE), one delivered by hand included. The proof is of one head: a
  step that closed on a later commit has proved nothing about that one;
- every other closed step is a `claim`, and `limits` says what is missing. That a pull request was seen open, or even merged,
  is no proof.

A step that is still at work has no result, and neither has an abandoned one.

WHAT IS A DECISION. A row of the inbox that names this run, and nothing else: only the operator can answer one (inbox.py). What a
worker asked its lead and what the lead told it, a plan's notes, a pull request's text and a turn's last words are not decisions.

WHO DID IT is the lineage that was stored with the step. A name with no lineage is `unknown`: names are used again.

WHEN. `observed_at` comes from the store's own stamps, so reading a run twice gives the same ones. No stamp says when a step was
registered. Steps are registered in order, so it was no later than the first event of that step, or of one after it (`_known_since`).
Only a step that nothing has happened to since has the time of this read.

The records are as they stand now, each with a revision after `rev`, the oldest first. What the project knew at an earlier time is its
store's to say, from the revisions it kept.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tldrack.checklists import LINEAGE
from tldrack.findings import compact_json, is_link
from tldrack.lead.close import BY_HAND, merge_proof
from tldrack.lead.runs import RUN_ID_RE, LeadRuns, kind_token
from tldrack.lessons.evidence import clean, kept_bytes, select, title_line
from tldrack.plans import PlanStore
from tldrack.project_map.wire import (
    MAP_COMMIT_RE,
    MAP_EVIDENCE_MAX,
    MAP_LINE_MAX,
    MAP_SOURCE_KINDS,
    MAP_TEXT_MAX,
    Coverage,
    Decision,
    Record,
    Result,
    SourceRef,
    check_record,
    check_source,
    source_id,
)

COVERED = Coverage(state="covered", reason=None)
NONE_RECORDED = Coverage(state="missing", reason="none_recorded")
REMOVED = Coverage(state="missing", reason="removed")
UNREADABLE = Coverage(state="unavailable", reason="unreadable")
UNPROVEN_SCOPE = Coverage(state="unavailable", reason="unproven_scope")
NOT_CHECKED = Coverage(state="unavailable", reason="not_checked")

#: What a claim lacks.
NO_MERGE = "Closed with no verified merge on record."
OPEN_PR = "Closed while its pull request was open. No merge of it was verified since."
OTHER_HEAD = "The commit it closed on is not the one that was verified as merged."
NO_PULL_REQUEST = "A merge is on record, and it names no pull request."
NO_REPORT = "Closed with no saved report on record."
REPORT_GONE = "The saved report is no longer there."
REPORT_UNREAD = "The saved report could not be read."
REPORT_CHANGED = "The saved report is not the one that was recorded."

#: What an answer reads as when none of it can be shown.
NOTHING_SHOWN = "(nothing that can be shown)"

#: The characters MAP_TEXT_RE refuses.
_UNSHOWN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ufeff]")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_DECISION_STATES = {"open": "asked", "answered": "answered", "dismissed": "dismissed", "withdrawn": "withdrawn"}


@dataclass(frozen=True)
class RunRead:
    """What one run came to. `run` is None when its project is unproven, and then nothing else of it is here. `steps` and `decisions`
    are the store's rows, a decision's with the `steps` of this run that it names. `plans` is every mirrored plan the run's path can
    mean. `coverage` has what was looked at, by kind of source; `plan_step` is `links.py`'s to say. `rev` is the last one taken."""

    project: str
    run_id: str
    read_at: int
    rev: int
    run: Mapping[str, Any] | None
    steps: Sequence[Mapping[str, Any]]
    decisions: Sequence[Mapping[str, Any]]
    plans: Sequence[Mapping[str, Any]]
    sources: Mapping[str, SourceRef]
    records: Sequence[Record]
    coverage: Mapping[str, Coverage]

    def ref(self, kind: str, **named: str) -> str:
        """The id of a source of this run, whether or not it is here."""
        run = {} if kind == "decision" else {"run": self.run_id}
        return source_id(self.project, {"kind": kind, **run, **named})


def run_records(
    runs: LeadRuns,
    plans: PlanStore,
    *,
    project: str,
    repo: str,
    run_id: str,
    rev: int = 0,
    clock: Callable[[], float] = time.time,
) -> RunRead | None:
    """The run `run_id` of `project`, whose repository's key is `repo`. None when that project has no such run."""
    if not RUN_ID_RE.fullmatch(run_id):
        return None
    now = int(clock())
    with runs.db.read() as conn:
        found = select(conn, "SELECT repo FROM lead_runs WHERE id = ?", run_id)
        if not found or (found[0]["repo"] and found[0]["repo"] != repo):
            return None
        if not found[0]["repo"]:
            return _unproven(project, run_id, now, rev)
        # The steps are read after what names them, so nothing here names a step that was registered in between.
        decisions = _decision_rows(select(conn, "SELECT * FROM decisions WHERE run_id = ? ORDER BY opened_at, key", run_id))
        links = select(conn, "SELECT decision_key, step_id FROM decision_steps WHERE run_id = ? ORDER BY step_id", run_id)
        events = select(
            conn,
            "SELECT step_id, MIN(at) AS first, MAX(CASE WHEN kind = 'ready' THEN at END) AS ready FROM lead_events "
            "WHERE run_id = ? AND step_id IS NOT NULL GROUP BY step_id",
            run_id,
        )
    run, steps = runs.run(run_id), runs.steps(run_id)
    known = {step["step_id"] for step in steps}
    for link in links:
        if link["decision_key"] in decisions and link["step_id"] in known:
            decisions[link["decision_key"]]["steps"].append(link["step_id"])
    reader = _Reader(project, run, now, {row["step_id"]: row["ready"] for row in events})
    reader.read(steps, list(decisions.values()), _known_since(steps, events, decisions.values(), now))
    records = sorted(reader.records, key=lambda record: (record["observed_at"], record["id"]))
    for place, record in enumerate(records, rev + 1):
        record["rev"] = place
    return RunRead(
        project=project,
        run_id=run_id,
        read_at=now,
        rev=rev + len(records),
        run=run,
        steps=steps,
        decisions=list(decisions.values()),
        plans=plans.plans_for_path(run["plan_path"]),
        sources={ref: check_source(source) for ref, source in reader.sources.items()},
        records=[check_record(record) for record in records],
        coverage={kind: reader.looked(kind) for kind in MAP_SOURCE_KINDS if kind != "plan_step"},
    )


def area_of(coverages: Iterable[Coverage]) -> Coverage:
    """What a look at one kind of source came to. One that could not be read leaves the whole of it unknown."""
    seen = list(coverages)
    unread = next((coverage for coverage in seen if coverage["state"] == "unavailable"), None)
    if unread is not None:
        return unread
    return next((coverage for coverage in seen if coverage["state"] == "covered"), seen[0] if seen else NONE_RECORDED)


def _unproven(project: str, run_id: str, now: int, rev: int) -> RunRead:
    source = _source(project, {"kind": "run", "run": run_id}, f"Run {run_id}", now, None, UNPROVEN_SCOPE)
    coverage = {kind: UNPROVEN_SCOPE for kind in MAP_SOURCE_KINDS if kind not in ("plan_step", "turn", "file")}
    return RunRead(
        project=project,
        run_id=run_id,
        read_at=now,
        rev=rev,
        run=None,
        steps=(),
        decisions=(),
        plans=(),
        sources={source["id"]: check_source(source)},
        records=(),
        coverage={**coverage, "turn": NOT_CHECKED, "file": NOT_CHECKED},
    )


def _decision_rows(rows: Iterable[sqlite3.Row]) -> dict[str, dict[str, Any]]:
    return {row["key"]: {**dict(row), "steps": []} for row in rows}


def _known_since(
    steps: Sequence[Mapping[str, Any]], events: Iterable[sqlite3.Row], decisions: Iterable[Mapping[str, Any]], now: int
) -> dict[str, int]:
    """By when each step was registered, as closely as the store can say (module note: when)."""
    first: dict[str, float] = {row["step_id"]: row["first"] for row in events}
    for decision in decisions:
        for step in decision["steps"]:
            first[step] = min(first.get(step, now), decision["opened_at"])
    since: dict[str, int] = {}
    bound = now
    for step in reversed(steps):  # as `LeadRuns.steps` has them: in the order of registration
        bound = min(bound, int(first.get(step["step_id"], now)))
        since[step["step_id"]] = bound
    return since


# ── Text ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def shown_line(text: object, otherwise: str) -> str:
    """`text` as a title of the wire, with no secret in it, or `otherwise` when nothing is left."""
    return title_line(_UNSHOWN.sub(" ", str(text or "")), otherwise, MAP_LINE_MAX)


def shown_words(text: object) -> str | None:
    """`text` as any other text of the wire, or None when nothing is left."""
    words = clean(_UNSHOWN.sub(" ", str(text or "")))[0].strip()
    return (words if len(words) <= MAP_TEXT_MAX else words[: MAP_TEXT_MAX - 1] + "…") or None


# ── The run, source by source ─────────────────────────────────────────────────────────────────────────────────────


def _source(
    project: str,
    locator: dict[str, str],
    title: str,
    observed_at: int,
    effective_at: int | None,
    coverage: Coverage = COVERED,
    *,
    revision: str | None = None,
    latest: str | None = None,
) -> SourceRef:
    return SourceRef(
        id=source_id(project, locator),
        project=project,
        locator=locator,
        title=title,
        revision=revision,
        latest=latest,
        observed_at=observed_at,
        effective_at=effective_at,
        coverage=coverage,
    )


def plan_step_source(read: RunRead, plan: str, step: str, title: object, observed_at: int, coverage: Coverage) -> SourceRef:
    """A plan's step. Nothing pins what a mirror says, so it has no revision."""
    locator = {"kind": "plan_step", "plan": plan, "step": step}
    return check_source(_source(read.project, locator, shown_line(title, f"Plan step {step}"), observed_at, None, coverage))


def _record_id(kind: str, project: str, *named: str) -> str:
    """The same record has the same id each time a run is read."""
    return f"{kind}-{hashlib.sha256(compact_json([project, kind, *named]).encode('utf-8')).hexdigest()[:12]}"


def _commit(value: object) -> str | None:
    return value if isinstance(value, str) and MAP_COMMIT_RE.fullmatch(value) else None


def _session(lineage: object, name: object) -> dict[str, str]:
    if not isinstance(lineage, str) or not LINEAGE.fullmatch(lineage):
        return {"kind": "unknown"}
    return {"kind": "session", "lineage": lineage, "name": shown_line(name, lineage[:8])}


class _Reader:
    """Turns one run's rows into sources and records. `ready` is when each step last said that it was."""

    def __init__(self, project: str, run: Mapping[str, Any], now: int, ready: Mapping[str, float | None]) -> None:
        self.project = project
        self.run = run
        self.now = now
        self.ready = ready
        self.sources: dict[str, SourceRef] = {}
        self.records: list[Any] = []

    def read(self, steps: Sequence[Mapping[str, Any]], decisions: Iterable[Mapping[str, Any]], since: Mapping[str, int]) -> None:
        run_id, started = self.run["id"], self._second(self.run["created_at"])
        self._keep({"kind": "run", "run": run_id}, shown_line(self.run["title"], f"Run {run_id}"), started, started)
        for step in steps:
            self._keep(self._of("step", step), self._title(step), since[step["step_id"]], None)
            if kind_token(step["kind"]) == "report":
                self._report(step)
            else:
                self._change(step)
        for decision in decisions:
            self._decision(decision)

    def looked(self, kind: str) -> Coverage:
        if kind in ("turn", "file"):
            return NOT_CHECKED
        return area_of(source["coverage"] for source in self.sources.values() if source["locator"]["kind"] == kind)

    def _second(self, *stamps: object) -> int:
        """The first of `stamps` that is one, in whole seconds, and never after this read."""
        found = (int(at) for at in stamps if isinstance(at, (int, float)) and not isinstance(at, bool) and at >= 0)
        return min(next(found, self.now), self.now)

    def _of(self, kind: str, step: Mapping[str, Any]) -> dict[str, str]:
        return {"kind": kind, "run": self.run["id"], "step": step["step_id"]}

    @staticmethod
    def _title(step: Mapping[str, Any]) -> str:
        return shown_line(step["title"], step["step_id"])

    def _keep(
        self,
        locator: dict[str, str],
        title: str,
        observed_at: int,
        effective_at: int | None,
        coverage: Coverage = COVERED,
        **pinned: str | None,
    ) -> SourceRef:
        source = _source(self.project, locator, title, observed_at, effective_at, coverage, **pinned)
        self.sources[source["id"]] = source
        return source

    def _report(self, step: Mapping[str, Any]) -> None:
        closed, recorded = step["state"] == "closed", step["report_sha256"]
        if not closed and not recorded:
            return
        saved = self._second(self.ready.get(step["step_id"]), step["closed_at"])
        digest = f"sha256:{recorded}" if isinstance(recorded, str) and _SHA256.fullmatch(recorded) else None
        latest, coverage, limits = None, NONE_RECORDED, NO_REPORT
        if digest is not None:
            data, lost = kept_bytes(Path(step["report_path"])) if step["report_path"] else (None, "missing")
            if data is not None:
                latest, coverage, limits = f"sha256:{hashlib.sha256(data).hexdigest()}", COVERED, REPORT_CHANGED
            elif lost == "missing":
                coverage, limits = REMOVED, REPORT_GONE
            else:
                coverage, limits = UNREADABLE, REPORT_UNREAD
        source = self._keep(self._of("report", step), self._title(step), saved, saved, coverage, revision=digest, latest=latest)
        if closed:
            proven = digest is not None and latest == digest
            proof = {"kind": "report", "digest": digest, "commit": None} if proven else {"kind": "claim", "pr": None}
            self._result(step, source, proof, None if proven else limits, self._second(step["closed_at"]), saved)

    def _change(self, step: Mapping[str, Any]) -> None:
        closed, proof = step["state"] == "closed", merge_proof(step)
        if not closed and proof is None:
            return
        facts: Mapping[str, Any] = (step["close_facts"] or {}) if closed else {}
        closed_on = _commit(facts.get("claim")) or _commit(facts.get("merged_head"))
        if proof is None:
            at = self._second(step["closed_at"])
            source = self._keep(self._of("merge", step), self._title(step), at, None, NONE_RECORDED)
            limits = OPEN_PR if facts.get("merge") == "open" else NO_MERGE
            self._result(step, source, _claim(facts.get("pr")), limits, at, None)
            return
        head, at = proof["head"], self._second(proof["at"], step["closed_at"])
        merged_at = at if proof["by"] == "lead merge" else None  # else the stamp is of the look at GitHub, not of the merge
        source = self._keep(self._of("merge", step), self._title(step), at, merged_at, revision=head, latest=closed_on)
        by_hand = proof["by"] == BY_HAND or facts.get("delivered") == BY_HAND
        link = proof["url"] if is_link(proof["url"]) else None
        if closed_on is not None and closed_on != head:
            self._result(step, source, _claim(facts.get("pr")), OTHER_HEAD, self._second(step["closed_at"]), None)
        elif link is None and not by_hand:
            self._result(step, source, _claim(None), NO_PULL_REQUEST, at, merged_at)
        else:
            merged = {"kind": "merge", "head": head, "commit": _commit(proof["commit"]), "pr": link, "by_hand": by_hand}
            self._result(step, source, merged, None, at, merged_at)

    def _result(
        self,
        step: Mapping[str, Any],
        source: SourceRef,
        proof: dict[str, Any],
        limits: str | None,
        observed_at: int,
        effective_at: int | None,
    ) -> None:
        self.records.append(
            Result(
                id=_record_id("result", self.project, self.run["id"], step["step_id"]),
                kind="result",
                project=self.project,
                rev=1,  # `run_records` numbers them, once all are here
                title=self._title(step),
                observed_at=observed_at,
                effective_at=None if effective_at is None else min(effective_at, observed_at),
                actor=_session(step["worker_lineage"], step["worker_session"]),
                scope=None,
                reason=None,
                revisit=None,
                evidence=[source["id"], source_id(self.project, self._of("step", step))],
                proof=proof,
                outcome=None,
                limits=limits,
            )
        )

    def _decision(self, row: Mapping[str, Any]) -> None:
        key, state = row["key"], _DECISION_STATES[row["state"]]
        asked = self._second(row["opened_at"])
        since = asked if state == "asked" else self._second(row["answered_at"], row["opened_at"])
        title, said = shown_line(row["title"], key), shown_words(row["answer"])
        source = self._keep({"kind": "decision", "decision": key}, title, asked, asked)
        by_operator = state in ("answered", "dismissed")
        steps = [source_id(self.project, {"kind": "step", "run": self.run["id"], "step": step}) for step in row["steps"]]
        self.records.append(
            Decision(
                id=_record_id("decision", self.project, key),
                kind="decision",
                project=self.project,
                rev=1,
                title=title,
                observed_at=since,
                effective_at=since,
                actor={"kind": "operator"} if by_operator else _session(row["session_lineage"], row["session"]),
                scope=None,
                # The inbox keeps why a question was dismissed or taken back where it keeps an answer.
                reason=said if state in ("dismissed", "withdrawn") else None,
                revisit=None,
                evidence=[source["id"], *steps][:MAP_EVIDENCE_MAX],  # `links.py` has every one of them
                state=state,
                detail=shown_words(row["detail"]) if row["detail"] != row["title"] else None,
                answer=(said or NOTHING_SHOWN) if state == "answered" else None,
            )
        )


def _claim(link: object) -> dict[str, Any]:
    return {"kind": "claim", "pr": link if is_link(link) else None}
