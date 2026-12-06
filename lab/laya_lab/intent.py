"""`laya-lab intent-bench`: does Laya read a prompt's intent better than the `?` rule? The measurement `INTENT_MODE` moves on.

    laya-lab intent-bench                 # the public suite and the operator's READ / DONE grades, base model, on MPS
    laya-lab intent-bench --device cpu

The question, its cut, its cost rule and the modes: owned by bridge/tldrack/open_work.py § An answer to read — see the
note there. Two sets, two voters.
- `suite`: lab/golden/agent-turn-intent.jsonl, invented prompts. The wording was chosen on it, so it flatters Laya.
- `grades`: every turn the operator graded READ (an answer to read) or DONE on LAYA REVIEW (`review_data.grade_of`)
  whose prompt the store knows (`open_work_data.read_sides`: the export's requests, then the session ledger's, which
  holds Codex turns and turns whose transcript is gone), found by the turn's own key or its judged state's. A turn
  nobody typed a prompt for asks nothing whatever its grade, and a turn whose prompt the store never heard is unknown:
  both are counted, neither is scored.
- voters: `rule` (`open_work.asks_question`, p 1 or 0) and `laya` (`INTENT_QUESTION` on `INTENT_MODEL`).

Per set: AUC, then at `ASKED_AT` accuracy, missed and false 📖; the cut the cost rule picks over `SWEEP`; and McNemar on
per-row costs both ways (`metrics.paired_test`). LIVE IS EARNED (`earned`) when Laya beats the rule on the grades,
one-sided p < `LIVE_P`, and the rule does not beat Laya on the suite. Then `INTENT_MODE = "live"` lands with the
numbers this prints. Numbers only: no prompt's text leaves the store.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from laya_lab import siblings  # noqa: F401  (puts tldrack and laya_bridge on sys.path)
from laya_lab import infer
from laya_lab import open_work_data as source
from laya_lab.golden import SUITES, load_cases
from laya_lab.metrics import at_cut, auc, paired_test, pick_cut, warning_costs
from laya_bridge import paths, review_data
from tldrack import open_work

SUITE = "agent-turn-intent"
#: The cuts the cost rule chooses among: the intent p sits low on the base model, so the sweep starts at 0.05.
SWEEP = tuple(round(0.05 * i, 2) for i in range(1, 20))
#: Laya must beat the rule on the grades at least this surely (one-sided, exact McNemar on per-row costs).
LIVE_P = 0.05
#: The grades a READ or a DONE counts as: `review_data.grade_of`'s classes for a turn that was not left open.
READ, DONE = "read", "done"


def graded_requests(base: Path) -> tuple[list[str], list[bool], dict[str, int]]:
    """`(prompts, expected, counts)`: each READ (True) or DONE (False) grade's prompt, and how many grades had none
    (`untyped`) or one the store never heard (`unknown`). Refuses an unreadable operator log (`operator_fold`)."""
    fold = source.operator_fold(base)
    sides = source.read_sides(base)
    found = review_data.texts(base, source.SURFACE)
    by_judged: dict[str, str | None] = {}
    for key, text in found.items():
        known, request = sides.request(key, text)
        if known:  # the rack grades a turn by the state it judged: that key finds the export's prompt too
            by_judged.setdefault(source.judged_key(text), request)
    prompts: list[str] = []
    expected: list[bool] = []
    counts = {"read": 0, "done": 0, "untyped": 0, "unknown": 0}
    for key, label in fold.labels.items():
        grade = review_data.grade_of(label)
        if grade not in (READ, DONE):
            continue
        known, request = sides.request(key, found[key]) if key in found else (key in sides.requests, sides.requests.get(key))
        if not known and key in by_judged:
            known, request = True, by_judged[key]
        if not known:
            counts["unknown"] += 1
            continue
        if request is None:
            counts["untyped"] += 1
            continue
        prompts.append(request)
        expected.append(grade == READ)
        counts[grade] += 1
    return prompts, expected, counts


def voter_block(probabilities: Sequence[float], expected: Sequence[bool]) -> dict[str, Any]:
    """One voter on one set: AUC, the numbers at `ASKED_AT`, the cost rule's pick over `SWEEP`, the per-row costs. Pure."""
    return {
        "auc": auc(probabilities, expected),
        "at": at_cut(probabilities, expected, open_work.ASKED_AT),
        "pick": pick_cut([at_cut(probabilities, expected, cut) for cut in SWEEP], open_work.FALSE_ASKED_COST),
        "costs": warning_costs(probabilities, expected, open_work.ASKED_AT, open_work.FALSE_ASKED_COST),
    }


def compare(rule: Sequence[float], laya: Sequence[float], expected: Sequence[bool]) -> dict[str, Any]:
    """Both voters on one set, and McNemar both ways: `laya_better` (is the rule worse?) and `laya_worse`. Pure."""
    blocks = {"rule": voter_block(rule, expected), "laya": voter_block(laya, expected)}
    return {
        "n": len(expected),
        "read": sum(expected),
        **blocks,
        "laya_better": paired_test(blocks["rule"]["costs"], blocks["laya"]["costs"]),
        "laya_worse": paired_test(blocks["laya"]["costs"], blocks["rule"]["costs"]),
    }


def earned(suite: dict[str, Any], grades: dict[str, Any] | None) -> tuple[bool, str]:
    """Has Laya earned `live`? Pure. On the grades it must beat the rule (p < `LIVE_P`); on the suite the rule must
    not beat it at the same bar."""
    if grades is None or not grades["n"]:
        return False, "no graded turn with a prompt yet"
    if suite["laya_worse"]["p"] < LIVE_P:
        return False, f"the rule beats Laya on the suite (p {suite['laya_worse']['p']})"
    if grades["laya_better"]["p"] >= LIVE_P:
        return False, (
            f"Laya does not beat the rule on the grades yet (p {grades['laya_better']['p']}, "
            f"{grades['laya_better']['discordant']} rows where they disagree)"
        )
    return True, f"Laya beats the rule on the grades (p {grades['laya_better']['p']}) and is not worse on the suite"


def report_lines(name: str, found: dict[str, Any]) -> list[str]:
    """One set as a readout: numbers only."""
    lines = [f"  {name}: {found['n']} prompts · {found['read']} ask for an answer"]
    for voter in ("rule", "laya"):
        block = found[voter]
        head = block["at"]
        lines.append(
            f"    {voter:<5} AUC {block['auc'] if block['auc'] is not None else '–'} · at {open_work.ASKED_AT}: accuracy "
            f"{head['accuracy']} · missed 📖 {head['missed_open']} · false 📖 {head['false_warnings']} · "
            f"cost rule picks {block['pick']['at']}"
        )
    # `laya_better` is `paired_test(rule, laya)`: its "worse" rows are the rule's, so Laya's better ones.
    test = found["laya_better"]
    lines.append(f"    paired: Laya better on {test['worse']} prompts, worse on {test['better']} · one-sided p {test['p']}")
    return lines


def run(base: Path, *, device: str = "mps", router: Any = None) -> int:
    suite = SUITES[SUITE]
    cases = load_cases(paths.PUBLIC_GOLDEN_DIR / f"{SUITE}.jsonl", suite.text_field)
    suite_prompts = [suite.text(case) for case in cases]
    suite_expected = [case["expected"] for case in cases]
    prompts, expected, counts = graded_requests(base)
    router = router if router is not None else infer.open_router(base, device, {})
    every = [*suite_prompts, *prompts]
    laya = infer.predict_noul(router, open_work.INTENT_MODEL, [open_work.intent_state(text) for text in every], suite.question)
    rule = [1.0 if open_work.asks_question(text) else 0.0 for text in every]
    cut = len(suite_prompts)
    on_suite = compare(rule[:cut], laya[:cut], suite_expected)
    on_grades = compare(rule[cut:], laya[cut:], expected) if expected else None
    print(
        f"[laya-lab] intent-bench · q v{open_work.INTENT_VERSION} on {open_work.INTENT_MODEL} · cut {open_work.ASKED_AT} · "
        f"mode {open_work.INTENT_MODE}"
    )
    for line in report_lines("suite", on_suite):
        print(line)
    print(
        f"  grades: {counts['read']} READ + {counts['done']} DONE with a prompt · {counts['untyped']} nobody typed · "
        f"{counts['unknown']} whose prompt the store never heard"
    )
    if on_grades is not None:
        for line in report_lines("grades", on_grades)[1:]:
            print(line)
    ok, why = earned(on_suite, on_grades)
    print(f"  live: {'EARNED' if ok else 'not yet'}: {why}")
    return 0
