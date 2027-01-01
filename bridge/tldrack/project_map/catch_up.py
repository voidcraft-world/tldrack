"""One review interval, independent of the clock and of LEAD's wake queue.

On the first page only, take each run's history cursor before refreshing its proofs. Store that cursor alongside
the observations, so even a retry that changed no proof advances the project revision. A cursor holds no event text.
LEAD ids are global and sparse. Check counts within each run against each saved boundary, never subtract ids.
A missing start or a loss since a saved count leaves a gap. No count can prove that the first read had every interior row.

Membership is by observation revision. Order is by when the work happened, unknown last. Each version and each
LEAD event has one primary group. A decision naming several steps collects them all. Where several decisions name
the same step, the most recent explicit one wins, with the step itself as fallback. Never join two lines by title.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.ops import MapCall
from tldrack.project_map.reads import read_indexed
from tldrack.project_map.return_point import ReturnPoints
from tldrack.project_map.run_index import IndexedRun
from tldrack.project_map.run_sources import shown_line, shown_words
from tldrack.project_map.store import MapRefused, MapView
from tldrack.project_map.visibility import WORKER, Audience, Traced, audience_projection

Row = dict[str, Any]
DIGEST_LIMIT = 3
# An uncited local record (for instance a pinned idea) is itself the origin.
_PROJECT = Audience(operator=True, kinds=WORKER.kinds | frozenset(wire.MAP_NODE_KINDS))


def _cursor(call: MapCall, run: IndexedRun) -> Row:
    """One SQLite snapshot of the high water mark, step states and open questions. No wake or delivery fields."""
    with call.rack.runs.db.read() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS high,"
            " (SELECT json_group_object(step_id, state) FROM lead_steps WHERE run_id = ?) AS steps,"
            " (SELECT json_group_array(id) FROM worker_questions WHERE run_id = ? AND state = 'open' ORDER BY id) AS questions"
            " FROM lead_events WHERE run_id = ?",
            (run.id, run.id, run.id),
        ).fetchone()
    return {
        "n": row["n"],
        "high": row["high"],
        "steps": json.loads(row["steps"]),
        "questions": sorted(json.loads(row["questions"])),
    }


def _refresh(call: MapCall, runs: Sequence[IndexedRun]) -> None:
    for run in runs:
        with call.rack.reading:
            call.check_on()
            cursor = _cursor(call, run)
            opened = read_indexed(call, run)
            if opened is None:
                raise MapRefused("unknown_ref", NO_REF)
            if opened.full is not None:
                raise opened.full
            call.check_on()
            call.rack.store.observe_run(call.project.id, run.source, cursor)


def _step(project: str, run: str, step: str) -> str:
    return wire.source_id(project, {"kind": "step", "run": run, "step": step})


def _names(item: Row) -> list[str]:
    return [item[key] for key in ("from_id", "to_id", "origin") if item.get(key)] + item.get("evidence", [])


class _Batch:
    def __init__(self, call: MapCall, view: MapView):
        self.call, self.project = call, call.project.id
        runs = call.rack.index.runs_of(self.project)
        self.runs = {run.source: run.id for run in runs}
        self.history: dict[str, list[Row]] = defaultdict(list)
        self.items: dict[str, Row] = {}
        self.versions: list[tuple[int, Row]] = []
        self.gap = False
        scoped = {ref for _, ref in call.rack.index.ids(self.project, list(self.runs.values()), "source")}
        scoped.update(self.runs)
        traced = []
        plans: set[str] = set()
        for rev, kind, item in view.observations():
            if kind == "history":
                if item["source"] in self.runs:
                    self.history[item["source"]].append(item)
                else:
                    self.gap = True
                continue
            locator = item.get("locator")
            if locator and locator["kind"] in ("run", "step", "report", "merge", "decision") and item["id"] not in scoped:
                self.gap = True
                continue
            if item.get("relation") == "delivers" and item["from_id"] in scoped:
                plans.add(item["to_id"])
            origins = frozenset([locator["kind"]]) if locator else frozenset()
            names = frozenset(_names(item))
            if not origins and not names:
                origins = frozenset([kind])
            traced.append(Traced(item["id"], origins, names, (rev, item)))
        visible = (entry for entry in traced if "plan_step" not in entry.origins or entry.id in plans)
        for entry in audience_projection(visible, _PROJECT):
            self.versions.append(entry.item)
            self.items[entry.id] = entry.item[1]
        self.gap |= len(traced) != len(self.versions)
        self.lines: dict[str, str] = {}
        self.groups: dict[str, str] = {}
        self.states: dict[str, str] = {}
        self._group()

    def _group(self) -> None:
        decisions: dict[str, str] = {}
        for ref, item in self.items.items():
            loc = item.get("locator", {})
            if loc.get("kind") in ("step", "report", "merge"):
                self.lines[ref] = _step(self.project, loc["run"], loc["step"])
            if item.get("kind") in ("decision", "idea"):
                self.groups[ref] = ref
                if item["kind"] == "decision":
                    for cited in item["evidence"]:
                        if self.items[cited].get("locator", {}).get("kind") == "decision":
                            decisions[cited] = ref
        self.groups.update(decisions)
        for source, cursors in self.history.items():
            for name, state in cursors[-1]["steps"].items():
                self.states[_step(self.project, self.runs[source], name)] = state
        pairs = []
        for item in self.items.values():
            if item.get("standing") in ("exact", "confirmed"):
                start, end = item["from_id"], item["to_id"]
                if start in decisions and end in self.lines:
                    pairs.append((self.items[decisions[start]], end))
                elif end in self.groups and item["relation"] in ("raises", "settles", "contradicts", "replaces"):
                    self.groups.setdefault(start, self.groups[end])
            elif item.get("kind") == "decision":
                pairs.extend((item, ref) for ref in item["evidence"] if ref in self.lines)
        for decision, line in sorted(pairs, key=lambda pair: (pair[0]["effective_at"] or 0, pair[0]["rev"])):
            self.groups[line] = decision["id"]
        for _, item in self.versions:
            if item.get("kind") == "result":
                for ref in item["evidence"]:
                    if ref in self.lines:
                        self.lines[item["id"]] = self.lines[ref]
                        break

    def _row(
        self,
        key: str,
        rev: int,
        item: Row,
        kind: str,
        *,
        at: int | None,
        observed: int,
        activity: str | None = None,
        previous: int | None = None,
        question: str | None = None,
    ) -> Row:
        ref: str = item.get("from_id") or item["id"]
        line = self.lines.get(ref)
        group = self.groups.get(ref) or (self.groups.get(line, line) if line else None)
        return {
            "id": key,
            "rev": rev,
            "previous": previous,
            "group": group,
            "line": line,
            "state": self.states.get(line) if line else None,
            "kind": kind,
            "activity": activity,
            "question": question,
            "effective_at": at,
            "observed_at": observed,
            "item": item,
        }

    def changes(self) -> Iterator[Row]:
        last: dict[str, int] = {}
        for rev, item in self.versions:
            ref = item["id"]
            at = item.get("abandoned", {}).get("at", item["effective_at"])
            yield self._row(f"map-{rev}", rev, item, _kind(item), at=at, observed=item["observed_at"], previous=last.get(ref))
            last[ref] = rev
        for source, run in self.runs.items():
            if source not in self.items:
                continue
            cursors = self.history[source]
            if not cursors:
                self.gap = True
                continue
            yield from self._events(source, run, cursors)

    def _events(self, source: str, run: str, cursors: list[Row]) -> Iterator[Row]:
        self.call.check_on()
        upper = max(cursor["high"] for cursor in cursors)
        with self.call.rack.runs.db.read() as conn:
            rows = conn.execute(
                "SELECT id, at, kind, step_id, json_extract(detail, '$.decision') AS decision,"
                " json_extract(detail, '$.question') AS question FROM lead_events WHERE run_id = ? AND id <= ? ORDER BY id",
                (run, upper),
            ).fetchall()
            questions = dict(
                conn.execute(
                    "SELECT id, text FROM worker_questions WHERE run_id = ? AND id IN (SELECT value FROM json_each(?))",
                    (run, json.dumps(cursors[-1]["questions"])),
                )
            )
        self.gap |= not rows or rows[0]["kind"] != "started" or len(questions) != len(cursors[-1]["questions"])
        seen = 0
        states: dict[str, str] = {}
        for cursor in cursors:
            rev, observed = cursor["rev"], cursor["observed_at"]
            for name, state in cursor["steps"].items():
                ref = _step(self.project, run, name)
                if ref in self.items and states.get(name) != state:
                    yield self._row(
                        f"work-{rev}-{name}", rev, self.items[ref], _work(state), at=None, observed=observed, activity=state
                    )
            states = cursor["steps"]
            while seen < len(rows) and rows[seen]["id"] <= cursor["high"]:
                row = rows[seen]
                seen += 1
                ref = _step(self.project, run, row["step_id"]) if row["step_id"] else source
                self.gap |= ref not in self.items
                if row["decision"]:
                    decision = wire.source_id(self.project, {"kind": "decision", "decision": row["decision"]})
                    if decision in self.items:
                        ref = decision
                action = shown_line(row["kind"], "unknown")
                question = shown_words(questions.pop(row["question"], None)) if action == "asked" else None
                attempt = action in ("spawned", "ready", "asked", "failed", "abandoned")
                kind = "question" if question else "attempt" if attempt else "activity"
                yield self._row(
                    f"lead-{row['id']}",
                    rev,
                    self.items.get(ref, self.items[source]),
                    kind,
                    activity=action,
                    at=max(0, min(int(row["at"]), observed)),
                    observed=observed,
                    question=question,
                )
            self.gap |= seen != cursor["n"] or (rows[seen - 1]["id"] if seen else 0) != cursor["high"]
        self.gap |= bool(questions)


def _work(state: str) -> str:
    if state in ("working", "spawning"):
        return "active"
    return "reversal" if state == "reopened" else "attempt" if state in ("abandoned", "failed") else "activity"


def _kind(item: Row) -> str:
    if "locator" in item:
        return "missing" if item["coverage"]["state"] != "covered" else "source"
    if "relation" in item:
        if item["standing"] != "suggested":
            return {"contradicts": "contrary", "replaces": "reversal"}.get(item["relation"], "link")
        return "link"
    if item["kind"] == "result":
        return "missing" if item["proof"]["kind"] == "claim" else "verified"
    return item["kind"]


def _time(row: Row) -> tuple[bool, int, int, int, str]:
    at = row["effective_at"]
    return at is not None, at or 0, row["rev"], int(row["id"].split("-")[1]), row["id"]


def _investigation(row: Row) -> bool:
    item = row["item"]
    if item.get("kind") == "result":
        return item["actor"]["kind"] != "operator"
    return row["activity"] in ("ready", "asked") and row["line"] is not None


def _digest(rows: list[Row]) -> list[Row]:
    """Scan newest first within each priority so a retry cannot set the position of an older result."""
    groups: dict[str | None, Row] = {}
    for attempts_only in (False, True):
        for row in rows:
            kind = row["kind"]
            if kind in ("source", "link", "activity") or (kind in ("attempt", "active")) != attempts_only:
                continue
            groups.setdefault(row["group"], row)
            if len(groups) == DIGEST_LIMIT:
                return list(groups.values())
    return list(groups.values())


def changes_since(call: MapCall, asked: Mapping[str, Any]) -> Row:
    project = call.project.id
    if "rev" not in asked:
        _refresh(call, call.rack.index.runs_of(project))
    reviewed = ReturnPoints(call.rack.store).of(project, "reviewed")
    since = asked.get("since", reviewed.held["through"] if reviewed.held else 0)
    view = call.rack.store.read_as_of(project, rev=asked.get("rev"))
    batch = _Batch(call, view)
    all_rows = sorted(batch.changes(), key=_time, reverse=True)
    # Corrections may be backdated. Only the current version speaks for the result in the summary.
    current = [
        row
        for row in all_rows
        if row["item"] is batch.items[row["item"]["id"]]
        and (not row["id"].startswith("work-") or row["activity"] == row["state"])
    ]
    latest = max(
        (row for row in current if row["effective_at"] is not None and _investigation(row)),
        key=lambda row: (row["effective_at"], row["item"].get("kind") == "result", _time(row)),
        default=None,
    )
    rows = [row for row in all_rows if row["rev"] > since]
    start = 0
    if "after" in asked:
        start = next((i for i, row in enumerate(rows, 1) if row["id"] == asked["after"]), 0)
        if not start:
            raise MapRefused("unknown_ref", NO_REF)
    page = rows[start : start + asked["limit"]]
    call.check_on()
    return {
        "project": view.project,
        "since": since,
        "rev": view.rev,
        "read_at": view.read_at,
        "reviewed_rev": reviewed.rev,
        "gap": batch.gap,
        "total": len(rows),
        "digest": _digest([row for row in current if row["rev"] > since]),
        "latest_investigation": latest,
        "latest_recorded": next(iter(all_rows), None),
        "changes": page,
        "next_after": page[-1]["id"] if start + len(page) < len(rows) else None,
    }
