"""Scores a study's answers offline, by position, only after their fingerprint matches the rows and questions of today.

`report` prints the figures as JSON, which stays on this machine when it holds a private set. `study_report` prints them as a table that follows the win rule (lab/README.md
§ The win rule): misses, then skippable turns checked, then the rest. A set of invented turns and a set of the operator's
never share a table.

THE ✅ CUT. Each Laya checkpoint's ✅ is drawn at its own live cut (`check_cut`), because that is the system the operator
uses, and every other system's at the code's. A live cut may have been swept on the very rows it is scored on here: its
row then says `cut chosen on these rows`, and flatters it. A checkpoint whose alias has moved since it answered has no
cut, so no verdict: collect it again.

A FITTED STACK has two readings. Its scores come from the first study's folds, by row, which can put one conversation on
both sides. Its verdict never does: it is read only from `decision_stats.nested_cv`, whose folds keep a conversation
whole and which picks each cut without the turns it draws (`by_session`).

WHAT A VOTER TRAINED ON never scores it. A private set keeps the same rows for every voter, and each voter's figures are
read on the ones its own training record does not hold (`decision_voters.trained_on`): `N rows left out`. A combination
leaves out what any of its members trained on. A tuned voter with no readable record has no private figure.

THE NEEDS YOU COMPARISON is the one figure read on fewer rows: those served Laya never trained on either. Its row says on
how many, how many of them were NEEDS YOU, and which NEEDS YOU misses fell outside them. With no NEEDS YOU turn among them
there is no verdict.

WHAT ELSE SHAPED A VOTER is said beside its verdict and changes no figure: the rows its temperature or its training step
was chosen on, and the rows that share a conversation with one it trained on. That last count is a floor, because the
session ledger does not know the conversation of every training row. The JSON of a private set also says which rows they
are (`positions`), as places in the set and never as keys.

NO VERDICT is given on a set where nobody told NEEDS YOU from RUNNING: half of the limit was not measured. A voter that
has not answered every row is listed with how far it is, never scored. One that answered other rows than today's set
holds is listed too, and the rest are reported.

THE RANKING (`ranking`) is where systems are compared: every one of `decision_ensembles.systems_for`, in the order of the
win rule, each with what a turn costs and beside served Laya and its own best member. It differs from the table above it
in two ways. Every system in it answers the SAME rows, the ones no voter in it trained on, and every one has a ✅ cut
picked on other conversations; only served Laya is there at its live cut. A voter that trained on more than half of the
set, or has no training record, is left out of it, or the rest would be compared on what little it leaves. The same is
asked of the voters together: while they leave less than half of the set, the one that frees the most rows goes too,
served Laya last. Each one gone is named, with its rows. The ranking also says, per voter, how many of its rows shaped it
in another way (WHAT ELSE SHAPED A VOTER), and `without_near` ranks without every row that shares a conversation with a
training row of a voter in it.

Where NEEDS YOU was not measured the order rests on misses alone, and nobody wins. Nor does a system with a miss that
nobody told RUNNING from NEEDS YOU, in any deal: it is `first` so far, with how many are `ungraded`.

THE QUESTIONS (`question_figures`): under each table, every voter that was asked more than one has a line per question.
What the line says: `question_bank.py` § WHAT A REPORT SAYS OF A QUESTION. The table and the ranking read the answers
asked together; the other modes appear in these lines alone. A set labelled for signals has these lines and nothing else.
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from dataclasses import replace
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from laya_lab import (
    bench,
    compare,
    decision_ensembles,
    decision_stats,
    decisions,
    infer,
    metrics,
    question_bank,
    registry,
    stack,
)
from laya_lab.latency import spread
from laya_bridge import agreement, files, paths, signals
from tldrack import open_work

Columns = dict[str, list[float]]
#: Whose scores a fitted stack's are (A FITTED STACK of the module note).
ROW_FOLDS = "row folds"
SERVED = "laya-served"


class Answers(NamedTuple):
    columns: Columns
    times: dict[str, Any]
    revision: str
    #: The request time per row. NaN for the first, which pays for a cold start.
    ms: list[float]


def read_answers(folder: Path, job: decisions.Job, rows: Sequence[bench.Row]) -> Answers | int:
    """What one file holds, the first study's own when it holds the job; for a file that is not there or not finished, the
    number of rows it answers. Raises `decisions.OtherInputs` for one that answered other rows or questions."""
    raw = files.read_capped(folder / job.first_file, decisions.SHEET_CAP) if job.first_file else None
    if raw is not None:
        record = files.loads(raw)
        if not isinstance(record, dict) or record.get("voter") != job.voter:
            raise ValueError(f"{job.first_file}: not this voter's answers")
        if record.get("digest") != decisions.digest([rows, job.asked()]):
            raise decisions.OtherInputs(f"{job.voter} {job.dataset}: mismatched inputs")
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
    return Answers(columns, spread(times[1:]), revision, [math.nan, *map(float, times[1:])])


class Cut(NamedTuple):
    """Where a voter's ✅ is drawn."""

    #: None when it has none, for the reason in `why`.
    at: float | None
    why: str = ""
    #: Whether a sweep chose it: when, and on whose labels.
    swept: bool = False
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
    return Cut(at) if swept is None else Cut(at, "", True, swept["swept_at"], swept["labels"])


def chosen_here(cut: Cut, rows: Sequence[bench.Row]) -> bool:
    """Whether the sweep that chose `cut` read some of these rows. A sweep keeps no list of them, but it reads every
    held-out label there is: the operator's rows labelled by then, and any private row when it read other labels too. A
    sweep or a label with no readable date may have been either way, so it counts."""
    turns = getattr(rows, "turns", None)
    if not cut.swept or not turns:
        return False
    swept_at = registry.instant(cut.swept_at)
    if swept_at is None or cut.labels != "operator":
        return True
    labelled = [registry.instant(turn.labelled_at) for turn in turns if turn.labelled_at]
    return any(at is None or at <= swept_at for at in labelled)


def win_rows(rows: Sequence[bench.Row], ps: Sequence[float], cut: float) -> decision_stats.Rows:
    """One system's answers as the win rule reads them. A turn of no known conversation is one of its own. An open turn
    nobody split into RUNNING or NEEDS YOU says None."""
    turns = getattr(rows, "turns", None) or [decisions.Turn(None, None, None)] * len(rows)
    needs = [None if y and t.needs not in ("you", "running") else y and t.needs == "you" for (_, _, y), t in zip(rows, turns)]
    groups = getattr(rows, "groups", None) or [t.session or i for i, t in enumerate(turns)]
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
    compared = [decision_stats.skip_verdict(repeat.rows, served=served)["compared"] for repeat in found]
    outside = served and statistics.median(on["needs_misses_outside"] for on in compared)
    found_inside = {} if served is None or compared[0]["needs"] else {"inside_limit": None}  # no verdict
    return {
        **{
            key: value
            for key, value in decision_stats.nested_summary(found, served=served).items()
            if key not in ("picked", "fits")
        },
        **found_inside,
        "unsplit_misses": statistics.median(unsplit),
        "auc": round(statistics.median(aucs), 4),
        "compared": served and {**compared[0], "needs_misses_outside": outside},
    }


class Part(NamedTuple):
    """The rows that may score some voters together: the ones none of them trained on."""

    kept: list[int]
    rows: Sequence[bench.Row]

    def take(self, column: Sequence[float]) -> list[float]:
        return [column[i] for i in self.kept]


Known = Mapping[str, "Seen | None"]


def clean_part(rows: Sequence[bench.Row], known: Known, members: Iterable[str], without_near: bool = False) -> Part | str:
    """The rows clean for every member, or why there is no figure. `known` holds the rows that shaped each voter.
    `without_near` also leaves out the ones that share a conversation with a training row."""
    gone: set[int] = set()
    for member in members:
        if (shaped := known.get(member, Seen())) is None:
            return "training record missing"
        gone |= shaped.trained | (shaped.near if without_near else frozenset())
    index = [i for i in range(len(rows)) if i not in gone]
    return Part(index, decisions.rows_at(rows, index)) if index else "it trained on every row"


def marks_on(part: Part, known: Known, members: Iterable[str]) -> dict[str, int | None]:
    """What else shaped the members, on the rows that score them (WHAT ELSE SHAPED A VOTER of the module note).
    `calibrated_on` is None when a record does not say."""
    shaped = [found for member in members if (found := known.get(member))]
    fitted = [found.calibrated for found in shaped if found.calibrated is not None]
    kept, near = frozenset(part.kept), frozenset[int]().union(*(found.near for found in shaped))
    return {
        "calibrated_on": len(kept & frozenset[int]().union(*fitted)) if len(fitted) == len(shaped) else None,
        "near_training": len(kept & near),
    }


def served_rows(part: Part, answers: Sequence[float], live: float, known: Known) -> decision_stats.Rows | None:
    """Served Laya's answers on `part` at its live cut, compared only where it never trained (THE NEEDS YOU COMPARISON of
    the module note). None when nobody knows what it trained on."""
    shaped = known.get(SERVED, Seen())
    if shaped is None:
        return None
    return replace(win_rows(part.rows, part.take(answers), live), shared=[i not in shaped.trained for i in part.kept])


class Seen(NamedTuple):
    """The rows of a set that shaped a voter (`decision_voters.Record`)."""

    trained: frozenset[int] = frozenset()
    #: None when its record does not say.
    calibrated: frozenset[int] | None = frozenset()
    #: Those of a conversation it trained on a turn of, as far as the session ledger knows.
    near: frozenset[int] = frozenset()


def positions(seen: Seen | None) -> dict[str, list[int] | None] | None:
    """Which rows those are, by their place in the set, so that a reader of the JSON can score without them."""
    if seen is None:
        return None
    calibrated = None if seen.calibrated is None else sorted(seen.calibrated)
    return {"trained": sorted(seen.trained), "calibrated": calibrated, "near_training": sorted(seen.near)}


def seen_in(rows: Sequence[bench.Row], record: decisions.voters.Record) -> Seen:
    trained = rows_in(rows, record.trained)
    turns, sessions = getattr(rows, "turns", []), getattr(rows, "sessions", {})
    talks = {decisions.conversation(sessions[key]) for key in record.trained & sessions.keys()}
    talks |= {turns[i].session for i in trained if turns[i].session}
    near = frozenset(i for i, turn in enumerate(turns) if turn.session in talks) - trained
    return Seen(trained, None if record.calibrated is None else rows_in(rows, record.calibrated), near)


def rows_in(rows: Sequence[bench.Row], keys: frozenset[str]) -> frozenset[int]:
    """Which rows a training record holds: by label key, or by the state each trained as at any question version (a
    record without label keys holds only that)."""
    known = decisions.WORK.build_state_at
    assert known is not None  # `decisions.datasets` refuses a suite without one
    out = set()
    for i, ((key, state, _), raw) in enumerate(zip(rows, decisions.raws_of(rows))):
        states = [state] if raw is None else [state, *(known(raw, version) for version in open_work.STATE_VERSIONS)]
        if any(compare.was_trained(key, said, keys) for said in states):
            out.add(i)
    return frozenset(out)


def is_panel(columns: Columns) -> bool:
    """Whether a voter was asked the first study's seven questions and no other: what `/six` and `/seven` are fitted on."""
    return columns.keys() == {"q", *decisions.PANEL}


def evaluate(
    rows: Sequence[bench.Row],
    name: str,
    votes: dict[str, Columns],
    cut: float | None = None,
    check_cuts: Mapping[str, Cut] | None = None,
    seen: Mapping[str, Seen | None] | None = None,
) -> dict[str, Any]:
    """Every voter and combination on one set. `check_cuts` holds the voters' own ✅ cuts; without one, and for a
    combination, it is the code's. `seen` holds the rows that shaped each voter, None where that is unknown."""
    suite = decisions.INTENT if name == "intent" else decisions.WORK
    threshold = suite.threshold if name == "intent" or cut is None else decisions.probability(cut)
    results: dict[str, Any] = {}
    singles = {v: c["q"] for v, c in votes.items() if "q" in c}
    code_cut = Cut(suite.done_threshold)
    cuts, known = check_cuts or {}, seen or {}
    live = cuts.get(SERVED, code_cut).at if SERVED in singles and name != "intent" else None

    def part_for(members: Iterable[str]) -> Part | str:
        return clean_part(rows, known, members)

    def served_on(part: Part) -> decision_stats.Rows | None:
        return None if live is None else served_rows(part, singles[SERVED], live, known)

    def verdict_of(part: Part, ps: Sequence[float], at: float) -> dict[str, Any]:
        """The win rule on `part`."""
        graded = graded_in(part)
        verdict = decision_stats.skip_verdict(win_rows(part.rows, part.take(ps), at), served=served_on(part) if graded else None)
        verdict["needs_graded"] = graded
        if not graded or ((on := verdict["compared"]) and not on["needs"]):
            return verdict | {"inside_limit": None, "proven": None}
        return verdict

    def score(label: str, members: Sequence[str], part: Part, ps: Sequence[float], reference: Columns | None = None) -> None:
        """`ps` and the columns of `reference` have one entry per row of `part`."""
        expected = [y for _, _, y in part.rows]
        at = metrics.at_cut(ps, expected, threshold)
        results[label] = {
            "auc": metrics.auc(ps, expected),
            "auc_interval": decision_stats.auc_interval([ps], expected, win_rows(part.rows, ps, 0.0).groups),
            "pr_auc": metrics.pr_auc(ps, expected),
            "brier": metrics.brier(ps, expected),
            "ece": metrics.ece(ps, expected),
            "fp": at["false_warnings"],
            "fn": at["missed_open"],
            "accuracy": at["accuracy"],
            "cost": metrics.pick_cut([at], suite.false_warning_cost)["cost"],
            "left_out": len(rows) - len(part.kept),
            **marks_on(part, known, members),
        }
        if reference:
            results[label]["paired"] = stack.verdict(ps, reference, expected)

    def judge(label: str, members: Sequence[str], ps: list[float], *, paired: bool = False) -> bool:
        """Scores one voter's own answers, or answers made of its members' with nothing fitted."""
        part = part_for(members)
        if isinstance(part, str):
            results[label] = {"skipped": part}
            return False
        score(label, members, part, part.take(ps), {v: part.take(singles[v]) for v in members} if paired else None)
        cut_at = cuts.get(label, code_cut)
        if name != "intent" and cut_at.at is None:
            results[label]["no_verdict"] = cut_at.why
        elif name != "intent" and cut_at.at is not None:
            verdict = verdict_of(part, ps, cut_at.at)
            results[label] |= {"check_at": cut_at.at, "win_rule": verdict, "cut_chosen_here": chosen_here(cut_at, part.rows)}
        return True

    def fit(label: str, members: Sequence[str], columns: list[list[float]]) -> None:
        part = part_for(members)
        if isinstance(part, str):
            results[label] = {"skipped": part}
            return
        mine = [part.take(column) for column in columns]
        ids, expected = [i for i, _, _ in part.rows], [y for _, _, y in part.rows]
        why = stack.check(mine, expected, ids)
        if why:
            results[label] = {"skipped": why}
            return
        reference = {v: part.take(singles[v]) for v in members}
        score(label, members, part, stack.out_of_fold(mine, expected, ids).probabilities, reference)
        results[label]["folds"] = ROW_FOLDS
        if name != "intent" and graded_in(part):
            unscored = win_rows(part.rows, [0.0] * len(part.kept), 0.0)
            results[label]["by_session"] = by_session(mine, unscored, served_on(part))
        if name in decisions.PRIVATE_SETS and len(members) > 1:
            # Change only the fold assignment. This spread measures split sensitivity, not sampling uncertainty.
            aucs = []
            for seed in range(50):
                split = [f"{seed}:{key}" for key in ids]
                if stack.check(mine, expected, split) is None:
                    predicted = stack.out_of_fold(mine, expected, split).probabilities
                    if (auc := metrics.auc(predicted, expected)) is not None:
                        aucs.append(auc)
            aucs.sort()
            results[label]["split_auc"] = {
                "n": len(aucs),
                "p10_p50_p90": [round(agreement.percentile(aucs, p), 4) for p in (0.1, 0.5, 0.9)] if aucs else None,
            }

    for voter, q in singles.items():
        columns = votes[voter]
        if judge(voter, [voter], q) and name != "intent" and is_panel(columns):
            judge(voter + "/inverse-read", [voter], open_columns({voter: columns})[f"{voter}:read"], paired=True)
            # logit(0.5) is zero. The neutral column lets the same multi-voter solver refit q alone.
            fit(voter + "/refit", [voter], [columns["q"], [0.5] * len(rows)])
            part = part_for([voter])
            assert isinstance(part, Part)  # it was judged
            expected = [y for _, _, y in part.rows]
            results[voter]["signal_auc"] = {k: metrics.auc(part.take(columns[k]), expected) for k in decisions.PANEL}
            fit(voter + "/six", [voter], [columns[k] for k in decisions.PANEL])
            fit(voter + "/seven", [voter], list(columns.values()))

    laya = "laya-served" if "laya-served" in votes else "laya-base"
    for group in [(laya, "kev-4b"), ("kev-0.8b", laya, "kev-4b"), ("hosted", laya, "kev-4b")]:
        if not all(v in singles for v in group):
            continue
        key = "+".join(group)
        judge(key + "/mean", group, [statistics.fmean(x) for x in zip(*(singles[v] for v in group))], paired=True)
        fit(key + "/stack", group, [singles[v] for v in group])
        if name != "intent" and all(is_panel(votes[v]) for v in group):
            fit(key + "/panel", group, [ps for v in group for ps in votes[v].values()])
    return {
        "n": len(rows),
        "positive": sum(y for _, _, y in rows),
        "never_in": getattr(rows, "excluded", {}).get("trained", 0),
        "threshold": threshold,
        "scores": results,
    }


def open_columns(votes: Mapping[str, Columns]) -> Columns:
    """Every voter's every question as `<voter>:<question>`, each turned to point at open."""
    return {
        f"{voter}:{question}": question_bank.p_open(question, ps)
        for voter, columns in votes.items()
        for question, ps in columns.items()
    }


#: Said in the text and in the JSON (`decision_ensembles`, HOW TWO SYSTEMS ARE COMPARED).
ADJUSTED = (
    "Only the p of the checked turns against served Laya is adjusted, by Holm over every system: vs_served.checked.p_holm. "
    "Every other p and every interval is unadjusted."
)


def gone_for(known: Known, voter: str, without_near: bool) -> frozenset[int]:
    """The rows this voter keeps out of a ranking."""
    shaped = known.get(voter) or Seen()
    return shaped.trained | shaped.near if without_near else shaped.trained


def ranked_voters(
    rows: Sequence[bench.Row], voters: Sequence[str], known: Known, without_near: bool = False
) -> tuple[list[str], dict[str, str]]:
    """The voters that leave at least half of the set, each alone and all together, and why each other one is not there."""
    met = "trained on, or shares a conversation with its training on," if without_near else "trained on"
    there, off = [], {}
    for voter in voters:
        gone = gone_for(known, voter, without_near)
        if voter in known and known[voter] is None:
            off[voter] = "training record missing"
        elif 2 * len(gone) > len(rows):
            off[voter] = f"it {met} {len(gone)} of {len(rows)} rows"
        else:
            there.append(voter)

    def left_by(members: Iterable[str]) -> int:
        return len(rows) - len(frozenset[int]().union(*(gone_for(known, voter, without_near) for voter in members)))

    while 2 * (left := left_by(there)) < len(rows):
        without = {voter: left_by(other for other in there if other != voter) for voter in there}
        worst = max(there, key=lambda voter: (voter != SERVED, without[voter]))
        there.remove(worst)
        off[worst] = (
            f"together the voters left {left} of {len(rows)} rows; it {met} {len(gone_for(known, worst, without_near))}, "
            f"and without it {without[worst]} are left"
        )
    return there, off


def ranking(
    rows: Sequence[bench.Row],
    votes: Mapping[str, Columns],
    groups: Sequence[Sequence[str]],
    check_cuts: Mapping[str, Cut] | None = None,
    seen: Known | None = None,
    ms: Mapping[str, Sequence[float]] | None = None,
    without_near: bool = False,
) -> dict[str, Any]:
    """THE RANKING of the module note: `{n, positive, conversations, left_out, without_near, off, voters, needs_graded,
    live_cut_chosen_here, first, ungraded, winner, adjusted, systems}`, or `{skipped}` with the reason. `off` holds the
    voters left out of it, each with why; `voters` what shaped each of the others."""
    known = seen or {}
    there, off = ranked_voters(rows, list(votes), known, without_near)
    part = clean_part(rows, known, there, without_near)
    if not there or isinstance(part, str):
        return {"skipped": "no voter that may be scored here" if not there else part, "off": off}
    columns = {name: part.take(ps) for name, ps in open_columns({voter: votes[voter] for voter in there}).items()}
    systems = decision_ensembles.systems_for({voter: list(votes[voter]) for voter in there}, groups)
    graded = graded_in(part)
    cut = (check_cuts or {}).get(SERVED, Cut(decisions.WORK.done_threshold))
    live = None
    if SERVED in there and cut.at is not None and (found := served_rows(part, votes[SERVED]["q"], cut.at, known)):
        live = (SERVED, found)
    try:
        ranked = decision_ensembles.rank(
            systems,
            columns,
            win_rows(part.rows, [0.0] * len(part.kept), 0.0),
            served=live,
            hold=bool(graded),
            ms={voter: part.take(times) for voter, times in (ms or {}).items()},
        )
    except ValueError as error:  # too few conversations, or a fold with one class
        return {"skipped": str(error), "off": off}
    top = next(iter(ranked))
    measured = graded and live and ranked[top]["compared"]["needs"]
    first = top if measured and decision_ensembles.is_inside(ranked[top]) else None
    ungraded = ranked[first]["ungraded"] if first else None
    return {
        "n": len(part.kept),
        "positive": sum(y for _, _, y in part.rows),
        "conversations": len(set(win_rows(part.rows, [0.0] * len(part.kept), 0.0).groups)),
        "left_out": len(rows) - len(part.kept),
        "without_near": without_near,
        "off": off,
        "voters": {
            voter: {"left_out": len(gone_for(known, voter, without_near)), **marks_on(part, known, [voter])} for voter in there
        },
        "needs_graded": graded,
        "live_cut_chosen_here": live is not None and chosen_here(cut, part.rows),
        "first": first,
        "ungraded": ungraded,
        "winner": None if ungraded else first,
        "adjusted": ADJUSTED,
        "systems": ranked,
    }


def graded_in(part: Part) -> int:
    """How many of its open turns somebody told RUNNING from NEEDS YOU."""
    needs = win_rows(part.rows, [0.0] * len(part.kept), 0.0).needs
    return sum(is_open and need is not None for (_, _, is_open), need in zip(part.rows, needs))


def question_figures(
    rows: Sequence[bench.Row], votes: Mapping[str, Columns], modes: Mapping[str, Mapping[str, Columns]], known: Known
) -> dict[str, Any]:
    """THE QUESTIONS of the module note, per voter: `{rows, questions}`, or `{skipped}` with the reason. `votes` holds the
    answers asked together, `modes` each voter's answers in the other modes it finished."""
    labels = getattr(rows, "labels", None)
    out: dict[str, Any] = {}
    for voter, columns in votes.items():
        if len(columns) < 2:
            continue
        part = clean_part(rows, known, [voter])
        if isinstance(part, str):
            out[voter] = {"skipped": part}
            continue
        answers = {
            mode: {name: part.take(ps) for name, ps in asked.items()}
            for mode, asked in {question_bank.TOGETHER: columns, **modes.get(voter, {})}.items()
        }
        theirs = None if labels is None else [labels[i] for i in part.kept]
        found = question_bank.figures(answers, [y for _, _, y in part.rows], theirs)
        out[voter] = {"rows": len(part.kept), "questions": found}
    return out


def signals_scored(rows: Sequence[bench.Row]) -> dict[str, Any]:
    """What `evaluate` returns, for a set with no open label: nothing is scored on it as a decision."""
    return {"n": len(rows), "signals": len(signals.SIGNALS), "never_in": 0, "scores": {}}


def scored(
    folder: Path,
    config: Mapping[str, Any],
    sets: decisions.Sets,
    cut: float | None = None,
    ranked: bool = True,
    near: bool = True,
) -> dict[str, Any]:
    """`{set: its scores}` over every voter that answered it whole; the others are in its `unfinished`. A study with several
    question sets has one entry for each, as `<set>/<question set>`; a voter that answers one question is in all of them.
    A later repeat and another mode are never scored as a decision. The mode is in the set's `questions`, and the repeat says how far the served question's p moved (`repeat_shift`)."""
    output: dict[str, Any] = {}
    cuts: dict[str, Cut] = {}
    for name, rows in sets.items():
        decides = name not in ("intent", decisions.SIGNALS_SET)  # its rows are labelled open or done
        question_sets = [decisions.INTENT_SET] if name == "intent" else list(config["question_sets"])
        for chosen in question_sets:
            votes: dict[str, Columns] = {}
            modes: dict[str, dict[str, Columns]] = {}
            times: dict[str, dict] = {}
            ms: dict[str, list[float]] = {}
            shifts: dict[str, float] = {}
            revisions: dict[str, str] = {}
            unfinished: dict[str, str] = {}
            other_inputs: list[str] = []
            seen: dict[str, Seen | None] = {}
            for entry in config["voters"]:
                voter = entry["name"]
                for job in decisions.jobs_of(config, entry, [name]):
                    if job.questions not in (chosen, decisions.ONE):
                        continue
                    called = " ".join(
                        [voter, *([] if job.together else [job.mode]), *([] if job.repeat == 1 else [f"r{job.repeat}"])]
                    )
                    try:
                        found = read_answers(folder, job, rows)
                    except decisions.OtherInputs:
                        other_inputs.append(called)
                        continue
                    if isinstance(found, int):
                        unfinished[called] = f"{found} of {len(rows)}"
                        continue
                    if not job.together:
                        modes.setdefault(voter, {})[job.mode] = found.columns
                    elif job.repeat == 1:
                        # Raises when the run holds two of them (`decisions.py` § ONE REVISION).
                        revisions[voter] = decisions.held_revision(folder, config, entry, name) or found.revision
                        votes[voter], times[voter], ms[voter] = found.columns, found.times, found.ms
                        if decides and voter not in cuts:
                            cuts[voter] = check_cut(entry, found.revision)
                        if name in decisions.PRIVATE_SETS:
                            record = decisions.voters.trained_on(entry, found.revision, paths.laya_dir())
                            seen[voter] = record and seen_in(rows, record)
                    elif voter in votes and "q" in job.ids:
                        moved = max(abs(a - b) for a, b in zip(votes[voter]["q"], found.columns["q"]))
                        shifts[voter] = round(max(moved, shifts.get(voter, 0.0)), 4)
            key = name if len(question_sets) == 1 else f"{name}/{chosen}"
            output[key] = {
                **(signals_scored(rows) if name == decisions.SIGNALS_SET else evaluate(rows, name, votes, cut, cuts, seen)),
                "provisional": getattr(rows, "provisional", 0),
                "questions": question_figures(rows, votes, modes, seen),
                "request_ms": times,
                "revisions": revisions,
                "unfinished": unfinished,
                "other_inputs": other_inputs,
            }
            if ranked and decides and votes:
                print(f"[laya-lab] ranking every system on {key} …", file=sys.stderr, flush=True)
                output[key]["ranking"] = ranking(rows, votes, config.get("groups", decisions.GROUPS), cuts, seen, ms, not near)
            if name in decisions.PRIVATE_SETS:
                output[key]["positions"] = {voter: positions(shaped) for voter, shaped in seen.items()}
            if shifts:
                output[key]["repeat_shift"] = shifts
    return output


def report(
    folder: Path,
    config: Mapping[str, Any],
    sets: decisions.Sets,
    cut: float | None = None,
    ranked: bool = True,
    near: bool = True,
) -> None:
    print(json.dumps(scored(folder, config, sets, cut, ranked, near), indent=2, allow_nan=False))


def share_text(found: Mapping[str, Any]) -> str:
    """`3/27 11.1 (2.4 to 29.2)`: the count, then per 100 with its exact 95% interval."""
    if not found["n"]:
        return "no such turn"
    return f"{found['count']}/{found['n']} {found['value']:.1f} ({found['lo']:.1f} to {found['hi']:.1f})"


UNCOMPARED = "no verdict: no NEEDS YOU turn to compare with served Laya on"


def counted(n: float, of: str) -> str:
    return f"{n:g} {of}" + ("" if n == 1 else "s")


def compared_text(verdict: Mapping[str, Any]) -> str:
    """What the NEEDS YOU comparison rests on (THE NEEDS YOU COMPARISON of the module note)."""
    if not (on := verdict["compared"]):
        return ""
    text = f" · NEEDS YOU compared on {counted(on['rows'], 'shared row')}, {on['needs']} of them NEEDS YOU"
    if on["rows"] == verdict["misses"]["n"] + verdict["checked"]["n"]:
        return text
    return (
        text
        + f", {on['needs_misses_outside']:g} NEEDS YOU {'miss' if on['needs_misses_outside'] == 1 else 'misses'} outside them"
    )


def marks_text(scores: Mapping[str, Any]) -> str:
    """What shaped this system, beside its verdict."""
    said = ""
    if scores["calibrated_on"] is None:
        said += " · rows used to calibrate: unknown"
    elif fitted := scores["calibrated_on"]:
        said += f" · {counted(fitted, 'row')} used to calibrate or choose the step"
    if near := scores["near_training"]:
        said += f" · at least {counted(near, 'row')} {'shares' if near == 1 else 'share'} a conversation with its training rows"
    if left := scores["left_out"]:
        said += f" · {counted(left, 'row')} left out: trained on"
    return said


def standing(verdict: Mapping[str, Any]) -> str:
    if not verdict["needs_graded"]:
        return "NEEDS YOU not measured"
    if (on := verdict["compared"]) and not on["needs"]:
        return UNCOMPARED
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
        said = standing(verdict) + compared_text(verdict) + (" · cut chosen on these rows" if scores["cut_chosen_here"] else "")
        return [*shares[:2], str(verdict["unsplit_misses"]), shares[2], str(scores["check_at"])], said
    deals = scores.get("by_session")
    if deals is None or "skipped" in deals:
        return ["-"] * 5, deals["skipped"] if deals else scores.get("no_verdict", "NEEDS YOU not measured")
    shares = [
        f"{d['median']:g}/{d['n']} ({d['min']} to {d['max']})" for d in (deals[k] for k in ("misses", "needs_misses", "checked"))
    ]
    said = f"inside in {deals['inside_limit']} of {deals['repeats']} deals, AUC by session {deals['auc']:.3f}"
    if (on := deals["compared"]) and not on["needs"]:
        said = UNCOMPARED
    said += compared_text(deals) or "; served Laya is not here to compare"
    return [*shares[:2], f"{deals['unsplit_misses']:g}", shares[2], "own"], said


def change_text(found: Mapping[str, Any]) -> str:
    """`+3.1 (-2.0 to +8.2)`: a difference of two shares per 100, with its 95% interval."""
    if found["delta"] is None or found["lo"] is None:
        return "-"
    return "{:+.1f} ({:+.1f} to {:+.1f})".format(*(100 * found[key] + 0.0 for key in ("delta", "lo", "hi")))


def ungraded_text(misses: int) -> str:
    return f"{misses} {'miss' if misses == 1 else 'misses'} ungraded"


def ranked_standing(system: Mapping[str, Any], board: Mapping[str, Any]) -> str:
    deals = f"in {system['inside_limit']} of {system['repeats']} deals" if system["repeats"] > 1 else "at its live cut"
    if not decision_ensembles.is_inside(system):
        return f"over the limit: inside {deals}"
    if not board["needs_graded"]:
        return f"inside on misses {deals}"
    if not (on := system["compared"]):
        return f"inside on misses {deals}; served Laya is not here to compare"
    if not on["needs"]:
        return UNCOMPARED
    if system["ungraded"]:
        return f"inside so far {deals}, {ungraded_text(system['ungraded'])}"
    return f"inside {deals}, {'proven' if system['proven'] else 'not proven'}"


def ranking_lines(board: Mapping[str, Any]) -> list[str]:
    """THE RANKING as text: aggregates only."""
    off = [f"  not ranked, {voter}: {why}" for voter, why in board["off"].items()]
    if "skipped" in board:
        return ["", f"  ranking skipped: {board['skipped']}", *off]
    systems = board["systems"]
    lines = [
        "",
        f"  every system by the win rule · {board['n']} turns, {board['positive']} open · {len(systems)} systems compared",
    ]
    if board["left_out"]:
        why = "trained on, or of a conversation trained on" if board["without_near"] else "trained on"
        lines.append(f"  {counted(board['left_out'], 'row')} left out, so that every system answers the same ones: {why}")
    lines += [f"  {voter}{said}" for voter, shaped in board["voters"].items() if (said := marks_text(shaped))]
    if not board["needs_graded"]:
        lines.append("  NEEDS YOU not measured: the order rests on misses alone, and there is no winner")
    if board["live_cut_chosen_here"]:
        lines.append("  served Laya's live cut was chosen on these rows, which flatters it")
    names = (
        "misses",
        "NEEDS YOU misses",
        "skippable turns checked",
        "to large",
        "ms mean",
        "ms p90",
        "vs served: misses",
        "checked, * Holm",
    )
    widths = (28, 28, 30, 10, 9, 9, 25, 27)
    lines.append(
        f"  {'':<5}{'system':<46}"
        + "".join(f"{text:<{width}}" for text, width in zip((*names, "vs best member: misses", "checked"), (*widths, 25, 25)))
        + "the win rule"
    )
    for place, (name, found) in enumerate(systems.items(), 1):
        served, best = found.get("vs_served"), found.get("vs_best")
        cells = [share_text(found[key]["share"]) for key in ("misses", "needs_misses", "checked")]
        cells += ["-" if found["to_large"] is None else f"{100 * found['to_large']:.0f}%"]
        cells += [f"{found['ms'][key]:.0f}" if found["ms"] else "-" for key in ("mean", "p90")]
        cells += [change_text(served[on]) if served else "-" for on in ("misses", "checked")]
        cells[-1] += " *" if served and served["checked"]["holm"] else ""
        cells += [change_text(best[on]) if best else "-" for on in ("misses", "checked")]
        said = ranked_standing(found, board)
        if best:
            said += f" · best member {best['member']}"
        if kept := found.get("kept"):
            said += " · kept " + ", ".join(f"{unit} {count}/{found['fits']}" for unit, count in kept.items())
        if held := found.get("withheld"):
            said += f" · says nothing on {100 * held:.0f}%"
        drawn = "".join(f"{text:<{width}}" for text, width in zip(cells, (*widths, 25, 25)))
        lines.append(f"  {place:<5}{name:<46}{drawn}{said}")
    if board["winner"]:
        lines.append(f"  first by the win rule: {board['winner']}. A shortlist, not a proof: it was chosen on these rows.")
    elif board["first"]:
        lines.append(f"  first so far, {ungraded_text(board['ungraded'])}: {board['first']}. No winner until they are graded.")
    return [*lines, *off]


def table_lines(name: str, found: Mapping[str, Any]) -> list[str]:
    """One set as text: aggregates only."""
    dataset = name.partition("/")[0]
    whose = "operator-graded" if dataset == "heldout" else "operator- and Sonnet-labelled" if dataset == "merged" else "invented"
    if provisional := found.get("provisional"):
        whose += f" (labels provisional on {provisional})"
    what = "want an answer" if dataset == "intent" else "open"
    if dataset == decisions.SIGNALS_SET:
        head = f"{name} · {whose} turns · {found['n']}, each labelled for {found['signals']} signals and not for open work"
        return ["", head, *tail_lines(found)]
    lines = ["", f"{name} · {whose} turns · {found['n']}, {found['positive']} {what} · ⚠️ cut {found['threshold']}"]
    win = dataset != "intent"
    widths = (29, 29, 10, 29, 10)
    names = ("misses", "NEEDS YOU misses", "ungraded", "skippable turns checked", "✅ under")
    head = "".join(f"{text:<{width}}" for text, width in zip(names, widths)) if win else ""
    lines.append(f"  {'system':<42}{head}{'AUC':<17}{'PR AUC':<8}{'false':<7}{'missed':<8}" + ("the win rule" if win else ""))
    for system, scores in found["scores"].items():
        if "skipped" in scores:
            lines.append(f"  {system:<42}skipped: {scores['skipped']}")
            continue
        cells, said = verdict_cells(scores) if win else ([], "")
        drawn = "".join(f"{text:<{width}}" for text, width in zip(cells, widths))
        auc, pr_auc = ("-" if scores[key] is None else format(scores[key], ".3f") for key in ("auc", "pr_auc"))
        ranked = f"{(auc + ' ' + scores.get('folds', '')).rstrip():<17}{pr_auc:<8}"
        said += marks_text(scores)
        lines.append(f"  {system:<42}{drawn}{ranked}{scores['fp']:<7}{scores['fn']:<8}{said}".rstrip())
    return [*lines, *tail_lines(found)]


def tail_lines(found: Mapping[str, Any]) -> list[str]:
    """What stands under every set's table: who moved, who is not in it, and the revisions."""
    lines = [f"  {voter}: asked again, p moved by up to {moved}" for voter, moved in found.get("repeat_shift", {}).items()]
    if gone := found["never_in"]:
        lines.append(
            f"  {gone} labelled {'row is' if gone == 1 else 'rows are'} not in this set: a recorded Laya checkpoint trained on them"
        )
    if other := found.get("other_inputs"):
        lines.append("  collected on other inputs, collect again: " + " · ".join(other))
    if waiting := found.get("unfinished"):
        lines.append("  not finished: " + " · ".join(f"{voter} {rows}" for voter, rows in waiting.items()))
    lines += [f"  {voter}: {revision}" for voter, revision in found.get("revisions", {}).items()]
    return lines


RANKING_HEAD = (
    """The ranking under each table gives every system a ✅ cut picked on other conversations, over the same deals: the
median count with its exact interval. `to large` is the share of turns that reached its largest voter, and `ms` a turn's
measured request times added up. Differences are per conversation. * marks one in checked turns against served Laya that
holds after Holm over every system. """
    + ADJUSTED
)


def study_report(
    folder: Path,
    config: Mapping[str, Any],
    *,
    private: bool = False,
    cut: float | None = None,
    as_json: bool = False,
    ranked: bool = True,
    near: bool = True,
) -> None:
    """`near` False ranks without the rows near a voter's training (THE RANKING of the module note)."""
    sets = decisions.datasets(private, False, config["datasets"])
    if as_json:
        report(folder, config, sets, cut, ranked, near)
        return
    print("Per 100 turns with exact 95% intervals. `false` and `missed` are ⚠️ at the ⚠️ cut.")
    print("A fitted stack's turns: the median, lowest and highest count over deals of whole conversations. Its AUC, PR AUC,")
    print("false and missed are from row folds, which can split a conversation.")
    if ranked:
        print(RANKING_HEAD)
    for name, found in scored(folder, config, sets, cut, ranked, near).items():
        print("\n".join(table_lines(name, found)))
        for voter, asked in found["questions"].items():
            print("\n".join(question_bank.lines(voter, asked)))
        if board := found.get("ranking"):
            print("\n".join(ranking_lines(board)))
