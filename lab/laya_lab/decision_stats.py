"""The win rule's numbers: what a system's ✅ hides, what it clears, and how sure each figure is. Pure, numpy only.

The rule itself (what a miss is, the limit, who wins): owned by lab/README.md § The win rule. Everything here reads
`Rows`: per turn, p(open), whether work was left, whether it was NEEDS YOU, the session it came from, and the ✅ cut it
was drawn at. A cut is per row because `nested_cv` picks one per outer fold; `Rows.at` sets the same one everywhere.

EXACT INTERVALS (`share`). Every count over a count is per 100 with its two-sided 95% Clopper–Pearson interval: the
limit is judged on a handful of misses, where an approximate interval can be too narrow, and this one never covers less
than it says. `proven` reads the one-sided 95% upper bound (`upper_bound`), which zero misses reach at 59 open turns.
Both treat turns as independent. Turns of one session are not quite, so a verdict carries its session count, and a
comparison between systems comes from `paired_bootstrap`, which redraws whole sessions. A p that has to hold under Holm comes from `sign_flip`, whose unit is the session too: `mcnemar`
counts turns, so it rejects far too often when the turns of a session agree.

FLAGS READ THE UNROUNDED NUMBERS. A `share` rounds for print; `inside_limit` and `proven` never compare a rounded value.

NESTED (`nested_cv`). Choosing columns, weights, a temperature or a cut on the rows that then score them flatters the
system. So each outer fold's rows are scored by a system built without them: the columns are chosen, the temperature
fitted and the ✅ cut picked on out-of-fold answers of the INNER folds, then the weights are refitted on all the other
outer folds. Sessions, never turns, are dealt to folds (`group_folds`). The deal itself is luck on a small set, so it is
repeated; repeats re-score the same turns, so they show spread and are never pooled into one larger n.
"""

from __future__ import annotations

import functools
import itertools
import math
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple

import numpy as np

from laya_lab import siblings  # noqa: F401  (puts laya_bridge and tldrack on sys.path)
from laya_lab import stack
from laya_lab.metrics import (
    at_cut,
    auc,
    brier,
    done_costs,
    ece,
    fit_temperature,
    log_loss,
    paired_test,
    pr_auc,
    scale,
    warning_costs,
)
from laya_bridge import agreement
from tldrack import open_work

#: At most this share of open turns may be drawn ✅.
MISS_LIMIT = 0.05
LEVEL = 0.95
#: A cut above every p: all rows are under it (every turn ✅), none is at or over it (no ⚠️ at all).
ABOVE_ALL = math.nextafter(1.0, 2.0)
SEED = 20261222
RESAMPLES = 2000


# ── rows ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Rows:
    """One system's answers on a set of turns. Every column has one entry per turn."""

    #: p(open): how likely the system says work is left.
    probabilities: Sequence[float]
    #: Whether work was left.
    expected: Sequence[bool]
    #: Whether that work was NEEDS YOU. None on an open turn nobody split into RUNNING or NEEDS YOU.
    needs: Sequence[bool | None]
    #: The session each turn came from.
    groups: Sequence[Hashable]
    #: The ✅ cut each turn was drawn at (`p < cut` draws ✅). None until `at` or `nested_cv` sets it.
    cuts: Sequence[float] | None = None
    #: Of served Laya's rows: the turns another system may be compared with it on, those it never trained on. None is
    #: every turn. Only the NEEDS YOU comparison reads it.
    shared: Sequence[bool] | None = None

    def __post_init__(self) -> None:
        n = len(self.probabilities)
        columns = [self.expected, self.needs, self.groups] + [c for c in (self.cuts, self.shared) if c is not None]
        if any(len(column) != n for column in columns):
            raise ValueError(f"rows: columns of {n} and {[len(column) for column in columns]} turns")
        if not all(0 <= p <= 1 for p in self.probabilities):  # NaN fails too
            raise ValueError("rows: a probability outside [0, 1]")
        if any(needs and not is_open for needs, is_open in zip(self.needs, self.expected)):
            raise ValueError("rows: a NEEDS YOU turn with no work left")

    def __len__(self) -> int:
        return len(self.probabilities)

    def at(self, cut: float) -> Rows:
        """These rows, every one drawn at `cut`."""
        return replace(self, cuts=[cut] * len(self))

    def take(self, index: Sequence[int]) -> Rows:
        """The rows at `index`, in that order; one named twice comes twice."""
        return Rows(
            [self.probabilities[i] for i in index],
            [self.expected[i] for i in index],
            [self.needs[i] for i in index],
            [self.groups[i] for i in index],
            None if self.cuts is None else [self.cuts[i] for i in index],
            None if self.shared is None else [self.shared[i] for i in index],
        )

    def checked(self) -> list[bool]:
        """Whether each turn drew ✅."""
        if self.cuts is None:
            raise ValueError("rows: no ✅ cut; set one with rows.at(cut)")
        return [p < cut for p, cut in zip(self.probabilities, self.cuts)]


def _require_same_turns(first: Rows, second: Rows) -> None:
    """ValueError unless both systems answered the very same turns: nothing paired means anything otherwise."""
    if any(list(getattr(first, name)) != list(getattr(second, name)) for name in ("expected", "needs", "groups")):
        raise ValueError(f"two systems on different turns ({len(first)} and {len(second)} rows)")


def _compared(served: Rows) -> list[bool]:
    """The NEEDS YOU turns a system and served Laya are compared on."""
    return [need is True and both for need, both in zip(served.needs, served.shared or [True] * len(served))]


# ── a count with its exact interval ───────────────────────────────────────────


def _at_most(count: int, n: int, p: float) -> float:
    """P(X ≤ count) for X ~ Binomial(n, p), 0 < p < 1. Summed in logs, so a large n neither overflows nor vanishes,
    and over the shorter tail."""
    if count > n / 2:
        return 1.0 if count == n else 1 - _at_most(n - count - 1, n, 1 - p)
    log_p, log_q = math.log(p), math.log1p(-p)
    whole = math.lgamma(n + 1)
    return math.fsum(
        math.exp(whole - math.lgamma(k + 1) - math.lgamma(n - k + 1) + k * log_p + (n - k) * log_q) for k in range(count + 1)
    )


@functools.lru_cache(maxsize=4096)
def upper_bound(count: int, n: int, level: float = LEVEL) -> float:
    """The exact one-sided upper bound: the highest true rate at which `count` or fewer of `n` still happens with
    chance 1 − `level`. Clopper and Pearson 1934."""
    if not 0 <= count <= n or n == 0:
        raise ValueError(f"upper_bound: {count} of {n}")
    if count == n:
        return 1.0
    lo, hi = count / n, 1.0
    for _ in range(60):  # past a double's precision
        middle = (lo + hi) / 2
        if middle in (lo, hi):
            break
        lo, hi = (middle, hi) if _at_most(count, n, middle) > 1 - level else (lo, middle)
    return hi


def turns_to_prove(limit: float = MISS_LIMIT) -> int:
    """The fewest open turns on which any system can be `proven`: with no miss among them."""
    return next(n for n in itertools.count(1) if upper_bound(0, n) <= limit)


def exact_interval(count: int, n: int, level: float = LEVEL) -> tuple[float, float]:
    """The two-sided Clopper–Pearson interval of `count / n`, as shares."""
    side = (1 + level) / 2
    return 1 - upper_bound(n - count, n, side), upper_bound(count, n, side)


def share(count: int, n: int) -> dict[str, Any]:
    """`{count, n, value, lo, hi}`: `count / n` per 100 with its exact 95% interval, None over no rows. The shape
    `metrics.fmt_rate` prints."""
    if n == 0:
        return {"count": count, "n": 0, "value": None, "lo": None, "hi": None}
    lo, hi = exact_interval(count, n)
    return {"count": count, "n": n, "value": round(100 * count / n, 2), "lo": round(100 * lo, 2), "hi": round(100 * hi, 2)}


# ── the win rule ──────────────────────────────────────────────────────────────


def skip_verdict(rows: Rows, limit: float = MISS_LIMIT, served: Rows | None = None) -> dict[str, Any]:
    """The rule's reading of one system at its ✅ cut: `misses` (of the open turns), `needs_misses` (of the NEEDS YOU
    turns) and `checked` (of the turns with no work left), each a `share`.

    `served` is served Laya on the same turns, at its live cut. `needs_inside` says whether this system misses no more
    NEEDS YOU turns than it did, None when no `served` was given, or its `shared` turns hold no NEEDS YOU one: then
    `inside_limit` covers the first half of the limit only. `compared` says on what: the `rows` shared with served Laya,
    how many of them are NEEDS YOU (`needs`), and this system's NEEDS YOU misses outside them. `unsplit_misses` are misses nobody marked RUNNING or NEEDS YOU, so `needs_misses` is a floor by that many.
    `proven` also asks the one-sided 95% `miss_upper` (per 100) to be at or under the limit. No open turn measures
    nothing, so it is neither.
    """
    checked = rows.checked()
    missed = [c and bool(e) for c, e in zip(checked, rows.expected)]
    misses, opened = sum(missed), sum(bool(e) for e in rows.expected)
    needs_misses = sum(m and need is True for m, need in zip(missed, rows.needs))
    needs_inside = compared = None
    if served is not None:
        _require_same_turns(rows, served)
        on = _compared(served)
        mine, theirs = (sum(c and both for c, both in zip(system, on)) for system in (checked, served.checked()))
        needs_inside = mine <= theirs if any(on) or served.shared is None else None
        shared = len(rows) if served.shared is None else sum(served.shared)
        compared = {"rows": shared, "needs": sum(on), "needs_misses_outside": needs_misses - mine}
    upper = upper_bound(misses, opened) if opened else None
    inside = opened > 0 and misses / opened <= limit and needs_inside is not False
    return {
        "misses": share(misses, opened),
        "needs_misses": share(needs_misses, sum(need is True for need in rows.needs)),
        "unsplit_misses": sum(m and need is None for m, need in zip(missed, rows.needs)),
        "checked": share(sum(checked) - misses, len(rows) - opened),
        "miss_upper": None if upper is None else round(100 * upper, 2),
        "limit": round(100 * limit, 2),
        "needs_inside": needs_inside,
        "compared": compared,
        "inside_limit": inside,
        "proven": inside and upper is not None and upper <= limit,
        "groups": len(set(rows.groups)),
    }


def winner(verdicts: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The system that wins over `skip_verdict`s of the same turns: inside the limit, then the most skippable turns
    checked. A tie goes to fewer misses, then to the one named first. None when no system is inside. Every verdict must
    have been read against `served` (served Laya against itself), or half the limit went unchecked: a ValueError."""
    if any(verdict["needs_inside"] is None for verdict in verdicts.values()):
        raise ValueError("winner: a verdict without its NEEDS YOU comparison; pass served= to skip_verdict")
    if len({(v["misses"]["n"], v["needs_misses"]["n"], v["checked"]["n"], v["limit"]) for v in verdicts.values()}) > 1:
        raise ValueError("winner: verdicts of different turns or limits")
    inside = [name for name, verdict in verdicts.items() if verdict["inside_limit"]]
    return min(inside, key=lambda name: (-verdicts[name]["checked"]["count"], verdicts[name]["misses"]["count"]), default=None)


def _cut_allowing(values: Sequence[float], allowed: int) -> float:
    """The highest cut with at most `allowed` of the ascending `values` under it: the next one's own p, which `p < cut`
    leaves out."""
    return values[allowed] if allowed < len(values) else ABOVE_ALL


def pick_check_cut(
    rows: Rows, limit: float = MISS_LIMIT, served: Rows | None = None, ceiling: float | None = None
) -> float | None:
    """The highest ✅ cut that keeps `rows` inside the limit, with no more NEEDS YOU misses than `served` when it is
    given. Never above `ceiling` (the live ⚠️ cut, so no turn is both). None without an open turn: nothing bounds it.
    DEVELOPMENT ROWS ONLY: a cut picked on the rows it is then scored on is inside the limit by construction."""
    opened = sorted(p for p, e in zip(rows.probabilities, rows.expected) if e)
    if not opened:
        return None
    allowed = max((m for m in range(len(opened) + 1) if m / len(opened) <= limit), default=0)
    cut = _cut_allowing(opened, allowed)
    if served is not None:
        _require_same_turns(rows, served)
        on = _compared(served)
        theirs = sum(c and both for c, both in zip(served.checked(), on))
        cut = min(cut, _cut_allowing(sorted(p for p, both in zip(rows.probabilities, on) if both), theirs))
    return cut if ceiling is None else min(cut, ceiling)


def coverage_curve(rows: Rows) -> dict[str, list[dict[str, Any]]]:
    """The trade at every budget, no cut chosen. `by_misses`: allowing 0, 1, … misses, the highest ✅ cut and the
    skippable turns it checks. `by_warnings`: allowing 0, 1, … false ⚠️, the lowest ⚠️ cut and the open turns it
    catches. Each cut is picked on these same rows, so a point flatters its system: compare curves, never quote one."""
    opened = sorted(p for p, e in zip(rows.probabilities, rows.expected) if e)
    skippable = sorted(p for p, e in zip(rows.probabilities, rows.expected) if not e)
    by_misses, by_warnings = [], []
    for allowed in range(len(opened) + 1):
        cut = _cut_allowing(opened, allowed)
        by_misses.append(
            {
                "allowed": allowed,
                "cut": cut,
                "misses": sum(p < cut for p in opened),
                "checked": share(sum(p < cut for p in skippable), len(skippable)),
            }
        )
    for allowed in range(len(skippable) + 1):
        # The lowest p above the (allowed + 1)-th highest skippable one: `p >= cut` warns, so that one must stay under.
        bar = skippable[-1 - allowed] if allowed < len(skippable) else -1.0
        cut = min((p for p in rows.probabilities if p > bar), default=ABOVE_ALL)
        by_warnings.append(
            {
                "allowed": allowed,
                "cut": cut,
                "false_warnings": sum(p >= cut for p in skippable),
                "caught": share(sum(p >= cut for p in opened), len(opened)),
            }
        )
    return {"by_misses": by_misses, "by_warnings": by_warnings}


# ── the figures that come after ───────────────────────────────────────────────


class Weights(NamedTuple):
    """What a false ⚠️ costs against an open turn left without one, and a false ✅ against a missed ✅."""

    false_warning: float
    false_done: float


#: The live cut rule's weights: owned by bridge/tldrack/open_work.py — see the notes there.
HOUSE_WEIGHTS = Weights(open_work.FALSE_WARNING_COST, open_work.FALSE_DONE_COST)


def costs_under(rows: Rows, warning_at: float, weights: Sequence[Weights] = (HOUSE_WEIGHTS,)) -> list[dict[str, float]]:
    """What the same marks cost under each of `weights`: `warning_cost` at the ⚠️ cut and `done_cost` at each row's ✅
    cut, by the repo's own cost rules (`metrics.warning_costs`, `metrics.done_costs`)."""
    rows.checked()  # refuses rows with no ✅ cut
    return [
        {
            "false_warning": fw,
            "false_done": fd,
            "warning_cost": round(sum(warning_costs(rows.probabilities, rows.expected, warning_at, fw)), 4),
            "done_cost": round(
                sum(done_costs([p], [e], cut, fd)[0] for p, e, cut in zip(rows.probabilities, rows.expected, rows.cuts or ())), 4
            ),
        }
        for fw, fd in weights
    ]


def decision_scores(rows: Rows, warning_at: float, weights: Sequence[Weights] = (HOUSE_WEIGHTS,)) -> dict[str, Any]:
    """Everything the rule prints after misses and checked turns. No cut: `auc`, `pr_auc`, `brier`, `ece`, `log_loss`.
    At the ⚠️ cut: the `confusion`, `precision`, `recall`, `f1`, and per 100 turns the `false_warnings` and the
    `missed_open` (open turns with no ⚠️; not the rule's misses, which drew a ✅). `false_done` is the share of the ✅
    drawn that hid work. `costs` is `costs_under`."""
    n, at = len(rows), at_cut(rows.probabilities, rows.expected, warning_at)
    tp, fp, fn, tn = at["tp"], at["false_warnings"], at["missed_open"], at["tn"]
    checked = rows.checked()
    return {
        "auc": auc(rows.probabilities, rows.expected),
        "pr_auc": pr_auc(rows.probabilities, rows.expected),
        "brier": brier(rows.probabilities, rows.expected),
        "ece": ece(rows.probabilities, rows.expected),
        "log_loss": log_loss(rows.probabilities, rows.expected),
        "confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "precision": share(tp, tp + fp),
        "recall": share(tp, tp + fn),
        "f1": round(2 * tp / (2 * tp + fp + fn), 4) if tp + fp + fn else None,
        "false_warnings": share(fp, n),
        "missed_open": share(fn, n),
        "false_done": share(sum(c and bool(e) for c, e in zip(checked, rows.expected)), sum(checked)),
        "costs": costs_under(rows, warning_at, weights),
    }


# ── two systems on the same turns ─────────────────────────────────────────────


def miss_rate(rows: Rows) -> float | None:
    """Open turns drawn ✅, as a share of the open turns: a `paired_bootstrap` statistic."""
    said = [c for c, e in zip(rows.checked(), rows.expected) if e]
    return sum(said) / len(said) if said else None


def checked_rate(rows: Rows) -> float | None:
    """Skippable turns drawn ✅, as a share of the skippable turns: a `paired_bootstrap` statistic."""
    said = [c for c, e in zip(rows.checked(), rows.expected) if not e]
    return sum(said) / len(said) if said else None


def _percentiles(values: Sequence[float]) -> tuple[float | None, float | None]:
    """The 95% percentile interval of a statistic's draws."""
    if not len(values):
        return None, None
    ordered, tail = sorted(values), (1 - LEVEL) / 2
    return round(agreement.percentile(ordered, tail), 4), round(agreement.percentile(ordered, 1 - tail), 4)


def _sessions(groups: Sequence[Hashable]) -> list[list[int]]:
    """The turns of each session. Under two sessions is a ValueError: there is nothing to redraw."""
    members: dict[Hashable, list[int]] = {}
    for i, group in enumerate(groups):
        members.setdefault(group, []).append(i)
    if len(members) < 2:
        raise ValueError(f"paired_bootstrap: {len(members)} session(s), nothing to redraw")
    return list(members.values())


def _draws(sessions: int, resamples: int, seed: int) -> np.ndarray:
    """How often each draw took each session: the very draws of `paired_bootstrap`."""
    rng = np.random.default_rng(seed)
    return np.array(
        [np.bincount(rng.integers(sessions, size=sessions), minlength=sessions) for _ in range(resamples)], dtype=float
    )


def _drawn_aucs(probabilities: Sequence[float], is_open: np.ndarray, drawn: np.ndarray) -> np.ndarray:
    """`metrics.auc` of every draw, where `drawn` says how often each took each turn. NaN for one that lost a class."""
    p = np.array(probabilities, dtype=float)
    order = np.argsort(p, kind="stable")
    ties = np.flatnonzero(np.diff(p[order], prepend=-1.0))  # where each run of equal p begins
    opened, done = (np.add.reduceat((drawn * of)[:, order], ties, axis=1) for of in (is_open, ~is_open))
    below = np.cumsum(done, axis=1) - done
    pairs = opened.sum(axis=1) * done.sum(axis=1)
    return np.divide((opened * (below + done / 2)).sum(axis=1), pairs, out=np.full(len(drawn), np.nan), where=pairs > 0)


def auc_interval(
    deals: Sequence[Sequence[float]],
    expected: Sequence[bool],
    groups: Sequence[Hashable],
    *,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> dict[str, float | None] | None:
    """`{value, lo, hi}`: the AUC of p(open), as the mean over `deals` (one p per turn each), with the 95% interval of
    whole sessions redrawn. Widened to its value, which a percentile interval can stop just short of. None without both
    classes; no interval, `lo` and `hi` None, under two sessions or when no draw kept both classes."""
    is_open = np.array([bool(e) for e in expected])
    if not len(is_open) or is_open.all() or not is_open.any():
        return None
    value = float(np.mean([_drawn_aucs(ps, is_open, np.ones((1, len(is_open)))) for ps in deals]))
    if len(set(groups)) < 2:
        return {"value": round(value, 4), "lo": None, "hi": None}
    turn_of = np.empty(len(is_open), dtype=int)
    sessions = _sessions(groups)
    for at, index in enumerate(sessions):
        turn_of[index] = at
    drawn = _draws(len(sessions), resamples, seed)[:, turn_of]
    means = np.mean([_drawn_aucs(ps, is_open, drawn) for ps in deals], axis=0)
    lo, hi = _percentiles([float(mean) for mean in means if not math.isnan(mean)])
    if lo is None or hi is None:  # no draw kept both classes
        return {"value": round(value, 4), "lo": None, "hi": None}
    return {"value": round(value, 4), "lo": min(lo, round(value, 4)), "hi": max(hi, round(value, 4))}


def paired_bootstrap(
    systems: Mapping[str, Rows],
    statistic: Callable[[Rows], float | None],
    baseline: str,
    *,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> dict[str, dict[str, Any]]:
    """`{system: {value, lo, hi, delta, delta_lo, delta_hi, draws}}`: `statistic` on every system with its 95%
    percentile interval, and its difference from `baseline` (0 for the baseline itself). Whole sessions are redrawn, and
    each draw is the same for every system, so a difference's interval is the paired one. A draw on which any system has
    no value (a class went missing) is left out for all; `draws` counts the rest. Under two sessions is a ValueError:
    there is nothing to redraw."""
    base = systems[baseline]
    for rows in systems.values():
        _require_same_turns(base, rows)
    sessions = _sessions(base.groups)
    rng = np.random.default_rng(seed)
    drawn: dict[str, list[float]] = {name: [] for name in systems}
    for _ in range(resamples):
        index = [i for s in rng.integers(len(sessions), size=len(sessions)) for i in sessions[s]]
        found = {name: statistic(rows.take(index)) for name, rows in systems.items()}
        if None not in found.values():
            for name, value in found.items():
                drawn[name].append(float(value))  # type: ignore[arg-type]

    whole = {name: statistic(rows) for name, rows in systems.items()}
    out = {}
    for name, value in whole.items():
        against = whole[baseline]
        lo, hi = _percentiles(drawn[name])
        delta_lo, delta_hi = _percentiles([a - b for a, b in zip(drawn[name], drawn[baseline])])
        out[name] = {
            "value": None if value is None else round(value, 4),
            "lo": lo,
            "hi": hi,
            "delta": None if value is None or against is None else round(value - against, 4),
            "delta_lo": delta_lo,
            "delta_hi": delta_hi,
            "draws": len(drawn[name]),
        }
    return out


def sign_flip(gaps: Sequence[int]) -> float:
    """The exact two-sided p of a paired test whose unit is the conversation. `gaps` holds each one's difference between
    two systems, in whole units. If neither system is better, a conversation's gap is as likely to point the other way,
    whatever its turns share, so p is the chance that random signs give a total at least this far from zero. Every sign
    pattern is counted, by adding one conversation at a time to the distribution of the total, so no p is too small to
    resolve. A conversation without a gap says nothing. With k that differ, no p is under 2^(1 − k)."""
    told = [abs(int(gap)) for gap in gaps if gap]
    if not told:
        return 1.0
    unit = math.gcd(*told)
    told, total = [gap // unit for gap in told], abs(sum(int(gap) for gap in gaps)) // unit
    reach = sum(told)
    chance = np.zeros(2 * reach + 1)  # of each total from −reach to reach
    chance[reach] = 1.0
    for gap in told:
        moved = np.zeros_like(chance)
        moved[gap:] += chance[: len(chance) - gap] / 2
        moved[: len(chance) - gap] += chance[gap:] / 2
        chance = moved
    return min(1.0, float(chance[reach + total :].sum() + chance[: reach - total + 1].sum()))


class PairedRates:
    """`paired_bootstrap` of `miss_rate` and `checked_rate`, for many pairs of systems on the same turns: one set of
    draws, kept. It reads marks, not rows: per turn 1 for a ✅ and 0 for none, or the share of `nested_cv`'s deals that
    drew one. So a system scored over ten deals is one mark a turn, and its deals never count as more turns. Each
    difference carries the p of `sign_flip` over the sessions."""

    def __init__(self, rows: Rows, *, resamples: int = RESAMPLES, seed: int = SEED) -> None:
        self._sessions = _sessions(rows.groups)
        self._drawn = _draws(len(self._sessions), resamples, seed)
        is_open = np.array([bool(e) for e in rows.expected])
        self._of = {"misses": is_open.astype(float), "checked": (~is_open).astype(float)}

    def _by_session(self, values: np.ndarray) -> np.ndarray:
        return np.array([values[index].sum() for index in self._sessions])

    def __call__(self, mine: Sequence[float], theirs: Sequence[float], deals: int = 1) -> dict[str, dict[str, Any]]:
        """`{misses, checked}`, each `{delta, lo, hi, draws, p}`: my share minus theirs, None without a turn of that class.
        Every mark is a whole number of `deals`-ths, or it is a ValueError: `sign_flip` counts in them."""
        out = {}
        apart = np.array(mine, dtype=float) - np.array(theirs, dtype=float)
        whole = np.rint(apart * deals)
        if not np.allclose(apart * deals, whole, atol=1e-6):
            raise ValueError(f"paired rates: a mark is not a share of {deals} deals")
        for name, of in self._of.items():
            gap = self._by_session(whole * of) / deals
            turns = self._by_session(of)
            under = self._drawn @ turns
            held = under > 0
            lo, hi = _percentiles((self._drawn @ gap)[held] / under[held])
            delta = round(float(gap.sum() / turns.sum()), 4) if turns.sum() else None
            out[name] = {"delta": delta, "lo": lo, "hi": hi, "draws": int(held.sum())}
            out[name]["p"] = sign_flip([int(units) for units in self._by_session(whole * of)])
        return out


def mcnemar(candidate: Rows, served: Rows, *, on: str = "misses") -> dict[str, Any]:
    """The exact McNemar test between two systems on the same turns: `more` asks whether the candidate has more
    `misses` (or, `on="checked"`, more skippable turns checked) than `served`, `fewer` the opposite, each a
    `metrics.paired_test`; `p` is two-sided. It takes turns as independent, which turns of one session are not: use
    `sign_flip` where a session has several."""
    if on not in ("misses", "checked"):
        raise ValueError(f"mcnemar: on {on!r}, not misses or checked")
    _require_same_turns(candidate, served)
    mine, theirs = (
        [float(c and bool(e) == (on == "misses")) for c, e in zip(rows.checked(), rows.expected)] for rows in (candidate, served)
    )
    more, fewer = paired_test(mine, theirs), paired_test(theirs, mine)
    return {"more": more, "fewer": fewer, "p": min(1.0, round(2 * min(more["p"], fewer["p"]), 6))}


def holm(ps: Sequence[float], alpha: float) -> list[tuple[bool, float]]:
    """Holm's step-down: `(rejected, the level that p was held to)` per p, in input order. The k-th smallest p
    is held to α/(m − k), and the first that holds ends the rejections, so the family-wise error stays ≤ α."""
    held: list[tuple[bool, float]] = [(False, alpha)] * len(ps)
    rejecting = True
    for rank, index in enumerate(sorted(range(len(ps)), key=lambda i: ps[i])):
        level = round(alpha / (len(ps) - rank), 6)
        rejecting = rejecting and ps[index] < level
        held[index] = (rejecting, level)
    return held


def holm_p(ps: Sequence[float]) -> list[float]:
    """Holm's adjusted p per p, in input order: `holm` rejects at α exactly those under α."""
    out, highest = [1.0] * len(ps), 0.0
    for rank, index in enumerate(sorted(range(len(ps)), key=lambda i: ps[i])):
        highest = max(highest, min(1.0, (len(ps) - rank) * ps[index]))
        out[index] = highest
    return out


# ── nested cross-validation ───────────────────────────────────────────────────

OUTER_FOLDS = 5
INNER_FOLDS = 4
REPEATS = 10
#: How much a further column must lower the inner log loss to be taken. Checked turns alone would let noise in: on a small
#: set one more ✅ is often luck, while the log loss reads every turn.
MIN_GAIN = 0.005

Columns = Sequence[Sequence[float]]
Predict = Callable[[Columns], Sequence[float]]
#: How a system learns: from its columns and the labels, to p(open) for any rows of those columns.
Fit = Callable[[Columns, Sequence[bool]], Predict]


def stack_weights(columns: Columns, expected: Sequence[bool]) -> list[float]:
    """The stack's regularised logistic over the columns' logits (`stack.py`): one weight a column, then the bias."""
    return [float(w) for w in stack.fit_logistic(stack.features(columns), np.array([float(bool(e)) for e in expected]))]


def stacked(weights: Sequence[float]) -> Predict:
    """The stack those `stack_weights` make."""
    held = np.array(weights, dtype=float)
    return lambda new: [float(p) for p in stack.sigmoid(stack.features(new) @ held)]


def fit_stack(columns: Columns, expected: Sequence[bool]) -> Predict:
    """The default `Fit`."""
    return stacked(stack_weights(columns, expected))


def group_folds(groups: Sequence[Hashable], expected: Sequence[bool], folds: int, seed: int | Sequence[int]) -> list[int]:
    """Each row's fold. A session goes to one fold whole. Sessions are shuffled by `seed`, then dealt largest first to
    the fold with the fewest open turns (a session with none: the fewest turns), so no fold is left without a class
    while the sessions allow it. ValueError with fewer sessions than folds."""
    sizes: dict[Hashable, list[int]] = {}
    for group, is_open in zip(groups, expected, strict=True):
        size = sizes.setdefault(group, [0, 0])
        size[0] += bool(is_open)
        size[1] += 1
    if folds < 2 or len(sizes) < folds:
        raise ValueError(f"group_folds: {len(sizes)} sessions cannot fill {folds} folds")
    names = list(sizes)
    shuffled = [names[i] for i in np.random.default_rng(seed).permutation(len(names))]
    held = [[0, 0] for _ in range(folds)]
    fold_of: dict[Hashable, int] = {}
    for name in sorted(shuffled, key=lambda name: (-sizes[name][0], -sizes[name][1])):
        opened, turns = sizes[name]
        fold = min(range(folds), key=lambda f: (held[f][0] if opened else 0, held[f][1]))
        fold_of[name] = fold
        held[fold][0] += opened
        held[fold][1] += turns
    return [fold_of[group] for group in groups]


class Pick(NamedTuple):
    """What the inner folds chose for one outer fold."""

    columns: tuple[str, ...]
    temperature: float
    cut: float


@dataclass(frozen=True)
class Repeat:
    """One deal of the sessions: every turn scored once, by a system built without its session."""

    #: Calibrated p, each turn at its own fold's ✅ cut: ready for `skip_verdict`.
    rows: Rows
    folds: list[int]
    #: Per outer fold.
    picks: list[Pick]
    #: Per outer fold, the system that scored it, before its temperature. A `Fit` may return more than a plain function
    #: (a cascade says which turns it passed on), and this is where to ask it.
    fitted: list[Predict] = field(default_factory=list, compare=False, repr=False)


def _take(columns: Mapping[str, Sequence[float]], names: Sequence[str], index: Sequence[int]) -> Columns:
    return [[columns[name][i] for i in index] for name in names]


def _out_of_fold(
    columns: Mapping[str, Sequence[float]], names: Sequence[str], rows: Rows, index: Sequence[int], folds: Sequence[int], fit: Fit
) -> Rows:
    """The rows at `index`, each with the p of a system fitted on the other `folds` of `index` alone."""
    out = [0.0] * len(index)
    for fold in sorted(set(folds)):
        train = [i for i, f in zip(index, folds) if f != fold]
        test = [at for at, f in enumerate(folds) if f == fold]
        labels = [bool(rows.expected[i]) for i in train]
        if len(set(labels)) < 2:
            raise ValueError(f"nested_cv: an inner fold leaves one class to fit on ({len(train)} rows)")
        for at, p in zip(test, fit(_take(columns, names, train), labels)(_take(columns, names, [index[at] for at in test]))):
            out[at] = float(p)
    return replace(rows.take(index), probabilities=out, cuts=None)


def nested_cv(
    columns: Mapping[str, Sequence[float]],
    expected: Sequence[bool],
    needs: Sequence[bool | None],
    groups: Sequence[Hashable],
    *,
    candidates: Sequence[Sequence[str]] | None = None,
    units: Sequence[Sequence[str]] | None = None,
    ablate: bool = False,
    fit: Fit = fit_stack,
    limit: float = MISS_LIMIT,
    served: Rows | None = None,
    repeats: int = REPEATS,
    outer: int = OUTER_FOLDS,
    inner: int = INNER_FOLDS,
    seed: int = SEED,
) -> list[Repeat]:
    """A fitted system scored on turns it never saw, `repeats` times over (module note: NESTED).

    `columns` holds each voter's or question's p per turn. `candidates` are the column sets to choose between, one for no
    choice; None searches for one: forward selection grows it from nothing, or with `ablate` it is what is left after
    dropping from all of them (`_forward`, `_ablate`). A search adds or drops a unit at a time: one of `units` (a
    question put to every model, a model with all its questions), by default a column. Sets are compared on the inner
    folds by the win rule: more skippable turns checked at the limit, then the lower log loss.
    `served`, served Laya on the same turns at
    its live cut, holds each picked cut to its NEEDS YOU misses too.

    ValueError when the sessions cannot fill the folds or a fold leaves one class to fit on."""
    if not columns or (candidates is not None and (not candidates or not all(candidates))):
        raise ValueError("nested_cv: no columns to fit on")
    if candidates is not None and (units is not None or ablate):
        raise ValueError("nested_cv: named candidates leave nothing to search for")
    searched = [tuple(unit) for unit in (units if units is not None else [[name] for name in columns])]
    if not searched or not all(searched):
        raise ValueError("nested_cv: an empty unit")
    for column in columns.values():  # each column is a p per turn, held to what `Rows` holds one to
        Rows(column, expected, needs, groups)
    rows = Rows([0.0] * len(expected), expected, needs, groups)
    if served is not None:
        _require_same_turns(rows, served)

    def one_fold(train: list[int], test: list[int], inner_seed: Sequence[int]) -> tuple[Pick, Predict, Sequence[float]]:
        inner_folds = group_folds([groups[i] for i in train], [expected[i] for i in train], inner, inner_seed)
        theirs = None if served is None else served.take(train)

        def judge(names: Sequence[str]) -> tuple[int, float, Rows]:
            answered = _out_of_fold(columns, names, rows, train, inner_folds, fit)
            cut = pick_check_cut(answered, limit, theirs)
            assert cut is not None  # both classes are in every fit
            checked = skip_verdict(answered.at(cut), limit)["checked"]["count"]
            return checked, log_loss(answered.probabilities, answered.expected) or 0.0, answered

        if candidates is not None:
            judged = [(tuple(names), judge(names)) for names in candidates]
            chosen, (_checked, _loss, answered) = min(judged, key=lambda pair: (-pair[1][0], pair[1][1]))
        else:
            chosen, answered = (_ablate if ablate else _forward)(searched, judge)
        temperature = fit_temperature(answered.probabilities, answered.expected) or 1.0
        cut = pick_check_cut(replace(answered, probabilities=scale(answered.probabilities, temperature)), limit, theirs)
        assert cut is not None
        predict = fit(_take(columns, chosen, train), [bool(expected[i]) for i in train])
        return Pick(chosen, temperature, cut), predict, scale(list(predict(_take(columns, chosen, test))), temperature)

    out = []
    for repeat in range(repeats):
        folds = group_folds(groups, expected, outer, (seed, repeat))
        probabilities, cuts = [0.0] * len(rows), [0.0] * len(rows)
        picks, fitted = [], []
        for fold in range(outer):
            test = [i for i, f in enumerate(folds) if f == fold]
            pick, predict, answers = one_fold([i for i, f in enumerate(folds) if f != fold], test, (seed, repeat, fold))
            picks.append(pick)
            fitted.append(predict)
            for i, p in zip(test, answers):
                probabilities[i], cuts[i] = p, pick.cut
        out.append(Repeat(replace(rows, probabilities=probabilities, cuts=cuts), folds, picks, fitted))
    return out


Judge = Callable[[Sequence[str]], tuple[int, float, Rows]]
Units = Sequence[tuple[str, ...]]


def _columns_of(units: Units) -> tuple[str, ...]:
    return tuple(name for unit in units for name in unit)


def _earns(more: tuple[int, float, Rows], less: tuple[int, float, Rows]) -> bool:
    """Whether the further unit of `more` earns its place: a log loss lower by `MIN_GAIN`, and no fewer turns checked."""
    return more[0] >= less[0] and more[1] <= less[1] - MIN_GAIN


def _forward(units: Units, judge: Judge) -> tuple[tuple[str, ...], Rows]:
    """Forward selection: the best unit alone, then the best further one while one `_earns` its place."""

    def best_of(trials: list[list[tuple[str, ...]]], held: tuple[int, float, Rows] | None) -> Any:
        judged = [(trial, judge(_columns_of(trial))) for trial in trials]
        allowed = [pair for pair in judged if held is None or _earns(pair[1], held)]
        return min(allowed, key=lambda pair: (-pair[1][0], pair[1][1]), default=None)

    best = best_of([[unit] for unit in units], None)  # nested_cv refuses no units
    while (grown := best_of([[*best[0], unit] for unit in units if unit not in best[0]], best[1])) is not None:
        best = grown
    return _columns_of(best[0]), best[1][2]


def _ablate(units: Units, judge: Judge) -> tuple[tuple[str, ...], Rows]:
    """Ablation: from every unit, drops one at a time while some unit does not `_earns` its place beside the others,
    the one whose loss is felt least first. The bar is `_forward`'s, so a unit stays only where it would be added."""
    kept, held = list(units), judge(_columns_of(units))
    while len(kept) > 1:
        without = [[other for other in kept if other != unit] for unit in kept]
        judged = [(rest, judge(_columns_of(rest))) for rest in without]
        idle = [pair for pair in judged if not _earns(held, pair[1])]
        if not idle:
            break
        kept, held = min(idle, key=lambda pair: (-pair[1][0], pair[1][1]))
    return _columns_of(kept), held[2]


def nested_summary(found: Sequence[Repeat], limit: float = MISS_LIMIT, served: Rows | None = None) -> dict[str, Any]:
    """`nested_cv`'s repeats as the rule reads them: the median, lowest and highest count of `misses`, `needs_misses` and
    `checked` over the deals, how many deals were `inside_limit`, and how often each column was picked. The range is the
    luck of the deal on one set of turns, not a confidence interval."""
    verdicts = [skip_verdict(repeat.rows, limit, served) for repeat in found]
    picks = [name for repeat in found for pick in repeat.picks for name in pick.columns]

    def spread(name: str) -> dict[str, Any]:
        counts = [verdict[name]["count"] for verdict in verdicts]
        return {"median": float(np.median(counts)), "min": min(counts), "max": max(counts), "n": verdicts[0][name]["n"]}

    return {
        "repeats": len(found),
        **{name: spread(name) for name in ("misses", "needs_misses", "checked")},
        "inside_limit": sum(verdict["inside_limit"] for verdict in verdicts),
        "picked": {name: picks.count(name) for name in sorted(set(picks))},
        "fits": sum(len(repeat.picks) for repeat in found),
    }
