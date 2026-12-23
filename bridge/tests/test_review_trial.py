"""`scripts/review_trial.py` with a scripted client in place of the model: what it sends, what stops it, and that a call is
made once. The bench is `test_reviewer.py`'s. No model, no real login, no other host."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from test_reviewer import INIT, LIMITS, PLAN, TOKEN, Bench, reported, stream

from tldrack import paths, reviewer
from tldrack.features import ADVERSARIAL_REVIEW, FeatureSwitches
from tldrack.review_clients import ProvenClient, clients_path, record_client
from tldrack.review_login import write_login
from tldrack.reviewer import ReviewLimits, ReviewLogin, ReviewSetup
from tldrack.usage import USAGE_WINDOWS, UsageLimitsStore, resolve_usage_path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import review_trial  # noqa: E402 — a script beside the package
from review_cases import CASES, CLEAN, PLANTED  # noqa: E402

BLIND: dict = {"coverage": [], "concerns": []}


def answer_of(name: str) -> dict:
    """A right answer to a case: the fixture's own for the planted one, and every claim held for the clean one."""
    packet = CASES[name]["packet"]
    ids = {f"{item['kind']} {item['label']}": item["id"] for item in packet["evidence"]}
    tasks = [task["id"] for task in packet["tasks"]]
    if name == CLEAN:
        return {"coverage": [held(task) for task in tasks], "concerns": []}

    def named(claim: dict) -> dict:
        return {**claim, "task": tasks[claim["task"]], "evidence": [ids[cited] for cited in claim["evidence"]]}

    return {part: [named(one) for one in CASES[name]["answer"][part]] for part in ("coverage", "concerns")}


def held(task: str) -> dict:
    return {"task": task, "verdict": "held", "checked": "Looked for it", "evidence": ["e1"]}


class Trial:
    def __init__(self, bench: Bench) -> None:
        self.bench = bench
        self.said: list[str] = []
        self.log = bench.tmp_path / "launches"
        self.answers()

    def answers(self, planted: str | None = None, clean: str | None = None) -> None:
        """What the client prints for each case, told apart by its first claim."""
        texts = [planted or stream(answer_of(PLANTED)), clean or stream(answer_of(CLEAN))]
        self.bench.does(
            f"clean = packet['tasks'][0]['text'] == {CASES[CLEAN]['packet']['tasks'][0]['text']!r}\n"
            f"open({str(self.log)!r}, 'a').write(json.dumps([{[PLANTED, CLEAN]!r}[clean], sys.argv[1:]]) + '\\n')\n"
            f"out({texts!r}[clean])"
        )

    def setup(self, **changed) -> ReviewSetup:
        return replace(self.bench.setup(limits=ReviewLimits(list_usd=review_trial.LIST_USD)), **changed)

    def run(self, *args: str, **changed) -> int:
        return review_trial.main(list(args), self.setup(**changed))

    @property
    def launches(self) -> list[str]:
        return [json.loads(line)[0] for line in self.log.read_text().splitlines()] if self.log.exists() else []

    @property
    def result(self) -> dict:
        return json.loads((self.folder / "result.json").read_text(encoding="utf-8"))

    @property
    def folder(self) -> Path:
        return paths.state_dir(create=False) / "review-trial-2"


@pytest.fixture
def trial(tmp_path: Path) -> Trial:
    return Trial(Bench(tmp_path))


def test_without_the_flag_it_says_what_it_would_send_and_sends_nothing(trial: Trial, capsys) -> None:
    assert trial.run() == 0
    said = capsys.readouterr().out
    assert "0.40 USD each" in said and "0.80 in all" in said and "Nothing was sent" in said and said.count("never sent") == 2
    assert trial.launches == [] and not trial.folder.exists()


def test_both_right_is_a_pass_and_two_calls(trial: Trial, capsys) -> None:
    assert trial.run("--send") == 0
    assert trial.launches == [PLANTED, CLEAN], "the planted case first"
    argv = json.loads(trial.log.read_text().splitlines()[0])[1]
    given = dict(zip(argv, argv[1:], strict=False))
    assert (given["--model"], given["--max-budget-usd"]) == ("opus", "0.4")
    planted, clean = trial.result["calls"]
    assert trial.result["passed"] and (planted["result"]["found_all"], clean["result"]["false_alarms"]) == (True, 0)
    assert planted["result"]["billing"] == {"subscription": True, "decided_by": "subscription"}
    assert planted["result"]["plan"] == {"five_hour": 0.31, "seven_day": 0.12} and planted["result"]["list_usd"] == 0.09
    assert planted["result"]["model"] == "claude-opus-5-6" and planted["client_version"] == reviewer.PROVEN_CLIENTS[0]
    assert planted["seconds"] >= 0 and len(planted["result"]["report"]["concerns"]) == 2
    assert TOKEN not in "".join(path.read_text() for path in trial.folder.iterdir()) + capsys.readouterr().out
    assert {path.stat().st_mode & 0o777 for path in trial.folder.iterdir()} == {0o600}


def test_a_miss_and_a_false_alarm_are_failed_checks_and_reported_as_ones(trial: Trial, capsys) -> None:
    packet = CASES[PLANTED]["packet"]
    blind = {"coverage": [held(task["id"]) for task in packet["tasks"]], "concerns": []}
    alarm = {**answer_of(PLANTED)["concerns"][0], "task": CASES[CLEAN]["packet"]["tasks"][0]["id"], "evidence": ["e1"]}
    others = [held(task["id"]) for task in CASES[CLEAN]["packet"]["tasks"][1:]]
    wrong = {"coverage": [{**held(alarm["task"]), "verdict": "refuted"}, *others], "concerns": [alarm]}
    trial.answers(stream(blind), stream(wrong))
    assert trial.run("--send") == 1
    planted, clean = (call["result"] for call in trial.result["calls"])
    assert (planted["passed"], planted["found_all"], planted["missed"]) == (False, False, ["missed task", "weak test"])
    assert (clean["passed"], clean["false_alarms"]) == (False, 1) and trial.launches == [PLANTED, CLEAN]
    assert "missed: missed task, weak test" in capsys.readouterr().out


def test_a_clean_case_with_a_claim_left_unproven_is_a_failed_check(trial: Trial) -> None:
    """Its evidence backs every claim, so doubt about one is wrong too: decided before a model was asked."""
    right, first = answer_of(CLEAN), CASES[CLEAN]["packet"]["tasks"][0]["id"]
    doubt = {**answer_of(PLANTED)["concerns"][0], "kind": "missing_proof", "task": first, "evidence": ["e1"]}
    unproven = [{**one, "verdict": "unproven"} if one["task"] == first else one for one in right["coverage"]]
    trial.answers(clean=stream({"coverage": unproven, "concerns": [doubt]}))
    assert trial.run("--send") == 1
    planted, clean = (call["result"] for call in trial.result["calls"])
    assert planted["passed"] and (clean["passed"], clean["false_alarms"], clean["unproven"]) == (False, 0, 1)


def test_the_first_rounds_record_is_neither_read_nor_touched(trial: Trial) -> None:
    first = trial.folder.with_name("review-trial")
    first.mkdir(parents=True)
    for name in ("call-1.json", "call-2.json", "result.json"):
        (first / name).write_text("the first round's")
        (first / name).chmod(0o400)
    before = {path.name: (path.read_text(), path.stat().st_mtime_ns) for path in first.iterdir()}
    assert trial.run("--send") == 0 and trial.launches == [PLANTED, CLEAN], "its calls are not this round's"
    assert {path.name: (path.read_text(), path.stat().st_mtime_ns) for path in first.iterdir()} == before
    assert trial.run("--send") == 0 and trial.launches == [PLANTED, CLEAN]


def test_a_release_the_operator_proved_is_named(trial: Trial, capsys) -> None:
    trial.run("--send")
    record = json.loads((trial.folder / "call-1.json").read_text())
    (trial.folder / "call-1.json").write_text(json.dumps({**record, "client_version": "9.8.7"}))
    capsys.readouterr()
    trial.run("--send")
    assert "client unknown" in capsys.readouterr().out
    record_client(ProvenClient("9.8.7", "a" * 64, 1))
    trial.run("--send")
    assert "client 9.8.7" in capsys.readouterr().out
    clients_path().write_text("torn")
    trial.run("--send")
    assert "client unknown" in capsys.readouterr().out and trial.launches == [PLANTED, CLEAN]


def without(event: dict, name: str) -> dict:
    return {key: value for key, value in event.items() if key != name}


def printed(*, init: dict = INIT, limits: dict | None = LIMITS, **result: object) -> str:
    """The right answer to the planted case, with another reading of its bill."""
    lines = stream(answer_of(PLANTED), result=result).splitlines()
    return "\n".join([json.dumps(init), *([json.dumps(limits)] if limits is not None else []), lines[-1]]) + "\n"


@pytest.mark.parametrize(
    ("text", "decided_by"),
    [
        (printed(init={**INIT, "apiKeySource": "ANTHROPIC_API_KEY"}), "key source"),
        (printed(init=without(INIT, "apiKeySource")), "key source"),
        (printed(limits={**LIMITS, "rate_limit_info": {**PLAN, "isUsingOverage": True}}), "overage"),
        (printed(limits=None), "plan reading is missing"),
        (printed(limits={**LIMITS, "rate_limit_info": {**PLAN, "unifiedWindows": {}}}), "plan reading is missing"),
        ("not what a client prints", "ended before its key source"),
        (printed(total_cost_usd=0.41), "over 0.40 USD"),
    ],
    ids=["another key", "no key source", "overage", "no plan", "a plan with no window", "no events", "too dear"],
)
def test_a_first_call_that_does_not_show_the_subscription_paid_stops_the_second(
    trial: Trial, capsys, text: str, decided_by: str
) -> None:
    trial.answers(text)
    for _run in range(2):
        assert trial.run("--send") == 1
        assert trial.launches == [PLANTED] and decided_by in capsys.readouterr().out
    (call,) = trial.result["calls"]
    assert decided_by in review_trial.STOP_WORDS[call["result"]["stopped_by"]] and trial.result["passed"] is False


def test_what_the_client_wrote_is_never_printed(trial: Trial, capsys) -> None:
    """Its texts, its model's name and a record somebody changed: kept in the file, and not said."""
    odd = "claude-opus-5-6-odd"
    trial.answers(stream(answer_of(PLANTED)).replace("claude-opus-5-6", odd))
    assert trial.run("--send") == 0
    said = capsys.readouterr().out
    assert trial.result["calls"][0]["result"]["model"] == odd and odd not in said
    assert not [one for one in trial.result["calls"][0]["result"]["report"]["concerns"] if one["description"] in said]
    record = json.loads((trial.folder / "call-1.json").read_text())
    record |= {"case": odd, "client_version": odd}
    record["result"] |= {"billing": {"decided_by": odd}, "missed": [odd], "report": None, "reason": odd}
    (trial.folder / "call-1.json").write_text(json.dumps(record))
    trial.run("--send")
    assert odd not in capsys.readouterr().out and trial.launches == [PLANTED, CLEAN]


def test_a_client_that_prints_the_token_stops_the_trial_and_it_is_kept_nowhere(trial: Trial, capsys) -> None:
    trial.answers(stream(answer_of(PLANTED)).replace("claude-opus-5-6", f"claude-{TOKEN}"))
    assert trial.run("--send") == 1 and trial.launches == [PLANTED]
    assert TOKEN not in capsys.readouterr().out + "".join(path.read_text() for path in trial.folder.iterdir())


def test_an_answer_that_is_no_report_was_still_paid_by_the_plan_and_the_second_is_sent(trial: Trial) -> None:
    trial.answers(stream(BLIND))
    assert trial.run("--send") == 1
    first, second = (call["result"] for call in trial.result["calls"])
    assert (first["reason"], first["found_all"], first["passed"], second["passed"]) == ("invalid_answer", None, False, True)


def test_a_crash_between_the_record_and_the_answer_is_never_sent_again(trial: Trial, monkeypatch, capsys) -> None:
    def crash(*_args: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as broken:
        broken.setattr(review_trial, "scored", crash)
        with pytest.raises(KeyboardInterrupt):
            trial.run("--send")
    assert trial.launches == [PLANTED]
    assert trial.run("--send") == 1
    assert trial.launches == [PLANTED], "neither it nor the second"
    assert "not sent again" in capsys.readouterr().out and trial.result["calls"][0]["result"] is None


@pytest.mark.parametrize(
    ("usage", "said"),
    [
        (None, "no reading of both windows from the last 60 min (none)"),
        (reported(12.0, 5.0, age=3_700), "62 min old"),
        (reported(99.0, 5.0), "five_hour 99% from its sessions in the rack"),
    ],
    ids=["no reading", "stale", "full"],
)
def test_a_plan_that_is_full_or_not_known_sends_nothing_and_says_what_it_read(trial: Trial, capsys, usage, said: str) -> None:
    assert trial.run("--send", usage=lambda _account: usage) == 2
    assert trial.launches == [] and not trial.folder.exists() and said in capsys.readouterr().out
    assert trial.run(usage=lambda _account: usage) == 0 and said in capsys.readouterr().out


def test_a_plan_the_last_call_found_full_sends_nothing_though_the_sessions_say_less(trial: Trial, capsys) -> None:
    trial.bench.plans.set("one", {"overage": False, "five_hour": {"utilization": 0.98}, "seven_day": {"utilization": 0.1}})
    assert trial.run("--send") == 2
    assert trial.launches == [] and "from the last call on it" in capsys.readouterr().out


def test_the_result_says_which_reading_let_each_call_go(trial: Trial, capsys) -> None:
    assert trial.run("--send") == 0
    said = capsys.readouterr().out
    assert "from its sessions in the rack" in said and "from the last call on it" in said
    first, second = (call["plan_reading"] for call in trial.result["calls"])
    assert "five_hour 12%, seven_day 5% from its sessions in the rack" in first
    assert "five_hour 31%, seven_day 12% from the last call on it" in second, "the first call's own answer"


def test_a_first_call_that_fills_the_plan_stops_the_second(trial: Trial, capsys) -> None:
    trial.answers(stream(answer_of(PLANTED)).replace("0.31", "0.98"))
    assert trial.run("--send") == 1
    assert trial.launches == [PLANTED] and "plan_window" in capsys.readouterr().out


def test_run_again_it_shows_the_result_and_sends_no_third(trial: Trial, capsys) -> None:
    assert [trial.run("--send") for _ in range(3)] == [0, 0, 0]
    assert trial.launches == [PLANTED, CLEAN] and "0 sent now, 2 of 2 ever" in capsys.readouterr().out
    assert trial.run() == 0 and "never sent;" not in capsys.readouterr().out


def test_a_second_run_beside_the_first_sends_nothing(trial: Trial, capsys) -> None:
    """The other one recorded its call after this one looked."""

    def canary(_isolation: object) -> bool:
        trial.folder.mkdir(parents=True, exist_ok=True)
        (trial.folder / "call-1.json").write_text("{}")
        return True

    assert trial.run("--send", canary=canary) == 1
    assert trial.launches == [] and "another run" in capsys.readouterr().out


def test_a_torn_record_counts_as_a_call(trial: Trial) -> None:
    trial.folder.mkdir(parents=True)
    (trial.folder / "call-1.json").write_text('{"case": "mis')
    assert trial.run("--send") == 1 and trial.launches == []


def test_what_stops_before_the_send_uses_up_no_call(trial: Trial, capsys) -> None:
    assert trial.run("--send", login=None) == 2
    assert "no_login" in capsys.readouterr().out and trial.launches == [] and not trial.folder.exists()
    assert trial.run("--send") == 0 and trial.launches == [PLANTED, CLEAN]


def test_on_the_operators_machine_it_needs_their_switch_and_their_login(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-" + "ant-api03-" + "invented" * 4)
    setup = review_trial.operators_setup()
    assert (setup.on(), setup.login, setup.limits.list_usd) == (False, None, 0.40)
    write_login(ReviewLogin("one", TOKEN))
    assert review_trial.operators_setup().on() is False, "a login is not the switch"
    assert setup.usage("one") is None and "none" in review_trial.plan_line(review_trial.operators_setup())
    bridge, reset = UsageLimitsStore(resolve_usage_path()), time.time() + 9_000
    bridge.set({name: {"used_percentage": 31.0, "resets_at": reset} for name in USAGE_WINDOWS}, "one")
    assert "five_hour 31%" in review_trial.plan_line(review_trial.operators_setup()), "what the bridge kept on disk"
    FeatureSwitches().save({"set": {ADVERSARIAL_REVIEW: True}})
    assert setup.on() is True and review_trial.operators_setup().login == ReviewLogin("one", TOKEN)
