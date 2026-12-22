"""Scores a study's answers offline, by position, only after their fingerprint matches the rows and questions of today.

`report` prints the aggregates as JSON. `study_report` prints them as a table that follows the win rule (lab/README.md
§ The win rule): misses, then skippable turns checked, then the rest. A set of invented turns and a set of the operator's
never share a table.

THE ✅ CUT. Each Laya checkpoint's ✅ is drawn at its own live cut (`check_cut`), because that is the system the operator
uses, and every other system's at the code's. A live cut may have been swept on the very rows it is scored on here: its
row then says `cut chosen on these rows`, and flatters it. A checkpoint whose alias has moved since it answered has no
cut, so no verdict: collect it again.

A FITTED STACK has two readings. Its scores come from the first study's folds, by row, which can put one conversation on
both sides. Its verdict never does: it is read only from `decision_stats.nested_cv`, whose folds keep a conversation
whole and which picks each cut without the turns it draws (`by_session`).

NO VERDICT is given on a set where nobody told NEEDS YOU from RUNNING: half of the limit was not measured. A voter that
has not answered every row is listed with how far it is, never scored.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from laya_lab import bench, decision_stats, decisions, infer, metrics, registry, stack
from laya_lab.latency import spread
from laya_bridge import agreement, files, paths

Columns = dict[str, list[float]]
SERVED = "laya-served"


class Answers(NamedTuple):
    columns: Columns
    times: dict[str, Any]
    revision: str


def read_answers(folder: Path, job: decisions.Job, rows: Sequence[bench.Row]) -> Answers | int:
    """What one file holds, the first study's own when it holds the job; for a file that is not there or not finished, the
    number of rows it answers. One that answered other rows or questions is refused."""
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
            return 0
        decisions.refuse_changed(job.file, sheet.header, decisions.fingerprint(job, rows))
        results, revision = sheet.answers, str(sheet.header["revision"])
    if not isinstance(results, list) or len(results) > len(rows):
        raise ValueError(f"{job.voter} {job.dataset}: not this set's answers")
    if len(results) < len(rows):
        return len(results)
    columns: Columns = {k: [] for k in job.ids}
    times = []
    for scores, ms in results:
        if not isinstance(scores, dict) or scores.keys() != columns.keys() or not files.is_number(ms) or ms < 0:
            raise ValueError("invalid cached result")
        times.append(round(ms))
        for k in columns:
            columns[k].append(decisions.probability(scores[k]))
    return Answers(columns, spread(times[1:]), revision)


class Cut(NamedTuple):
    """Where a voter's ✅ is drawn."""

    #: None when it has none, for the reason in `why`.
    at: float | None
    why: str = ""
    #: The sweep that chose it, when one did: when, and on whose labels.
    swept_at: str | None = None
    labels: str | None = None


def check_cut(entry: Mapping[str, Any], revision: str) -> Cut:
    """THE ✅ CUT of the module note, for the checkpoint that answered as `revision`."""
    if entry["kind"] != "laya":
        return Cut(decisions.WORK.done_threshold)
    base, surface = paths.laya_dir(), decisions.WORK.surface
    try:
        model, path = registry.resolve_model(base, surface, entry["model"])
        moved = infer.checkpoint_digest(model, path) != revision
    except SystemExit:  # the alias is gone
        moved = True
    if moved:
        return Cut(None, f"no verdict: {entry['model']} is another checkpoint now, collect it under a new --run")
    at, source = registry.served_done_threshold(base, surface, model)
    swept = registry.swept_cut(base, surface, model) if source == "swept" else None
    return Cut(at) if swept is None else Cut(at, "", swept["swept_at"], swept["labels"])


def chosen_here(cut: Cut, rows: Sequence[bench.Row]) -> bool:
    """Whether the sweep that chose `cut` read some of these rows. A sweep keeps no list of them, but it reads every
    held-out label there is: the operator's rows labelled by then, and any private row when it read other labels too."""
    turns = getattr(rows, "turns", None)
    if cut.swept_at is None or not turns:
        return False
    return cut.labels != "operator" or any(t.labelled_at and t.labelled_at <= cut.swept_at for t in turns)


def win_rows(rows: Sequence[bench.Row], ps: Sequence[float], cut: float) -> decision_stats.Rows:
    """One system's answers as the win rule reads them. A turn of no known conversation is one of its own. An open turn
    nobody split into RUNNING or NEEDS YOU says None."""
    turns = getattr(rows, "turns", None) or [decisions.Turn(None, None, None)] * len(rows)
    needs = [None if y and t.needs not in ("you", "running") else y and t.needs == "you" for (_, _, y), t in zip(rows, turns)]
    groups = [t.session or i for i, t in enumerate(turns)]
    return decision_stats.Rows(ps, [y for _, _, y in rows], needs, groups).at(cut)


def by_session(columns: Sequence[Sequence[float]], rows: decision_stats.Rows, served: decision_stats.Rows | None) -> dict:
    """A fitted stack's verdict over several deals of whole conversations (A FITTED STACK of the module note)."""
    named = {str(i): column for i, column in enumerate(columns)}
    try:
        found = decision_stats.nested_cv(
            named, rows.expected, rows.needs, rows.groups, candidates=[list(named)], served=served, repeats=decision_stats.REPEATS
        )
    except ValueError as error:
        return {"skipped": f"no verdict: {error}"}
    unsplit = [decision_stats.skip_verdict(repeat.rows)["unsplit_misses"] for repeat in found]
    aucs = [metrics.auc(repeat.rows.probabilities, rows.expected) or 0.0 for repeat in found]
    return {
        **{
            key: value
            for key, value in decision_stats.nested_summary(found, served=served).items()
            if key not in ("picked", "fits")
        },
        "unsplit_misses": statistics.median(unsplit),
        "auc": round(statistics.median(aucs), 4),
        "compared": served is not None,
    }


def evaluate(
    rows: Sequence[bench.Row],
    name: str,
    votes: dict[str, Columns],
    cut: float | None = None,
    check_cuts: Mapping[str, Cut] | None = None,
) -> dict[str, Any]:
    """Every voter and combination on one set. `check_cuts` holds the voters' own ✅ cuts; without one, and for a
    combination, it is the code's."""
    ids = [i for i, _, _ in rows]
    expected = [y for _, _, y in rows]
    suite = decisions.INTENT if name == "intent" else decisions.WORK
    threshold = suite.threshold if name == "intent" or cut is None else decisions.probability(cut)
    results: dict[str, Any] = {}
    singles = {v: c["q"] for v, c in votes.items() if "q" in c}
    code_cut = Cut(suite.done_threshold)
    cuts = check_cuts or {}
    live = cuts.get(SERVED, code_cut).at
    served = win_rows(rows, singles[SERVED], live) if SERVED in singles and name != "intent" and live is not None else None
    graded = sum(y and need is not None for y, need in zip(expected, win_rows(rows, [0.0] * len(rows), 0.0).needs))

    def score(label: str, ps: list[float], reference: Columns | None = None, *, fitted: bool = False) -> None:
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
        cut_at = cuts.get(label, code_cut)
        if name != "intent" and cut_at.at is None:
            results[label]["no_verdict"] = cut_at.why
        elif name != "intent" and cut_at.at is not None and not fitted:
            verdict = decision_stats.skip_verdict(win_rows(rows, ps, cut_at.at), served=served) | {"needs_graded": graded}
            if not graded:
                verdict |= {"inside_limit": None, "proven": None, "needs_inside": None}
            results[label] |= {"check_at": cut_at.at, "win_rule": verdict, "cut_chosen_here": chosen_here(cut_at, rows)}
        if reference:
            results[label]["paired"] = stack.verdict(ps, reference, expected)

    def fit(label: str, columns: list[list[float]], reference: Columns) -> None:
        why = stack.check(columns, expected, ids)
        if why:
            results[label] = {"skipped": why}
            return
        score(label, stack.out_of_fold(columns, expected, ids).probabilities, reference, fitted=True)
        if graded:
            results[label]["by_session"] = by_session(columns, win_rows(rows, [0.0] * len(rows), 0.0), served)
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
    """`{set: its scores}` over every voter that answered it whole; the others are in its `unfinished`. A study with several
    question sets has one entry for each, as `<set>/<question set>`; a voter that answers one question is in all of them.
    A later repeat is never scored: it says how far the served question's p moved (`repeat_shift`)."""
    output: dict[str, Any] = {}
    cuts: dict[str, Cut] = {}
    for name, rows in sets.items():
        question_sets = [decisions.INTENT_SET] if name == "intent" else list(config["question_sets"])
        for chosen in question_sets:
            votes: dict[str, Columns] = {}
            times: dict[str, dict] = {}
            shifts: dict[str, float] = {}
            revisions: dict[str, str] = {}
            unfinished: dict[str, str] = {}
            for entry in config["voters"]:
                voter = entry["name"]
                for job in decisions.jobs_of(config, entry, [name]):
                    if job.questions not in (chosen, decisions.ONE):
                        continue
                    found = read_answers(folder, job, rows)
                    if isinstance(found, int):
                        unfinished[voter if job.repeat == 1 else f"{voter} r{job.repeat}"] = f"{found} of {len(rows)}"
                        continue
                    if job.repeat == 1:
                        # Raises when the run holds two of them (`decisions.py` § ONE REVISION).
                        revisions[voter] = decisions.held_revision(folder, config, entry, name) or found.revision
                        votes[voter], times[voter] = found.columns, found.times
                        if name != "intent" and voter not in cuts:
                            cuts[voter] = check_cut(entry, found.revision)
                    elif voter in votes and "q" in job.ids:
                        moved = max(abs(a - b) for a, b in zip(votes[voter]["q"], found.columns["q"]))
                        shifts[voter] = round(max(moved, shifts.get(voter, 0.0)), 4)
            key = name if len(question_sets) == 1 else f"{name}/{chosen}"
            output[key] = {
                **evaluate(rows, name, votes, cut, cuts),
                "request_ms": times,
                "revisions": revisions,
                "unfinished": unfinished,
            }
            if shifts:
                output[key]["repeat_shift"] = shifts
    return output


def report(folder: Path, config: Mapping[str, Any], sets: decisions.Sets, cut: float | None = None) -> None:
    print(json.dumps(scored(folder, config, sets, cut), indent=2, allow_nan=False))


def share_text(found: Mapping[str, Any]) -> str:
    """`3/27 11.1 (2.4 to 29.2)`: the count, then per 100 with its exact 95% interval."""
    if not found["n"]:
        return "no such turn"
    return f"{found['count']}/{found['n']} {found['value']:.1f} ({found['lo']:.1f} to {found['hi']:.1f})"


def standing(verdict: Mapping[str, Any]) -> str:
    if not verdict["needs_graded"]:
        return "NEEDS YOU not measured"
    if not verdict["inside_limit"]:
        return "over the limit"
    if unsplit := verdict["unsplit_misses"]:
        return f"inside so far, {unsplit} {'miss' if unsplit == 1 else 'misses'} ungraded"
    if verdict["needs_inside"] is None:
        return "inside on misses; served Laya is not here to compare"
    return "inside, proven" if verdict["proven"] else "inside, not proven"


def verdict_cells(scores: Mapping[str, Any]) -> tuple[list[str], str]:
    """`(misses, NEEDS YOU misses, ungraded misses, turns checked and the cut; the reading)` of one system."""
    if verdict := scores.get("win_rule"):
        shares = [share_text(verdict[key]) for key in ("misses", "needs_misses", "checked")]
        said = standing(verdict) + (" · cut chosen on these rows" if scores["cut_chosen_here"] else "")
        return [*shares[:2], str(verdict["unsplit_misses"]), shares[2], str(scores["check_at"])], said
    deals = scores.get("by_session")
    if deals is None or "skipped" in deals:
        return ["-"] * 5, deals["skipped"] if deals else scores.get("no_verdict", "NEEDS YOU not measured")
    shares = [
        f"{d['median']:g}/{d['n']} ({d['min']} to {d['max']})" for d in (deals[k] for k in ("misses", "needs_misses", "checked"))
    ]
    said = f"inside in {deals['inside_limit']} of {deals['repeats']} deals, AUC {deals['auc']:.3f}"
    said += "" if deals["compared"] else "; served Laya is not here to compare"
    return [*shares[:2], f"{deals['unsplit_misses']:g}", shares[2], "own"], said


def table_lines(name: str, found: Mapping[str, Any]) -> list[str]:
    """One set as text: aggregates only."""
    dataset = name.partition("/")[0]
    whose = "operator-graded" if dataset == "heldout" else "operator- and Sonnet-labelled" if dataset == "merged" else "invented"
    what = "want an answer" if dataset == "intent" else "open"
    lines = ["", f"{name} · {whose} turns · {found['n']}, {found['positive']} {what} · ⚠️ cut {found['threshold']}"]
    win = dataset != "intent"
    widths = (29, 29, 10, 29, 10)
    names = ("misses", "NEEDS YOU misses", "ungraded", "skippable turns checked", "✅ under")
    head = "".join(f"{text:<{width}}" for text, width in zip(names, widths)) if win else ""
    lines.append(f"  {'system':<42}{head}{'AUC':<8}{'PR AUC':<8}{'false':<7}{'missed':<8}" + ("the win rule" if win else ""))
    for system, scores in found["scores"].items():
        if "skipped" in scores:
            lines.append(f"  {system:<42}skipped: {scores['skipped']}")
            continue
        cells, said = verdict_cells(scores) if win else ([], "")
        drawn = "".join(f"{text:<{width}}" for text, width in zip(cells, widths))
        ranked = "".join(f"{'-' if scores[key] is None else format(scores[key], '.3f'):<8}" for key in ("auc", "pr_auc"))
        lines.append(f"  {system:<42}{drawn}{ranked}{scores['fp']:<7}{scores['fn']:<8}{said}".rstrip())
    lines += [f"  {voter}: asked again, p moved by up to {moved}" for voter, moved in found.get("repeat_shift", {}).items()]
    if waiting := found.get("unfinished"):
        lines.append("  not finished: " + " · ".join(f"{voter} {rows}" for voter, rows in waiting.items()))
    lines += [f"  {voter}: {revision}" for voter, revision in found.get("revisions", {}).items()]
    return lines


def study_report(
    folder: Path, config: Mapping[str, Any], *, private: bool = False, cut: float | None = None, as_json: bool = False
) -> None:
    sets = decisions.datasets(private, False, config["datasets"])
    if as_json:
        report(folder, config, sets, cut)
        return
    print("Per 100 turns with exact 95% intervals. `false` and `missed` are ⚠️ at the ⚠️ cut.")
    print("A fitted stack's turns: the median, lowest and highest count over deals of whole conversations.")
    for name, found in scored(folder, config, sets, cut).items():
        print("\n".join(table_lines(name, found)))
