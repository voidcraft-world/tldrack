"""Score private caches by position only after verifying the full ordered input and question digest."""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

from laya_lab import bench, decisions, metrics, stack
from laya_lab.latency import spread
from laya_bridge import agreement, files

Columns = dict[str, list[float]]


def read_answers(folder: Path, voter: str, name: str, rows: list[bench.Row]) -> tuple[Columns, dict] | None:
    raw = files.read_capped(folder / f"{voter}-{name}.json", 4 * 1024 * 1024)
    if raw is None:
        return None
    record = files.loads(raw)
    asked = decisions.questions(name)
    if not isinstance(record, dict) or record.get("voter") != voter or record.get("digest") != decisions.digest([rows, asked]):
        raise ValueError(f"{voter} {name}: mismatched inputs")
    results = record.get("results")
    if not isinstance(results, list) or len(results) != len(rows):
        raise ValueError(f"{voter} {name}: incomplete run")
    columns: Columns = {k: [] for k in asked}
    times = []
    for scores, ms in results:
        if not isinstance(scores, dict) or scores.keys() != asked.keys() or not files.is_number(ms) or ms < 0:
            raise ValueError("invalid cached result")
        times.append(round(ms))
        for k in columns:
            columns[k].append(decisions.probability(scores[k]))
    return columns, spread(times[1:])


def evaluate(rows: list[bench.Row], name: str, votes: dict[str, Columns], cut: float | None = None) -> dict[str, Any]:
    ids = [i for i, _, _ in rows]
    expected = [y for _, _, y in rows]
    suite = decisions.INTENT if name == "intent" else decisions.WORK
    threshold = suite.threshold if name == "intent" or cut is None else decisions.probability(cut)
    results: dict[str, Any] = {}
    singles = {v: c["q"] for v, c in votes.items()}

    def score(label: str, ps: list[float], reference: Columns | None = None) -> None:
        at = metrics.at_cut(ps, expected, threshold)
        results[label] = {
            "auc": metrics.auc(ps, expected),
            "brier": metrics.brier(ps, expected),
            "ece": metrics.ece(ps, expected),
            "fp": at["false_warnings"],
            "fn": at["missed_open"],
            "accuracy": at["accuracy"],
            "cost": metrics.pick_cut([at], suite.false_warning_cost)["cost"],
        }
        if reference:
            results[label]["paired"] = stack.verdict(ps, reference, expected)

    def fit(label: str, columns: list[list[float]], reference: Columns) -> None:
        why = stack.check(columns, expected, ids)
        if why:
            results[label] = {"skipped": why}
            return
        score(label, stack.out_of_fold(columns, expected, ids).probabilities, reference)
        if name == "heldout" and len(reference) > 1:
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

    for voter, columns in votes.items():
        score(voter, columns["q"])
        if name != "intent":
            reference = {voter: columns["q"]}
            score(voter + "/inverse-read", [1 - p for p in columns["read"]], reference)
            # logit(0.5) is zero. The neutral column lets the same multi-voter solver refit q alone.
            fit(voter + "/refit", [columns["q"], [0.5] * len(rows)], reference)
            results[voter]["signal_auc"] = {k: metrics.auc(columns[k], expected) for k in decisions.PANEL}
            fit(voter + "/six", [columns[k] for k in decisions.PANEL], reference)
            fit(voter + "/seven", list(columns.values()), reference)

    laya = "laya-served" if "laya-served" in votes else "laya-base"
    for group in [(laya, "kev-4b"), ("kev-0.8b", laya, "kev-4b"), ("hosted", laya, "kev-4b")]:
        if not all(v in votes for v in group):
            continue
        key = "+".join(group)
        members = {v: singles[v] for v in group}
        score(key + "/mean", [statistics.fmean(x) for x in zip(*members.values())], members)
        fit(key + "/stack", list(members.values()), members)
        if name != "intent":
            fit(key + "/panel", [ps for v in group for ps in votes[v].values()], members)
    return {"n": len(rows), "positive": sum(expected), "threshold": threshold, "scores": results}


def report(folder: Path, sets: decisions.Sets, cut: float | None = None) -> None:
    output: dict[str, Any] = {}
    for name, rows in sets.items():
        votes = {}
        times = {}
        for voter in decisions.VOTERS:
            if name == "heldout" and voter in decisions.HOSTED:
                continue
            cached = read_answers(folder, voter, name, rows)
            if cached:
                votes[voter], times[voter] = cached
        if not votes:
            raise ValueError(f"no scores for {name}")
        output[name] = {**evaluate(rows, name, votes, cut), "request_ms": times}
    print(json.dumps(output, indent=2, allow_nan=False))
