"""The decision study's one final test: its frozen finalists on the blind study's drawn turns, once.

    laya-lab study final score --sha256 <digest>                   # ask every frozen voter, keep the answers
    laya-lab study final judge --sha256 <digest>                   # read the blind grades and print the test
    laya-lab study final judge --sha256 <digest> --stopped-early   # the operator stopped before the last turn

THE FROZEN FILE (`decision_shadow.py`: THE FINALISTS) says who is asked what, at which cut, and in its `test` block how
the answers are judged. Its sha256 is typed, never kept in the code: another file is refused. The file is the authority
on the test. What is read from it: the draw and that file's own digest, the miss limit, the baseline, the family of
comparisons in its order, and the sentence for each outcome (`checked_test`). The rest of `test` is prose this module
carries out.

TWO PARTS, so that nothing is known of a grade while a model still answers.
- `score` reads the frozen file and the draw file, which never held a verdict. The operator log, where the grades are, it
  never opens: the draw is checked against the digest in the frozen file and not against the log's record. It asks one
  voter at a time, behind the gpu guard, and closes it before the next. A voter that answers with another identity than
  the frozen one stops it there. A killed run goes on where it stopped (`decisions.collect_job`). It prints how many turns
  were answered, never an answer.
- `judge` asks no model. It reads the answers `score` kept, holds them to the frozen identities once more, and reads the
  blind grades.

THE STATES are built as the development rows' were: the closing alone, through `open_work_data.raw_state` at the file's
question version. A turn judged at an older version has its closing in the draw file, and is fitted from there.

ONCE. The first judging writes `judged.json` before it prints: when, on which digest, on how many grades, and every
figure. A later one prints those same figures and says it is not the first, whatever was graded or undone in between. So
a study stopped early is judged as it was then, for good.

WHAT IS PRINTED beside the test decides nothing: the same table without the turns that set the baseline's temperature,
without those that share a conversation with a training row of a voter, and the AUCs of NEEDS YOU and of RUNNING.

Everything is in `<laya store>/evals/decisions/final-<id>-<first 12 of the digest>/`, private. No key, text or
conversation is written there or printed.
"""

from __future__ import annotations

import argparse
import functools
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from laya_lab import data, decision_report, decision_shadow, decision_stats, decisions, infer, kev_server
from laya_lab import decision_voters as voters
from laya_lab import open_work_data as source
from laya_bridge import files, review_data, rows, study
from tldrack import open_work

REFUSED = 3
DIGEST = re.compile(r"[0-9a-f]{64}")
#: The name a voter hears for these rows. It is no public set, so a voter that refuses private rows refuses them.
DATASET = "drawn"
JUDGED_FILE = "judged.json"
JUDGED_CAP = 4 * 1024 * 1024
#: What the frozen file states of a difference's interval, and the level Holm's adjusted p is held to.
RESAMPLES, SEED = 2000, 20261222
ALPHA = 0.05
#: The sentences `test.said` must have, one per outcome.
OUTCOMES = ("nothing_inside", "nobody_but_laya_live", "a_winner_without_holm", "a_winner_not_proven", "under_59_open")
OPEN_GRADES, FINISHED_GRADES = ("you", "running"), ("done", "read")

#: Each voter's answers about the same turns, by question, as its replies had them.
Replies = Mapping[str, decision_report.Columns]
Say = Callable[[str], None]


def _need(ok: object, what: str) -> None:
    if not ok:
        raise ValueError(what)


def _read(path: Path, cap: int) -> bytes:
    raw = files.read_capped(path, cap)
    if raw is None:
        raise ValueError(f"there is no {path.name} in the laya store")
    return raw


# ── what was frozen ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Trial:
    """The frozen finalists, their test, and the drawn turns as they are asked."""

    digest: str
    frozen: decision_shadow.Frozen
    test: Mapping[str, Any]
    #: In the draw's order.
    turns: tuple[study.Turn, ...]
    #: The same turns as a voter reads them. A row's label holds False: nobody has read a grade here.
    rows: decisions.PrivateRows
    folder: Path

    @property
    def limit(self) -> float:
        return float(self.test["win_rule"]["miss_limit"])

    @property
    def baseline(self) -> decision_shadow.Finalist:
        return next(f for f in self.frozen.finalists if f.name == self.test["comparisons"]["baseline"])

    @property
    def family(self) -> list[str]:
        return list(self.test["comparisons"]["order"])


def checked_test(payload: Any, frozen: decision_shadow.Frozen) -> Mapping[str, Any]:
    """The file's `test`, holding all that is read from it."""
    test = payload.get("test")
    if not isinstance(test, dict) or not all(
        isinstance(test.get(key), dict) for key in ("turns", "win_rule", "comparisons", "said")
    ):
        raise ValueError("the frozen file states no test")
    turns, rule, compared, said = (test[key] for key in ("turns", "win_rule", "comparisons", "said"))
    _need(isinstance(turns.get("draw"), str) and study.DRAW_ID.fullmatch(turns["draw"]), "the frozen test names no draw")
    _need(
        isinstance(turns.get("draw_sha256"), str) and DIGEST.fullmatch(turns["draw_sha256"]),
        "the frozen test does not say which draw file it is about",
    )
    _need(files.is_p(rule.get("miss_limit")), "the frozen test has no miss limit")
    order = compared.get("order")
    _need(
        isinstance(order, list) and [compared.get("baseline"), *order] == [finalist.name for finalist in frozen.finalists],
        "the frozen test's order is not the finalists' own, the baseline first",
    )
    _need(all(isinstance(said.get(key), str) for key in OUTCOMES), "the frozen test has no sentence for some outcome")
    return test


def state_of(turn: study.Turn, version: int) -> tuple[str, dict[str, Any]]:
    """`(the state a voter reads, its raw state)` (THE STATES of the module note)."""
    raw = {"hand_off": turn.read["reply"] if turn.read else open_work.split_state(turn.text, turn.version).reply}
    return source.raw_state(raw, version), raw


def drawn_turns(base: Path, test: Mapping[str, Any]) -> tuple[study.Turn, ...]:
    """The draw's turns, from the very file the test was frozen on. The operator log is not opened (TWO PARTS)."""
    path = study.draw_path(base, test["turns"]["draw"])
    raw = _read(path, study.DRAW_CAP_BYTES)
    _need(study.digest_of(raw) == test["turns"]["draw_sha256"], f"{path.name} is not the draw the test was frozen on")
    payload = study.parse_draw(raw)
    if payload is None or payload["surface"] != decision_shadow.SURFACE:
        raise ValueError(f"{path.name} does not read as a draw")
    return tuple(study.Turn(**{**turn, "draw": payload["id"], "also": tuple(turn["also"])}) for turn in payload["turns"])


def open_trial(base: Path, digest: str, chosen: str = decision_shadow.DEFAULT_ID) -> Trial:
    """Everything both parts read, refused unless the finalists file is the one `digest` names."""
    _need(DIGEST.fullmatch(digest), "--sha256 is the frozen file's whole digest, 64 lower-case hex digits")
    path = decision_shadow.finalists_path(base, chosen)
    raw = _read(path, decision_shadow.FILE_CAP)
    _need(study.digest_of(raw) == digest, f"{path.name} is not the file --sha256 names: nothing was read from it")
    payload = files.loads(raw)
    frozen = decision_shadow.parse_finalists(payload)
    _need(frozen.id == chosen, f"{path.name} names itself {frozen.id}")
    version = frozen.question_version
    spec = open_work.STATE_SPECS.get(version)
    _need(
        spec is not None and not (spec.request_chars or spec.facts),
        f"question version {version} reads more than a closing, and the test is on the closing alone",
    )
    test = checked_test(payload, frozen)
    turns = drawn_turns(base, test)
    built = [state_of(turn, version) for turn in turns]
    listed = [(turn.key, state, False) for turn, (state, _raw) in zip(turns, built, strict=True)]
    talks = [decisions.Turn(None, None, turn.conversation) for turn in turns]
    folder = path.parent / f"final-{chosen}-{digest[:12]}"
    return Trial(digest, frozen, test, turns, decisions.PrivateRows(listed, [raw for _state, raw in built], talks), folder)


# ── the first part: the answers ───────────────────────────────────────────────


def job_of(voter: decision_shadow.FrozenVoter) -> decisions.Job:
    return decisions.Job(voter.name, DATASET, "asked", 1, voter.asked, decisions.KINDS[voter.entry["kind"]])


def require_frozen(voter: decision_shadow.FrozenVoter, found: Mapping[str, Any]) -> None:
    """ValueError, with the voter's name, unless what answers is what was frozen."""
    try:
        voter.require_same(found)
    except ValueError as error:
        raise ValueError(f"{voter.name}: {error}") from None


def kept_answers(trial: Trial, voter: decision_shadow.FrozenVoter) -> decision_report.Columns | int:
    """What the voter answered, by question, or how many turns when that is not all of them. Refuses answers to other
    turns or questions, or of another identity."""
    job = job_of(voter)
    header = decisions.read_sheet(trial.folder / job.file).header
    if header is not None:
        require_frozen(voter, header)
    found = decision_report.read_answers(trial.folder, job, trial.rows)
    return found if isinstance(found, int) else found.columns


def score(trial: Trial, base: Path, say: Say = print) -> None:
    """Asks each frozen voter what it has not answered yet (TWO PARTS of the module note). Raises at the first voter that
    is not the frozen one."""
    data.make_private_dirs(trial.folder)
    commit = decisions.code_commit()
    for voter in trial.frozen.voters:
        asked = 0
        if isinstance(kept_answers(trial, voter), int):
            try:
                # The frozen device, by name: `auto` could land on another one.
                client = voters.voter_of(voter.entry, device=voter.identity["device"], base=base)
                try:
                    require_frozen(voter, client.identity(DATASET, voter.questions))
                    held = functools.partial(voter.identity.__getitem__, "revision")
                    asked = decisions.collect_job(client, job_of(voter), trial.rows, trial.folder, commit, held)
                finally:
                    client.close()
            finally:
                infer.release_slots()
        say(f"[laya-lab] study final score: {voter.name}: {len(trial.rows)} turns answered, {asked} asked now")


# ── the second part: the grades ───────────────────────────────────────────────


def blind_grades(trial: Trial, base: Path) -> list[str | None]:
    """The operator's grade of each drawn turn: done · read · running · you, `skip`, or None for one not graded yet."""
    draw = trial.test["turns"]["draw"]
    _need(draw in source.require_study(base, decision_shadow.SURFACE).draws, f"draw {draw} is given up")
    given = source.operator_fold(base, decision_shadow.SURFACE).studies

    def grade(turn: study.Turn) -> str | None:
        row = given.get(turn.key)
        if row is None or row["draw"] != draw:
            return None
        return review_data.grade_of(row) if "open" in row else "skip"

    return [grade(turn) for turn in trial.turns]


def taken(replies: Replies, index: Sequence[int]) -> Replies:
    return {name: {q: [ps[i] for i in index] for q, ps in columns.items()} for name, columns in replies.items()}


@dataclass(frozen=True)
class Board:
    """Every finalist on some of the graded turns, drawn at its frozen cut."""

    systems: Mapping[str, decision_stats.Rows]
    verdicts: Mapping[str, Mapping[str, Any]]


def board_of(trial: Trial, replies: Replies, grades: Sequence[str | None], index: Sequence[int]) -> Board:
    """The win rule's reading of the turns at `index`, all of them graded."""
    said = taken(replies, index)
    expected = [grades[i] in OPEN_GRADES for i in index]
    needs = [grades[i] == "you" for i in index]
    # A turn of no known conversation is one of its own.
    talks = [trial.turns[i].conversation or f"turn {i}" for i in index]
    systems = {
        finalist.name: decision_stats.Rows(decision_shadow.answers_of(finalist, said), expected, needs, talks).at(finalist.cut)
        for finalist in trial.frozen.finalists
    }
    served = systems[trial.baseline.name]
    verdicts = {name: decision_stats.skip_verdict(system, trial.limit, served) for name, system in systems.items()}
    return Board(systems, verdicts)


def comparisons(trial: Trial, board: Board) -> dict[str, dict[str, Any]]:
    """Each of the family against the baseline, in the frozen order: `misses` and `checked`, with Holm over the p of
    `checked`. A tie goes by that order, because `holm_p` ranks them by a stable sort."""
    marks = {name: [float(checked) for checked in system.checked()] for name, system in board.systems.items()}
    base = trial.baseline.name
    rates = decision_stats.PairedRates(board.systems[base], resamples=RESAMPLES, seed=SEED)
    found = {name: rates(marks[name], marks[base]) for name in trial.family}
    adjusted = decision_stats.holm_p([each["checked"]["p"] for each in found.values()])
    for each, p in zip(found.values(), adjusted, strict=True):
        each["checked"] |= {"p_holm": p, "holds": p < ALPHA}
    return found


def outcome(trial: Trial, board: Board, compared: Mapping[str, Mapping[str, Any]]) -> tuple[str | None, list[str]]:
    """`(the winner, the frozen sentences for it)`. The finalists' own order breaks a last tie: the baseline is first."""
    said = trial.test["said"]
    winner = decision_stats.winner(board.verdicts)
    opened = board.verdicts[trial.baseline.name]["misses"]["n"]
    lines = [said["under_59_open"]] if opened < decision_stats.turns_to_prove(trial.limit) else []
    if winner is None:
        return None, [*lines, said["nothing_inside"]]
    if winner == trial.baseline.name:
        lines.append(said["nobody_but_laya_live"])
    elif not compared[winner]["checked"]["holds"]:
        lines.append(said["a_winner_without_holm"])
    return winner, lines if board.verdicts[winner]["proven"] else [*lines, said["a_winner_not_proven"]]


def aucs(replies: Replies, board: Board, grades: Sequence[str]) -> dict[str, dict[str, Any]]:
    """How well each finalist, and each question of each voter, parts NEEDS YOU and RUNNING from no work left. `replies`
    are about the board's turns."""
    systems = {name: system.probabilities for name, system in board.systems.items()}
    columns: dict[str, Sequence[float]] = {**systems, **decision_report.open_columns(replies)}
    talks = next(iter(board.systems.values())).groups

    def against(ps: Sequence[float], half: str) -> dict[str, float | None] | None:
        kept = [i for i, grade in enumerate(grades) if grade == half or grade in FINISHED_GRADES]
        opened = [grades[i] == half for i in kept]
        groups = [talks[i] for i in kept]
        return decision_stats.auc_interval([[ps[i] for i in kept]], opened, groups, resamples=RESAMPLES, seed=SEED)

    return {name: {half: against(ps, half) for half in OPEN_GRADES} for name, ps in columns.items()}


def set_temperature(trial: Trial, base: Path) -> frozenset[int]:
    """The drawn turns that set the temperature of the baseline's voters, under any key the turn goes by."""
    found: set[int] = set()
    for voter in trial.frozen.voters:
        if voter.name not in trial.baseline.voters:
            continue
        record = voters.trained_on(voter.entry, voter.identity["revision"], base)
        if record is None or record.calibrated is None:
            raise ValueError(f"nobody knows which turns set {voter.name}'s temperature")
        found |= decision_report.rows_in(trial.rows, record.calibrated)
        found |= {i for i, turn in enumerate(trial.turns) if not record.calibrated.isdisjoint(turn.keys)}
    return frozenset(found)


def near_training(trial: Trial, base: Path) -> frozenset[int]:
    """The drawn turns that share a conversation with a training row of any voter, as far as the session ledger knows."""
    trained: set[str] = set()
    for voter in trial.frozen.voters:
        record = voters.trained_on(voter.entry, voter.identity["revision"], base)
        if record is None:
            raise ValueError(f"{voter.name} has no training record")
        trained |= record.trained
    sessions = source.ledger_sessions()
    talks = {sessions[key] for key in trained & sessions.keys()}
    return frozenset(
        i
        for i, turn in enumerate(trial.turns)
        if not talks.isdisjoint({turn.conversation, *(sessions.get(key) for key in turn.keys)} - {None})
    )


#: The tables beside the main one: what each leaves out, and which turns those are.
EXTRAS: tuple[tuple[str, Callable[[Trial, Path], frozenset[int]]], ...] = (
    ("without the turns that set the baseline's temperature", set_temperature),
    ("without the turns that share a conversation with a training row of a voter", near_training),
)


def extra_tables(
    trial: Trial, base: Path, replies: Replies, grades: Sequence[str | None], index: Sequence[int]
) -> list[dict[str, Any]]:
    """The same systems on fewer turns. One whose turns cannot be known says why: it decides nothing, so it stops nothing."""
    out: list[dict[str, Any]] = []
    for about, turns_of in EXTRAS:
        try:
            gone = turns_of(trial, base)
        except (OSError, ValueError, SystemExit, files.SourceError) as error:  # SystemExit: a checkpoint's folder is gone
            out.append({"about": about, "why": infer.why_line(error)})
            continue
        kept = [i for i in index if i not in gone]
        out.append(
            {"about": about, "left_out": len(index) - len(kept), "systems": board_of(trial, replies, grades, kept).verdicts}
        )
    return out


def figures(trial: Trial, base: Path, grades: Sequence[str | None]) -> dict[str, Any]:
    """The whole test over `grades`: counts and rates, never a key."""
    replies: dict[str, decision_report.Columns] = {}
    for voter in trial.frozen.voters:
        found = kept_answers(trial, voter)
        if isinstance(found, int):
            raise ValueError(f"{voter.name} answered {found} of {len(trial.rows)} turns: run `laya-lab study final score` first")
        replies[voter.name] = found
    index = [i for i, grade in enumerate(grades) if grade is not None and grade != "skip"]
    graded = [str(grades[i]) for i in index]
    missing = [i for i, grade in enumerate(grades) if grade is None]
    last = max((i for i, grade in enumerate(grades) if grade is not None), default=-1)
    board = board_of(trial, replies, grades, index)
    compared = comparisons(trial, board)
    winner, said = outcome(trial, board, compared)
    return {
        "counts": {
            "drawn": len(grades),
            "graded": len(index),
            "skipped": grades.count("skip"),
            "missing": len(missing),
            # A study stopped early is the first turns of the draw only while none of those was passed over.
            "missing_before_last": sum(i < last for i in missing),
            **{grade: graded.count(grade) for grade in (*OPEN_GRADES, *FINISHED_GRADES)},
            "conversations": len({*board.systems[trial.baseline.name].groups}),
        },
        "systems": board.verdicts,
        "winner": winner,
        "said": said,
        "comparisons": compared,
        "auc": aucs(taken(replies, index), board, graded),
        "extra": extra_tables(trial, base, replies, grades, index),
    }


def judge(trial: Trial, base: Path, *, stopped_early: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """`judged.json` after this run: `{digest, runs, figures}`. The figures are the first run's (ONCE of the module note)."""
    _need(trial.folder.is_dir(), "nothing is scored yet: run `laya-lab study final score` first")
    path = trial.folder / JUDGED_FILE
    with decisions.run_lock(trial.folder):
        raw = files.read_capped(path, JUDGED_CAP)
        if raw is not None:
            kept = files.loads(raw)
            _need(isinstance(kept, dict) and kept.get("digest") == trial.digest, f"{JUDGED_FILE} is not this file's")
        else:
            grades = blind_grades(trial, base)
            missing = grades.count(None)
            _need(
                stopped_early or not missing,
                f"{missing} of {len(grades)} drawn turns are neither graded nor skipped. The test is run once: grade them, "
                "or say --stopped-early if the operator stopped there",
            )
            kept = {"digest": trial.digest, "runs": [], "figures": figures(trial, base, grades)}
        counts = kept["figures"]["counts"]
        kept["runs"].append({"at": rows.utc_stamp(now), "digest": trial.digest, "grades": counts["graded"]})
        # Before anything is printed: nobody sees a figure the record does not have.
        data.atomic_write_text(path, json.dumps(kept, indent=2, allow_nan=False) + "\n")
    return kept


# ── what is printed ───────────────────────────────────────────────────────────


def reading(verdict: Mapping[str, Any]) -> str:
    if not verdict["misses"]["n"]:
        return "not measured: no open turn"
    if verdict["inside_limit"]:
        return "inside, proven" if verdict["proven"] else "inside, not proven"
    over = ["over the limit"] if 100 * verdict["misses"]["count"] / verdict["misses"]["n"] > verdict["limit"] else []
    return " and ".join([*over, *([] if verdict["needs_inside"] else ["more NEEDS YOU misses than the baseline"])])


def table_lines(systems: Mapping[str, Mapping[str, Any]]) -> list[str]:
    cells = [("", "misses", "at most", "NEEDS YOU misses", "finished turns checked", "")]
    for name, verdict in systems.items():
        shares = [decision_report.share_text(verdict[key]) for key in ("misses", "needs_misses", "checked")]
        upper = "-" if verdict["miss_upper"] is None else f"{verdict['miss_upper']:.1f}"
        cells.append((name, shares[0], upper, shares[1], shares[2], reading(verdict)))
    widths = [max(map(len, column)) for column in zip(*cells, strict=True)]
    return ["  " + "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip() for row in cells]


def comparison_lines(trial: Trial, compared: Mapping[str, Mapping[str, Any]]) -> list[str]:
    lines = []
    for name in trial.family:
        checked, misses = compared[name]["checked"], compared[name]["misses"]
        held = "holds" if checked["holds"] else "does not hold"
        lines.append(
            f"  {name}: checked {decision_report.change_text(checked)}, p {checked['p']:.3g}, {checked['p_holm']:.3g} after Holm: "
            f"{held} · misses {decision_report.change_text(misses)}, p {misses['p']:.3g} unadjusted"
        )
    return lines


def auc_text(found: Mapping[str, Any] | None) -> str:
    if found is None:
        return "-"
    return f"{found['value']:.3f}" + ("" if found["lo"] is None else f" ({found['lo']:.3f} to {found['hi']:.3f})")


def judged_lines(trial: Trial, kept: Mapping[str, Any]) -> list[str]:
    """The test as text. The first run and a later one differ in the line that says which it is, and in nothing else."""
    found, runs = kept["figures"], kept["runs"]
    counts, base = found["counts"], trial.baseline.name
    first = f"judged {runs[0]['at']}, on {runs[0]['grades']} grades"
    lines = [
        f"[laya-lab] study final judge · finalists-{trial.frozen.id}, frozen {trial.frozen.frozen_at} · sha256 {trial.digest}"
    ]
    if len(runs) > 1:
        which = "a second run" if len(runs) == 2 else f"run {len(runs)}"
        lines.append(f"  This is {which}: nothing was judged again. The figures are the first run's, {first}.")
    else:
        lines.append(f"  The first run: {first}. It is on record, and a later one prints these same figures.")
    lines.append(
        f"  {counts['drawn']} drawn · {counts['graded']} graded: {counts['you']} NEEDS YOU, {counts['running']} RUNNING, "
        f"{counts['done']} DONE, {counts['read']} READ · {counts['skipped']} skipped and left out · "
        f"{counts['conversations']} conversations"
    )
    if counts["missing"]:
        gaps = counts["missing_before_last"]
        order = f"{gaps} of them before the last graded one, so this is not the draw's first turns" if gaps else "the draw's last"
        lines.append(f"  STOPPED EARLY: {counts['missing']} turns are not graded, {order}.")
    winner = found["winner"]
    lines += [
        "",
        *(f"  {said}" for said in found["said"]),
        "  No winner." if winner is None else f"  Winner by the rule: {winner}.",
        "",
        f"  Per 100, with exact 95% intervals. Inside: at most {100 * trial.limit:g} misses per 100 open turns, and no more NEEDS YOU",
        f"  misses than {base}. Proven: also the one-sided 95% bound (at most) is no higher. It is not adjusted for there being",
        f"  {len(found['systems'])} systems.",
        "",
        *table_lines(found["systems"]),
        "",
        f"  Against {base}, per 100: whole conversations redrawn for the interval, the exact sign-flip test by conversation",
        f"  for p. Holm is over the {len(trial.family)} p of finished turns checked; every other p is unadjusted.",
        *comparison_lines(trial, found["comparisons"]),
    ]
    chosen = trial.test.get("chosen_after_seeing_graded_turns")
    if isinstance(chosen, dict) and chosen:
        lines += ["", "  Chosen after seeing graded turns:", *(f"  {name}: {why}" for name, why in chosen.items())]
    for extra in found["extra"]:
        lines += ["", f"  EXTRA, decides nothing: the same table {extra['about']}."]
        if "why" in extra:
            lines.append(f"  No table: {extra['why']}.")
        elif extra["left_out"]:
            lines += [f"  {extra['left_out']} graded turns left out.", *table_lines(extra["systems"])]
        else:
            lines.append("  No graded turn is one of them: it is the table above.")
    lines += ["", "  EXTRA, decides nothing: the AUC against turns with no work left, unadjusted.", "  NEEDS YOU · RUNNING"]
    lines += [f"  {name}: {auc_text(each['you'])} · {auc_text(each['running'])}" for name, each in found["auc"].items()]
    return lines


# ── the command ───────────────────────────────────────────────────────────────


def command(args: argparse.Namespace, base: Path) -> int:
    """`laya-lab study final score | judge`: 0 done · 3 refused or stopped, with the reason · 75 the gpu slot is held."""
    try:
        trial = open_trial(base, args.sha256, args.id)
        if args.part == "score":
            _need(not args.stopped_early, "--stopped-early is for judge: score asks about every drawn turn")
            score(trial, base)
        else:
            print("\n".join(judged_lines(trial, judge(trial, base, stopped_early=args.stopped_early))))
    except (kev_server.KevError, OSError, ValueError, files.SourceError) as error:
        print(f"[laya-lab] study final {args.part}: {infer.why_line(error)}")
        return error.code if isinstance(error, kev_server.KevError) else REFUSED
    return 0
