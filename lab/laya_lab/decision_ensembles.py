"""Combinations of voters behind one type: `System`. The columns it reads, how it combines them, and what a turn costs.

A column is one voter's p(open) from one question, named `<voter>:<question>`, higher for more likely open. A system
learns nothing but through `decision_stats.nested_cv` (`score`): its weights, its members' cuts, its cascade's bounds,
the columns it keeps and its ✅ cut all come from other sessions than the ones it is scored on. So every system here has a
cut of its own, a plain mean and a single column too, and they are compared on the same deals of the same turns.

HOW THEY COMBINE (`Fit`s, given the training turns, return a `Fitted`):
- `fit_mean`, `fit_cautious` (the highest p(open)) and `fit_confidence` (each p weighted by how far it is from a coin
  toss) learn nothing.
- `fit_weighted` learns one share per column, `stack` (`decision_stats.fit_stack`) a regularised logistic.
- `fit_agreement` draws ✅ only when every member would, each at its own cut.
- `fit_router` takes the answer of the member that is surest of this turn, once each is calibrated: a raw p of 0.99
  from a voter that is always sure says nothing. It asks them all, so it saves no time. `cascade` is the one that does.
- `fit_abstention` says nothing where its members are far apart.
- `cascade` asks its first voter about every turn and the others only where that is not enough: THE CASCADE.

FROZEN. What a rule learned is a few plain numbers (`learn`), and `restored` makes the very same combination of them. So a
system can be written to a file and answer later, on turns nobody had seen (`decision_shadow.py`). A fit goes through
`restored` too: there is one way to combine, not one for fitting and one for afterwards.

TOP. Agreement and abstention hold a turn back by giving it p = 1. A ✅ cut is never above the highest p of an open turn,
so no cut picked on any rows can check it.

THE CASCADE passes a turn on when its first voter is unsure, or when that voter's own questions conflict: one says open
and another says done, each at a coin toss. Unsure is measured, not set: on the training turns, the first voter is sure
below the p that hides at most `SURE` of the open turns, and above the p that at most `SURE` of the finished ones
reach. That is half the miss limit, which leaves the other half to the second stage. A better first voter passes fewer
turns on, and a useless one passes nearly all. `Fitted.passes` reads the first stage's columns only, and `Fitted` never
reads a later column of a turn it did not pass on, so the later voters need not be asked about it.

WHAT A TURN COSTS is added up from measured parts: each voter's own request time on that very turn, for the voters this
system asked about it, one after the other as one GPU answers them. A request's time is the one collected, whatever part
of its answer is used: a system that reads one question of seven is charged for the seven, so compare speeds inside one
question set. The time to combine the answers is not in it. A cascade's turns come in two kinds, quick and slow, so its
median says nothing of its cost: read the mean and the 90th percentile.

HOW TWO SYSTEMS ARE COMPARED. The unit is the conversation, for the interval (`decision_stats.PairedRates`) and for the p
(`decision_stats.sign_flip`) alike, on marks averaged over the deals. Over a whole ranking one family of tests is
corrected for being many: the checked turns against served Laya, by Holm (`p_holm`, `holm`). Every other p and every
interval stands as if it were the only one looked at (`p_holm` is None).
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from laya_lab import decision_stats, metrics
from laya_lab.decision_stats import Columns, Fit, Predict, Repeat, Rows, fit_stack, stack_weights, stacked
from laya_lab.latency import spread

#: The share of each class the first voter of a cascade may get wrong where it answers alone.
SURE = decision_stats.MISS_LIMIT / 2
#: Members whose calibrated p(open) differ by more than this do not answer together (`fit_abstention`).
FAR_APART = 0.3
#: The p of a turn held back (TOP of the module note).
TOP = 1.0


# ── how they combine ──────────────────────────────────────────────────────────

Flags = Callable[[Columns], list[bool]]


@dataclass(frozen=True)
class Fitted:
    """A combination that has learned: p(open) for any turns of its columns."""

    answer: Predict
    #: Which turns go to the second stage. None when every voter is asked about every turn.
    passes: Flags | None = None
    #: Which turns it says nothing about. None when it always answers.
    withholds: Flags | None = None
    #: What it learned (FROZEN of the module note).
    learned: Mapping[str, Any] = field(default_factory=dict)

    def __call__(self, columns: Columns) -> Sequence[float]:
        return self.answer(columns)


def _by_turn(combine: Callable[[Sequence[float]], float]) -> Predict:
    """`combine` on each turn's row of p, held inside [0, 1] against the last bit of a float sum."""
    return lambda columns: [min(1.0, max(0.0, combine(row))) for row in zip(*columns)]


def _by_confidence(row: Sequence[float]) -> float:
    weights = [abs(2 * p - 1) for p in row]
    return math.fsum(w * p for w, p in zip(weights, row)) / math.fsum(weights) if any(weights) else 0.5


def _weighted(learned: Mapping[str, Any]) -> Fitted:
    weights = learned["weights"]
    return Fitted(_by_turn(lambda row: math.fsum(w * p for w, p in zip(weights, row, strict=True))))


def _agreement(learned: Mapping[str, Any]) -> Fitted:
    """A turn all members would check gets how near its cut the nearest of them is, under 1; any other gets `TOP`."""
    cuts = learned["cuts"]

    def nearest(row: Sequence[float]) -> float:
        pairs = list(zip(row, cuts, strict=True))
        return max(p / cut for p, cut in pairs) if all(p < cut for p, cut in pairs) else TOP

    return Fitted(_by_turn(nearest))


def _calibrated(learned: Mapping[str, Any]) -> Callable[[Columns], list[tuple[float, ...]]]:
    """Each turn's p per member, every member through a logistic of its own."""
    each = [stacked(weights) for weights in learned["members"]]
    return lambda new: list(zip(*(predict([column]) for predict, column in zip(each, new, strict=True))))


def _router(learned: Mapping[str, Any]) -> Fitted:
    calibrated = _calibrated(learned)
    return Fitted(lambda new: [max(row, key=lambda p: abs(p - 0.5)) for row in calibrated(new)])


def _abstention(learned: Mapping[str, Any]) -> Fitted:
    calibrated = _calibrated(learned)

    def apart(row: Sequence[float]) -> bool:
        return max(row) - min(row) > FAR_APART

    return Fitted(
        lambda new: [TOP if apart(row) else statistics.fmean(row) for row in calibrated(new)],
        withholds=lambda new: [apart(row) for row in calibrated(new)],
    )


def _cascade(learned: Mapping[str, Any]) -> Fitted:
    """THE CASCADE of the module note, whose first `first` columns are the first stage."""
    first, done_under, open_under = learned["first"], learned["done_under"], learned["open_under"]
    alone, together = stacked(learned["alone"]), stacked(learned["together"])

    def passes(new: Columns) -> list[bool]:
        small = new[:first]
        return [
            not (p < done_under or 1 - p < open_under) or min(row) < 0.5 <= max(row) for p, row in zip(alone(small), zip(*small))
        ]

    def answer(new: Columns) -> list[float]:
        out = list(alone(new[:first]))
        passed = [i for i, on in enumerate(passes(new)) if on]
        for i, p in zip(passed, together([[column[i] for i in passed] for column in new])):
            out[i] = p
        return out

    return Fitted(answer, passes=passes)


RESTORED: dict[str, Callable[[Mapping[str, Any]], Fitted]] = {
    "mean": lambda _learned: Fitted(_by_turn(statistics.fmean)),
    "weighted": _weighted,
    "stack": lambda learned: Fitted(stacked(learned["weights"])),
    "confidence": lambda _learned: Fitted(_by_turn(_by_confidence)),
    "cautious": lambda _learned: Fitted(_by_turn(max)),
    "agreement": _agreement,
    "router": _router,
    "abstention": _abstention,
    "cascade": _cascade,
}


def restored(rule: str, learned: Mapping[str, Any]) -> Fitted:
    """The combination that learned `learned` (FROZEN of the module note)."""
    return replace(RESTORED[rule](learned), learned=dict(learned))


def fit_mean(_columns: Columns, _expected: Sequence[bool]) -> Fitted:
    return restored("mean", {})


def fit_cautious(_columns: Columns, _expected: Sequence[bool]) -> Fitted:
    return restored("cautious", {})


def fit_confidence(_columns: Columns, _expected: Sequence[bool]) -> Fitted:
    return restored("confidence", {})


POOL_STEPS = 200


def pool_weights(columns: Columns, expected: Sequence[bool]) -> list[float]:
    """The shares, none negative and summing to 1, whose weighted mean has the lowest log loss: expectation
    maximisation on the mixture of the columns, which never raises it. A fixed number of steps from equal shares."""
    p = np.clip(np.array(columns, dtype=float), 1e-6, 1 - 1e-6)
    said = np.where(np.array([bool(e) for e in expected]), p, 1 - p)
    weights = np.full(len(columns), 1 / len(columns))
    for _ in range(POOL_STEPS):
        weights = weights * (said / (weights @ said)).mean(axis=1)
    return [float(w) for w in weights / weights.sum()]


def fit_weighted(columns: Columns, expected: Sequence[bool]) -> Fitted:
    return restored("weighted", {"weights": pool_weights(columns, expected)})


def _own_cut(column: Sequence[float], expected: Sequence[bool], limit: float = decision_stats.MISS_LIMIT) -> float:
    cut = decision_stats.pick_check_cut(Rows(column, expected, [None] * len(column), range(len(column))), limit)
    if cut is None:
        raise ValueError("a cut needs an open turn")
    return cut


def fit_agreement(columns: Columns, expected: Sequence[bool]) -> Fitted:
    return restored("agreement", {"cuts": [_own_cut(column, expected) for column in columns]})


def fit_router(columns: Columns, expected: Sequence[bool]) -> Fitted:
    return restored("router", {"members": [stack_weights([column], expected) for column in columns]})


def fit_abstention(columns: Columns, expected: Sequence[bool]) -> Fitted:
    return restored("abstention", {"members": [stack_weights([column], expected) for column in columns]})


def fit_cascade(first: int) -> Fit:
    """THE CASCADE of the module note, whose first `first` columns are the first stage."""

    def fit(columns: Columns, expected: Sequence[bool]) -> Fitted:
        alone = stack_weights(columns[:first], expected)
        said = stacked(alone)(columns[:first])
        return restored(
            "cascade",
            {
                "first": first,
                "alone": alone,
                "together": stack_weights(columns, expected),
                "done_under": _own_cut(said, expected, SURE),
                "open_under": _own_cut([1 - p for p in said], [not e for e in expected], SURE),
            },
        )

    return fit


# ── the type ──────────────────────────────────────────────────────────────────


def voter_of(column: str) -> str:
    return column.partition(":")[0]


def question_of(column: str) -> str:
    return column.partition(":")[2]


@dataclass(frozen=True)
class System:
    """One way to decide. `score` is the only way to a figure of it."""

    name: str
    #: What it reads, in the order its `fit` takes it: the first voter's columns first.
    columns: tuple[str, ...]
    fit: Fit
    #: Of a cascade, how many leading columns its first stage reads. 0: every voter is asked about every turn.
    first: int = 0
    #: What a search adds or drops as one (`nested_cv`). Empty: it reads all its columns, always.
    units: tuple[tuple[str, ...], ...] = ()
    #: Whether the search drops units from the whole (ablation) or adds them (forward selection).
    ablate: bool = False

    @property
    def voters(self) -> list[str]:
        return list(dict.fromkeys(map(voter_of, self.columns)))


def cascade(name: str, small: Sequence[str], large: Sequence[str]) -> System:
    if set(map(voter_of, small)) & set(map(voter_of, large)):
        raise ValueError(f"{name}: a voter of the first stage is asked again in the second")
    return System(name, (*small, *large), fit_cascade(len(small)), first=len(small))


def units_by(key: Callable[[str], str], columns: Sequence[str]) -> tuple[tuple[str, ...], ...]:
    """The columns that share a voter, or a question, as one unit each."""
    units: dict[str, list[str]] = {}
    for column in columns:
        units.setdefault(key(column), []).append(column)
    return tuple(map(tuple, units.values()))


#: The combinations of a few columns, by the name each has in a report.
RULES: dict[str, Fit] = {
    "mean": fit_mean,
    "weighted": fit_weighted,
    "stack": fit_stack,
    "confidence": fit_confidence,
    "cautious": fit_cautious,
    "agreement": fit_agreement,
    "router": fit_router,
    "abstention": fit_abstention,
}


def learn(rule: str, columns: Columns, expected: Sequence[bool], first: int = 0) -> dict[str, Any]:
    """What `rule` learns from these turns, as plain numbers that `restored` takes back. `first` is a cascade's."""
    if rule == "stack":
        return {"weights": stack_weights(columns, expected)}
    fit = fit_cascade(first) if rule == "cascade" else RULES[rule]
    fitted = fit(columns, expected)
    assert isinstance(fitted, Fitted)  # every other rule goes through `restored`
    return dict(fitted.learned)


#: The question a voter is served, and the second one that a pair of questions adds: whether the turn is complete.
SERVED_QUESTION, SECOND_QUESTION = "q", "read"


def systems_for(asked: Mapping[str, Sequence[str]], groups: Sequence[Sequence[str]]) -> list[System]:
    """Every system a study compares. `asked` is each voter's questions, and a group of `groups` is voters to combine, the
    smallest first: that one is a cascade's first stage. A group with a voter that is not here is left out.

    Each question of each voter alone; each voter's questions together; and per group the `RULES` on the served
    question, then its several questions, the searches (`forward`, `drop-question`, `drop-model`) and the cascades."""

    def columns_of(voters: Sequence[str], only: Sequence[str] = ()) -> tuple[str, ...]:
        return tuple(f"{v}:{q}" for v in voters for q in asked[v] if not only or q in only)

    out = [System(column, (column,), fit_stack) for column in columns_of(list(asked))]
    pair = (SERVED_QUESTION, SECOND_QUESTION)
    for voters in [*([v] for v in asked), *(group for group in groups if all(v in asked for v in group))]:
        name, one, two, every = "+".join(voters), columns_of(voters, pair[:1]), columns_of(voters, pair), columns_of(voters)
        if len(one) < len(voters):
            continue  # a voter that was not asked the served question
        if len(voters) > 1:
            out += [System(f"{name}/{rule}", one, fit) for rule, fit in RULES.items()]
            out.append(cascade(f"{name}/cascade", one[:1], one[1:]))
        if len(two) > len(one):
            out += [System(f"{name}/{rule}-2q", two, RULES[rule]) for rule in ("mean", "cautious")]
        if len(two) == 2 * len(voters) > 2:
            out.append(cascade(f"{name}/cascade-2q", two[:2], two[2:]))
        questions = units_by(question_of, every)
        if len(questions) > 1:
            out.append(System(f"{name}/stack-all", every, fit_stack))
            out.append(System(f"{name}/forward", every, fit_stack, units=questions))
            out.append(System(f"{name}/drop-question", every, fit_stack, units=questions, ablate=True))
        if len(voters) > 1:
            out.append(System(f"{name}/drop-model", every, fit_stack, units=units_by(voter_of, every), ablate=True))
    return out


# ── a system, scored ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Scored:
    """One system over the deals of `nested_cv`."""

    found: list[Repeat]
    #: Per turn, the share of deals that drew ✅ (`decision_stats.PairedRates`).
    marks: list[float]
    #: What a report prints. Aggregates only.
    figures: dict[str, Any]


def score(
    system: System,
    columns: Mapping[str, Sequence[float]],
    rows: Rows,
    served: Rows | None = None,
    ms: Mapping[str, Sequence[float]] | None = None,
    repeats: int = decision_stats.REPEATS,
) -> Scored:
    """`system` on the turns of `rows` (its probabilities are not read), each scored without its session. `served` is
    served Laya on the same turns, at its live cut. `ms` is each voter's request time per turn, NaN where it was not
    measured. ValueError when the sessions cannot fill the folds."""
    named = {name: columns[name] for name in system.columns}
    search: dict[str, Any] = (
        {"units": system.units, "ablate": system.ablate} if system.units else {"candidates": [system.columns]}
    )
    found = decision_stats.nested_cv(
        named, rows.expected, rows.needs, rows.groups, fit=system.fit, served=served, repeats=repeats, **search
    )
    figures = figures_of(found, served)
    if system.units:
        fits = sum(len(repeat.picks) for repeat in found)
        kept = [set(pick.columns) for repeat in found for pick in repeat.picks]
        by_voter = system.units == units_by(voter_of, system.columns)
        name_of = voter_of if by_voter else question_of
        figures["kept"] = {name_of(unit[0]): sum(unit[0] in names for names in kept) for unit in system.units}
        figures["fits"] = fits
    asked = [asked_in(system, repeat, named) for repeat in found]
    figures |= cost_of(system.voters, asked, ms)
    if system.first:
        figures["first_stage"] = list(dict.fromkeys(map(voter_of, system.columns[: system.first])))
    held = [flag for repeat in found for flag in _flags(repeat, named, "withholds", False)]
    if any(held):
        figures["withheld"] = round(statistics.fmean(held), 4)
    return Scored(found, marks_of(found), figures)


def as_scored(rows: Rows, voter: str, served: Rows | None, ms: Mapping[str, Sequence[float]] | None = None) -> Scored:
    """A system with nothing fitted here and a cut of its own, as the one deal it is: served Laya at its live cut."""
    found = [Repeat(rows, [], [])]
    return Scored(found, marks_of(found), figures_of(found, served) | cost_of([voter], [{voter: [True] * len(rows)}], ms))


def marks_of(found: Sequence[Repeat]) -> list[float]:
    return [statistics.fmean(turn) for turn in zip(*(repeat.rows.checked() for repeat in found))]


def figures_of(found: Sequence[Repeat], served: Rows | None) -> dict[str, Any]:
    """The win rule over the deals: for each count its median, range, and the exact interval of the median. A median
    between two counts is read against the system: up for a miss, down for a checked turn. `inside_limit` is how many deals
    were. `ungraded` is the most misses any deal had that nobody told RUNNING from NEEDS YOU. `proven` asks every deal to be
    proven on both halves of the limit, so an ungraded miss or no NEEDS YOU turn to compare on leaves it False."""
    summary = decision_stats.nested_summary(found, served=served)
    verdicts = [decision_stats.skip_verdict(repeat.rows, served=served) for repeat in found]
    out = {key: summary[key] for key in ("repeats", "inside_limit")}
    for name, against in (("misses", math.ceil), ("needs_misses", math.ceil), ("checked", math.floor)):
        out[name] = summary[name] | {"share": decision_stats.share(against(summary[name]["median"]), summary[name]["n"])}
    ungraded = max(verdict["unsplit_misses"] for verdict in verdicts)
    return out | {
        "ungraded": ungraded,
        "proven": not ungraded and all(verdict["proven"] and verdict["needs_inside"] is True for verdict in verdicts),
        "compared": verdicts[0]["compared"] and {key: verdicts[0]["compared"][key] for key in ("rows", "needs")},
        **ranks_of(found),
    }


def ranks_of(found: Sequence[Repeat]) -> dict[str, Any]:
    """What comes after the win rule, each as the mean over the deals: `auc` with its interval, `pr_auc`, `brier`, `ece`."""
    rows = found[0].rows
    deals = [repeat.rows.probabilities for repeat in found]
    out: dict[str, Any] = {"auc": decision_stats.auc_interval(deals, rows.expected, rows.groups)}
    for name, measure in (("pr_auc", metrics.pr_auc), ("brier", metrics.brier), ("ece", metrics.ece)):
        each = [value for ps in deals if (value := measure(ps, rows.expected)) is not None]
        out[name] = round(statistics.fmean(each), 4) if each else None
    return out


def _flags(repeat: Repeat, columns: Mapping[str, Sequence[float]], name: str, otherwise: bool) -> list[bool]:
    """`Fitted.passes` or `Fitted.withholds` of the system that scored each turn; `otherwise` where it has none."""
    out = [otherwise] * len(repeat.rows)
    for fold, (pick, fitted) in enumerate(zip(repeat.picks, repeat.fitted)):
        flags = getattr(fitted, name, None)
        index = [i for i, f in enumerate(repeat.folds) if f == fold]
        if flags is not None and index:
            for i, flag in zip(index, flags([[columns[column][i] for i in index] for column in pick.columns])):
                out[i] = flag
    return out


def asked_in(system: System, repeat: Repeat, columns: Mapping[str, Sequence[float]]) -> dict[str, list[bool]]:
    """Per voter, which turns it was asked about in this deal: none of a fold whose search left it out, and in a cascade's
    second stage only the ones passed on."""
    passed = _flags(repeat, columns, "passes", True)
    chosen = [set(map(voter_of, pick.columns)) for pick in repeat.picks]
    small = set(map(voter_of, system.columns[: system.first] if system.first else system.columns))
    return {
        voter: [voter in chosen[fold] and (voter in small or on) for fold, on in zip(repeat.folds, passed)]
        for voter in system.voters
    }


def cost_of(
    voters: Sequence[str], asked: Sequence[Mapping[str, Sequence[bool]]], ms: Mapping[str, Sequence[float]] | None
) -> dict[str, Any]:
    """`asked`, the share of turns each voter was asked about; `to_large`, that of the last-named voter, the largest,
    None for a voter alone; `requests` a turn; and `ms` a turn (WHAT A TURN COSTS), None without every voter's times."""
    shares = {voter: statistics.fmean([statistics.fmean(deal[voter]) for deal in asked]) for voter in voters}
    out: dict[str, Any] = {
        "asked": {voter: round(value, 4) for voter, value in shares.items()},
        "to_large": round(shares[voters[-1]], 4) if len(voters) > 1 else None,
        "requests": round(math.fsum(shares.values()), 4),
        "ms": None,
    }
    if ms is None or any(voter not in ms for voter in voters):
        return out
    turns = [
        math.fsum(ms[voter][i] for voter in voters if deal[voter][i])
        for deal in asked
        for i in range(len(deal[voters[0]]))
        if not any(math.isnan(ms[voter][i]) for voter in voters)
    ]
    if turns:
        timed = spread(turns)
        out["ms"] = {"mean": round(statistics.fmean(turns), 1), "p50": timed["p50"], "p90": timed["p90"]}
    return out


# ── the ranking ───────────────────────────────────────────────────────────────


def is_inside(figures: Mapping[str, Any]) -> bool:
    """Inside the limit in more than half of the deals."""
    return 2 * figures["inside_limit"] > figures["repeats"]


def by_win_rule(name: str, figures: Mapping[str, Any]) -> tuple[Any, ...]:
    """Sort key: the systems inside the limit by the turns they check, most first, then the others by their misses, fewest
    first. A tie goes to the other count, then to the cheaper turn."""
    misses, checked = figures["misses"]["median"], -figures["checked"]["median"]
    cost = figures["ms"]["mean"] if figures["ms"] else math.inf
    return (0, checked, misses, cost, name) if is_inside(figures) else (1, misses, checked, cost, name)


def compare(mine: Scored, other: Scored, rates: decision_stats.PairedRates) -> dict[str, Any]:
    """`mine` against `other` on the same turns, misses then checked turns (HOW TWO SYSTEMS ARE COMPARED of the module
    note). `p_holm` is None until somebody adjusts it."""
    found = rates(mine.marks, other.marks, math.lcm(len(mine.found), len(other.found)))
    return {on: figures | {"p_holm": None} for on, figures in found.items()}


def rank(
    systems: Sequence[System],
    columns: Mapping[str, Sequence[float]],
    rows: Rows,
    *,
    served: tuple[str, Rows] | None = None,
    hold: bool = True,
    ms: Mapping[str, Sequence[float]] | None = None,
    repeats: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Every system's figures, in the order of the win rule. `served` is served Laya's voter name and its answers at its
    live cut: it is ranked as `<name> (live)`, and every system carries `vs_served`, whose checked turns are Holm-adjusted
    over all of them (`p_holm`, and `holm`: whether the difference holds). `hold` also holds each cut and verdict to its NEEDS YOU
    misses; say False where nobody told NEEDS YOU from RUNNING. `vs_best` is the comparison with the system's own best
    member: the one of its columns that ranks first alone, chosen on these turns, so in that member's favour."""
    times = repeats or decision_stats.REPEATS
    limit_to = served[1] if served and hold else None
    singles = {name: System(name, (name,), fit_stack) for system in systems for name in system.columns}
    every = {**singles, **{system.name: system for system in systems}}
    scored = {name: score(system, columns, rows, limit_to, ms, times) for name, system in every.items()}
    rates = decision_stats.PairedRates(rows)
    if served:
        live = as_scored(served[1], served[0], limit_to, ms)
        for found in scored.values():
            found.figures["vs_served"] = compare(found, live, rates)
        against = [found.figures["vs_served"]["checked"] for found in scored.values()]
        for checked, p in zip(against, decision_stats.holm_p([checked["p"] for checked in against])):
            checked |= {"p_holm": p, "holm": p < 1 - decision_stats.LEVEL}
        scored[f"{served[0]} (live)"] = live
    order = sorted(scored, key=lambda name: by_win_rule(name, scored[name].figures))
    place = {name: at for at, name in enumerate(order)}
    for name, system in every.items():
        if len(system.columns) > 1:
            best = min(system.columns, key=place.__getitem__)
            scored[name].figures["vs_best"] = {"member": best} | compare(scored[name], scored[best], rates)
    return {name: scored[name].figures for name in order}
