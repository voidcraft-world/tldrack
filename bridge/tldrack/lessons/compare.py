"""Do lessons help? The steps that were given one against the steps that went without, by a rule written before any result.

This text is the protocol. It was written before the comparison was run on a real store. To change a rule after a result was
seen is to choose the result, so a change here needs a reason that is not one.

WHO. The change steps of one repository with the arm `given` or `held_out`, each counted in the arm it was assigned, whether
or not its worker read the brief, the lesson was retired since, or the lesson became code. A step counts once it is closed.

FROM WHEN. Arms were stored some time before a brief could show a lesson, and a step of that time reads `given` though its
worker saw nothing. So the comparison starts at the moment a brief first showed one (the earliest `read_at` of the rack), and
takes the steps assigned from then on, in both arms alike. The step that was read first was assigned before that moment and is
left out: a worker that is still running can read its brief again under newer code, so its early `read_at` proves nothing
about the steps assigned after it. That moment never moves, because every later read is later.

THE MAIN OUTCOME is the share that finished `clean` by `outcome.py`. A step whose outcome is `unknown`, and one that was
abandoned, is on neither side: it is shown in its arm and left out of the share. A lesson that changed how many steps end so
would bias the share, which is why both numbers stand beside it. A step with a known outcome is called counted here.

BESIDE IT, WITH NO CLAIM: questions, the time from the first spawn to the merge, steps with a failing check among those whose
repository reports checks, and reports that a lesson was wrong. No interval, no difference, and no word on them.

HOW MANY STEPS. Fixed once, when HELD_OUT_FIRST held-out steps are counted, from the share of those that were clean: as many
counted steps, both arms together, as show a difference of 20 points either way with 95% certainty and 80% power, one in three
held out. The spread is the largest of that share and the two shares 20 points from it, so a share near 0 or 1 cannot make the
number small. It is never less than the steps counted by then. The number for 10 points is said beside it and decides nothing.
It is stored and never changes: a later look at a changed record cannot move it.

WHAT IT MAY SAY.
  - Before that number: counts, and that there are not enough steps yet. No share, no difference and no interval, because a
    reader who looks each week and stops at a good one finds an effect that is not there.
  - At that number, once: the difference with its 95% interval, on the steps that finished up to it, in the order they closed,
    and on none after. It is stored with its words and never made again. What finishes later is only a number beside it.
  - An effect is claimed when that interval excludes zero, and in no other case. An interval with zero in it is said to show no
    effect, not that there is none.
  - When what is missing takes more than REACH_WEEKS at the current pace: that the number is out of reach, and counts. It is a
    forecast and ends nothing. If the number is reached all the same, the result is given.

THE INTERVAL is Newcombe's, made from the Wilson interval of each share. It holds its level at these sizes, where the textbook
one does not.

THE SECOND INTERVAL draws whole runs again, because the steps of one run are alike: one plan, one lead, one week. It decides
nothing. When the first excludes zero and this one does not, the words say that a few runs may carry the effect. It is
not made from fewer than RUNS_LEAST runs, nor when many draws have an empty arm, as when one run holds most of the steps.

THE SAME STORE GIVES THE SAME WORDS. Nothing here reads a clock: the pace is that of the last PACE_WEEKS up to the newest
counted step, and the draws have a fixed seed.

WHO STORES. `compare` only selects, and works on a snapshot (`evidence.open_snapshot`). `look` is for the operator's read of the
comparison, and that read is where the number and the result are fixed: nothing else runs when a step closes, and a timer or a
press would be one more thing that could be left undone. So that GET writes, at most twice for a repository in its whole life:
one row, then its result. Any other look only reads, and two at once store one row. When the write fails, `look` raises and says
nothing, so no result is ever shown that is not stored. Neither function is asked by a lead or a worker: owned by `assign.py` —
see the note there.

WHAT IS STORED IS THE SAME WHOEVER LOOKED, AND WHENEVER. The number comes from the steps up to the last of the first held-out
ones, the result from the steps up to that number. How many finished `later` is of the moment, so it is counted at each look and
never stored.
"""

from __future__ import annotations

import json
import math
import random
import sqlite3
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import NormalDist, median
from typing import Any, NamedTuple, TypedDict, cast

from tldrack.findings import compact_json
from tldrack.lead.close import merge_proof
from tldrack.lessons import outcome
from tldrack.lessons.assign import HELD_OUT_OF
from tldrack.lessons.evidence import select
from tldrack.lessons.wire import LESSON_COMPARISON_STATES
from tldrack.rack_db import RackDb

GIVEN, HELD_OUT = ARMS = ("given", "held_out")
ABANDONED, OPEN = "abandoned", "open"

#: The number of steps is fixed when this many held-out steps are counted.
HELD_OUT_FIRST = 30
#: The differences, as shares: the one the number of steps is for, and the smaller one it is said beside.
DIFFERENCE, SMALLER = 0.20, 0.10
CERTAINTY, POWER = 0.95, 0.80
#: The most weeks the missing steps may take.
REACH_WEEKS = 26
PACE_WEEKS = 4
WEEK = 7 * 24 * 3600.0
#: Whole runs drawn again: how often, from at least how many, and the most draws with an empty arm, as a share.
DRAWS, RUNS_LEAST, EMPTY_DRAWS_MOST = 2000, 10, 0.05
SEED = 20261223

#: What a comparison is at: no brief has shown a lesson, too few steps, the number is out of reach, or it was reached.
NOT_STARTED, TOO_FEW, OUT_OF_REACH, REACHED = STATES = LESSON_COMPARISON_STATES


class Arm(TypedDict):
    """One arm's steps, by how they ended, and what is shown beside with no claim."""

    steps: int
    clean: int
    corrected: int
    unknown: int
    abandoned: int
    #: Not closed yet, or open again. 0 in a result, which has only steps that ended.
    open: int
    #: Asked by its closed steps.
    questions: int
    #: The median of its merged steps, None with none.
    hours_to_merge: float | None
    #: Its closed steps with a failing check, of those whose checks were seen at all.
    failing: int
    checked: int
    #: Reports that a lesson was wrong. None for `held_out`, which has none to report.
    wrong: int | None


class Target(TypedDict):
    """Fixed once. `steps` is for 20 points and decides; `steps_smaller` is for 10 and does not."""

    steps: int
    steps_smaller: int
    #: The held-out steps it was made from, and how many of them were clean.
    held_out: int
    held_out_clean: int
    #: When the last of them closed.
    at: float


class ByRuns(TypedDict):
    runs: int
    low: float | None
    high: float | None


class Result(TypedDict):
    """Shares from -1 to 1, `given` less `held_out`. All None when an arm has no counted step."""

    difference: float | None
    low: float | None
    high: float | None
    by_runs: ByRuns


class Report(TypedDict):
    repository: str
    state: str
    #: The whole answer in plain words. A reader adds no arithmetic of its own.
    words: str
    since: int | None
    arms: dict[str, Arm]
    #: Steps with a known outcome, both arms together, and how many of them the target needs.
    counted: int
    target: Target | None
    #: About how many weeks the missing steps take at the current pace.
    weeks: int | None
    result: Result | None
    #: Steps of either arm that closed after the result's last one, and are not in it. Counted at each look: 0 as stored.
    later: int


@dataclass(frozen=True)
class Step:
    """One assigned step. `end`: an outcome of `outcome.py`, ABANDONED, or OPEN, which has no `at`."""

    run: str
    step: str
    arm: str
    end: str
    at: float | None = None
    questions: int = 0
    hours: float | None = None
    #: Whether a check failed. None: no check was seen.
    failing: bool | None = None
    wrong: int = 0

    @property
    def counted(self) -> bool:
        return self.end in (outcome.CLEAN, outcome.CORRECTED)


# ── The arithmetic ────────────────────────────────────────────────────────────────────────────────────────────────


def steps_for(spread: float, difference: float) -> int:
    """The steps, both arms together, that show `difference` between two shares of this `spread` (p·(1-p)), two-sided."""
    held_out = 1 / HELD_OUT_OF
    z = NormalDist().inv_cdf((1 + CERTAINTY) / 2) + NormalDist().inv_cdf(POWER)
    return math.ceil(z**2 * spread * (1 / held_out + 1 / (1 - held_out)) / difference**2)


def _needed(share: float, difference: float) -> int:
    near = [p for p in (share, share + difference, share - difference) if 0 <= p <= 1]
    return steps_for(max(p * (1 - p) for p in near), difference)


def target_of(counted: Sequence[Step]) -> Target | None:
    """The target the first HELD_OUT_FIRST held-out steps give, or None before there are as many. `counted` in the order they
    closed."""
    places = [place for place, step in enumerate(counted) if step.arm == HELD_OUT][:HELD_OUT_FIRST]
    if len(places) < HELD_OUT_FIRST:
        return None
    clean = sum(counted[place].end == outcome.CLEAN for place in places)
    share, by_then = clean / HELD_OUT_FIRST, places[-1] + 1
    return Target(
        steps=max(_needed(share, DIFFERENCE), by_then),
        steps_smaller=max(_needed(share, SMALLER), by_then),
        held_out=HELD_OUT_FIRST,
        held_out_clean=clean,
        at=cast(float, counted[places[-1]].at),
    )


class Tally(NamedTuple):
    """The counted steps of some set, by arm."""

    given_clean: int
    given: int
    held_out_clean: int
    held_out: int

    @property
    def difference(self) -> float:
        return self.given_clean / self.given - self.held_out_clean / self.held_out


def tally(counted: Iterable[Step]) -> Tally:
    of = Counter((step.arm, step.end) for step in counted)
    given, held_out = of[GIVEN, outcome.CLEAN], of[HELD_OUT, outcome.CLEAN]
    return Tally(given, given + of[GIVEN, outcome.CORRECTED], held_out, held_out + of[HELD_OUT, outcome.CORRECTED])


def _wilson(clean: int, of: int) -> tuple[float, float]:
    z = NormalDist().inv_cdf((1 + CERTAINTY) / 2)
    share, wide = clean / of, z**2 / of
    middle = (share + wide / 2) / (1 + wide)
    reach = z * math.sqrt(share * (1 - share) / of + wide / (4 * of)) / (1 + wide)
    return middle - reach, middle + reach


def interval(seen: Tally) -> tuple[float, float]:
    """The 95% interval of the difference (Newcombe 1998, method 10). Both arms have a step."""
    given, held_out = seen.given_clean / seen.given, seen.held_out_clean / seen.held_out
    given_low, given_high = _wilson(seen.given_clean, seen.given)
    held_low, held_high = _wilson(seen.held_out_clean, seen.held_out)
    low = seen.difference - math.hypot(given - given_low, held_high - held_out)
    high = seen.difference + math.hypot(given_high - given, held_out - held_low)
    return low, high


def by_runs(counted: Iterable[Step]) -> ByRuns:
    """The 95% interval from drawing whole runs again, or none where the docstring's rule gives none."""
    of_run: dict[str, list[Step]] = {}
    for step in counted:
        of_run.setdefault(step.run, []).append(step)
    runs = [tally(of_run[run]) for run in sorted(of_run)]
    nothing = ByRuns(runs=len(runs), low=None, high=None)
    if len(runs) < RUNS_LEAST:
        return nothing
    draw = random.Random(SEED)
    sums = (Tally(*map(sum, zip(*draw.choices(runs, k=len(runs))))) for _ in range(DRAWS))
    found = sorted(one.difference for one in sums if one.given and one.held_out)
    if len(found) < DRAWS * (1 - EMPTY_DRAWS_MOST):
        return nothing
    tail = int(len(found) * (1 - CERTAINTY) / 2)
    return ByRuns(runs=len(runs), low=found[tail], high=found[-1 - tail])


def result_of(counted: Sequence[Step]) -> Result:
    """What the steps up to the target say. For those alone: `report_of` is the one that knows when."""
    seen, runs = tally(counted), by_runs(counted)
    if not seen.given or not seen.held_out:
        return Result(difference=None, low=None, high=None, by_runs=runs)
    low, high = interval(seen)
    return Result(difference=seen.difference, low=low, high=high, by_runs=runs)


def _weeks(counted: Sequence[Step], since: float, missing: int) -> float:
    """How long `missing` more steps take at the pace of the last PACE_WEEKS. Less than a week of steps is taken as a week."""
    last = cast(float, counted[-1].at)
    recent = sum(cast(float, step.at) > last - PACE_WEEKS * WEEK for step in counted)
    weeks = min(max((last - since) / WEEK, 1), PACE_WEEKS)
    return missing / (recent / weeks)


# ── The report ────────────────────────────────────────────────────────────────────────────────────────────────────


def _arm(steps: Sequence[Step], arm: str) -> Arm:
    own = [step for step in steps if step.arm == arm]
    ends = Counter(step.end for step in own)
    closed = [step for step in own if step.end in outcome.OUTCOMES]
    hours = [step.hours for step in closed if step.hours is not None]
    return Arm(
        steps=len(own),
        clean=ends[outcome.CLEAN],
        corrected=ends[outcome.CORRECTED],
        unknown=ends[outcome.UNKNOWN],
        abandoned=ends[ABANDONED],
        open=ends[OPEN],
        questions=sum(step.questions for step in closed),
        hours_to_merge=round(median(hours), 1) if hours else None,
        failing=sum(step.failing is True for step in closed),
        checked=sum(step.failing is not None for step in closed),
        wrong=sum(step.wrong for step in own) if arm == GIVEN else None,
    )


def report_of(repository: str, since: int | None, steps: Iterable[Step], fixed: Target | None = None) -> Report:
    """What the protocol says of these steps. `fixed`: the target when it is stored. Pure."""
    steps = list(steps)
    ended = sorted((step for step in steps if step.at is not None), key=lambda step: (step.at, step.run, step.step))
    counted = [step for step in ended if step.counted]
    target = fixed or target_of(counted)
    report = Report(
        repository=repository,
        state=NOT_STARTED if since is None else TOO_FEW,
        words="",
        since=since,
        arms={arm: _arm(steps, arm) for arm in ARMS},
        counted=len(counted),
        target=target,
        weeks=None,
        result=None,
        later=0,
    )
    if since is not None and target is not None:
        missing = target["steps"] - len(counted)
        if missing <= 0:
            sample = counted[: target["steps"]]
            upto = ended[: ended.index(sample[-1]) + 1]
            report["state"], report["result"] = REACHED, result_of(sample)
            report["arms"] = {arm: _arm(upto, arm) for arm in ARMS}
            report["counted"], report["later"] = len(sample), _closed(ended) - _closed(upto)
        elif counted:
            weeks = _weeks(counted, since, missing)
            report["weeks"] = math.ceil(weeks)
            report["state"] = OUT_OF_REACH if weeks > REACH_WEEKS else TOO_FEW
    report["words"] = _words(report)
    return report


def _closed(steps: Iterable[Step]) -> int:
    return sum(step.end in outcome.OUTCOMES for step in steps)


def _words(report: Report) -> str:
    if report["state"] == NOT_STARTED:
        return "No worker has read a lesson yet, so there is nothing to compare."
    target, counted = report["target"], report["counted"]
    if target is None:
        held_out = report["arms"][HELD_OUT]
        first = held_out["clean"] + held_out["corrected"]
        return (
            f"Not enough steps yet: {first} of the first {HELD_OUT_FIRST} steps without lessons have a known outcome. "
            "They set how many steps the comparison needs."
        )
    if report["result"] is not None:
        return _result_words(report["result"], report["arms"])
    needs = f"the {target['steps']} steps that a difference of {DIFFERENCE * 100:.0f} points needs"
    have = f"{counted} of {needs} have a known outcome"
    if report["state"] == OUT_OF_REACH:
        return (
            f"Out of reach: {have}, and at the current pace the rest take more than {REACH_WEEKS} weeks. Only counts are shown."
        )
    weeks = report["weeks"]
    when = "" if weeks is None else f" At the current pace the rest take about {weeks} {'week' if weeks == 1 else 'weeks'}."
    return f"Not enough steps yet: {have}.{when}"


def _points(share: float) -> str:
    return f"{share * 100:+.1f}"


def _result_words(result: Result, arms: dict[str, Arm]) -> str:
    difference, low, high = result["difference"], result["low"], result["high"]
    if difference is None or low is None or high is None:
        empty = next(arm for arm in ARMS if not arms[arm]["clean"] + arms[arm]["corrected"])
        who = "with lessons" if empty == GIVEN else "without lessons"
        return f"The number of steps was reached, but no step {who} has a known outcome, so there is nothing to compare."

    def share(arm: str) -> str:
        of = arms[arm]["clean"] + arms[arm]["corrected"]
        return f"{arms[arm]['clean']} of {of} steps ({arms[arm]['clean'] / of:.0%})"

    shown = low > 0 or high < 0
    if not shown:
        verdict = "That shows no effect, which is not proof that there is none."
    elif low > 0:
        verdict = "Lessons helped."
    else:
        verdict = "Lessons did harm."
    return (
        f"With lessons {share(GIVEN)} finished with no correction, without them {share(HELD_OUT)}. "
        f"The difference is {_points(difference)} points, 95% interval {_points(low)} to {_points(high)}. {verdict} "
        f"{_by_runs_words(result['by_runs'], shown)}"
    )


def _by_runs_words(runs: ByRuns, shown: bool) -> str:
    low, high = runs["low"], runs["high"]
    if low is None or high is None:
        those = "1 run" if runs["runs"] == 1 else f"{runs['runs']} runs"
        return f"The steps come from {those}, which is too few or too uneven to say how much a single run matters."
    said = f"Drawing the {runs['runs']} runs again as wholes gives {_points(low)} to {_points(high)}"
    return f"{said}: a few runs may carry the effect." if shown and low <= 0 <= high else f"{said}."


# ── The store ─────────────────────────────────────────────────────────────────────────────────────────────────────


def started_at(conn: sqlite3.Connection) -> int | None:
    """When a brief first showed a lesson, in any repository: from then on the bridge is known to show them."""
    return conn.execute("SELECT MIN(read_at) FROM lesson_assignments").fetchone()[0]


#: The steps the comparison is about. Takes the repository, the start and the two arms.
_ASSIGNED = "FROM lesson_assignments a WHERE a.repository = ? AND a.at >= ? AND a.arm IN (?, ?)"


def read_steps(conn: sqlite3.Connection, run_root: Path, repository: str, since: int) -> list[Step]:
    """The assigned steps of both arms from `since` on, each with how it ended."""
    arms: dict[str, dict[str, str]] = {}
    for row in select(conn, f"SELECT run_id, step_id, arm {_ASSIGNED} ORDER BY seq", repository, since, *ARMS):
        arms.setdefault(row["run_id"], {})[row["step_id"]] = row["arm"]
    reports = "SELECT run_id, step_id, COUNT(*) AS n FROM lesson_entries WHERE run_id IS NOT NULL GROUP BY run_id, step_id"
    wrong = {(row["run_id"], row["step_id"]): row["n"] for row in select(conn, reports)}
    steps = []
    for run_id, own in arms.items():
        record = outcome.read_run(conn, run_root, run_id)
        for step in record.steps:
            if (arm := own.get(step["step_id"])) is not None:
                steps.append(_step(record, step, arm, wrong.get((run_id, step["step_id"]), 0)))
    return steps


def _step(record: outcome.RunRecord, step: dict[str, Any], arm: str, wrong: int) -> Step:
    events = [event for event in record.events if event["step_id"] == step["step_id"]]
    first = {event["kind"]: event["at"] for event in reversed(events)}
    end, at = OPEN, None
    if step["state"] == "closed" and step["closed_at"] is not None:
        end, at = outcome.step_outcome(step, record.events, record.tells).outcome, step["closed_at"]
    elif step["state"] == "abandoned":
        end = ABANDONED
        at = max((event["at"] for event in events if event["kind"] == "abandoned"), default=None)
    spawned, merged = first.get("spawned", step["spawned_at"]), (merge_proof(step) or {}).get("at")
    checks = {event["detail"].get("ci") for event in events if event["kind"] == "ci"} & {"passing", "failing"}
    return Step(
        run=step["run_id"],
        step=step["step_id"],
        arm=arm,
        end=end,
        at=at,
        questions=sum(event["kind"] == "asked" for event in events),
        hours=(merged - spawned) / 3600 if merged is not None and spawned is not None else None,
        failing="failing" in checks if checks else None,
        wrong=wrong,
    )


class _Stored(NamedTuple):
    target: Target | None = None
    result: Report | None = None


def _stored(conn: sqlite3.Connection, repository: str) -> _Stored:
    for row in select(conn, "SELECT target, result FROM lesson_comparisons WHERE repository = ?", repository):
        return _Stored(json.loads(row["target"]), json.loads(row["result"]) if row["result"] else None)
    return _Stored()


def compare(conn: sqlite3.Connection, run_root: Path, repository: str) -> Report:
    """The comparison of one repository as its store has it now. Only selects. `run_root` holds the runs' longer tells. There is
    no start or end to pass: the one who looks does not choose which steps count."""
    since, stored = started_at(conn), _stored(conn, repository)
    if since is None:
        return report_of(repository, None, ())
    if stored.result is None:
        return report_of(repository, since, read_steps(conn, run_root, repository, since), stored.target)
    closed = (
        f"SELECT COUNT(*) {_ASSIGNED} AND EXISTS (SELECT 1 FROM lead_steps s"
        " WHERE s.run_id = a.run_id AND s.step_id = a.step_id AND s.state = 'closed')"
    )
    now = conn.execute(closed, (repository, since, *ARMS)).fetchone()[0]
    in_it = sum(arm["clean"] + arm["corrected"] + arm["unknown"] for arm in stored.result["arms"].values())
    return {**stored.result, "later": max(now - in_it, 0)}


def look(db: RackDb, run_root: Path, repository: str) -> Report:
    """`compare`, for the operator who looks: what this look fixed is stored first, and what is stored is what is said."""
    with db.read() as conn:
        conn.execute("BEGIN")
        stored, report = _stored(conn, repository), compare(conn, run_root, repository)
    target, reached = report["target"], report["state"] == REACHED
    if target is None or (stored.target and (stored.result or not reached)):
        return report
    with db.write() as conn:
        conn.execute(
            "INSERT INTO lesson_comparisons (repository, target) VALUES (?, ?) ON CONFLICT DO NOTHING",
            (repository, compact_json(target)),
        )
        if reached:
            conn.execute(
                "UPDATE lesson_comparisons SET result = ? WHERE repository = ? AND result IS NULL AND target = ?",
                (compact_json({**report, "later": 0}), repository, compact_json(target)),
            )
    with db.read() as conn:
        conn.execute("BEGIN")
        return compare(conn, run_root, repository)
