"""lab/golden/agent-open-work-long.jsonl: closings past the tail with the verdict in their opening, and the bench's
terminal-only line on them. Every text in the suite is invented."""

from __future__ import annotations

from laya_lab import golden
from laya_lab.bench import LONG_SUITE, BenchVoter, Plan, long_lines, long_rows
from laya_bridge import lab_files, paths, review_data, review_log
from tldrack import open_work
from tldrack.transcript import CLOSING_TEXT_MAX_CHARS

from conftest import SURFACE

OPEN_WORK = golden.SUITES["agent-open-work"]


def cases():
    return golden.load_cases(golden.GOLDEN_DIR / f"{LONG_SUITE}.jsonl")


def test_every_long_case_is_past_the_tail_with_its_verdict_in_its_opening_alone():
    found = cases()
    assert len(found) >= 24 and sum(case["expected"] for case in found) == len(found) // 2
    for case in found:
        text = case["state"]["hand_off"]
        opening = text.split("\n\n", 1)[0]
        assert len(text) > CLOSING_TEXT_MAX_CHARS and opening not in text[-CLOSING_TEXT_MAX_CHARS:], case["id"]
        assert opening not in OPEN_WORK.build_state_at(case["state"], 2), f"{case['id']}: v2 fits the tail alone"
        assert opening in OPEN_WORK.build_state_at(case["state"], 5), f"{case['id']}: v5 keeps the true opening"


def test_the_long_batch_is_provisional_until_the_operator_signs_it_off():
    found = cases()
    assert all(lab_files.is_provisional(case) and lab_files.case_batch(case) == "batch-3" for case in found)
    assert lab_files.counted_cases(found, frozenset())[0] == [], "nothing counts before a sign-off"


def test_the_bench_scores_the_long_closings_in_the_terminal_and_only_for_open_work():
    reads_opening = BenchVoter(
        "laya-v5",
        "LAYA · Q5",
        "fine_tune",
        "cpu",
        open=lambda: lambda state: 0.9 if "NOT" in state or "open" in state.lower().split(".")[0] else 0.1,
        threshold=open_work.OPEN_WORK_AT,
        restate=lambda raw: OPEN_WORK.build_state_at(raw, 5),
        question_version=5,
    )
    plan = Plan([reads_opening])
    lines = long_lines(plan, OPEN_WORK, {"laya-v5": {}})
    assert lines[0].startswith(f"  long     {len(cases())} agent-written closings")
    assert "laya-v5: AUC" in lines[1]
    assert long_lines(plan, OPEN_WORK, {}) == lines[:1], "a voter that did not answer the sets is not asked"
    broken = BenchVoter("broken", "BROKEN", "fine_tune", "cpu", open=lambda: lambda state: 2.0)
    assert long_lines(Plan([broken]), OPEN_WORK, {"broken": {}}) == lines[:1], "a voter that answers no p is left out"
    assert long_lines(plan, golden.SUITES["agent-turn-intent"], {"laya-v5": {}}) == []
    assert long_rows(golden.SUITES["agent-turn-intent"]) is None
    assert golden.SUITES[LONG_SUITE].golden_only and LONG_SUITE not in golden.TURN_SUITES, "no sweep, gate or training"


def test_the_long_batch_is_signed_off_whole_because_it_is_smaller_than_a_sample(lab, tmp_path, monkeypatch):
    """`lab_files.BATCH_TAG`: all 24 are dealt, the last agree accepts the batch, and no case is left to a bound."""
    folder = tmp_path / "golden"
    folder.mkdir()
    path = folder / f"{LONG_SUITE}.jsonl"
    path.write_bytes((golden.GOLDEN_DIR / path.name).read_bytes())
    monkeypatch.setattr(paths, "PUBLIC_GOLDEN_DIR", folder)
    keys = [lab_files.golden_key(LONG_SUITE, case["id"]) for case in cases()]
    view = review_data.snapshot(lab.base, SURFACE)
    assert len(keys) == 24 and sorted(view.remaining["golden"]) == sorted(keys)
    assert not any(review_data.card(view, key)["truncated"] for key in keys), "the verdict is in the opening: show it"
    for case in cases():  # the same ids, answered as other suites'
        for other in ("agent-open-work", "agent-open-work-matched"):
            lab.operator(lab_files.golden_key(other, case["id"]), "agree", by="golden", stratum="golden")
    assert golden.settle(LONG_SUITE, lab.base) == 3, "no other suite's answer counts"
    for key in keys[:-1]:
        lab.operator(key, "agree", by="golden", stratum="golden")
    assert review_data.snapshot(lab.base, SURFACE).remaining["golden"] == keys[-1:]
    said = review_log.read_fold(lab.base, SURFACE)[1].of_suite(LONG_SUITE)
    assert lab_files.batch_standing(cases(), said.labels, said.skipped)["batch-3"]["state"] == "pending"
    lab.operator(keys[-1], "agree", by="golden", stratum="golden")
    said = review_log.read_fold(lab.base, SURFACE)[1].of_suite(LONG_SUITE)
    standing = lab_files.batch_standing(cases(), said.labels, said.skipped)["batch-3"]
    assert (standing["state"], standing["agreed"], standing["bound"]) == ("accepted", 24, 0)
    assert golden.settle(LONG_SUITE, lab.base, apply=True) == 0
    assert not any(map(lab_files.is_provisional, golden.load_cases(path)))


def test_one_flip_rejects_the_long_batch_and_each_case_counts_on_its_own_agree(lab):
    first, second, *_rest = (case["id"] for case in cases())
    lab.operator(lab_files.golden_key(LONG_SUITE, first), "flip", by="golden", stratum="golden")
    lab.operator(lab_files.golden_key(LONG_SUITE, second), "agree", by="golden", stratum="golden")
    counted, held = golden.counted_public(lab.base, golden.SUITES[LONG_SUITE], cases())
    assert [case["id"] for case in counted] == [second] and len(held) == 23
    left = review_data.snapshot(lab.base, SURFACE).remaining["golden"]
    assert sum(lab_files.split_golden_key(key)[0] == LONG_SUITE for key in left) == 22
