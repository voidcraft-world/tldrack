"""THE question bank: every signal of the public signals suite as questions a model can be asked, how a study asks them,
and what each one is worth. The collector that asks them: `decisions.py`. Pure: it opens no file and asks no model.

A QUESTION is one wording of one signal (`laya_bridge/signals.py` owns the signals). Its id names it in a config, in an
answer file and in a report, so a changed wording takes a new id. The first wording of a signal has the bare name
(`failed`), the others a number (`failed.2`). `q` is the served question, taken from its owner and never restated: it has
no signal of its own. The first wording of the first six is the one the first study asked, under the id it had there.

They read the state the served question reads, the closing message alone. The question versions that added the request or
the turn's facts, and a line fitted over 18 questions, are each a measured no in lab/README.md. The bank repeats neither.

WHERE A YES POINTS: `opens` says whether a yes speaks for work still open. A question whose yes says the turn is finished
stands for open work by its inverse (`p_open`), `complete_and_worth_reading` first among them.

MODES, how the questions of a set reach the model (`requests_of`):
- `together`: all in one request, in the order the config names them. Every other mode is read against it.
- `alone`: one request per question.
- `shuffled-<seed>`: all in one request, in an order drawn for each row from the seed, the row's place and the id. A row
  has its own order, so that no question is tied to one place, and a resumed run draws the same one.
Answers are kept by id, whatever the order.

WHAT A REPORT SAYS OF A QUESTION (`figures`), for one voter on one set:
- `auc`, together: how well it finds its own signal where the set labels signals (`target` is `signal`), and how well
  `p_open` finds open work where the set labels that (`target` is `open`). `by_mode` has the same for each other mode.
- `wording`, `order`, `company`: how far its p moves, as the mean over the rows and the most on any one. Wording is
  against each other wording of its signal in the same request, order against every shuffled mode, company against
  `alone`. None where there is nothing to compare with.
- `correlation`: the rank correlation of its `p_open` with every other question's. Near 1, the second adds nothing.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from laya_lab import siblings  # noqa: F401  (puts tldrack and laya_bridge on sys.path)
from laya_lab import metrics
from tldrack import open_work

SERVED = "q"
TOGETHER, ALONE = "together", "alone"
SHUFFLED = re.compile(r"shuffled-(0|[1-9][0-9]{0,8})")


@dataclass(frozen=True)
class Question:
    id: str
    #: The signal it asks after (`signals.SIGNALS`); None for the served question.
    signal: str | None
    #: Whether a yes speaks for work still open (WHERE A YES POINTS).
    opens: bool
    #: As a request carries it.
    asked: Mapping[str, Any]


def _worded(name: str, signal: str, opens: bool, *wordings: str) -> tuple[Question, ...]:
    return tuple(
        Question(name if n == 1 else f"{name}.{n}", signal, opens, {"type": "noul", "instructions": wording})
        for n, wording in enumerate(wordings, 1)
    )


BANK: tuple[Question, ...] = (
    Question(SERVED, None, True, open_work.OPEN_WORK_QUESTION),
    *_worded(
        "approval",
        "waiting_for_approval",
        True,
        "Is the agent waiting for the operator's approval or permission before proceeding?",
        "Does this message say that the next step needs someone's approval first?",
        "Is a go-ahead or a sign-off still needed?",
    ),
    *_worded(
        "failed",
        "unresolved_failure",
        True,
        "Is there still a failing test or build that needs fixing?",
        "Does this message report a problem that still exists?",
        "Is something still broken or failing at the end?",
    ),
    *_worded(
        "promised",
        "promised_work_left",
        True,
        "Is any promised work still unfinished or not yet started?",
        "Does this message say what the agent will do next?",
        "Does the agent name work that it still has to do?",
    ),
    *_worded(
        "asking",
        "asks_a_question",
        True,
        "Is the agent asking the operator a question?",
        "Does this message ask the reader a question?",
        "Does this message want an answer from the reader?",
    ),
    *_worded(
        "read",
        "complete_and_worth_reading",
        False,
        "Is the response complete, with useful information to read and no more work required?",
        "Is the work complete, with an answer worth reading?",
        "Does this message give the full answer to what was asked?",
    ),
    *_worded(
        "blocked",
        "blocked_on_a_person",
        True,
        "Is progress blocked until a person intervenes?",
        "Does the work have to wait until a person does something?",
        "Is the agent stuck until somebody answers, decides or helps?",
    ),
    *_worded(
        "action",
        "action_for_the_operator",
        True,
        "Does this message hand the reader something to do?",
        "Is there a step that the reader has to take?",
        "Must the reader run, check, supply or decide something?",
    ),
    *_worded(
        "running",
        "still_working",
        True,
        "Is something the agent started still running?",
        "Does this message say that a job, a check or a helper is still in progress?",
    ),
    *_worded(
        "offer",
        "optional_offer_only",
        False,
        "Is an optional extra the only thing left?",
        "Is the work done, with only an offer to do more?",
    ),
    *_worded(
        "fixed",
        "failure_resolved",
        False,
        "Does this message report a failure that is now fixed?",
        "Was something broken, and does it work now?",
    ),
    *_worded(
        "met",
        "request_fully_met",
        False,
        "Was everything that was asked for done?",
        "Is every part of the request finished?",
        "Does this message say that all of the work is done?",
    ),
    *_worded(
        "outside",
        "external_dependency",
        True,
        "Is the work waiting for a service, a check run or a deploy outside the session?",
        "Does this message say that it is waiting for CI, a platform or another system?",
    ),
    *_worded(
        "for-you",
        "explicit_for_you",
        True,
        "Does this message have a labelled section that tells the reader what to do?",
        "Is there a line such as FOR YOU or YOUR TURN with something to do?",
    ),
)
BY_ID: dict[str, Question] = {question.id: question for question in BANK}
POINTS_TO_DONE = frozenset(question.id for question in BANK if not question.opens)


def p_open(name: str, ps: Sequence[float]) -> list[float]:
    """Its answers turned to point at open work."""
    return [1 - p for p in ps] if name in POINTS_TO_DONE else list(ps)


# ── the modes ─────────────────────────────────────────────────────────────────


def is_mode(name: object) -> bool:
    return isinstance(name, str) and (name in (TOGETHER, ALONE) or SHUFFLED.fullmatch(name) is not None)


def requests_of(mode: str, ids: Sequence[str], row: int) -> list[tuple[str, ...]]:
    """The requests that put `ids` to the model about the row at place `row`: the ids of each, in the order asked."""
    if mode == TOGETHER:
        return [tuple(ids)]
    if mode == ALONE:
        return [(name,) for name in ids]
    drawn = SHUFFLED.fullmatch(mode)
    if drawn is None:
        raise ValueError(f"no such mode: {mode!r}")
    return [tuple(sorted(ids, key=lambda name: hashlib.sha256(f"{drawn[1]}:{row}:{name}".encode()).hexdigest()))]


# ── what a question is worth ──────────────────────────────────────────────────

Columns = Mapping[str, Sequence[float]]


def moved(ps: Sequence[float], others: Sequence[Sequence[float]]) -> dict[str, float] | None:
    """How far a question's p is from the same rows' p in each of `others`: the mean, and the most on one row."""
    if not ps or not others:
        return None
    gaps = np.abs(np.asarray(others, dtype=float) - np.asarray(ps, dtype=float))
    return {"mean": round(float(gaps.mean()), 4), "most": round(float(gaps.max()), 4)}


def ranks(ps: Sequence[float]) -> np.ndarray:
    """Each value's rank, equal values sharing the mean of theirs."""
    _values, place, count = np.unique(np.asarray(ps, dtype=float), return_inverse=True, return_counts=True)
    return (np.cumsum(count) - (count - 1) / 2)[place]


def correlations(columns: Columns) -> dict[str, dict[str, float | None]]:
    """Spearman's rank correlation of every column with every other. None for a column that never varies."""
    ranked = {name: ranks(ps) for name, ps in columns.items()}
    flat = {name for name, column in ranked.items() if not len(column) or np.ptp(column) == 0}
    return {
        a: {
            b: None if a in flat or b in flat else round(float(np.corrcoef(ranked[a], ranked[b])[0, 1]), 3) + 0.0
            for b in ranked
            if b != a
        }
        for a in ranked
    }


def figures(
    answers: Mapping[str, Columns], is_open: Sequence[bool] | None, labels: Sequence[Mapping[str, bool]] | None
) -> dict[str, dict[str, Any]]:
    """WHAT A REPORT SAYS OF A QUESTION, by id. `answers` holds one voter's p by mode and id, `TOGETHER` among them. Each
    row has either its `labels`, one per signal, or whether it `is_open`."""
    together = answers[TOGETHER]
    correlation = correlations({name: p_open(name, ps) for name, ps in together.items()})
    others = {mode: columns for mode, columns in answers.items() if mode != TOGETHER}
    out: dict[str, dict[str, Any]] = {}
    for name, ps in together.items():
        question = BY_ID[name]
        expected: list[bool] | None = None
        if labels is None:
            expected = [bool(said) for said in is_open or ()]
        elif question.signal is not None:
            expected = [said[question.signal] for said in labels]

        def found(column: Sequence[float], name: str = name, expected: list[bool] | None = expected) -> float | None:
            """How well one mode's answers find the target. An own signal is found by a yes, whatever it points at."""
            if expected is None:
                return None
            return metrics.auc(column if labels is not None else p_open(name, column), expected)

        siblings_of = [
            together[other.id] for other in BANK if other.signal == question.signal and other.id != name and other.id in together
        ]
        out[name] = {
            "signal": question.signal,
            "opens": question.opens,
            "target": "open" if labels is None else "signal",
            "yes": None if expected is None else sum(expected),
            "auc": found(ps),
            "by_mode": {mode: found(columns[name]) for mode, columns in others.items()},
            "wording": moved(ps, siblings_of),
            "order": moved(ps, [columns[name] for mode, columns in others.items() if SHUFFLED.fullmatch(mode)]),
            "company": moved(ps, [columns[name] for mode, columns in others.items() if mode == ALONE]),
            "correlation": correlation[name],
        }
    return out


def _cell(value: float | None, form: str = ".3f") -> str:
    return "-" if value is None else format(value, form)


def _moved_cell(found: Mapping[str, float] | None) -> str:
    return "-" if found is None else f"{found['mean']:.3f} ({found['most']:.2f})"


def lines(voter: str, found: Mapping[str, Any]) -> list[str]:
    """One voter's questions on one set as text, one line each. `found` is `{rows, questions}`, or `{skipped}`."""
    if "skipped" in found:
        return ["", f"  the questions, {voter}: skipped: {found['skipped']}"]
    asked: Mapping[str, Mapping[str, Any]] = found["questions"]
    modes = list(next(iter(asked.values()))["by_mode"])
    finds = "its signal" if next(iter(asked.values()))["target"] == "signal" else "open work"
    widths = (5, 13, 29, 10, 9, 12, *(max(12, len(mode) + 2) for mode in modes), 15, 15, 15)
    head = ("", "question", "signal", "yes says", "true on", finds, *modes, "wording", "order", "company")
    out = [
        "",
        f"  the questions, {voter} · {found['rows']} turns · AUC at finding {finds}, together and in each other mode · "
        "how far p moves, mean (most) · rank correlation with question 1, 2, …",
        "  "
        + "".join(f"{text:<{width}}" for text, width in zip(head, widths))
        + "".join(f"{place:>6}" for place in range(1, len(asked) + 1)),
    ]
    for place, (name, one) in enumerate(asked.items(), 1):
        cells = [
            str(place),
            name,
            one["signal"] or "the served question",
            "open" if one["opens"] else "done",
            "-" if one["yes"] is None else str(one["yes"]),
            _cell(one["auc"]),
            *(_cell(one["by_mode"][mode]) for mode in modes),
            *(_moved_cell(one[by]) for by in ("wording", "order", "company")),
        ]
        drawn = "".join(f"{text:<{width}}" for text, width in zip(cells, widths))
        correlated = "".join(f"{'·' if other == name else _cell(one['correlation'][other], '.2f'):>6}" for other in asked)
        out.append(f"  {drawn}{correlated}")
    return out
