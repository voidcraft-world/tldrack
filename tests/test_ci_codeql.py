"""scripts/ci_codeql.py: CI's CodeQL verdict fails on what GitHub's own "CodeQL" check fails on, one annotation
per failing result, and is the route codeql.yml's heredoc took before it, line for line.

    uvx --from pytest==9.2.0 pytest -q tests/test_ci_codeql.py

`REFERENCE` is that heredoc, verbatim, as codeql.yml ran it until the judge replaced it. Every fixture runs
through both, each in its own process on the same folder, and their stdout, stderr and exit status must be
equal byte for byte; each fixture also names the status it must end in, so a change that broke both alike
still fails. Nothing here touches the network or a real analysis: the SARIF files are written per case into
a temporary folder.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci_codeql.py"
WORKFLOW = ROOT / ".github" / "workflows" / "codeql.yml"

sys.path.insert(0, str(SCRIPT.parent))
import ci_codeql  # noqa: E402

#: The gate step's heredoc as it ran before scripts/ci_codeql.py, kept as the oracle the judge is held to.
REFERENCE = r"""import json, os, pathlib, sys
HIGH = 7.0  # GitHub's "high" starts here (CVSS bands)
def escaped(text, prop=False):
    # A workflow command's own escapes, so a message can never end the annotation early.
    text = str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if prop else text
files = sorted(pathlib.Path(os.environ["SARIF_DIR"]).glob("*.sarif"))
if not files:
    sys.exit("::error::the analysis wrote no SARIF: nothing was judged")
failing = 0
for path in files:
    for run in json.loads(path.read_text())["runs"]:
        rules = {}
        for component in [run["tool"]["driver"], *run["tool"].get("extensions", [])]:
            for rule in component.get("rules", []):
                rules[rule["id"]] = rule
        for result in run.get("results", []):
            if result.get("suppressions"):
                continue
            rule_id = result.get("ruleId") or result.get("rule", {}).get("id")
            rule = rules.get(rule_id, {})
            level = result.get("level") or rule.get("defaultConfiguration", {}).get("level", "warning")
            severity = rule.get("properties", {}).get("security-severity")
            try:
                high = severity is not None and float(severity) >= HIGH
            except (TypeError, ValueError):
                high, severity = True, f"{severity!r}, unreadable"
            if level != "error" and not high:
                continue
            failing += 1
            location = result["locations"][0]["physicalLocation"]
            file = location["artifactLocation"]["uri"]
            line = location.get("region", {}).get("startLine", 1)
            why = f"level {level}" + (f", security severity {severity}" if severity is not None else "")
            message = f"{rule_id} ({why}): {result['message']['text']}"
            print(f"::error file={escaped(file, True)},line={line}::{escaped(message)}")
print(f"{failing} result(s) at level error or security severity {HIGH}+ in {len(files)} SARIF file(s)")
sys.exit(1 if failing else 0)
"""


# --- SARIF builders: the shapes CodeQL writes, cut to the keys the judge reads ---------------------------------


def rule(rule_id: str, level: str | None = None, severity: Any = None) -> dict[str, Any]:
    built: dict[str, Any] = {"id": rule_id}
    if level is not None:
        built["defaultConfiguration"] = {"level": level}
    if severity is not None:
        built["properties"] = {"security-severity": severity, "tags": ["security"]}
    return built


def result(
    rule_id: str | None, text: str = "a finding", uri: str = "scripts/planted.py", line: int | None = 3, **extra: Any
) -> dict[str, Any]:
    region = {} if line is None else {"region": {"startLine": line}}
    built: dict[str, Any] = {
        "message": {"text": text},
        "locations": [{"physicalLocation": {"artifactLocation": {"uri": uri}, **region}}],
        **extra,
    }
    if rule_id is not None:
        built["ruleId"] = rule_id
    return built


def run(
    results: list[dict[str, Any]], driver: Sequence[dict[str, Any]] = (), extensions: Sequence[list[dict[str, Any]]] = ()
) -> dict[str, Any]:
    tool: dict[str, Any] = {"driver": {"name": "CodeQL", "rules": list(driver)}}
    if extensions:
        tool["extensions"] = [{"name": f"pack-{n}", "rules": rules} for n, rules in enumerate(extensions)]
    return {"tool": tool, "results": results}


def sarif(*runs: dict[str, Any]) -> str:
    return json.dumps({"version": "2.1.0", "runs": list(runs)})


#: Each case: the files its folder holds (name -> text), and the status the judge must end in.
CASES: dict[str, tuple[dict[str, str], int]] = {
    "no-files": ({}, 1),
    "no-sarif-files": ({"python.json": sarif(run([])), "notes.txt": "not SARIF"}, 1),
    "clean-run": ({"python.sarif": sarif(run([], driver=[rule("py/a", "error")]))}, 0),
    "run-with-no-results-key": ({"python.sarif": json.dumps({"runs": [{"tool": {"driver": {"name": "CodeQL"}}}]})}, 0),
    "warnings-and-notes-pass": (
        {
            "python.sarif": sarif(
                run(
                    [result("py/w"), result("py/n"), result("py/unknown")],
                    driver=[rule("py/w", "warning"), rule("py/n", "note")],
                )
            )
        },
        0,
    ),
    "suppressed-error": (
        {"python.sarif": sarif(run([result("py/e", suppressions=[{"kind": "inSource"}])], driver=[rule("py/e", "error")]))},
        0,
    ),
    "empty-suppressions-still-count": (
        {"python.sarif": sarif(run([result("py/e", suppressions=[])], driver=[rule("py/e", "error")]))},
        1,
    ),
    "driver-default-error": ({"python.sarif": sarif(run([result("py/e")], driver=[rule("py/e", "error")]))}, 1),
    "extension-default-error": (
        {"js.sarif": sarif(run([result("js/e", uri="ui/src/a.ts")], extensions=[[rule("js/other")], [rule("js/e", "error")]]))},
        1,
    ),
    "extension-overrides-driver": (
        {"js.sarif": sarif(run([result("js/e")], driver=[rule("js/e", "error")], extensions=[[rule("js/e", "note")]]))},
        0,
    ),
    "explicit-error-over-note-default": (
        {"python.sarif": sarif(run([result("py/n", level="error")], driver=[rule("py/n", "note")]))},
        1,
    ),
    "explicit-warning-over-error-default": (
        {"python.sarif": sarif(run([result("py/e", level="warning")], driver=[rule("py/e", "error")]))},
        0,
    ),
    "rule-id-from-rule-object": (
        {"python.sarif": sarif(run([result(None, rule={"id": "py/e", "index": 0})], driver=[rule("py/e", "error")]))},
        1,
    ),
    "severity-below-high": ({"python.sarif": sarif(run([result("py/s")], driver=[rule("py/s", "warning", "6.9")]))}, 0),
    "severity-at-high": ({"python.sarif": sarif(run([result("py/s")], driver=[rule("py/s", "warning", "7.0")]))}, 1),
    "severity-critical-on-a-note": ({"python.sarif": sarif(run([result("py/s")], driver=[rule("py/s", "note", "9.8")]))}, 1),
    "severity-as-a-number": ({"python.sarif": sarif(run([result("py/s")], driver=[rule("py/s", "warning", 7)]))}, 1),
    "error-with-a-low-severity": ({"python.sarif": sarif(run([result("py/s")], driver=[rule("py/s", "error", "2.0")]))}, 1),
    "unreadable-severity-word": ({"python.sarif": sarif(run([result("py/s")], driver=[rule("py/s", "note", "high")]))}, 1),
    "unreadable-severity-list": ({"python.sarif": sarif(run([result("py/s")], driver=[rule("py/s", "note", ["7"])]))}, 1),
    "no-region-is-line-one": (
        {
            "actions.sarif": sarif(
                run([result("actions/e", uri=".github/workflows/ci.yml", line=None)], driver=[rule("actions/e", "error")])
            )
        },
        1,
    ),
    "annotation-escaping": (
        {
            "python.sarif": sarif(
                run(
                    [result("py/e", text="100% bad:\r\nsee a, b::c", uri="odd dir/a:b,c%d.py", line=12)],
                    driver=[rule("py/e", "error", "8.1")],
                )
            )
        },
        1,
    ),
    "files-in-sorted-order-and-runs-in-file-order": (
        {
            "z-python.sarif": sarif(run([result("py/e", uri="z.py")], driver=[rule("py/e", "error")])),
            "a-js.sarif": sarif(
                run([result("js/e", uri="a1.ts"), result("js/w", uri="a2.ts")], driver=[rule("js/e", "error"), rule("js/w")]),
                run([result("js/e", uri="a3.ts")], driver=[rule("js/e", "error")]),
            ),
            "m-actions.sarif": sarif(run([])),
        },
        1,
    ),
}


def folder(tmp_path: Path, files: dict[str, str]) -> Path:
    sarif_dir = tmp_path / "codeql-sarif"
    sarif_dir.mkdir()
    for name, text in files.items():
        (sarif_dir / name).write_text(text, encoding="utf-8")
    return sarif_dir


def reference(tmp_path: Path, sarif_dir: Path) -> subprocess.CompletedProcess[str]:
    """The heredoc as the workflow ran it: `python3 -` with the folder in SARIF_DIR."""
    env = {**os.environ, "SARIF_DIR": str(sarif_dir), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, "-"], input=REFERENCE, cwd=tmp_path, env=env, capture_output=True, text=True)


def judge(tmp_path: Path, sarif_dir: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    env.pop("SARIF_DIR", None)
    return subprocess.run([sys.executable, str(SCRIPT), str(sarif_dir)], cwd=tmp_path, env=env, capture_output=True, text=True)


@pytest.mark.parametrize(("files", "status"), CASES.values(), ids=CASES.keys())
def test_the_judge_matches_the_heredoc_byte_for_byte(tmp_path, files, status):
    sarif_dir = folder(tmp_path, files)
    old, new = reference(tmp_path, sarif_dir), judge(tmp_path, sarif_dir)
    assert (new.stdout, new.stderr, new.returncode) == (old.stdout, old.stderr, old.returncode)
    assert new.returncode == status


def test_an_unreadable_sarif_fails_both_routes(tmp_path):
    # Not a supported input: the traceback names each route's own frames, so only the status is held.
    sarif_dir = folder(tmp_path, {"python.sarif": "{ not json"})
    assert reference(tmp_path, sarif_dir).returncode == judge(tmp_path, sarif_dir).returncode == 1


def test_a_failing_result_with_no_location_fails_both_routes(tmp_path):
    bare = {"ruleId": "py/e", "message": {"text": "nowhere"}}
    sarif_dir = folder(tmp_path, {"python.sarif": sarif(run([bare], driver=[rule("py/e", "error")]))})
    assert reference(tmp_path, sarif_dir).returncode == judge(tmp_path, sarif_dir).returncode == 1


# --- the verdict, read directly: what the parity cases above print, said once in words ------------------------


def test_no_sarif_is_an_error_on_stderr_and_never_a_pass(tmp_path, capsys):
    assert ci_codeql.main([str(folder(tmp_path, {}))]) == 1
    out, err = capsys.readouterr()
    assert (out, err) == ("", "::error::the analysis wrote no SARIF: nothing was judged\n")


def test_each_failing_result_is_one_annotation_then_the_count(tmp_path, capsys):
    files = CASES["files-in-sorted-order-and-runs-in-file-order"][0]
    assert ci_codeql.main([str(folder(tmp_path, files))]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        "::error file=a1.ts,line=3::js/e (level error): a finding",
        "::error file=a3.ts,line=3::js/e (level error): a finding",
        "::error file=z.py,line=3::py/e (level error): a finding",
        "3 result(s) at level error or security severity 7.0+ in 3 SARIF file(s)",
    ]


def test_an_annotation_cannot_be_ended_early_by_its_own_text(tmp_path, capsys):
    ci_codeql.main([str(folder(tmp_path, CASES["annotation-escaping"][0]))])
    first = capsys.readouterr().out.splitlines()[0]
    assert first == (
        "::error file=odd dir/a%3Ab%2Cc%25d.py,line=12::py/e (level error, security severity 8.1): 100%25 bad:%0D%0Asee a, b::c"
    )


def test_an_unreadable_severity_says_so(tmp_path, capsys):
    ci_codeql.main([str(folder(tmp_path, CASES["unreadable-severity-word"][0]))])
    assert "py/s (level note, security severity 'high', unreadable): a finding" in capsys.readouterr().out


def test_the_workflow_gates_on_the_checked_in_judge_over_the_analysis_output():
    # The gate's last step: the judge, on the folder the analyze step wrote, and no embedded Python left.
    text = WORKFLOW.read_text(encoding="utf-8")
    step = text.split("- name: Fail on what GitHub's CodeQL check fails on\n", 1)[1]
    assert '\n        run: python3 scripts/ci_codeql.py "$SARIF_DIR"\n' in step
    output = text.split("\n          output: ", 1)[1].split("\n", 1)[0]
    assert f"\n          SARIF_DIR: {output}\n" in step
    assert "python3 -" not in text and "<<" not in text
