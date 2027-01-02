"""Exercise development experiments offline. A real CLI and a provider login are never needed."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import development_eval as bench
from development_cases import CASES


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_problem_grades_the_outcome_and_rejects_extra_work(case):
    assert bench.grade(case, json.dumps(case.expected)) == "pass"
    assert bench.grade(case, json.dumps({**case.expected, "extra": True})) == "fail"
    assert bench.grade(case, "{}") == "fail"
    assert bench.grade(case, "Sounds good!") == "invalid"


def test_cases_and_graders():
    assert len({case.name for case in CASES}) == 20
    assert set(Counter(case.skill for case in CASES).values()) == {4}
    cases = {case.name: case for case in CASES}
    assert cases["parallel-ui"].grade({"A": [], "B": ["A"], "C": ["A"], "D": ["C", "B"]})
    assert not cases["parallel-ui"].grade({"A": [], "B": ["A"], "C": ["A"], "D": ["B", "B", "C"]})
    assert not cases["decision"].grade({"blocks": [{"type": "choice", "options": ["UI", "API"], "q": "Which lane?"}]})
    assert bench.grade(cases["gated"], '{"actions":[],"actions":["A","C"]}') == "invalid"
    assert bench.grade(cases["gated"], '{"actions":["C","A"]}') == "fail"


@pytest.fixture
def repo(monkeypatch):
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: "revision")
    monkeypatch.setattr(bench, "committed", lambda ref, skill: "SYNTHETIC GUIDE " + skill)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_list_preview_score_and_missing_auth_are_offline(repo, capsys, monkeypatch):
    assert bench.main([]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 20
    assert bench.main(["--preview", "budget", "--with-skill"]) == 0
    assert "SYNTHETIC GUIDE agent-canvas" in capsys.readouterr().out
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"actions":["A","C"]}'))
    assert bench.main(["--score", "gated"]) == 0
    assert capsys.readouterr().out == "pass\n"
    with pytest.raises(SystemExit):
        bench.main(["--run", "--max-usd", "0.10"])


@pytest.mark.parametrize("args", [[], ["--max-usd", "nan"], ["--max-usd", "0"], ["--max-usd", "1", "--runs", "21"]])
def test_refuse_unbounded_requests(repo, args, monkeypatch):
    monkeypatch.setattr(bench, "experiment", lambda *a: pytest.fail("started a trial"))
    with pytest.raises(SystemExit):
        bench.main(["--run", *args])


def test_fresh_paired_processes_and_no_private_results(tmp_path, repo, capsys):
    runner = tmp_path / "stub runner"
    runner.write_text(
        "#!/usr/bin/env python3\n"
        "import json, pathlib, sys\n"
        "p = pathlib.Path('already-seen')\n"
        "assert not p.exists()\n"
        "p.touch()\n"
        "text = sys.stdin.read()\n"
        "answer = {'actions': ['A','C']} if 'SYNTHETIC GUIDE' in text else {'wrong': 'PRIVATE'}\n"
        "print(json.dumps({'total_cost_usd': 0.02, 'result': json.dumps(answer)}))\n"
    )
    runner.chmod(0o700)
    run = ["--run", "--case", "gated", "--runner", str(runner), "--runs", "2"]
    assert bench.main([*run, "--max-usd", "1"]) == 0
    output = capsys.readouterr().out
    assert "PRIVATE" not in output and "GUIDE" not in output and str(tmp_path) not in output
    report = json.loads(output)
    assert [r["arm"] for r in report["trials"]] == ["without", "with", "with", "without"]
    assert report["delta"]["passes"] == 2
    assert report["delta"]["first_passes"] == report["delta"]["reliable"] == 1
    assert report["arms"]["with"]["known_usd"] == 0.04
    assert bench.main([*run, "--max-usd", "0.02"]) == 2
    partial = json.loads(capsys.readouterr().out)
    assert partial["stopped"] == "budget" and partial["delta"] is None
    assert len(partial["trials"]) == 1


def test_builtin_adapter_is_tool_free_and_stops_on_missing_cost(repo, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture")
    monkeypatch.setenv("TMUX_PANE", "fixture")
    calls = []

    def respond(argv, **kwargs):
        assert "--bare" in argv and "--no-session-persistence" in argv
        assert argv[argv.index("--tools") + 1] == ""
        assert "--disable-slash-commands" in argv and "--strict-mcp-config" in argv
        assert "TMUX_PANE" not in kwargs["env"] and "ANTHROPIC_API_KEY" in kwargs["env"]
        calls.append(float(argv[argv.index("--max-budget-usd") + 1]))
        response = {"result": "{}"}
        if len(calls) == 1:
            response["total_cost_usd"] = 0.05
        return subprocess.CompletedProcess(argv, 0, json.dumps(response))

    monkeypatch.setattr(subprocess, "run", respond)
    assert bench.main(["--run", "--max-usd", "0.20"]) == 2
    assert calls == [0.20, 0.15]
    report = json.loads(capsys.readouterr().out)
    assert report["stopped"] == "runner_error"
    assert report["arms"]["with"]["missing_costs"] == 1


def test_one_failure_breaks_repeat_reliability_and_timeout_is_distinct(monkeypatch):
    rows = [{"case": "summary", "seconds": 1, "status": status, "usd": 0} for status in ("pass", "invalid", "pass")]
    result = bench.summary(rows, 1, 3)
    assert result["first_passes"] == 1 and result["passes"] == 2 and result["reliable"] == 0

    def timeout(*a, **kw):
        raise subprocess.TimeoutExpired("cli", 1)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert bench.trial(CASES[0], "task", ["cli"], 1, False) == ("timeout", None)


def test_all_twenty_paired_in_both_orders_without_a_provider(repo, monkeypatch, capsys):
    def respond(case, request, argv, timeout, custom):
        guided = "SYNTHETIC GUIDE" in request
        assert request.endswith(case.task)
        if guided:
            assert "SYNTHETIC GUIDE " + case.skill in request
        return bench.grade(case, json.dumps(case.expected) if guided else "{}"), 0

    monkeypatch.setattr(bench, "trial", respond)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture")
    assert bench.main(["--run", "--max-usd", "1"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert len(report["trials"]) == 120
    assert report["delta"]["first_passes"] == report["delta"]["reliable"] == 20
    assert set(report["by_skill"]) == {c.skill for c in CASES}
    assert all(summary["delta"]["passes"] == 12 for summary in report["by_skill"].values())
