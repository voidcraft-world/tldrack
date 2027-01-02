"""Which LEAD runs are a project's, and which of them an id is of.

THE PROJECT FIRST. A run is looked at only once its row is known to be the project's: it recorded a repository key the project has
or had, at a time when that key was this project's (`MapStore.project_of_record`). Nothing of any other run is read, not even its
title, and a run that recorded no repository is nobody's.

AN ID IS OF A RUN whether or not the map holds it, because it is made of what it names (`wire.source_id`, `run_sources.record_id`).
So a link to a run that was never opened works, and no index of the runs is kept that could be wrong.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

from tldrack.findings import compact_json
from tldrack.lead.runs import LeadRuns
from tldrack.lessons.evidence import select
from tldrack.project_map.run_sources import has_result, record_id, shown_line
from tldrack.project_map.store import MapStore
from tldrack.project_map.wire import RunRecord, node_kind, source_id


@dataclass(frozen=True)
class IndexedRun:
    """A run of the project. `source` is the id that the map gives it. `repo` is the key it recorded."""

    source: str
    id: str
    repo: str
    title: str
    started_at: int
    ended_at: int | None


class RunIndex:
    def __init__(self, store: MapStore, runs: LeadRuns) -> None:
        self.store = store
        self.runs = runs

    def runs_of(self, project: str) -> list[IndexedRun]:
        """The runs of a project, the newest first."""
        with self.runs.db.read() as conn:
            rows = select(
                conn,
                "SELECT id, title, repo, created_at, ended_at FROM lead_runs WHERE repo IN (SELECT value FROM json_each(?))"
                " ORDER BY created_at DESC, id DESC",
                compact_json(self.store.keys_of(project)),
            )
        cover = self.store.cover_of(project)
        runs = [
            IndexedRun(
                source=source_id(project, {"kind": "run", "run": row["id"]}),
                id=row["id"],
                repo=row["repo"],
                title=shown_line(row["title"], f"Run {row['id']}"),
                started_at=int(row["created_at"]),
                ended_at=int(row["ended_at"]) if row["ended_at"] is not None else None,
            )
            for row in rows
            if self.store.project_of_record(row["repo"], int(row["created_at"])) == project
        ]
        return [replace(run, title=cover.text(run.title, (run.source,))) for run in runs] if cover.erasures else runs

    def run_of(self, project: str, ref: str) -> IndexedRun | None:
        """The run that the source or the record `ref` is of, or None. A plan's step is of no one run, and an idea of none."""
        runs = {run.id: run for run in self.runs_of(project)}
        whole = next((run for run in runs.values() if run.source == ref), None)
        if whole is not None:
            return whole
        return next((runs[run_id] for run_id, held in self.ids(project, list(runs), node_kind(ref)) if held == ref), None)

    def sources_of(self, project: str) -> set[str]:
        """Every source that a run of the project can have, and each run's own."""
        runs = {run.id: run.source for run in self.runs_of(project)}
        return {*runs.values(), *(ref for _, ref in self.ids(project, list(runs), "source"))}

    def landing(self, project: str, run: IndexedRun) -> RunRecord | None:
        """The record a reader of the run starts at: the result of the step that closed last, else the newest decision."""
        steps = [step for step in self.runs.steps(run.id) if has_result(step)]
        if steps:
            last = max(steps, key=lambda step: (step["closed_at"] or 0, step["ord"]))
            named = record_id("result", project, run.id, last["step_id"])
            step_ref = source_id(project, {"kind": "step", "run": run.id, "step": last["step_id"]})
            title = self.store.cover_of(project).text(shown_line(last["title"], last["step_id"]), (named, step_ref))
            return {"id": named, "project": project, "title": title}
        with self.runs.db.read() as conn:
            asked = select(
                conn, "SELECT key, title FROM decisions WHERE run_id = ? ORDER BY opened_at DESC, key DESC LIMIT 1", run.id
            )
        if not asked:
            return None
        key = asked[0]["key"]
        named = record_id("decision", project, key)
        title = self.store.cover_of(project).text(
            shown_line(asked[0]["title"], key), (named, source_id(project, {"kind": "decision", "decision": key}))
        )
        return {"id": named, "project": project, "title": title}

    def ids(self, project: str, runs: Sequence[str], kind: str) -> Iterator[tuple[str, str]]:
        """Each id of this kind that these runs can have, but for their own, with the run it is of."""
        listed = compact_json(runs)
        among = "WHERE run_id IN (SELECT value FROM json_each(?))"
        if kind in ("source", "result"):
            with self.runs.db.read() as conn:
                steps = select(conn, f"SELECT run_id, step_id FROM lead_steps {among}", listed)
            for run_id, step_id in steps:
                if kind == "result":
                    yield run_id, record_id("result", project, run_id, step_id)
                else:
                    for part in ("step", "report", "merge"):
                        yield run_id, source_id(project, {"kind": part, "run": run_id, "step": step_id})
        if kind in ("source", "decision"):
            with self.runs.db.read() as conn:
                decisions = select(conn, f"SELECT run_id, key FROM decisions {among}", listed)
            for run_id, key in decisions:
                if kind == "decision":
                    yield run_id, record_id("decision", project, key)
                else:
                    yield run_id, source_id(project, {"kind": "decision", "decision": key})
