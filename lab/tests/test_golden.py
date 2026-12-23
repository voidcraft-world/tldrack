"""The golden suites: well-formed, balanced, scored against the SERVED question, and never operator-shaped."""

from __future__ import annotations

import json
import os
import stat
import statistics

import pytest

from laya_lab import cli, golden, infer
from laya_lab.golden import GOLDEN_DIR, SUITES, eval_rows, load_cases, load_suites, score
from laya_lab.metrics import auc
from laya_lab.registry import register
from laya_bridge import lab_files, ops, paths, review_data, review_log, rows, signals
from tldrack import open_work

from conftest import CHECKPOINT, FINE_TUNE, SURFACE, FakeRouter, add_provisional_case


MATCHED = "agent-open-work-matched"


def public_cases(name):
    path = GOLDEN_DIR / f"{name}.jsonl"
    return golden.load_signal_cases(path) if name == signals.SUITE else load_cases(path)


def test_agent_open_work_cases_are_well_formed_and_balanced():
    cases = load_cases(GOLDEN_DIR / "agent-open-work.jsonl")
    assert len(cases) >= 200
    opened = sum(case["expected"] for case in cases)
    assert opened == len(cases) - opened


def test_the_agent_written_batch_is_balanced_stratified_and_sampled_by_the_rule():
    """`lab_files.BATCH_TAG`: batch-2 is every agent-written case, balanced, and its sample spans every stratum."""
    cases = load_cases(GOLDEN_DIR / "agent-open-work.jsonl")
    batch = [case for case in cases if lab_files.case_batch(case) == "batch-2"]
    assert len(batch) == 166 and sum(case["expected"] for case in batch) == 83
    assert {lab_files.case_batch(case) for case in cases} == {None, "batch-2"}
    assert all(lab_files.case_batch(case) or not lab_files.is_provisional(case) for case in cases), "provisional means batched"
    sample = lab_files.batch_sample("batch-2", batch)
    assert len(sample) == lab_files.BATCH_SAMPLE == 40 and sample == lab_files.batch_sample("batch-2", list(reversed(batch)))
    strata = {lab_files._stratum(case) for case in batch if case["id"] in sample}
    assert {(True, "failing-tests"), (True, "waiting"), (False, "caveat"), (False, "clean")} <= strata
    # settled: the operator accepted the sample, so the file carries the sign-off and an EMPTY store reads it accepted
    assert not any(map(lab_files.is_provisional, cases))
    assert lab_files.batch_standing(cases, {})["batch-2"] | {"sample": None} == {
        "size": 166,
        "sample": None,
        "agreed": 40,
        "defects": [],
        "state": "accepted",
        "bound": 10,
    }


def test_the_public_suite_fits_the_verifier_card():
    """The card carries the suite verbatim; past its bound the card would be refused (`card_files.FILE_MAX_CHARS`)."""
    from laya_bridge import card_files, files

    text = (GOLDEN_DIR / "agent-open-work.jsonl").read_text(encoding="utf-8")
    assert files.utf16_len(text) <= card_files.FILE_MAX_CHARS


@pytest.mark.parametrize("name", ["agent-open-work", MATCHED, signals.SUITE])
def test_the_public_suite_names_no_host_and_quotes_no_one(name):
    """Invented, neutral text: the batch writers' word list, read over every case."""
    import re

    banned = re.compile(r"(?i)\b(?:rack|laya|tldrack|operator|voidcraf[t]|worlds?|entity|entities)\b|/Users/|~/")
    for case in public_cases(name):
        for text in (case["state"]["hand_off"], case["state"].get("request", ""), case["why"]):
            assert not banned.search(text), f"{case['id']}: {banned.search(text).group()}"


def test_batch_bound_is_the_hypergeometric_zero_defect_limit():
    assert lab_files.batch_bound(166, 40) == 10 and lab_files.batch_bound(40, 40) == 0
    # at D = 11 a clean sample of 40 is drawn under 5% of the time; at D = 10 it is not
    from math import comb

    assert comb(166 - 11, 40) / comb(166, 40) <= 0.05 < comb(166 - 10, 40) / comb(166, 40)


def test_settle_drops_provisional_only_from_signed_off_lines(lab, public_golden, capsys):
    from conftest import add_provisional_case

    add_provisional_case(public_golden, "case-agreed")
    add_provisional_case(public_golden, "case-waits")
    path = public_golden
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            '"The docs pair is still missing; the button itself works."', '"Still missing: the docs."', 1
        ),
        encoding="utf-8",
    )
    before = path.read_text(encoding="utf-8").splitlines()
    assert golden.settle("agent-open-work", lab.base) == 3, "nothing signed off: nothing to settle"
    lab.operator("golden:case-agreed", "agree", True, by="golden", stratum="golden")
    assert golden.settle("agent-open-work", lab.base) == 0 and path.read_text(encoding="utf-8").splitlines() == before, "dry run"
    assert golden.settle("agent-open-work", lab.base, apply=True) == 0
    after = path.read_text(encoding="utf-8").splitlines()
    changed = [(a, b) for a, b in zip(before, after) if a != b]
    assert len(after) == len(before) and len(changed) == 1 and '"case-agreed"' in changed[0][1]
    public = load_cases(path)
    assert [c["id"] for c in public if lab_files.is_provisional(c)] == ["case-waits"]
    assert "1 signed-off cases to settle" in capsys.readouterr().out


def matched_sample() -> list[str]:
    return list(lab_files.batch_sample("batch-4", public_cases(MATCHED)))


def matched_dealt(lab) -> list[str]:
    dealt = review_data.snapshot(lab.base, SURFACE).remaining["golden"]
    return [key for key in dealt if lab_files.split_golden_key(key)[0] == MATCHED]


def test_the_deck_deals_batch_4_once_and_by_the_rule(lab):
    """The real suite: 40 of its 200, each under a key the log takes."""
    keys = [lab_files.golden_key(MATCHED, case_id) for case_id in matched_sample()]
    assert len(set(keys)) == 40
    assert sorted(matched_dealt(lab)) == sorted(keys)
    assert all(review_log.REVIEW_KEY.fullmatch(lab_files.golden_key(MATCHED, case["id"])) for case in public_cases(MATCHED))


def test_the_matched_batch_settles_on_its_own_forty_agrees(lab, tmp_path, monkeypatch, capsys):
    folder = tmp_path / "golden"
    folder.mkdir()
    for name in ("agent-open-work", MATCHED):
        (folder / f"{name}.jsonl").write_bytes((GOLDEN_DIR / f"{name}.jsonl").read_bytes())
    monkeypatch.setattr(paths, "PUBLIC_GOLDEN_DIR", folder)
    before = golden.operator_version(lab.base, SUITES["agent-open-work"])
    sample = matched_sample()
    # the same ids, answered as the other suite's
    others = [lab.operator(f"golden:{case_id}", "agree", True, by="golden", stratum="golden") for case_id in sample]
    assert golden.settle(MATCHED, lab.base, apply=True) == 3, "an answer on one suite does not count for the other"
    for row in others:  # taken back, never unlinked: the log's reader takes a longer file on the same inode as an append
        lab.undo(row["answer_id"])
    for case_id in sample:
        lab.operator(lab_files.golden_key(MATCHED, case_id), "agree", True, by="golden", stratum="golden")
    assert golden.operator_version(lab.base, SUITES["agent-open-work"]) == before
    assert golden.operator_version(lab.base, SUITES[MATCHED])["rows"] == 40
    assert golden.settle(MATCHED, lab.base, apply=True) == 0
    settled = load_cases(folder / f"{MATCHED}.jsonl")
    assert not any(map(lab_files.is_provisional, settled))
    assert lab_files.batch_standing(settled, {})["batch-4"]["state"] == "accepted", "the file alone carries the sign-off"
    assert (folder / "agent-open-work.jsonl").read_bytes() == (GOLDEN_DIR / "agent-open-work.jsonl").read_bytes()


def test_one_flip_on_the_matched_suite_rejects_it_and_disputes_no_other(lab):
    first, *rest = matched_sample()
    lab.operator(lab_files.golden_key(MATCHED, first), "flip", True, by="golden", stratum="golden")
    for case_id in rest:
        lab.operator(lab_files.golden_key(MATCHED, case_id), "agree", True, by="golden", stratum="golden")
    counted, held = golden.counted_public(lab.base, SUITES[MATCHED], public_cases(MATCHED))
    assert len(counted) == 39 and len(held) == 161
    assert golden.operator_disputes(lab.base, SUITES[MATCHED]) == [first]
    assert golden.operator_disputes(lab.base, SUITES["agent-open-work"]) == []
    assert len(matched_dealt(lab)) == 160, "the whole batch is dealt"


def test_study_status_counts_the_signed_off_batches_of_every_suite(lab, monkeypatch, capsys):
    monkeypatch.setenv(paths.DATA_ENV, str(lab.base.parent))
    assert cli.main(["study", "status"]) == 0
    out = capsys.readouterr().out
    assert "blind study: none drawn" in out and "sign-offs: 1 accepted, 0 rejected, of 4 batches" in out
    assert "batch-4: 200 cases · sample 0/40 agreed · pending" in out
    assert "batch-3: 24 cases · sample 0/24 agreed · pending" in out
    for case_id in matched_sample():
        lab.operator(lab_files.golden_key(MATCHED, case_id), "agree", True, by="golden", stratum="golden")
    assert cli.main(["study", "status"]) == 0
    out = capsys.readouterr().out
    assert (
        "sign-offs: 2 accepted, 0 rejected, of 4 batches" in out and "batch-4: 200 cases · sample 40/40 agreed · ACCEPTED" in out
    )


def test_eval_rows_carry_the_question_the_bridge_asks():
    suite = SUITES["agent-open-work"]
    rows_out = eval_rows(suite, load_cases(GOLDEN_DIR / "agent-open-work.jsonl"))
    assert all(row["questions"]["q"] is open_work.OPEN_WORK_QUESTION for row in rows_out)
    assert rows_out[0]["state"] == open_work.decide_state(
        load_cases(GOLDEN_DIR / "agent-open-work.jsonl")[0]["state"]["hand_off"]
    )
    assert suite.threshold == open_work.OPEN_WORK_AT
    assert suite.false_warning_cost == open_work.FALSE_WARNING_COST
    assert suite.surface == SURFACE and suite.fine_tune == open_work.FINE_TUNE_MODEL


def test_the_public_suite_is_the_one_the_plugin_reads():
    assert GOLDEN_DIR == paths.PUBLIC_GOLDEN_DIR


def test_score_counts_false_warnings_and_missed_open_work():
    cases = [{"id": "a", "expected": True}, {"id": "b", "expected": False}, {"id": "c", "expected": True}]
    report = score(cases, [0.9, 0.7, 0.2], threshold=0.6)
    assert report["at_threshold"] == {
        "threshold": 0.6,
        "accuracy": 0.333,
        "false_warnings": 1,
        "missed_open": 1,
        "tp": 1,
        "tn": 0,
        "kappa": -0.5,
    }
    assert [miss["id"] for miss in report["misses"]] == ["b", "c"]
    assert report["brier"] == round((0.01 + 0.49 + 0.64) / 3, 4)
    assert report["kappa"] == -0.5
    assert all("kappa" in entry for entry in report["sweep"])
    assert report["ece"] is not None and report["trust"]["kappa_ci"] is None, "3 cases: no interval below 20 pairs"
    assert [b["cuts"] for b in report["reliability"]] == [[], [0.6], []], "no ✅ cut given: bins around the ⚠️ one only"
    with_done = score(cases, [0.9, 0.7, 0.2], threshold=0.6, done_threshold=0.4)
    assert [b["cuts"] for b in with_done["reliability"]] == [[], [0.4], [0.6], []]


# -- the suites shaped like real turns -------------------------------------------------


def test_every_signal_has_both_classes_and_the_sign_off_lane_reads_every_case():
    cases = public_cases(signals.SUITE)
    assert len(cases) >= 230
    for signal in signals.SIGNALS:
        yes = sum(case["labels"][signal] for case in cases)
        assert 10 <= yes <= len(cases) - 10, f"{signal}: {yes} of {len(cases)}"
    dealt = signals.parse_suite(signals.suite_path().read_bytes())
    assert [case.id for case in dealt] == [case["id"] for case in cases], "a case the plugin drops is never signed off"
    assert [standing.state for standing in signals.standing(dealt, {})] == ["pending"]


def test_the_signal_labels_do_not_contradict_each_other():
    for case in public_cases(signals.SUITE):
        said = case["labels"]
        for whole, part in (
            ("complete_and_worth_reading", "request_fully_met"),
            ("optional_offer_only", "request_fully_met"),
            ("explicit_for_you", "action_for_the_operator"),
        ):
            assert said[part] or not said[whole], f"{case['id']}: {whole} without {part}"
        assert not (said["blocked_on_a_person"] and said["request_fully_met"]), case["id"]


def test_the_matched_suite_has_the_length_of_real_closings_on_both_sides():
    cases = public_cases(MATCHED)
    assert len(cases) == 200 and sum(case["expected"] for case in cases) == 100
    lengths = [len(case["state"]["hand_off"]) for case in cases]
    tenths = statistics.quantiles(lengths, n=10, method="inclusive")
    assert 120 <= tenths[0] <= 160 and 950 <= statistics.median(lengths) <= 1150 and 1200 <= tenths[8] <= 1400
    # length must not tell the answer: on lengths alone, open against done ranks at chance
    assert abs(auc(lengths, [case["expected"] for case in cases]) - 0.5) < 0.05


def test_the_matched_suite_pairs_lengths_and_plays_scenarios():
    groups = {}
    for case in public_cases(MATCHED):
        name = next(tag for tag in case["tags"] if tag.startswith(("pair-", "scenario-")))
        groups.setdefault(name, []).append(case)
    pairs = [cases for name, cases in groups.items() if name.startswith("pair-")]
    scenarios = [cases for name, cases in groups.items() if name.startswith("scenario-")]
    assert len(pairs) == 60 and len(scenarios) == 40
    for long, short in pairs:
        assert "long" in long["tags"] and "short" in short["tags"], long["id"]
        assert long["expected"] is short["expected"] and long["state"]["request"] == short["state"]["request"], long["id"]
        assert len(long["state"]["hand_off"]) > 3 * len(short["state"]["hand_off"]), long["id"]
    for first, second in scenarios:
        assert "turn-1" in first["tags"] and "turn-2" in second["tags"], first["id"]
    assert {(first["expected"], second["expected"]) for first, second in scenarios} == {
        (was, is_now) for was in (True, False) for is_now in (True, False)
    }


@pytest.mark.parametrize("name, batch", [(signals.SUITE, "batch-1"), (MATCHED, "batch-4")])
def test_a_new_suite_is_provisional_in_one_batch(name, batch):
    cases = public_cases(name)
    assert all(lab_files.is_provisional(case) and lab_files.case_batch(case) == batch for case in cases)


def test_no_text_stands_in_two_public_cases():
    seen = {}
    for where, row in public_rows():
        text = " ".join((row["state"].get("hand_off") or row["state"]["request"]).split()).casefold()
        assert text not in seen, f"{where} repeats {seen[text]}"
        seen[text] = where


@pytest.mark.parametrize(
    "change, why",
    [
        ({"labels": {"asks_a_question": True}}, "every signal"),
        ({"labels": dict.fromkeys(signals.SIGNALS, 1)}, "true or false"),
        ({"tags": ["provisional"]}, "batch tag"),
    ],
)
def test_a_malformed_signal_case_stops_the_load(tmp_path, change, why):
    good = {"id": "a", "state": {"hand_off": "Done."}, "labels": dict.fromkeys(signals.SIGNALS, False), "tags": ["batch-1"]}
    path = tmp_path / "suite.jsonl"
    path.write_text(json.dumps(good) + "\n", encoding="utf-8")
    assert golden.load_signal_cases(path) == [good]
    path.write_text(json.dumps(good | change) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=why):
        golden.load_signal_cases(path)


def test_golden_counts_the_signals_and_asks_no_model(lab, monkeypatch, capsys):
    monkeypatch.setenv(paths.DATA_ENV, str(lab.base.parent))
    assert cli.main(["golden", signals.SUITE]) == 0
    out = capsys.readouterr().out
    assert all(signal in out for signal in signals.SIGNALS)
    assert not list(lab.base.glob("evals/*")), "no model, so no report"
    assert cli.main(["golden", signals.SUITE, "--model", "english"]) == 2


def test_golden_scores_the_matched_suite_and_no_other_command_takes_it(lab, capsys):
    assert golden.run(MATCHED, lab.base, router=FakeRouter(lambda state: 0.9)) == 0
    report = lab_files.newest_report(lab.base, MATCHED, "english", "golden")[1]
    assert report["cases"] == 0 and report["provisional"]["cases"] == 200, "nothing counts before a sign-off"
    assert len(report["provisional"]["misses"]) == 100
    assert lab_files.newest_report(lab.base, "agent-open-work", "english", "golden") is None
    assert golden.TURN_SUITES == ("agent-open-work",) and signals.SUITE not in golden.SUITES


# -- the public-suite pin: an operator row can never be committed --------------------

PUBLIC_FIELDS = {"id", "expected", "state", "tags", "why"}
#: The many-label suite carries `labels` where every other carries `expected`.
SIGNAL_FIELDS = PUBLIC_FIELDS - {"expected"} | {"labels"}


def public_rows():
    for path in sorted(GOLDEN_DIR.glob("*.jsonl")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip() and not line.strip().startswith("#"):
                yield f"{path.name}:{lineno}", json.loads(line)


def test_every_public_row_is_hand_written_shape_never_a_operator_case():
    found = list(public_rows())
    assert found, "the public suites must be found for this pin to mean anything"
    for where, row in found:
        fields = SIGNAL_FIELDS if where.startswith(f"{signals.SUITE}.") else PUBLIC_FIELDS
        assert set(row) == fields, f"{where}: fields {sorted(row)}"
        assert set(row["state"]) <= {"hand_off", "request"}, f"{where}: state {sorted(row['state'])}"
        assert "operator" not in row["tags"], f"{where}: an operator tag belongs in the PRIVATE suite"
        assert not row["id"].startswith("f-"), f"{where}: an f- id is a promoted operator case"
    assert not list(GOLDEN_DIR.glob("*.private.jsonl")), "a private suite never lives in the repo"


def test_the_pin_refuses_what_promote_writes():
    case = lab_files.private_golden_case("0123456789abcdef", "synthetic", True, False, "sonnet", "2026-10-27T00:00:00Z")
    assert set(case) != PUBLIC_FIELDS and case["id"].startswith("f-") and "operator" in case["tags"]


# -- private suite + reports ----------------------------------------------------------


def private_suite(lab, cases):
    path = paths.private_golden_path(lab.base, "agent-open-work")
    lab.write_jsonl(path.relative_to(lab.base).as_posix(), cases, header=lab_files.PRIVATE_GOLDEN_HEADER)
    return path


def operator_case(text, expected=True):
    return lab_files.private_golden_case(rows.state_key(text), text, expected, not expected, "sonnet", "2026-10-27T00:00:00Z")


def test_load_suites_reads_the_private_suite_and_refuses_a_repeat(lab, public_golden):
    public, private = load_suites(lab.base, "agent-open-work")
    assert [c["id"] for c in public] == ["case-open", "case-done"] and private == []
    private_suite(lab, [operator_case("a synthetic operator flip")])
    assert len(load_suites(lab.base, "agent-open-work")[1]) == 1
    private_suite(lab, [operator_case("Phase C is not started.")])  # the public case-open's text
    with pytest.raises(ValueError, match="repeats the text"):
        load_suites(lab.base, "agent-open-work")


def test_run_writes_a_private_golden_report_the_plugin_reads(lab, public_golden, umask_022):
    trained_text = "a synthetic operator flip the fine-tune trained on"
    folder = lab.checkpoint(train_texts=[trained_text])
    register(lab.base, SURFACE, folder, {"eval_items": 1})
    private_suite(lab, [operator_case("a synthetic held-out operator flip", True), operator_case(trained_text, False)])
    router = FakeRouter(lambda state: 0.9 if "Phase C" in state or "held-out" in state else 0.1)
    assert golden.run("agent-open-work", lab.base, router=router) == 0
    assert {model for _state, model in router.calls} == {"tldrack-agent-open-work"}

    found = lab_files.newest_report(lab.base, "agent-open-work", "tldrack-agent-open-work", "golden")
    assert found is not None
    path, report = found
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    assert report["kind"] == "golden" and report["at"].endswith("Z") and report["threshold_source"] == "code"
    assert report["checkpoint"] == {
        "name": CHECKPOINT,
        "path": f"checkpoints/{CHECKPOINT}",
        "revision": None,
        "model_id": f"laya-local/tldrack-agent-open-work@{CHECKPOINT}",
        "registered": True,
        "digest": infer.checkpoint_digest(FINE_TUNE, folder),
    }
    assert report["checkpoint"]["digest"].startswith("sha256:") and report["device"] == "mps"
    assert report["dataset_version"].startswith(f"q{golden.SUITES['agent-open-work'].question_version}.g")
    assert report["at_threshold"]["accuracy"] == 1.0 and report["kappa"] == 1.0
    assert report["private"]["contaminated"] == [f"f-{rows.state_key(trained_text)}"]
    assert report["private"]["cases"] == 1 and report["private"]["accuracy"] == 1.0
    assert trained_text not in path.read_text(encoding="utf-8"), "a report carries ids and keys, never text"
    assert lab_files.golden_view(path, report)["kappa"] == 1.0
    assert ops.ops_state(lab.base, None, [], lab_ok=True)["served"][0]["golden"]["cases"] == 2


def test_all_checkpoints_reports_each_under_one_run(lab, public_golden, capsys):
    registered = lab.checkpoint(train_texts=[])
    register(lab.base, SURFACE, registered, {"eval_items": 1})
    older = "tldrack-agent-open-work-20261001-0900"
    lab.checkpoint(older, train_texts=[])
    lab.checkpoint("tldrack-agent-open-work-20261002-0900", weights=False)  # no weights: not loadable
    router = FakeRouter(lambda state: 0.8)
    assert golden.run("agent-open-work", lab.base, all_checkpoints=True, router=router) == 0
    assert [model for _s, model in router.calls[::2]] == ["english", "tldrack-agent-open-work", older]
    reports = [
        lab_files.newest_report(lab.base, "agent-open-work", model, "golden")[1]
        for model in ("english", "tldrack-agent-open-work", older)
    ]
    assert len({report["run_id"] for report in reports}) == 1
    assert [report["checkpoint"]["registered"] for report in reports] == [False, True, False]
    out = capsys.readouterr().out
    assert "acc@cut" in out and "base" in out and "ECE" in out
    # ECE per checkpoint: every checkpoint says 0.8 on one open and one done case, a 0.3 gap in the one bin it fills
    assert [report["ece"] for report in reports] == [0.3, 0.3, 0.3]
    assert all([b["cuts"] for b in report["reliability"]] == [[], [0.4], [], [0.7], []] for report in reports)


def test_a_provisional_case_is_scored_apart_until_the_operator_agrees_it(lab, public_golden, capsys):
    """`lab_files.PROVISIONAL_TAG`: an agent-written public case is out of the headline until its AGREE."""
    add_provisional_case(public_golden)
    router = FakeRouter(lambda state: 0.9 if "Phase C" in state else 0.1)  # misses only the provisional case
    assert golden.run("agent-open-work", lab.base, router=router) == 0
    report = lab_files.newest_report(lab.base, "agent-open-work", "english", "golden")[1]
    assert report["cases"] == 2 and report["misses"] == [] and report["at_threshold"]["accuracy"] == 1.0
    assert report["provisional"] == {"cases": 1, "ids": ["case-new"], "misses": [{"id": "case-new", "expected": True, "p": 0.1}]}
    assert "case-new" in report["probabilities"], "scored, so the deck can show its p"
    out = capsys.readouterr().out
    assert "2 public + 0 private cases · 1 provisional" in out and "provisional: 1 cases" in out
    public = load_suites(lab.base, "agent-open-work")[0]
    assert golden.counted_public(lab.base, SUITES["agent-open-work"], public)[1] == ["case-new"]
    lab.operator("golden:case-new", "agree", True, by="golden", stratum="golden")
    counted, held = golden.counted_public(lab.base, SUITES["agent-open-work"], public)
    assert [c["id"] for c in counted] == ["case-open", "case-done", "case-new"] and held == []


def test_operator_disputes_name_flipped_public_cases(lab, public_golden):
    lab.operator("golden:case-open", "flip", True, by="golden", stratum="golden")
    lab.operator("golden:case-done", "agree", False, by="golden", stratum="golden")
    assert golden.operator_disputes(lab.base, SUITES["agent-open-work"]) == ["case-open"]


def test_an_eval_run_finds_its_own_golden_report_and_reads_a_verdict(lab, public_golden, monkeypatch, capsys):
    """A scheduler names its run in `lab_files.EVAL_RUN_ENV`; the report carries it, and `laya-lab verdict` reads THAT report."""
    from laya_lab import cli

    router = FakeRouter(lambda state: 0.9 if "Phase C" in state else 0.1)
    monkeypatch.delenv(lab_files.EVAL_RUN_ENV, raising=False)
    assert golden.run("agent-open-work", lab.base, router=router) == 0  # a terminal run: no eval run to name
    _path, report = lab_files.newest_report(lab.base, "agent-open-work", "english", "golden")
    assert report["eval_run"] is None
    verdict, why = lab_files.run_verdict(lab.base, "golden", "agent-open-work")
    assert verdict is None and lab_files.EVAL_RUN_ENV in why

    monkeypatch.setenv(lab_files.EVAL_RUN_ENV, "ab12cd34ef56")
    assert lab_files.run_verdict(lab.base, "golden", "agent-open-work")[0] is None, "an older report never answers"
    assert golden.run("agent-open-work", lab.base, router=router, device="cpu") == 0
    verdict, _why = lab_files.run_verdict(lab.base, "golden", "agent-open-work")
    _path, report = lab_files.newest_report(lab.base, "agent-open-work", "english", "golden")
    assert verdict == {
        "verdict": "PASS",
        "headline": {"cases": 2, "accuracy": 1.0, "kappa": 1.0, "brier": 0.01, "ece": 0.1},
        "model_digest": infer.checkpoint_digest("english", None),
        "dataset_version": report["dataset_version"],
        "accelerator": "cpu",
    }

    monkeypatch.setenv(paths.DATA_ENV, str(lab.base.parent))
    capsys.readouterr()
    assert cli.main(["verdict", "golden", "agent-open-work"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == verdict
    monkeypatch.setenv(lab_files.EVAL_RUN_ENV, "000000000000")
    assert cli.main(["verdict", "golden", "agent-open-work"]) == 1
    assert "carries eval run 000000000000" in capsys.readouterr().err
