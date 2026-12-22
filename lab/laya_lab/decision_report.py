"""Scores a study's answers offline, by position, only after their fingerprint matches the rows and questions of today.

`report` prints the aggregates as JSON. `study_report` prints them as a table that follows the win rule (lab/README.md
§ The win rule): misses, then skippable turns checked, then the rest. Each voter's ✅ is drawn at `check_cut`, never at a
cut chosen on the rows it scores. A set of invented turns and a set of the operator's never share a table.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from laya_lab import bench, decision_stats, decisions, infer, metrics, registry, stack
from laya_lab.latency import spread
from laya_bridge import agreement, files, paths

Columns = dict[str, list[float]]
SERVED = "laya-served"


def read_answers(folder: Path, job: decisions.Job, rows: Sequence[bench.Row]) -> tuple[Columns, dict, str] | None:
    """`(p by question, request times, revision)` of one file, the first study's own when it holds the job. None when neither is
    there; a file that answered other rows or questions, or not every row, is refused."""
    raw = files.read_capped(folder / job.first_file, decisions.SHEET_CAP) if job.first_file else None
    if raw is not None:
        record = files.loads(raw)
        if (
            not isinstance(record, dict)
            or record.get("voter") != job.voter
            or record.get("digest") != decisions.digest([rows, job.asked()])
        ):
            raise ValueError(f"{job.voter} {job.dataset}: mismatched inputs")
        results, revision = record.get("results"), str(record.get("revision"))
    else:
        sheet = decisions.read_sheet(folder / job.file)
        if sheet.header is None:
            return None
        decisions.refuse_changed(job.file, sheet.header, decisions.fingerprint(job, rows))
        results, revision = sheet.answers, str(sheet.header["revision"])
    if not isinstance(results, list) or len(results) != len(rows):
        raise ValueError(f"{job.voter} {job.dataset}: incomplete run; collect it again to finish it")
    columns: Columns = {k: [] for k in job.ids}
    times = []
    for scores, ms in results:
        if not isinstance(scores, dict) or scores.keys() != columns.keys() or not files.is_number(ms) or ms < 0:
            raise ValueError("invalid cached result")
        times.append(round(ms))
        for k in columns:
            columns[k].append(decisions.probability(scores[k]))
    return columns, spread(times[1:]), revision


def check_cut(entry: Mapping[str, Any], revision: str) -> float:
    """Where a voter's ✅ is drawn: a Laya checkpoint's own live cut, else the code's. An alias that has moved since the
    answers were collected names another checkpoint, whose cut is not theirs: then the code's."""
    if entry["kind"] != "laya":
        return decisions.WORK.done_threshold
    base = paths.laya_dir()
    try:
        model, path = registry.resolve_model(base, decisions.WORK.surface, entry["model"])
    except SystemExit:  # the alias is gone
        return decisions.WORK.done_threshold
    if infer.checkpoint_digest(model, path) != revision:
        return decisions.WORK.done_threshold
    return registry.served_done_threshold(base, decisions.WORK.surface, model)[0]


def win_rows(rows: Sequence[bench.Row], ps: Sequence[float], cut: float) -> decision_stats.Rows:
    """One system's answers as the win rule reads them. A turn of no known conversation is one of its own. An open turn
    nobody split into RUNNING or NEEDS YOU says None."""
    turns = getattr(rows, "turns", None) or [decisions.Turn(None, None, None)] * len(rows)
    needs = [None if y and t.needs not in ("you", "running") else y and t.needs == "you" for (_, _, y), t in zip(rows, turns)]
    groups = [t.session or i for i, t in enumerate(turns)]
    return decision_stats.Rows(ps, [y for _, _, y in rows], needs, groups).at(cut)


def evaluate(
    rows: Sequence[bench.Row],
    name: str,
    votes: dict[str, Columns],
    cut: float | None = None,
    check_cuts: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Every voter and combination on one set. `check_cuts` holds the voters whose ✅ cut is not the code's; a
    combination is drawn at the code's."""
    ids = [i for i, _, _ in rows]
    expected = [y for _, _, y in rows]
    suite = decisions.INTENT if name == "intent" else decisions.WORK
    threshold = suite.threshold if name == "intent" or cut is None else decisions.probability(cut)
    results: dict[str, Any] = {}
    singles = {v: c["q"] for v, c in votes.items() if "q" in c}
    done_at = {**dict.fromkeys(votes, suite.done_threshold), **(check_cuts or {})}
    served = win_rows(rows, singles[SERVED], done_at[SERVED]) if SERVED in singles and name != "intent" else None

    def score(label: str, ps: list[float], reference: Columns | None = None) -> None:
        at = metrics.at_cut(ps, expected, threshold)
        results[label] = {
            "auc": metrics.auc(ps, expected),
            "pr_auc": metrics.pr_auc(ps, expected),
            "brier": metrics.brier(ps, expected),
            "ece": metrics.ece(ps, expected),
            "fp": at["false_warnings"],
            "fn": at["missed_open"],
            "accuracy": at["accuracy"],
            "cost": metrics.pick_cut([at], suite.false_warning_cost)["cost"],
        }
        if name != "intent":
            check_at = done_at.get(label, suite.done_threshold)
            verdict = decision_stats.skip_verdict(win_rows(rows, ps, check_at), served=served)
            results[label] |= {"check_at": check_at, "win_rule": verdict}
        if reference:
            results[label]["paired"] = stack.verdict(ps, reference, expected)

    def fit(label: str, columns: list[list[float]], reference: Columns) -> None:
        why = stack.check(columns, expected, ids)
        if why:
            results[label] = {"skipped": why}
            return
        score(label, stack.out_of_fold(columns, expected, ids).probabilities, reference)
        if name in decisions.PRIVATE_SETS and len(reference) > 1:
            # Change only the fold assignment. This spread measures split sensitivity, not sampling uncertainty.
            aucs = []
            for seed in range(50):
                split = [f"{seed}:{key}" for key in ids]
                if stack.check(columns, expected, split) is None:
                    predicted = stack.out_of_fold(columns, expected, split).probabilities
                    if (auc := metrics.auc(predicted, expected)) is not None:
                        aucs.append(auc)
            aucs.sort()
            results[label]["split_auc"] = {
                "n": len(aucs),
                "p10_p50_p90": [round(agreement.percentile(aucs, p), 4) for p in (0.1, 0.5, 0.9)] if aucs else None,
            }

    for voter, q in singles.items():
        columns = votes[voter]
        score(voter, q)
        if name != "intent" and decisions.PANEL.keys() <= columns.keys():
            reference = {voter: q}
            score(voter + "/inverse-read", [1 - p for p in columns["read"]], reference)
            # logit(0.5) is zero. The neutral column lets the same multi-voter solver refit q alone.
            fit(voter + "/refit", [columns["q"], [0.5] * len(rows)], reference)
            results[voter]["signal_auc"] = {k: metrics.auc(columns[k], expected) for k in decisions.PANEL}
            fit(voter + "/six", [columns[k] for k in decisions.PANEL], reference)
            fit(voter + "/seven", list(columns.values()), reference)

    laya = "laya-served" if "laya-served" in votes else "laya-base"
    for group in [(laya, "kev-4b"), ("kev-0.8b", laya, "kev-4b"), ("hosted", laya, "kev-4b")]:
        if not all(v in singles for v in group):
            continue
        key = "+".join(group)
        members = {v: singles[v] for v in group}
        score(key + "/mean", [statistics.fmean(x) for x in zip(*members.values())], members)
        fit(key + "/stack", list(members.values()), members)
        if name != "intent" and all(decisions.PANEL.keys() <= votes[v].keys() for v in group):
            fit(key + "/panel", [ps for v in group for ps in votes[v].values()], members)
    return {"n": len(rows), "positive": sum(expected), "threshold": threshold, "scores": results}


def scored(folder: Path, config: Mapping[str, Any], sets: decisions.Sets, cut: float | None = None) -> dict[str, Any]:
    """`{set: its scores}` over every voter with answers. A study with several question sets has one entry for each, as
    `<set>/<question set>`; a voter that answers one question is in all of them. A later repeat is never scored: it
    says how far the served question's p moved (`repeat_shift`)."""
    output: dict[str, Any] = {}
    cuts: dict[str, float] = {}
    for name, rows in sets.items():
        question_sets = [decisions.INTENT_SET] if name == "intent" else list(config["question_sets"])
        for chosen in question_sets:
            votes: dict[str, Columns] = {}
            times: dict[str, dict] = {}
            shifts: dict[str, float] = {}
            for entry in config["voters"]:
                voter = entry["name"]
                for job in decisions.jobs_of(config, entry, [name]):
                    if job.questions not in (chosen, decisions.ONE):
                        continue
                    found = read_answers(folder, job, rows)
                    if found is None:
                        continue
                    if job.repeat == 1:
                        votes[voter], times[voter], revision = found
                        if name != "intent" and voter not in cuts:
                            cuts[voter] = check_cut(entry, revision)
                    elif voter in votes and "q" in job.ids:
                        moved = max(abs(a - b) for a, b in zip(votes[voter]["q"], found[0]["q"]))
                        shifts[voter] = round(max(moved, shifts.get(voter, 0.0)), 4)
            if not votes:
                continue
            key = name if len(question_sets) == 1 else f"{name}/{chosen}"
            output[key] = {**evaluate(rows, name, votes, cut, cuts), "request_ms": times}
            if shifts:
                output[key]["repeat_shift"] = shifts
        if not any(key.partition("/")[0] == name for key in output):
            raise ValueError(f"no scores for {name}")
    return output


def report(folder: Path, config: Mapping[str, Any], sets: decisions.Sets, cut: float | None = None) -> None:
    print(json.dumps(scored(folder, config, sets, cut), indent=2, allow_nan=False))


def share_text(found: Mapping[str, Any]) -> str:
    """`3/27 11.1 (2.4 to 29.2)`: the count, then per 100 with its exact 95% interval."""
    if not found["n"]:
        return "no such turn"
    return f"{found['count']}/{found['n']} {found['value']:.1f} ({found['lo']:.1f} to {found['hi']:.1f})"


def standing(verdict: Mapping[str, Any]) -> str:
    if not verdict["inside_limit"]:
        return "over the limit"
    if verdict["needs_inside"] is None:
        return "inside on misses; served Laya is not here to compare"
    return "inside, proven" if verdict["proven"] else "inside, not proven"


def table_lines(name: str, found: Mapping[str, Any]) -> list[str]:
    """One set as text: aggregates only."""
    dataset = name.partition("/")[0]
    whose = "operator-graded" if dataset == "heldout" else "operator- and Sonnet-labelled" if dataset == "merged" else "invented"
    what = "want an answer" if dataset == "intent" else "open"
    lines = ["", f"{name} · {whose} turns · {found['n']}, {found['positive']} {what} · ⚠️ cut {found['threshold']}"]
    win = dataset != "intent"
    head = f"{'misses':<29}{'NEEDS YOU misses':<29}{'skippable turns checked':<29}{'✅ under':<10}" if win else ""
    lines.append(f"  {'system':<42}{head}{'AUC':<8}{'PR AUC':<8}{'false':<7}{'missed':<8}" + ("the win rule" if win else ""))
    for system, scores in found["scores"].items():
        if "skipped" in scores:
            lines.append(f"  {system:<42}skipped: {scores['skipped']}")
            continue
        verdict = scores.get("win_rule")
        shares = [share_text(verdict[key]) for key in ("misses", "needs_misses", "checked")] if verdict else []
        ranked = "".join(f"{'-' if scores[key] is None else format(scores[key], '.3f'):<8}" for key in ("auc", "pr_auc"))
        drawn = f"{scores['check_at']:<10}" if verdict else ""
        cells = "".join(f"{text:<29}" for text in shares) + f"{drawn}{ranked}{scores['fp']:<7}{scores['fn']:<8}"
        lines.append(f"  {system:<42}{cells}{standing(verdict) if verdict else ''}".rstrip())
    lines += [f"  {voter}: asked again, p moved by up to {moved}" for voter, moved in found.get("repeat_shift", {}).items()]
    return lines


def study_report(
    folder: Path, config: Mapping[str, Any], *, private: bool = False, cut: float | None = None, as_json: bool = False
) -> None:
    sets = decisions.datasets(private, False, config["datasets"])
    if as_json:
        report(folder, config, sets, cut)
        return
    print("Per 100 turns with exact 95% intervals. `false` and `missed` are ⚠️ at the ⚠️ cut.")
    for name, found in scored(folder, config, sets, cut).items():
        print("\n".join(table_lines(name, found)))
