"""The local runner shares its source checks with CI and keeps failures visible."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify


def names(mode):
    return {step.name for batch in verify.plan(mode) for step in batch}


def test_modes_and_ci_source_job():
    assert names("dupes") == {"duplicates"}
    assert names("lint") == names("source") | {"zizmor"}
    assert {"oxlint-types", "ruff", "prettier", "vue", "duplicates", "context", "url-checks"} <= names("source")
    assert names("quick") | names("lint") | names("tests") <= names("all")
    workflow = (verify.ROOT / ".github/workflows/ci.yml").read_text()
    assert "run: python3 scripts/verify.py --source" in workflow
    assert all("--fix" not in step.argv for batch in verify.plan("all") for step in batch)


def test_list_is_read_only_even_with_fix(monkeypatch, capsys):
    monkeypatch.setattr(verify, "run", lambda *_: pytest.fail("ran a command while listing"))
    assert verify.main(["--list", "--fix"]) == 0
    output = capsys.readouterr().out
    assert output.index("ruff-fix") < output.index("prettier-write") < output.index("duplicates")


def test_selected_tests_use_the_project_matrix():
    assert [step.name for step in verify.plan("tests", "ui")[0]] == ["test ui"]
    assert [step.name for step in verify.plan("tests", ".")[0]] == ["root"]
    with pytest.raises(ValueError):
        verify.plan("tests", "../unlisted")


def test_failed_step_does_not_mask_other_results(tmp_path, capsys):
    bad = verify.Check("bad", (sys.executable, "-c", "raise SystemExit(1)"))
    other = verify.Check("other", (sys.executable, "-c", "print(42)"))
    assert verify.run([[bad], [other]], tmp_path, 1, True) == 1
    text = capsys.readouterr().out
    assert "42" in text and "Failed: bad" in text
    assert "1 passed, 1 failed" in text


def test_advisory_cannot_hide_missing_tool(tmp_path):
    check = verify.Check("missing", (str(tmp_path / "absent"),), report=True)
    assert verify.execute(check, tmp_path).status == "FAIL"
    check = verify.Check("report", (sys.executable, "-c", "raise SystemExit(1)"), report=True)
    assert verify.execute(check, tmp_path).status == "REPORT"


def test_scan_policy_in_ci():
    checks = {check.name: check for check in verify.plan("scans")[0]}
    assert checks.keys() <= names("source")
    assert {name for name, check in checks.items() if check.report} == {"repository", "knip-ui", "knip-schemas", "dependencies"}
    assert not checks["gitleaks"].report
    assert "--strict-links" in checks["repository"].argv


def test_symbol_counts_and_literal_output(monkeypatch, capsys):
    import json

    monkeypatch.setenv("COLUMNS", "86")
    report = verify.Report()
    data = {"issues": [{"file": "[red]a.ts", "exports": [{"name": "alpha"}, {"name": "beta"}], "types": []}]}
    result = verify.Result("knip-ui", "REPORT", 0, json.dumps(data))
    assert verify.summary(result, verify.scan_data(result)) == "2 exports"
    verify.show_knip(report, result.name, data, False)
    first = capsys.readouterr().out
    assert "Items" in first and "Files" in first and "[red]a.ts (2)" in first and "alpha" not in first
    verify.show_knip(report, result.name, data, True)
    assert "alpha, beta" in capsys.readouterr().out


def test_missing_structured_output_cannot_pass(tmp_path):
    check = verify.Check("knip-ui", (sys.executable, "-c", "print('{}')"), report=True)
    assert verify.execute(check, tmp_path).status == "FAIL"


def test_import_cycles_show_the_route_and_clean_scans_are_visible(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "96")
    report = verify.Report()
    verify.show_knip(report, "knip-ui", {"issues": []}, False)
    output = capsys.readouterr().out
    assert "Import cycles" in output and "Unused files" in output
    edges = [{"name": "a.js", "line": 3}, {"name": "b.js", "line": 5}]
    data = {"issues": [{"file": "a.js", "cycles": [edges]}]}
    verify.show_knip(report, "knip-ui", data, True)
    assert "a.js:3 → b.js:5 → a.js" in capsys.readouterr().out


def test_short_diagnostics_hide_middle_only(capsys):
    lines = ["first", *(["middle"] * 10), "hidden", *(["last"] * 9)]
    result = verify.Result("compile", "FAIL", 1.5, "\n".join(lines))
    verify.show_diagnostics(verify.Report(), result, False)
    out = capsys.readouterr().out
    assert "first" in out and "last" in out and "--verbose" in out
    assert out.count("middle") == 3


def test_missing_program_is_named_before_the_check_starts(tmp_path):
    check = verify.Check("osv", (sys.executable, "-c", "raise SystemExit('ran')"), needs=("no-such-scanner-here",))
    result = verify.execute(check, tmp_path)
    assert result.status == "FAIL" and result.note == "no-such-scanner-here not on PATH"
    assert "Traceback" not in result.output and verify.GUIDE in result.output
    assert verify.summary(result, None) == result.note
    needs = {step.name: step.needs for batch in verify.plan("all") for step in batch if step.needs}
    assert needs == {"gitleaks": ("gitleaks",), "osv": ("osv-scanner",)}


def test_check_is_not_run_after_its_prerequisite_fails(tmp_path, capsys):
    bad = verify.Check("bad", (sys.executable, "-c", "raise SystemExit(1)"))
    mark = tmp_path / "ran"
    reader = verify.Check("reader", (sys.executable, "-c", f"open({str(mark)!r}, 'w')"), after=("bad",))
    assert verify.run([[bad], [reader]], tmp_path, 1, False) == 1
    text = capsys.readouterr().out
    assert not mark.exists()
    assert "0 passed, 1 failed, 0 advisory, 1 skipped" in text and "Not run: bad did not pass" in text and "Failed: bad" in text
    good = verify.Check("bad", (sys.executable, "-c", "pass"))
    assert verify.run([[good], [reader]], tmp_path, 1, False) == 0
    assert mark.exists() and "skipped" not in capsys.readouterr().out


@pytest.mark.parametrize("mode", ["all", "tests"])
def test_every_prerequisite_runs_in_an_earlier_batch(mode):
    earlier = set()
    waits = {}
    for batch in verify.plan(mode):
        for step in batch:
            assert set(step.after) <= earlier, step.name
            waits[step.name] = step.after
        earlier.update(step.name for step in batch)
    assert waits["android-count"] == ("android",)
    if mode == "all":
        assert waits["dev-rack"] == ("install",)
        assert waits["release-install"] == waits["archive-drift"] == ("pack",)


def test_android_toolchain_is_found_when_the_shell_names_none(tmp_path, monkeypatch):
    sdk = tmp_path / "sdk"
    (sdk / "platform-tools").mkdir(parents=True)
    (tmp_path / "android").mkdir()
    monkeypatch.setattr(verify, "JAVA_HOME_FINDER", str(tmp_path / "absent"))
    monkeypatch.setattr(verify, "ANDROID_SDKS", (str(tmp_path / "none"),))
    env = {}
    assert verify.android_toolchain(env, tmp_path).startswith("No Android SDK found")
    assert env == {}
    for named in ({"ANDROID_HOME": "/chosen"}, {"ANDROID_SDK_ROOT": "/chosen"}):
        env = dict(named)
        assert verify.android_toolchain(env, tmp_path) == "" and env == named
    (tmp_path / "android" / "local.properties").write_text("sdk.dir=/chosen\n")
    assert verify.android_toolchain(env := {}, tmp_path) == "" and env == {}
    (tmp_path / "android" / "local.properties").unlink()
    monkeypatch.setattr(verify, "ANDROID_SDKS", (str(tmp_path / "none"), str(sdk)))
    finder = tmp_path / "java_home"
    finder.write_text(f'#!/bin/sh\n[ "$3" = {verify.ANDROID_JDK} ] && echo {tmp_path}/jdk\n')
    finder.chmod(0o755)
    monkeypatch.setattr(verify, "JAVA_HOME_FINDER", str(finder))
    assert verify.android_toolchain(env := {}, tmp_path) == ""
    assert env == {"ANDROID_HOME": str(sdk), "JAVA_HOME": f"{tmp_path}/jdk"}
    assert verify.android_toolchain(env := {"JAVA_HOME": "/mine"}, tmp_path) == "" and env["JAVA_HOME"] == "/mine"


def test_scratch_root_fits_a_sealed_rack_and_is_removed(monkeypatch):
    seen = []

    def fake_run(_batches, temp, *_):
        seen.append(temp)
        sealed = verify.dev_rack.sealed_dirs((temp / "install").resolve())
        socket = verify.dev_rack.tmux_socket_dir(sealed["TMUX_TMPDIR"]) / verify.dev_rack.bridge_socket(7791)
        assert len(str(socket).encode()) <= verify.dev_rack.SOCKET_PATH_MAX
        return 0

    monkeypatch.setattr(verify, "run", fake_run)
    assert verify.main(["--quick"]) == 0
    assert seen and not seen[0].exists()


def test_summaries_count_what_needs_review():
    risen = "a.ts: 3 missed lines, the baseline allows 1\nb.ts: 2 missed lines, the baseline allows 0\n"
    assert verify.summary(verify.Result("coverage ui", "REPORT", 0, risen), None) == "2 files above the baseline"
    import json

    rows = {"broken-link": [], "hotspot": [["a.py", 12]], "co-change": [["a.py", "b.py", 5, 6]]}
    result = verify.Result("repository", "PASS", 0, json.dumps(rows))
    assert verify.summary(result, verify.scan_data(result)) == "No findings"
    rows["loop-io"] = [["a.py", 3, "read_text"]]
    result = verify.Result("repository", "REPORT", 0, json.dumps(rows))
    assert verify.summary(result, verify.scan_data(result)) == "1 findings in 1 categories"
