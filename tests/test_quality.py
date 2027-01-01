"""Public check levels, report policy, dependency evidence and ratchet direction."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import quality
import verify


def test_modes_are_wired_to_ci_and_do_not_start_heavy_checks_in_lint():
    def names(mode):
        return {item.name for batch in verify.plan(mode) for item in batch}

    assert names("architecture") <= names("source")
    assert names("maintenance") == {"maintenance", "prose", "suppressions"}
    assert {"mutation", "repeat-tests", "tool-versions"} == names("weekly") <= names("deep")
    assert {"android-lint", "type-health", "accessibility", "components"} <= names("deep")
    assert not names("deep") & names("source")
    assert names("maintenance") | names("weekly") | {"components", "axe-report", "archive-drift"} <= names("all")
    assert "--maintenance" in (quality.ROOT / ".github/workflows/maintenance.yml").read_text()


@pytest.mark.parametrize("status", quality.ORDER)
def test_group_status_round_trip(status, tmp_path, capsys, monkeypatch):
    rows = [("[test].py", "one literal [red] item")] if status not in ("PASS", "SKIPPED") else []
    data = [quality.group("sample", rows, status=status)]
    script = f"print({json.dumps(data)!r});raise SystemExit({int(status == 'FAIL')})"
    check = verify.Check("maintenance", (sys.executable, "-c", script), report=True)
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert verify.run([[check]], tmp_path, 1, False, True) == int(status == "FAIL")
    assert f"|sample|{status}|" in summary.read_text()
    output = capsys.readouterr().out
    if rows:
        assert "[red] item" in output


def test_android_lint_preserves_the_gradle_cause_before_the_help(monkeypatch):
    cause = "Could not resolve the lint dependency"
    stderr = f"FAILURE\n* What went wrong:\n{cause}\n* Try:\n" + "more help " * 100
    failure = SimpleNamespace(returncode=1, stdout="", stderr=stderr)
    monkeypatch.setenv("ANDROID_HOME", "sdk")
    monkeypatch.setattr(quality, "command", lambda *args, **kwargs: failure)
    with pytest.raises(RuntimeError, match=cause) as error:
        quality.android()
    assert "more help" not in str(error.value)
    failure.stdout, failure.stderr = "SDK directory was missing", ""
    with pytest.raises(RuntimeError, match="SDK directory was missing"):
        quality.android()


def test_fail_closed_on_incomplete_or_inconsistent_scan(tmp_path):
    for text in [
        "[]",
        "[{}]",
        json.dumps([quality.group("invalid", [(1, 2)])]),
        json.dumps([quality.group("invalid", [], status="FAIL")]),
    ]:
        check = verify.Check("prose", (sys.executable, "-c", f"print({text!r})"), report=True)
        assert verify.execute(check, tmp_path).status == "FAIL"


def test_dependency_scope_and_indirect_imports():
    assert quality.dependency_kind("lab", "DEP001", "laya_bridge", set()) is None
    assert quality.dependency_kind("other", "DEP001", "laya_bridge", set()) == "DEP001"
    assert quality.dependency_kind("lab", "DEP001", "huggingface_hub", {"huggingface-hub"}) == "DEP003"
    assert quality.dependency_kind("lab", "DEP004", "pytest", set()) == "DEP004"


def test_inconsistent_and_persistently_failed_tests_are_distinct():
    varied, repeated = quality.stability([{"a": "pass", "b": "failure", "c": "pass"}, {"a": "failure", "b": "failure"}])
    assert varied["status"] == "REPORT" and varied["rows"] == [("a", "pass → failure"), ("c", "pass → absent")]
    assert repeated["status"] == "FAIL" and repeated["rows"] == [("b", "failure")]


def test_baseline_changes_show_both_directions_and_leave_the_file_alone(monkeypatch, tmp_path):
    path = tmp_path / "caps.json"
    quality.ratchet.save(path, {"old": 2})
    monkeypatch.setattr(quality, "BASELINE", path)
    monkeypatch.setattr(quality, "ROOT", tmp_path)
    data = [{"code": "RUF100", "filename": str(tmp_path / "new"), "location": {"row": 1}, "message": "unused"}]
    monkeypatch.setattr(quality, "command", lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps(data)))
    findings = quality.suppressions()
    assert [g["status"] for g in findings] == ["REPORT", "REGRESSION", "IMPROVED"]
    assert quality.ratchet.load(path) == {"old": 2}
    quality.suppressions("tighten")
    assert quality.ratchet.load(path) == {}


def test_version_check_uses_only_known_names_and_discloses_missing_metadata(monkeypatch):
    import io

    def registry(url, timeout):
        if url.endswith("/ruff/json"):
            return io.BytesIO(b'{"info":{"version":"999.0.0"}}')
        raise OSError()

    monkeypatch.setattr(quality.urllib.request, "urlopen", registry)
    checked, offline = quality.tool_versions()
    assert checked["rows"][0][0] == "ruff"
    assert offline["status"] == "SKIPPED"


def test_component_report_lists_missed_files_and_static_templates(monkeypatch, tmp_path):
    ui = tmp_path / "ui"
    (ui / "coverage").mkdir(parents=True)
    counts = {"lines": {"total": 10, "covered": 6, "pct": 60}}
    static = {"lines": {"total": 0, "covered": 0, "pct": 100}}
    data = {"total": counts, str(ui / "src/A.vue"): counts, str(ui / "src/B.vue"): static}
    (ui / "coverage/coverage-summary.json").write_text(json.dumps(data))
    monkeypatch.setattr(quality, "ROOT", tmp_path)
    monkeypatch.setattr(quality, "command", lambda *args, **kwargs: None)
    report = quality.ui_check(True)
    assert report[0]["rows"] == [("A.vue", "6 / 10 lines · 60%"), ("B.vue", "No executable lines")]
    assert quality.verdict(report) == "PASS"
    assert "finding" not in verify.summary(verify.Result("components", "PASS", 0, ""), report)
