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
    assert {"oxlint-types", "ruff", "prettier", "vue", "duplicates"} <= names("source")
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
