"""One operator's pilot, on a press. Only aggregates leave this module.

Readings follow the frozen order in trial.py. Match only complete blocks of decisions from the same period.
A quiet case tests restraint separately. A later visit, an overlong reading and a missing answer never fill a hole.
The rating of a record stands on its own, even when the reader made no choice or found it useful to stop.

Worker results are by assignment. A missing run, an open change, a close without proof and an unknown correction
stay in the assigned count but out of the correction rate. The Newcombe interval treats steps as independent.
To see dependence on one run, omit each run in turn. Report how often both denominators survived, and the range
of those differences, never a run id. Differences are excerpt minus ordinary in basis points.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any

from tldrack.lead.close import merge_proof
from tldrack.lessons import compare, outcome
from tldrack.project_map import assignment, metrics, reply_sample, trial, wire
from tldrack.project_map.ops import MapCall
from tldrack.project_map.store import MapRefused, project_of_record_in

Row = dict[str, Any]


def pilot_summary(call: MapCall, begun: int) -> Row:
    project = call.project.id
    reply_sample.drop_what_is_gone(call)
    with call.rack.store.db.read() as conn:
        conn.execute("BEGIN")
        pilot = metrics.trial_that_is_on(conn, project, begun)
        readings = metrics.readings_in(conn, project)
        ratings = metrics.ratings_in(conn, project)
        consent = reply_sample.consent_in(conn, project)
        replies = Counter(row.kind for row in reply_sample.follow_ups_in(conn, project)) if consent else Counter()
        workers = _workers(call, conn)
        conn.execute("COMMIT")
    call.check_on()
    with call.rack.store.db.read() as conn:
        metrics.trial_that_is_on(conn, project, begun)
        if (
            consent != reply_sample.consent_in(conn, project)
            or workers["reviews_on"] != _on(call, "review")
            or workers["findings_on"] != _on(call, "finding")
        ):
            raise MapRefused("off", "pilot access changed during the comparison")
    return {
        "project": call.project.wire(),
        "begun": begun,
        **_readings(pilot, readings, ratings),
        "replies": {**{kind: replies[kind] for kind in reply_sample.KINDS}, "missing": replies[None]},
        **workers,
    }


def _readings(pilot: trial.Pilot, readings: list[metrics.Reading], ratings: list[metrics.Rating]) -> Row:
    batch = pilot.batch or {}
    cases = {case["id"]: case["rev"] for case in batch.get("decisions", []) if case["counts"]}
    quiet = dict(batch.get("quiet", []))
    assigned = {turn["case"]: turn["view"] for turn in batch.get("reading", [])}
    sampled = {row.record: row for row in readings if row.sampled}
    within = {ref: row for ref, row in sampled.items() if row.seconds <= pilot.rules["seconds"]}
    matched = set()
    decisions = list(cases)
    width = len(trial.VIEWS)
    for start in range(0, len(decisions), width):
        block = decisions[start : start + width]
        if (
            len(block) == width
            and all(ref in within for ref in block)
            and len({cases[ref] <= pilot.began_rev for ref in block}) == 1
        ):
            matched.update(block)
    groups = []
    for replay in (True, False):
        for is_quiet, pins in ((False, cases), (True, quiet)):
            for view in trial.VIEWS:
                refs = [ref for ref, rev in pins.items() if assigned[ref] == view and (rev <= pilot.began_rev) == replay]
                if not refs:
                    continue
                rows = [within[ref] for ref in refs if ref in within]
                chosen = [row.chosen_after for row in rows if row.chosen_after is not None]
                peers = [row for row in rows if row.record in matched]
                groups.append(
                    {
                        "view": view,
                        "replay": replay,
                        "quiet": is_quiet,
                        "assigned": len(refs),
                        "read": len(rows),
                        "seconds": sum(row.seconds for row in rows),
                        "opens": sum(row.opens for row in rows),
                        "chosen": len(chosen),
                        "choice_seconds": sum(chosen),
                        "matched": len(peers),
                        "matched_seconds": sum(row.seconds for row in peers),
                        "matched_choices": sum(row.chosen_after is not None for row in peers),
                    }
                )
    rated = Counter(row.rating for row in ratings)
    return {
        "reviewed": len(cases.keys() & within.keys()),
        "repeats": sum(row.place > 1 for row in readings),
        "other": sum(row.place == 1 and not row.sampled for row in readings),
        "over": len(sampled) - len(within),
        "views": groups,
        "ratings": {
            **{kind: rated[kind] for kind in metrics.RATINGS},
            "unrated": len(within.keys() - {row.record for row in ratings if row.rating is not None}),
            "changed": sum(row.changed is True for row in ratings),
            "answered": sum(row.changed is not None for row in ratings),
        },
    }


def _on(call: MapCall, kind: str) -> bool:
    return call.rack.tried is not None and call.rack.tried.on(kind)


def _workers(call: MapCall, conn: sqlite3.Connection) -> Row:
    project = call.project.id
    counts = assignment.counts_in(conn, project)
    reviews, findings = _on(call, "review"), _on(call, "finding")
    observed: dict[tuple[str, str], str] = {}
    arms: dict[str, Counter[str]] = {side: Counter(assigned=counts[side]) for side in assignment.SIDES}
    runs: dict[str, Counter[str]] = defaultdict(Counter)
    assigned: dict[str, dict[str, str]] = defaultdict(dict)
    for run, step, arm in conn.execute(
        "SELECT run_id, step_id, arm FROM map_brief_assignments WHERE project = ? AND arm IN (?, ?)", (project, *assignment.SIDES)
    ):
        assigned[run][step] = arm
    for run, steps in assigned.items():
        call.check_on()
        owner = conn.execute("SELECT repo, created_at FROM lead_runs WHERE id = ?", (run,)).fetchone()
        if owner is None or project_of_record_in(conn, owner["repo"], int(owner["created_at"])) != project:
            continue
        record = outcome.read_run(conn, call.rack.runs.db.path.parent / "runs", run)
        for step in record.steps:
            name = step["step_id"]
            if name not in steps or step["kind"] != "change":
                continue
            side = steps[name]
            arm = arms[side]
            result = _measure(record, step, arm)
            if result != outcome.UNKNOWN:
                runs[run][side] += 1
                runs[run][side + "_corrected"] += int(result == outcome.CORRECTED)
            observed[run, name] = side
            if reviews and _on(call, "review"):
                _cost(conn, run, name, arm)
    delivered = _exposures(conn, project, arms)
    if observed and findings and _on(call, "finding"):
        # A repeat must name an assigned step and an original finding from this same project.
        repeats = conn.execute(
            "SELECT DISTINCT f.seq, json_extract(e.entry, '$.run.id'), json_extract(e.entry, '$.run.step'), r.repo, r.created_at"
            " FROM finding_entries e JOIN findings f ON f.seq = e.finding"
            " JOIN lead_runs r ON r.id = json_extract(f.made, '$.run.id')"
            " JOIN map_brief_assignments a ON a.run_id = json_extract(e.entry, '$.run.id') AND a.step_id = json_extract(e.entry, '$.run.step')"
            " WHERE a.project = ? AND e.rev > 1 AND json_extract(e.entry, '$.kind') = 'repeated'",
            (project,),
        )
        for _, run, name, repo, at in repeats:
            if (run, name) in observed and project_of_record_in(conn, repo, int(at)) == project:
                arms[observed[run, name]]["problems"] += 1
    return {
        "delivery_known": delivered,
        "findings_on": findings,
        "reviews_on": reviews,
        "no_match": counts["no_match"],
        "failed": counts["failed"],
        **{side: _totals(arm) for side, arm in arms.items()},
        "difference": _difference(runs),
    }


def _exposures(conn: sqlite3.Connection, project: str, arms: dict[str, Counter[str]]) -> bool:
    """Only the first delivery and lookup per assignment. Never estimate the bytes from today's map."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(map_brief_exposures)")}
    if not columns:
        return False
    size = "e.bytes" if "bytes" in columns else "NULL"
    rows = conn.execute(
        f"SELECT a.arm, e.kind, {size} FROM map_brief_exposures e JOIN map_brief_assignments a ON a.seq = e.assignment"
        " WHERE a.project = ? AND a.arm IN (?, ?)",
        (project, *assignment.SIDES),
    )
    for side, kind, length in rows:
        arm = arms[side]
        arm[kind] += 1
        if kind == "delivery" and length is not None:
            arm["sized"] += 1
            arm["bytes"] += length
    return True


def _measure(record: outcome.RunRecord, step: Row, arm: Counter[str]) -> str:
    events = [event for event in record.events if event["step_id"] == step["step_id"]]
    arm["observed"] += 1
    arm["questions"] += sum(event["kind"] == "asked" for event in events)
    checks = [event["detail"].get("ci") for event in events if event["kind"] == "ci"]
    arm["checked"] += int(any(check in ("passing", "failing") for check in checks))
    # Equal failing polls on the same head are one problem. Count recurrence only on a different reported commit.
    heads = set()
    head = None
    for event in events:
        if event["kind"] == "ready":
            head = event["detail"].get("head")
        if head and event["kind"] == "ci" and event["detail"].get("ci") == "failing":
            heads.add(head)
    arm["repeated"] += int(len(heads) > 1)
    proof = merge_proof(step)
    if not proof or step["state"] != "closed" or step["closed_at"] is None:
        return outcome.UNKNOWN
    facts = step.get("close_facts") or {}
    claim = facts.get("claim") or facts.get("merged_head")
    if isinstance(claim, str) and wire.MAP_COMMIT_RE.fullmatch(claim) and claim != proof["head"]:
        return outcome.UNKNOWN
    spawned = next((event["at"] for event in events if event["kind"] == "spawned"), step["spawned_at"])
    if spawned is not None and proof["at"] is not None and proof["at"] >= spawned:
        arm["timed"] += 1
        arm["seconds"] += round(proof["at"] - spawned)
    end = outcome.step_outcome(step, record.events, record.tells).outcome
    if end != outcome.UNKNOWN:
        arm["known"] += 1
        arm["corrected"] += int(end == outcome.CORRECTED)
    return end


def _cost(conn: sqlite3.Connection, run: str, step: str, arm: Counter[str]) -> None:
    """Only sent reviews charged to this step. The rack's session totals cannot be attributed to one step."""
    for (price,) in conn.execute(
        "SELECT json_extract(a.usage, '$.list_usd') FROM lead_reviews r JOIN review_audits a ON a.id = r.audit"
        " WHERE r.run_id = ? AND r.own = 1 AND a.turn = ? AND a.sent_at IS NOT NULL",
        (run, f"{run}.{step}"),
    ):
        arm["reviews"] += 1
        if isinstance(price, (int, float)) and price >= 0:
            arm["priced"] += 1
            arm["micro_usd"] += round(price * 1_000_000)


def _totals(arm: Counter[str]) -> Row:
    return {
        **{
            name: arm[name]
            for name in (
                "assigned",
                "observed",
                "questions",
                "known",
                "corrected",
                "checked",
                "repeated",
                "timed",
                "seconds",
                "reviews",
                "priced",
                "micro_usd",
                "problems",
                "delivery",
                "lookup",
                "sized",
                "bytes",
            )
        },
        "missing": arm["assigned"] - arm["known"],
    }


def _tally(counts: Counter[str]) -> compare.Tally:
    return compare.Tally(counts["excerpt_corrected"], counts["excerpt"], counts["brief_corrected"], counts["brief"])


def _difference(runs: Mapping[str, Counter[str]]) -> Row | None:
    total: Counter[str] = Counter()
    for counts in runs.values():
        total.update(counts)
    seen = _tally(total)
    if not seen.given or not seen.held_out:
        return None
    low, high = compare.interval(seen)
    rest = [_tally(total - counts) for counts in runs.values()]
    sensitivity = [round(row.difference * 10000) for row in rest if row.given and row.held_out]
    return {
        "points": round(seen.difference * 10000),
        "low": round(low * 10000),
        "high": round(high * 10000),
        "runs": len(runs),
        "usable": len(sensitivity),
        "least": min(sensitivity, default=None),
        "most": max(sensitivity, default=None),
    }
