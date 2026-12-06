"""`laya-lab intent-bench` (intent.py): the intent question against the `?` rule, on the suite and the operator's grades."""

from __future__ import annotations

import json

import pytest

from laya_lab import cli, golden, infer, intent
from laya_lab.open_work_data import judged_key
from laya_bridge import ledger, paths, review_log, rows
from tldrack import open_work

from conftest import SURFACE, FakeRouter

AT = "2026-11-30T01:02:03Z"  # after `review_data.READ_SINCE`, so a bare DONE is a grade


def grade(lab, text, *, read, answer="agree"):
    """The operator grades `text` READ (an answer to read) or DONE on LAYA REVIEW; `flip` says it is OPEN."""
    row = review_log.answer_row(
        answer_id=review_log.new_answer_id(),
        at=AT,
        surface=SURFACE,
        key=rows.state_key(text),
        stratum="sample",
        answer=answer,
        against={"by": "sonnet", "open": False},
        laya=None,
        decision_id=None,
        held_out=True,
        needs="read" if read else None,
    )
    with lab.path("data/agent-open-work-operator.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def requests_file(lab, requests):
    lab.write_jsonl(
        "data/agent-open-work-requests.jsonl",
        [{"key": rows.state_key(text), "request": request} for text, request in requests.items()],
    )


def test_the_intent_suite_is_the_bridge_s_question_on_the_prompt_alone():
    suite = golden.SUITES[intent.SUITE]
    assert (suite.surface, suite.question, suite.question_version) == (
        open_work.INTENT_SURFACE,
        open_work.INTENT_QUESTION,
        open_work.INTENT_VERSION,
    )
    assert suite.threshold == open_work.ASKED_AT and suite.text_field == "request"
    assert suite.build_state({"request": "Explain\n\nthe cold start."}) == "Explain the cold start."
    assert intent.SUITE not in golden.TURN_SUITES and "agent-open-work" in golden.TURN_SUITES


def test_the_public_intent_suite_loads_balanced_and_every_rule_trap_is_there():
    cases = golden.load_cases(golden.GOLDEN_DIR / f"{intent.SUITE}.jsonl", "request")
    assert len(cases) >= 60 and sum(case["expected"] for case in cases) == len(cases) // 2
    rule_wrong = [case for case in cases if open_work.asks_question(case["state"]["request"]) != case["expected"]]
    assert {tag for case in rule_wrong for tag in case["tags"]} >= {"question-mark", "no-question-mark", "mid-question"}


def test_a_case_without_its_suite_s_text_is_refused(tmp_path):
    path = tmp_path / "suite.jsonl"
    path.write_text(json.dumps({"id": "a", "expected": True, "state": {"hand_off": "x"}}) + "\n")
    with pytest.raises(ValueError, match="state.request is required"):
        golden.load_cases(path, "request")


def test_the_intent_surface_is_a_rack_surface_that_keeps_its_text():
    """The bridge tags the ask natively with a conversation, and the lab rescores a new wording on the kept prompts."""
    assert open_work.INTENT_SURFACE in ledger.RACK_SURFACES and open_work.INTENT_SURFACE in ledger.KEEP_TEXT


def test_graded_requests_reads_each_grade_s_prompt_by_either_key(lab):
    asked, ordered, nobody, never_heard, short_long = (
        "Here is the cache answer.",
        "Renamed the module.",
        "The task finished.",
        "Some answer no export heard.",
        "x" * 1_400 + " the long answer's end.",
    )
    lab.unlabelled([asked, ordered, nobody, short_long])
    requests_file(lab, {asked: "Explain the cache.", ordered: "Rename it, please?", nobody: None, short_long: "Why?"})
    grade(lab, asked, read=True)
    grade(lab, ordered, read=False)
    grade(lab, nobody, read=False)
    grade(lab, never_heard, read=True)
    grade(lab, "Phase C is not started.", read=False, answer="flip")  # OPEN: neither READ nor DONE
    fitted = open_work.decide_state(short_long)
    assert rows.state_key(fitted) == judged_key(short_long) != rows.state_key(short_long)
    grade(lab, fitted, read=True)  # graded from the rack: the ledger's key, the judged state's
    prompts, expected, counts = intent.graded_requests(lab.base)
    assert sorted(zip(prompts, expected)) == [("Explain the cache.", True), ("Rename it, please?", False), ("Why?", True)]
    assert counts == {"read": 2, "done": 1, "untyped": 1, "unknown": 1}


def test_compare_counts_who_is_cheaper_and_earned_needs_both_sets():
    expected = [True] * 6 + [False] * 6
    rule = [0.0] * 6 + [0.0] * 6  # never draws 📖: misses every answer
    laya = [0.9] * 6 + [0.05] * 6  # reads them all
    found = intent.compare(rule, laya, expected)
    assert found["laya"]["at"]["missed_open"] == 0 and found["rule"]["at"]["missed_open"] == 6
    assert found["laya_better"]["p"] < intent.LIVE_P <= found["laya_worse"]["p"]
    assert intent.earned(found, found)[0] is True
    assert intent.earned(found, None) == (False, "no graded turn with a prompt yet")
    worse = intent.compare(laya, rule, expected)  # the rule reads them, Laya does not
    assert intent.earned(worse, found)[0] is False and "the rule beats Laya on the suite" in intent.earned(worse, found)[1]
    tie = intent.compare(rule[:2], laya[:2], expected[:2])
    assert intent.earned(found, tie)[0] is False


def test_the_bench_prints_numbers_and_never_a_prompt(lab, capsys):
    secret = "Explain the private cache layout."
    lab.unlabelled(["The private answer."])
    requests_file(lab, {"The private answer.": secret})
    grade(lab, "The private answer.", read=True)
    router = FakeRouter(lambda state: 0.9 if "Explain" in state or "?" in state else 0.05)
    assert intent.run(lab.base, router=router) == 0
    out = capsys.readouterr().out
    assert "suite: " in out and "grades: 1 READ + 0 DONE" in out and "live: not yet" in out
    assert secret not in out and "private" not in out
    assert {model for _state, model in router.calls} == {open_work.INTENT_MODEL}


def test_the_command_opens_its_own_router_on_the_device_asked(lab, monkeypatch, capsys):
    opened = []
    router = FakeRouter(lambda state: 0.5)
    monkeypatch.setattr(infer, "open_router", lambda base, device, extra: opened.append((device, extra)) or router)
    monkeypatch.setenv(paths.DATA_ENV, str(lab.base.parent))
    assert cli.main(["intent-bench", "--device", "cpu"]) == 0
    assert opened == [("cpu", {})] and "intent-bench" in capsys.readouterr().out
