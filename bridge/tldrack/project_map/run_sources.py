"""One LEAD run as the project map has it: its sources and its records, read from what the rack stored about the run.

ONLY WHAT IS STORED. Nothing here asks GitHub or git, and no plan file is opened: a plan is the bridge's mirror of it. The one
kind of file read is a saved report, the bridge's own copy, because its digest proves nothing until the bytes are hashed again.
So no result has a `scope` here. Where a merged one worked: owned by `merge_scope.py`, see the note there.

THE PROJECT FIRST. The run's repository is read before anything else of it. A run of another repository is answered as one that
does not exist. A run that recorded none, from before runs did, is `unproven_scope`: nobody can tell whose it is, so not even
its title is given.

WHAT IS A RESULT. A closed step, or one whose merge was verified:

- a `report` step whose saved bytes still are the recorded ones;
- a `change` step with a merge proof (lead/close.py § MERGE EVIDENCE), one delivered by hand included. The proof is of one head: a
  step that closed on a later commit has proved nothing about that one;
- every other closed step is a `claim`, and `limits` says what is missing. That a pull request was seen open, or even merged,
  is no proof.

A step that is still at work has no result, and neither has an abandoned one. That the lead abandoned it, when and why is said on the
step's source.

WHAT IS A DECISION. A row of the inbox that names this run, and nothing else: only the operator can answer one (inbox.py). What a
worker asked its lead and what the lead told it, a plan's notes, a pull request's text and a turn's last words are not decisions.

WHO DID IT is the lineage that was stored with the step. A name with no lineage is `unknown`: names are used again.

WHEN. `effective_at` is a stamp of the rack's store, or null: when a run started, a question was asked or settled, a report was saved, or
the bridge merged. The merge of anyone else has none, because only the look that verified it was stamped. A result has the time its step
came to it: when its report was saved, its merge made or verified, or, for a claim, when it closed. The same run reads the same twice.

WHAT THE PROJECT'S STORE SAYS, and not this: an item's `rev`, and when the project learned of it. Until then `unstored` fills them in,
so that each item is one the wire takes. The records are as they stand now, the oldest first.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple, Any

from tldrack.checklists import LINEAGE
from tldrack.findings import compact_json, is_link
from tldrack.lead.close import BY_HAND, merge_proof, recorded_merge
from tldrack.lead.runs import RUN_ID_RE, LeadRuns, kind_token
from tldrack.lessons.evidence import clean, kept_bytes, select, title_line
from tldrack.plans import PlanStore
from tldrack.project_map.erased import Cut
from tldrack.project_map.wire import (
    MAP_COMMIT_RE,
    MAP_EVIDENCE_MAX,
    MAP_LINE_MAX,
    MAP_SOURCE_KINDS,
    MAP_TEXT_MAX,
    Abandoned,
    Coverage,
    MapInvalid,
    Record,
    Scope,
    SourceRef,
    check_record,
    check_source,
    source_id,
)
from tldrack.rack_db import RackDb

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
    mean. `coverage` has what was looked at, by kind of source; `plan_step` is `links.py`'s to say."""

    project: str
    run_id: str
    read_at: int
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
            return _unproven(project, run_id, now)
        # The steps are read after what names them, so nothing here names a step that was registered in between.
        rows = select(conn, "SELECT * FROM decisions WHERE run_id = ? ORDER BY opened_at, key", run_id)
        links = select(conn, "SELECT decision_key, step_id FROM decision_steps WHERE run_id = ? ORDER BY step_id", run_id)
    run, steps = runs.run(run_id), runs.steps(run_id)
    known = {step["step_id"] for step in steps}
    decisions: dict[str, dict[str, Any]] = {row["key"]: {**dict(row), "steps": []} for row in rows}
    for link in links:
        if link["decision_key"] in decisions and link["step_id"] in known:
            decisions[link["decision_key"]]["steps"].append(link["step_id"])
    given_up = {step["step_id"]: runs.last_event(run_id, step["step_id"], "abandoned") for step in steps if _is_abandoned(step)}
    reader = _Reader(project, run, now, runs.last_answers(run_id, ("ready",)), given_up)
    reader.read(steps, decisions.values())
    records = sorted(reader.records, key=lambda record: (record["effective_at"], record["id"]))
    return RunRead(
        project=project,
        run_id=run_id,
        read_at=now,
        run=run,
        steps=steps,
        decisions=list(decisions.values()),
        plans=plans.plans_for_path(run["plan_path"]),
        sources=reader.sources,
        records=[check_record(unstored(record, now, place)) for place, record in enumerate(records, 1)],
        coverage={kind: reader.looked(kind) for kind in MAP_SOURCE_KINDS if kind != "plan_step"},
    )


class SavedReport(NamedTuple):
    ref: str
    state: str
    path: Path

    def is_there(self) -> bool | None:
        """Whether it is there to be read: False once it was deleted, and None where nobody can say."""
        try:
            there = stat.S_ISREG(os.lstat(self.path).st_mode) and os.access(self.path, os.R_OK)
        except (FileNotFoundError, NotADirectoryError):
            return None if _is_away(self.path) else False
        except OSError:
            return None
        return there or None


def saved_reports(db: RackDb, project: str) -> list[SavedReport]:
    """Only the project's cited reports, including citations in old versions. Start at live sources and look up the
    step by its key: the cost of a view must not include other projects or all the revisions of a source."""
    with db.read() as conn:
        rows = conn.execute(
            "SELECT i.subject, json_extract(e.body, '$.coverage.state'), s.report_path"
            " FROM map_index i INDEXED BY map_index_live"
            " CROSS JOIN map_events e ON e.project = i.project AND e.rev = i.rev"
            " CROSS JOIN lead_steps s ON s.run_id = json_extract(e.body, '$.locator.run')"
            " AND s.step_id = json_extract(e.body, '$.locator.step')"
            " WHERE i.project = ? AND i.until IS NULL AND i.kind = 'source'"
            " AND EXISTS (SELECT 1 FROM map_index_cites c WHERE c.project = i.project AND c.ref = i.subject)"
            " AND json_extract(e.body, '$.locator.kind') = 'report' AND s.report_path IS NOT NULL",
            (project,),
        )
        return [SavedReport(ref, state, Path(path)) for ref, state, path in rows]


def _is_away(path: Path) -> bool:
    """Whether the folder that holds every run (lead/service.py `verb_report`) is not there. A disk that went away deletes nothing."""
    return not path.parent.parent.parent.is_dir()


def report_bytes(path: Path) -> tuple[bytes | None, str | None]:
    """`kept_bytes` of a saved report, which is `missing` only once it was deleted."""
    data, lost = kept_bytes(path)
    return data, "unreadable" if lost == "missing" and _is_away(path) else lost


def work_sources(project: str, run: Mapping[str, Any], step: Mapping[str, Any] | None, now: int) -> list[SourceRef]:
    """A run, and one step of it, as `run_records` has them, and nothing of what they led to."""
    reader = _Reader(project, run, now, {})
    reader.whole()
    if step is not None:
        reader.part(step)
    return list(reader.sources.values())


def turn_source(project: str, conversation: str, turn: str, now: int, ended_at: int | None = None) -> SourceRef:
    """One turn of a conversation. The bridge saw it run, so it is there. Its words are not looked at. `ended_at` is only given for one
    whose end settled its card (`card_links.py`)."""
    locator = {"kind": "turn", "conversation": conversation, "turn": turn}
    return _source(project, locator, "The turn that wrote a card", now, ended_at)


def has_result(step: Mapping[str, Any]) -> bool:
    """Whether a run's step has a result (module note)."""
    return step["state"] == "closed" or merge_proof(step) is not None


def _is_abandoned(step: Mapping[str, Any]) -> bool:
    return step["state"] == "abandoned" and not has_result(step)


def area_of(coverages: Iterable[Coverage]) -> Coverage:
    """What a look at one kind of source came to. One that could not be read leaves the whole of it unknown."""
    seen = list(coverages)
    unread = next((coverage for coverage in seen if coverage["state"] == "unavailable"), None)
    if unread is not None:
        return unread
    return next((coverage for coverage in seen if coverage["state"] == "covered"), seen[0] if seen else NONE_RECORDED)


def _unproven(project: str, run_id: str, now: int) -> RunRead:
    source = _source(project, {"kind": "run", "run": run_id}, f"Run {run_id}", now, None, UNPROVEN_SCOPE)
    coverage = {kind: UNPROVEN_SCOPE for kind in MAP_SOURCE_KINDS if kind not in ("plan_step", "turn", "file")}
    return RunRead(
        project=project,
        run_id=run_id,
        read_at=now,
        run=None,
        steps=(),
        decisions=(),
        plans=(),
        sources={source["id"]: source},
        records=(),
        coverage={**coverage, "turn": NOT_CHECKED, "file": NOT_CHECKED},
    )


def unstored(item: Mapping[str, Any], read_at: int, place: int | None = None) -> dict[str, Any]:
    """`item` with a placeholder for each thing that the project's store will say of it (module note). `place` numbers the records and
    the edges of one read, and a source has none."""
    numbered = {} if place is None else {"rev": place}
    return {**item, **numbered, "observed_at": read_at}


# ── Text ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def shown_line(text: object, otherwise: str) -> str:
    """`text` as a title of the wire, with no secret in it, or `otherwise` when nothing is left."""
    said = _UNSHOWN.sub(" ", str(text or ""))
    line = title_line(said, otherwise, MAP_LINE_MAX)
    return Cut.of(line, title_line(said, otherwise, sys.maxsize)) if line.endswith("…") else line


def shown_words(text: object) -> str | None:
    """`text` as any other text of the wire, or None when nothing is left."""
    words = cleaned(text)
    return Cut.of(words if len(words) <= MAP_TEXT_MAX else words[: MAP_TEXT_MAX - 1] + "…", words) or None


def shown_scope(scope: Scope) -> Scope:
    """A session's scope with no secret in it. A path with a part taken out names another file, so it is refused and not changed."""
    if any(cleaned(path) != path for path in scope["paths"]):
        raise MapInvalid("request.scope.paths", "has no secret in it")
    conditions = scope["conditions"]
    return {**scope, "conditions": (shown_words(conditions) or NOTHING_SHOWN) if conditions is not None else None}


def cleaned(text: object) -> str:
    """`text` with no secret and no character that the wire refuses, however long it is."""
    return clean(_UNSHOWN.sub(" ", str(text or "")))[0].strip()


# ── The run, source by source ─────────────────────────────────────────────────────────────────────────────────────


def _source(
    project: str,
    locator: dict[str, str],
    title: str,
    read_at: int,
    effective_at: int | None,
    coverage: Coverage = COVERED,
    *,
    revision: str | None = None,
    latest: str | None = None,
    abandoned: Abandoned | None = None,
) -> SourceRef:
    source: dict[str, Any] = {
        "id": source_id(project, locator),
        "project": project,
        "locator": locator,
        "title": title,
        "revision": revision,
        "latest": latest,
        "effective_at": effective_at,
        "coverage": coverage,
        **({"abandoned": abandoned} if abandoned is not None else {}),
    }
    return check_source(unstored(source, read_at))


def plan_step_source(read: RunRead, plan: str, step: str, title: object, coverage: Coverage) -> SourceRef:
    """A plan's step. Nothing pins what a mirror says, so it has no revision."""
    locator = {"kind": "plan_step", "plan": plan, "step": step}
    return _source(read.project, locator, shown_line(title, f"Plan step {step}"), read.read_at, None, coverage)


def record_id(kind: str, project: str, *named: str) -> str:
    """The id of a result, named by its run and its step, or of a decision, named by its key: the same each time a run is read."""
    return f"{kind}-{hashlib.sha256(compact_json([project, kind, *named]).encode('utf-8')).hexdigest()[:12]}"


def _commit(value: object) -> str | None:
    return value if isinstance(value, str) and MAP_COMMIT_RE.fullmatch(value) else None


def _session(lineage: object, name: object) -> dict[str, str]:
    if not isinstance(lineage, str) or not LINEAGE.fullmatch(lineage):
        return {"kind": "unknown"}
    return {"kind": "session", "lineage": lineage, "name": shown_line(name, lineage[:8])}


class _Reader:
    """Turns one run's rows into sources and records. `ready` is when each step last said that it was. `given_up` has the event with
    which the lead abandoned a step."""

    def __init__(
        self,
        project: str,
        run: Mapping[str, Any],
        now: int,
        ready: Mapping[str, float | None],
        given_up: Mapping[str, Mapping[str, Any] | None] = MappingProxyType({}),
    ) -> None:
        self.project = project
        self.run = run
        self.now = now
        self.ready = ready
        self.given_up = given_up
        self.sources: dict[str, SourceRef] = {}
        self.records: list[dict[str, Any]] = []

    def read(self, steps: Sequence[Mapping[str, Any]], decisions: Iterable[Mapping[str, Any]]) -> None:
        self.whole()
        for step in steps:
            self.part(step)
            if kind_token(step["kind"]) == "report":
                self._report(step)
            else:
                self._change(step)
        for decision in decisions:
            self._decision(decision)

    def whole(self) -> None:
        run_id, started = self.run["id"], self._second(self.run["created_at"])
        self._keep({"kind": "run", "run": run_id}, shown_line(self.run["title"], f"Run {run_id}"), started)

    def part(self, step: Mapping[str, Any]) -> None:
        self._keep(self._of("step", step), self._title(step), None, abandoned=self._abandoned(step))

    def _abandoned(self, step: Mapping[str, Any]) -> Abandoned | None:
        if step["step_id"] not in self.given_up:
            return None
        event = self.given_up[step["step_id"]]
        if event is None:
            return {"at": None, "reason": None}
        return {"at": self._second(event["at"]), "reason": shown_words((event["detail"] or {}).get("reason"))}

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
        effective_at: int | None,
        coverage: Coverage = COVERED,
        *,
        abandoned: Abandoned | None = None,
        **pinned: str | None,
    ) -> SourceRef:
        source = _source(self.project, locator, title, self.now, effective_at, coverage, abandoned=abandoned, **pinned)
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
            data, lost = report_bytes(Path(step["report_path"])) if step["report_path"] else (None, "missing")
            if data is not None:
                latest, coverage, limits = f"sha256:{hashlib.sha256(data).hexdigest()}", COVERED, REPORT_CHANGED
            elif lost == "missing":
                coverage, limits = REMOVED, REPORT_GONE
            else:
                coverage, limits = UNREADABLE, REPORT_UNREAD
        source = self._keep(self._of("report", step), self._title(step), saved, coverage, revision=digest, latest=latest)
        if closed:
            proven = digest is not None and latest == digest
            proof = {"kind": "report", "digest": digest, "commit": None} if proven else {"kind": "claim", "pr": None}
            self._result(step, source, proof, None if proven else limits, saved if proven else self._second(step["closed_at"]))

    def _change(self, step: Mapping[str, Any]) -> None:
        if not has_result(step):
            return
        # A previous head still belongs on the map. The mismatch below explains why it proves no current delivery.
        closed, proof = step["state"] == "closed", recorded_merge(step)
        facts: Mapping[str, Any] = (step["close_facts"] or {}) if closed else {}
        closed_on = _commit(facts.get("claim")) or _commit(facts.get("merged_head"))
        if proof is None:
            at = self._second(step["closed_at"])
            source = self._keep(self._of("merge", step), self._title(step), None, NONE_RECORDED)
            limits = OPEN_PR if facts.get("merge") == "open" else NO_MERGE
            self._result(step, source, _claim(facts.get("pr")), limits, at)
            return
        head, at = proof["head"], self._second(proof["at"], step["closed_at"])
        merged_at = at if proof["by"] == "lead merge" else None  # else the stamp is of the look at GitHub, not of the merge
        source = self._keep(self._of("merge", step), self._title(step), merged_at, revision=head, latest=closed_on)
        by_hand = proof["by"] == BY_HAND or facts.get("delivered") == BY_HAND
        link = proof["url"] if is_link(proof["url"]) else None
        if closed_on is not None and closed_on != head:
            self._result(step, source, _claim(facts.get("pr")), OTHER_HEAD, self._second(step["closed_at"]))
        elif link is None and not by_hand:
            self._result(step, source, _claim(None), NO_PULL_REQUEST, at)
        else:
            merged = {"kind": "merge", "head": head, "commit": _commit(proof["commit"]), "pr": link, "by_hand": by_hand}
            self._result(step, source, merged, None, at)

    def _result(
        self, step: Mapping[str, Any], source: SourceRef, proof: dict[str, Any], limits: str | None, came_at: int
    ) -> None:
        self.records.append(
            {
                "id": record_id("result", self.project, self.run["id"], step["step_id"]),
                "kind": "result",
                "project": self.project,
                "title": self._title(step),
                "effective_at": came_at,
                "actor": _session(step["worker_lineage"], step["worker_session"]),
                "scope": None,
                "reason": None,
                "revisit": None,
                "evidence": [source["id"], source_id(self.project, self._of("step", step))],
                "proof": proof,
                "outcome": None,
                "limits": limits,
            }
        )

    def _decision(self, row: Mapping[str, Any]) -> None:
        key, state = row["key"], _DECISION_STATES[row["state"]]
        asked = self._second(row["opened_at"])
        since = asked if state == "asked" else self._second(row["answered_at"], row["opened_at"])
        title, said = shown_line(row["title"], key), shown_words(row["answer"])
        source = self._keep({"kind": "decision", "decision": key}, title, asked)
        by_operator = state in ("answered", "dismissed")
        steps = [source_id(self.project, {"kind": "step", "run": self.run["id"], "step": step}) for step in row["steps"]]
        self.records.append(
            {
                "id": record_id("decision", self.project, key),
                "kind": "decision",
                "project": self.project,
                "title": title,
                "effective_at": since,
                "actor": {"kind": "operator"} if by_operator else _session(row["session_lineage"], row["session"]),
                "scope": None,
                # The inbox keeps why a question was dismissed or taken back where it keeps an answer.
                "reason": said if state in ("dismissed", "withdrawn") else None,
                "revisit": None,
                "evidence": [source["id"], *steps][:MAP_EVIDENCE_MAX],  # `links.py` has every one of them
                "state": state,
                "detail": shown_words(row["detail"]) if row["detail"] != row["title"] else None,
                "answer": (said or NOTHING_SHOWN) if state == "answered" else None,
            }
        )


def _claim(link: object) -> dict[str, Any]:
    return {"kind": "claim", "pr": link if is_link(link) else None}
