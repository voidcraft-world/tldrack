"""scripts/weekly.py: the verdict, the host command, what is sent to the host and what a failure is read back
from. Nothing is started here: every runner is a fake, and every line below is invented for this file. A real
run is `python3 scripts/weekly.py`, on the operator's Mac."""

from __future__ import annotations

import json
import math
import plistlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import weekly  # noqa: E402

REMOTE = ["run-elsewhere", "--quiet", "--"]


def fake_runner(code: int, lines: list[str], calls: list | None = None):
    def run(argv, log, **_):
        if calls is not None:
            calls.append(list(argv))
        return code, lines

    return run


def never_runs(*_args, **_kwargs):
    raise AssertionError("nothing may start when the host is not configured")


# -- the verdict ---------------------------------------------------------------------------------------------


def test_every_check_passing_is_exit_zero_with_one_line_each_and_a_closing_line():
    code, text = weekly.verdict(
        [weekly.Result("drift", weekly.PASS, "claude and codex: no drift"), weekly.Result("soak", weekly.PASS, "soak: flat")]
    )
    lines = text.splitlines()
    assert code == 0
    assert len(lines) == 3
    assert lines[0].startswith("weekly: drift") and "pass" in lines[0] and "no drift" in lines[0]
    assert lines[-1] == "weekly: 2 of 2 checks passed"


def test_a_failure_and_a_check_not_configured_both_fail_the_week():
    results = [
        weekly.Result("drift", weekly.PASS, "claude and codex: no drift"),
        weekly.Result("speed", weekly.FAIL, "speed: 1 of 5 numbers over the baseline", ["snapshot p95 rose"]),
        weekly.not_configured("soak"),
    ]
    code, text = weekly.verdict(results)
    lines = text.splitlines()
    assert code == 1
    assert "FAIL" in lines[1]
    assert lines[2] == "weekly:   snapshot p95 rose"
    assert "not configured" in lines[3]
    assert lines[-1] == "weekly: 1 of 3 checks passed; 1 failed, 1 not configured"


def test_only_checks_not_configured_is_still_a_failed_week():
    code, text = weekly.verdict([weekly.not_configured("property")])
    assert code == 1
    assert text.splitlines()[-1] == "weekly: 0 of 1 checks passed; 1 not configured"


def test_no_check_at_all_is_not_a_pass():
    assert weekly.verdict([])[0] == 1


# -- the host command ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "env", [{}, {"TLDRACK_REMOTE_RUN": ""}, {"TLDRACK_REMOTE_RUN": "   "}, {"TLDRACK_REMOTE_RUN": "'unclosed"}]
)
def test_remote_command_is_none_when_unset_blank_or_not_a_shell_line(env):
    assert weekly.remote_command(env) is None


def test_remote_command_is_split_like_a_shell_line():
    assert weekly.remote_command({"TLDRACK_REMOTE_RUN": "run-elsewhere --quiet --"}) == REMOTE


@pytest.mark.parametrize("check", ["speed", "property", "soak"])
def test_a_host_check_with_no_host_reads_not_configured_and_starts_nothing(check):
    remote = weekly.remote_command({})
    if check == "speed":
        result = weekly.run_speed(remote, runner=never_runs)
    elif check == "property":
        result = weekly.run_property(remote, runner=never_runs)
    else:
        result = weekly.run_soak(remote, 12.0, runner=never_runs)
    assert result.status == weekly.NOT_CONFIGURED
    assert weekly.verdict([result])[0] == 1


def test_main_with_no_host_marks_every_host_check_not_configured_and_exits_one(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("TLDRACK_REMOTE_RUN", raising=False)
    monkeypatch.setenv("TLDRACK_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(weekly, "run_logged", never_runs)
    code = weekly.main(["--only", "speed", "--only", "property", "--only", "soak"])
    out = capsys.readouterr().out
    assert code == 1
    assert out.count("not configured") >= 3
    last = json.loads((tmp_path / "weekly" / "last.json").read_text())
    assert last["code"] == 1
    assert [c["status"] for c in last["checks"]] == [weekly.NOT_CONFIGURED] * 3
    assert last["logs"] is None  # nothing ran, so no run directory was made


# -- what goes to the host -----------------------------------------------------------------------------------


def test_only_the_fixed_values_and_the_allow_list_reach_the_host():
    env = {"HOME": "/home/someone", "PATH": "/usr/bin", "TLDRACK_PROPERTY_SEED": "12345", "UNRELATED": "x"}
    sent, refused = weekly.host_env(env, weekly.PROPERTY_ENV)
    assert sent == {"HYPOTHESIS_PROFILE": "long", "PROPERTY_RUNS": "5000", "TLDRACK_PROPERTY_SEED": "12345"}
    assert refused == []


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("GITHUB_TOKEN", "short"),
        ("ANTHROPIC_API_KEY", "x"),
        ("SOME_SECRET", "x"),
        ("DB_PASSWORD", "x"),
        ("AWS_SESSION_TOKEN", "x"),
        ("SSH_AUTH_SOCK", "/tmp/agent.sock"),
        ("HARMLESS_NAME", "Zm9vYmFyYmF6cXV1eGZvb2JhcmJhenF1dXhmb28"),
    ],
)
def test_a_credential_shaped_variable_is_never_passed_on_even_when_the_allow_list_names_it(name, value):
    sent, refused = weekly.host_env({name: value}, {}, allowed=[*weekly.HOST_PASS, name])
    assert name not in sent
    assert refused == [name]
    argv = weekly.host_argv(REMOTE, "property", sent)
    assert not any(word.startswith(f"{name}=") for word in argv)


def test_the_host_argv_sets_its_variables_with_env_and_runs_this_file():
    argv = weekly.host_argv(REMOTE, "soak", {"B": "2", "A": "1"}, ["--soak-hours", "3.0"])
    assert argv == [*REMOTE, "env", "A=1", "B=2", "python3", "scripts/weekly.py", "--on-host", "soak", "--soak-hours", "3.0"]


def test_a_refused_variable_is_named_and_the_check_still_runs(capsys):
    calls: list = []
    line = weekly.RESULT_MARK + json.dumps({"ok": True, "summary": "bridge passed, ui passed"})
    result = weekly.run_property(
        REMOTE, env={"PROPERTY_RUNS": "Zm9vYmFyYmF6cXV1eGZvb2JhcmJhenF1dXhmb28"}, runner=fake_runner(0, [line], calls)
    )
    assert result.status == weekly.PASS
    assert "PROPERTY_RUNS is not sent" in capsys.readouterr().out
    assert "PROPERTY_RUNS=5000" in calls[0]


# -- reading a host run back ---------------------------------------------------------------------------------


def test_a_host_run_that_reports_nothing_fails_with_its_last_lines():
    result = weekly.run_soak(REMOTE, 1.0, runner=fake_runner(255, ["connecting", "the link dropped"]))
    assert result.status == weekly.FAIL
    assert "exited 255" in result.summary
    assert result.details == ["connecting", "the link dropped"]


def test_the_last_result_line_wins_and_noise_around_it_is_ignored():
    lines = [
        "weekly-result: {not json",
        "x weekly-result: " + json.dumps({"ok": False}),
        "weekly-result: " + json.dumps({"ok": True}),
    ]
    assert weekly.read_result(lines) == {"ok": True}
    assert weekly.read_result(["nothing here"]) is None


def test_a_failed_property_run_carries_its_seed_and_counterexample():
    report = {"ok": False, "summary": "bridge FAILED (exit 1), ui passed", "details": ["bridge: property seed: 4242"]}
    result = weekly.run_property(REMOTE, env={}, runner=fake_runner(1, ["weekly-result: " + json.dumps(report)]))
    assert result.status == weekly.FAIL
    assert result.details == ["bridge: property seed: 4242"]


def test_evidence_keeps_the_seed_the_failed_tests_and_each_whole_example():
    lines = [
        "property seed: 4242 (replay: TLDRACK_PROPERTY_SEED=4242)",
        "tests/test_property_fold.py F",
        ">       return payload.get('kind') in KNOWN",
        "E       TypeError: an invented error",
        "E       Failing test case: test_fold_never_raises(",
        "E           entries=[{'type': 'invented'}],",
        "E       )",
        "E       ",
        "E       You can reproduce this test case by temporarily adding @reproduce_failure('6.0', b'AA==') as a decorator",
        "E       Falsifying example: test_older_wording(n=0)",
        "FAILED tests/test_property_fold.py::test_fold_never_raises",
        "1 failed in 3.2s",
    ]
    assert weekly.evidence(lines) == [
        "property seed: 4242 (replay: TLDRACK_PROPERTY_SEED=4242)",
        "E       TypeError: an invented error",
        "E       Failing test case: test_fold_never_raises(",
        "E           entries=[{'type': 'invented'}],",
        "E       )",
        "E       You can reproduce this test case by temporarily adding @reproduce_failure('6.0', b'AA==') as a decorator",
        "E       Falsifying example: test_older_wording(n=0)",
        "FAILED tests/test_property_fold.py::test_fold_never_raises",
    ]


def test_two_examples_each_keep_their_closing_line():
    block = ["E   ValueError: invented", "E   Failing test case: t(", "E       n=0,", "E   )"]
    assert weekly.evidence(block + block) == block + block


def test_evidence_reads_fast_checks_report():
    lines = [
        "property: seed -77, 5000 runs (replay: TLDRACK_PROPERTY_SEED=-77 PROPERTY_RUNS=5000)",
        "not ok 1 - parse_session_row never throws",
        "  Property failed after 12 tests",
        '  { seed: -77, path: "11:3", endOnFailure: true }',
        '  Counterexample: [{"name":""}]',
        "  Shrunk 4 time(s)",
        "# pass 3",
    ]
    kept = weekly.evidence(lines)
    assert kept[0].startswith("property: seed -77")
    assert any("Counterexample" in line for line in kept)
    assert any("Shrunk 4" in line for line in kept)
    assert not any("# pass" in line for line in kept)


# -- speed is judged here ------------------------------------------------------------------------------------


def speed_report(label: str = "linux-x86_64-8c", p50: float = 10.0) -> str:
    results = {
        "snapshot": {"p50_ms": p50, "p95_ms": p50 * 2},
        "events": {"p50_ms": p50, "p95_ms": p50 * 2},
        "cold_start": {"p50_ms": p50 * 100},
    }
    return weekly.RESULT_MARK + json.dumps({"ok": True, "machine": label, "results": results})


def test_a_label_the_baseline_lacks_fails_and_writes_nothing_without_record(tmp_path):
    baseline = tmp_path / "speed-baseline.json"
    baseline.write_text("{}\n")
    result = weekly.run_speed(REMOTE, baseline=baseline, runner=fake_runner(0, [speed_report()]))
    assert result.status == weekly.FAIL
    assert "--record" in result.summary
    assert json.loads(baseline.read_text()) == {}


def test_record_banks_the_hosts_numbers_here_and_a_later_rise_fails(tmp_path):
    baseline = tmp_path / "speed-baseline.json"
    baseline.write_text("{}\n")
    recorded = weekly.run_speed(REMOTE, record=True, baseline=baseline, runner=fake_runner(0, [speed_report()]))
    assert recorded.status == weekly.PASS
    assert all(key.startswith("linux-x86_64-8c/") for key in json.loads(baseline.read_text()))
    same = weekly.run_speed(REMOTE, baseline=baseline, runner=fake_runner(0, [speed_report()]))
    assert same.status == weekly.PASS
    slower = weekly.run_speed(REMOTE, baseline=baseline, runner=fake_runner(0, [speed_report(p50=30.0)]))
    assert slower.status == weekly.FAIL


def test_a_host_label_that_is_not_generic_is_refused(tmp_path):
    baseline = tmp_path / "speed-baseline.json"
    baseline.write_text("{}\n")
    result = weekly.run_speed(REMOTE, record=True, baseline=baseline, runner=fake_runner(0, [speed_report("box.local")]))
    assert result.status == weekly.FAIL
    assert json.loads(baseline.read_text()) == {}


# -- drift runs here -----------------------------------------------------------------------------------------


def test_drift_runs_both_clis_and_names_what_drifted():
    calls: list = []

    def run(argv, log, **_):
        calls.append(argv[-1])
        if argv[-1] == "codex":
            return 1, ["drift: codex 0.0.0", "DRIFT (codex 0.0.0): an invented record type"]
        return 0, ["drift: claude — no drift"]

    result = weekly.run_drift(runner=run)
    assert calls == ["claude", "codex"]
    assert result.status == weekly.FAIL
    assert result.details == ["codex: DRIFT (codex 0.0.0): an invented record type"]
    assert weekly.run_drift(runner=fake_runner(0, [])).status == weekly.PASS


# -- the job -------------------------------------------------------------------------------------------------


def test_the_launchd_job_runs_this_file_weekly_with_the_host_command():
    env = {"PATH": "/usr/bin:/bin", "TLDRACK_REMOTE_RUN": "run-elsewhere --", "OTHER": "x"}
    job = plistlib.loads(weekly.launchd_job(env, Path("/var/log/weekly.log"), python="/usr/bin/python3"))
    assert job["ProgramArguments"] == ["/usr/bin/python3", str(weekly.SCRIPT)]
    assert job["EnvironmentVariables"] == {"PATH": "/usr/bin:/bin", "TLDRACK_REMOTE_RUN": "run-elsewhere --"}
    assert job["StartCalendarInterval"] == {"Weekday": 0, "Hour": 22, "Minute": 0}


def test_the_cron_line_is_marked_so_installing_again_replaces_it():
    line = weekly.cron_job({"PATH": "/usr/bin"}, Path("/var/log/weekly.log"), python="/usr/bin/python3")
    assert line.startswith("0 22 * * 0 ")
    assert line.rstrip().endswith(weekly.CRON_MARK)
    assert f"grep -v '{weekly.CRON_MARK}'" in weekly.install_command("Linux")


def test_a_system_with_no_job_says_so():
    with pytest.raises(ValueError, match="no weekly job"):
        weekly.job_text("Windows", {}, Path("x.log"))


# -- the soak's slopes ---------------------------------------------------------------------------------------


def fit(slope: float, stderr: float, tolerance: float, *, judged: bool = True, grows: bool = False) -> dict:
    return {
        "slope": slope,
        "stderr": stderr,
        "median": 100.0,
        "points": 30,
        "tolerance": tolerance,
        "judged": judged,
        "grows": grows,
    }


def soak_json(fits: dict, *, verdict: list[str] | None = None, seconds: float = 3600.0) -> str:
    """What `soak.py --json` prints, invented: the keys the verdict line and the slopes read, and no samples."""
    lines = verdict or []
    body = {
        "flat": not lines,
        "verdict": lines,
        "seconds": seconds,
        "warmup": 720.0,
        "warmup_agents": 70,
        "ceilings": {"rack.snapshot_rows": 51.0},
        "period": 60.0,
        "churn": {"agents": 1800, "readers": 3, "events_refused": 0, "failures": 0},
        "fits": fits,
        "samples": [{"t": float(t)} for t in range(30)],
    }
    return json.dumps(body, indent=2) + "\n"


def soak_on_host(code: int, stdout: str) -> weekly.Result:
    """The soak's host half on `stdout`, read back here through the result line, as a real run would be."""
    line = weekly.RESULT_MARK + json.dumps(weekly.soak_report(code, stdout))
    return weekly.run_soak(REMOTE, 1.0, env={}, runner=fake_runner(code, ["soak: round 10, 9.0 min", line]))


#: Out of order on purpose: the verdict puts the bridge's memory, file handles and threads first.
FLAT_FITS = {
    "rack.snapshot_rows": fit(0.2, 0.3, 1.0),
    "tmux.fds": fit(0.0, 0.1, 2.0),
    "bridge.threads": fit(-0.1, 0.2, 2.0),
    "bridge.fds": fit(0.4, 0.3, 2.0),
    "bridge.mem_kb": fit(512.5, 210.3, 2048.0),
}


def test_a_flat_soak_reports_each_slope_bridge_first_and_keeps_them_as_numbers(tmp_path):
    stdout = soak_json(FLAT_FITS)
    result = soak_on_host(0, stdout)
    assert result.status == weekly.PASS
    assert result.summary == weekly.soak.verdict_line(json.loads(stdout))  # soak.py's own wording
    assert result.details == [
        "bridge.mem_kb +512.5/h ± 210.3 (flat within 2,048.0/h)",
        "bridge.fds +0.4/h ± 0.3 (flat within 2.0/h)",
        "bridge.threads -0.1/h ± 0.2 (flat within 2.0/h)",
        "rack.snapshot_rows +0.2/h ± 0.3 (flat within 1.0/h)",
        "tmux.fds +0.0/h ± 0.1 (flat within 2.0/h)",
    ]
    _, text = weekly.verdict([result])
    assert "weekly:   bridge.mem_kb +512.5/h ± 210.3 (flat within 2,048.0/h)" in text.splitlines()
    weekly.write_verdict(tmp_path / "last.json", [result], 0, None)
    kept = json.loads((tmp_path / "last.json").read_text())["checks"][0]["figures"]
    assert kept["slopes"]["bridge.mem_kb"] == {"slope": 512.5, "stderr": 210.3, "tolerance": 2048.0, "grows": False}
    assert list(kept["slopes"]) == ["bridge.mem_kb", "bridge.fds", "bridge.threads", "rack.snapshot_rows", "tmux.fds"]
    assert kept["not_judged"] == []


def test_a_growing_series_is_named_with_its_slope_and_fails_the_soak():
    fits = {**FLAT_FITS, "bridge.fds": fit(12.0, 0.5, 2.0, grows=True)}
    stdout = soak_json(fits, verdict=["bridge.fds grows +12.0/h ± 0.5 (flat is within 2.0/h)"])
    result = soak_on_host(1, stdout)
    assert result.status == weekly.FAIL
    assert result.summary.startswith("soak: NOT FLAT") and "bridge.fds grows +12.0/h" in result.summary
    assert "bridge.fds +12.0/h ± 0.5 (flat within 2.0/h): GROWS" in result.details
    assert result.figures["slopes"]["bridge.fds"]["grows"] is True


def test_a_series_not_judged_is_named_and_carries_no_slope():
    fits = {
        **FLAT_FITS,
        "bridge.mem_kb": fit(9000.0, 4000.0, 2048.0, judged=False),
        "rack.snapshot_bytes": fit(1.0, 1.0, 1024.0, judged=False),
    }
    result = soak_on_host(0, soak_json(fits, seconds=900.0))
    assert result.status == weekly.PASS
    assert not any(line.startswith("bridge.mem_kb +") for line in result.details)
    assert result.details[0] == "bridge.fds +0.4/h ± 0.3 (flat within 2.0/h)"
    assert result.details[-1] == "not judged, the window is too short: bridge.mem_kb, rack.snapshot_bytes"
    assert result.figures["not_judged"] == ["bridge.mem_kb", "rack.snapshot_bytes"]
    assert "bridge.mem_kb" not in result.figures["slopes"]


@pytest.mark.parametrize(
    "stdout",
    [
        "soak: could not run: the sealed tmux server did not answer\n",
        "",
        "[1, 2, 3]\n",
        json.dumps({"flat": True, "fits": {}}),  # JSON, but not the soak's: no churn, no seconds
    ],
)
def test_soak_output_that_is_not_its_json_fails_the_check_and_says_so(stdout):
    result = soak_on_host(0, stdout)
    assert result.status == weekly.FAIL
    assert "soak.py" in result.summary and "JSON" in result.summary
    if stdout.startswith("soak: could not run"):
        assert "the sealed tmux server did not answer" in result.summary


def host_says(figures: object, summary: str = "soak: flat (invented)") -> weekly.Result:
    """run_soak on a host report that says the soak was flat and carries `figures`."""
    line = weekly.RESULT_MARK + json.dumps({"ok": True, "summary": summary, "figures": figures})
    return weekly.run_soak(REMOTE, 1.0, env={}, runner=fake_runner(0, [line]))


def test_a_host_report_with_an_unreadable_slope_fails_here_too_and_keeps_the_rest():
    good = slope_fields(fit(0.4, 0.3, 2.0))
    result = host_says({"slopes": {"bridge.fds": {"slope": None}, "bridge.threads": good}, "not_judged": []})
    assert result.status == weekly.FAIL
    assert result.summary == "soak: flat (invented)"
    assert result.details[0].startswith("unreadable: bridge.fds has no number for slope")
    assert "bridge.threads +0.4/h ± 0.3 (flat within 2.0/h)" in result.details
    assert list(result.figures["slopes"]) == ["bridge.threads"]


@pytest.mark.parametrize("figures", [None, [], {"slopes": []}, {"slopes": {}, "not_judged": [3]}])
def test_host_figures_of_the_wrong_shape_fail_beside_the_verdict_line(figures):
    result = host_says(figures)
    assert result.status == weekly.FAIL
    assert result.summary == "soak: flat (invented)"
    assert result.details[0].startswith("unreadable: ")


def test_a_run_too_short_keeps_soak_pys_verdict_and_names_the_series_it_could_not_read():
    # Two samples after the warm-up: soak.py says run longer, and fits holds 2-point lines with an Infinity error.
    fits = {
        "bridge.fds": fit(3.0, math.inf, 2.0),
        "bridge.mem_kb": fit(100.0, math.inf, 2048.0, judged=False),
        "rack.snapshot_rows": fit(0.0, 0.0, 1.0),
    }
    stdout = soak_json(fits, verdict=["only 2 samples after the 12.0 min warm-up (needs 5): run longer"])
    host = weekly.soak_report(1, stdout)
    assert host["ok"] is False
    assert host["summary"] == weekly.soak.verdict_line(json.loads(stdout))
    assert "run longer" in host["summary"]
    assert host["figures"]["unreadable"] == ["bridge.fds has a stderr that is not finite: inf"]
    result = soak_on_host(1, stdout)
    assert result.status == weekly.FAIL
    assert "run longer" in result.summary
    assert result.details == [
        "unreadable: bridge.fds has a stderr that is not finite: inf",
        "rack.snapshot_rows +0.0/h ± 0.0 (flat within 1.0/h)",
        "not judged, the window is too short: bridge.mem_kb",
    ]


@pytest.mark.parametrize("key", ["slope", "stderr", "tolerance"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), "fast"])
def test_a_figure_that_is_not_a_finite_number_is_unreadable_on_the_host_and_here(key, value):
    # json.loads reads NaN and Infinity as numbers: a NaN slope with grows false would otherwise pass as flat.
    line = {**fit(0.4, 0.3, 2.0), key: value}
    stdout = soak_json({**FLAT_FITS, "bridge.fds": line})
    host = weekly.soak_report(0, stdout)
    assert host["ok"] is False
    assert host["summary"] == weekly.soak.verdict_line(json.loads(stdout))
    assert [why.split(" ")[0] for why in host["figures"]["unreadable"]] == ["bridge.fds"]
    assert "bridge.threads" in host["figures"]["slopes"]
    here = host_says({"slopes": {"bridge.fds": slope_fields(line)}, "not_judged": []})
    assert here.status == weekly.FAIL
    assert here.details[0].startswith(f"unreadable: bridge.fds has {'no number' if value == 'fast' else 'a ' + key}")


def slope_fields(line: dict) -> dict:
    return {key: line[key] for key in ("slope", "stderr", "tolerance", "grows")}
