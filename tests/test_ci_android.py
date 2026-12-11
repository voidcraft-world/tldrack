"""scripts/ci_android.py: the Android JUnit count gives the line, the run summary and the verdict CI's
`Every test ran` step gave, and is red on an empty run only (or on a result it cannot read).

    uvx --from pytest==9.2.0 pytest -q tests/test_ci_android.py

Every case builds its own results tree under a temporary root and its own summary file: nothing here runs
Gradle or reads the checkout's android/build.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ci_android  # noqa: E402

SCRIPT = ROOT / "scripts" / "ci_android.py"
WORKFLOW = ROOT / ".github" / "workflows" / "android.yml"
RESULTS_DIR = Path(ci_android.RESULTS).parent
PRIOR = "### An earlier step\nits own line\n"


def suite(name: str, **counts: int | str) -> str:
    """One Gradle-shaped JUnit file: a `<testsuite>` with only the count attributes given."""
    attributes = "".join(f' {key}="{value}"' for key, value in counts.items())
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<testsuite name="{name}"{attributes}>\n</testsuite>\n'


#: Each case: the result files written, then the line, the summary's file count and the exit status expected.
CASES = {
    "several-files": (
        {
            "TEST-a.LayaRulesTest.xml": suite("a", tests=12, failures=0, errors=0, skipped=1),
            "TEST-b.ReviewTest.xml": suite("b", tests=5, failures=0, errors=0, skipped=0),
            "TEST-c.TokenTest.xml": suite("c", tests=3, failures=0, errors=0, skipped=2),
        },
        "20 tests, 0 failures, 0 errors, 3 skipped",
        3,
        0,
    ),
    "missing-count-attributes": (
        {
            "TEST-a.xml": suite("a", tests=4),
            "TEST-b.xml": suite("b", tests=2, skipped=1),
            "TEST-c.xml": suite("c"),
        },
        "6 tests, 0 failures, 0 errors, 1 skipped",
        3,
        0,
    ),
    "zero-tests": (
        {"TEST-a.xml": suite("a", tests=0, failures=0, errors=0, skipped=0)},
        "0 tests, 0 failures, 0 errors, 0 skipped",
        1,
        1,
    ),
    "no-files": ({}, "0 tests, 0 failures, 0 errors, 0 skipped", 0, 1),
    "failures-from-gradle": (
        {
            "TEST-a.xml": suite("a", tests=7, failures=2, errors=1, skipped=0),
            "TEST-b.xml": suite("b", tests=3, failures=1, errors=0, skipped=0),
        },
        "10 tests, 3 failures, 1 errors, 0 skipped",
        2,
        0,
    ),
}


def plant(root: Path, files: dict[str, str]) -> Path:
    """A checkout-shaped root holding `files` where Gradle writes them; a file not named `.xml` is a decoy."""
    results = root / RESULTS_DIR
    results.mkdir(parents=True)
    (results / "binary").mkdir()  # Gradle's own output directory beside the XML: never read
    for name, text in files.items():
        (results / name).write_text(text)
    return root


def run(argv: list[str], *, cwd: Path, summary: Path, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if key != "GITHUB_STEP_SUMMARY"}
    env["GITHUB_STEP_SUMMARY"] = str(summary)
    return subprocess.run(argv, cwd=cwd, env=env, input=stdin, capture_output=True, text=True, check=False)


def summary_file(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    path.write_text(PRIOR)
    return path


@pytest.mark.parametrize("case", CASES)
def test_the_script_gives_the_line_the_summary_and_the_verdict(tmp_path, case):
    files, line, count, status = CASES[case]
    root = plant(tmp_path / "checkout", files)
    summary = summary_file(tmp_path, "summary.md")
    done = run([sys.executable, str(SCRIPT), "--root", str(root)], cwd=tmp_path, summary=summary)
    assert done.returncode == status, done.stdout + done.stderr
    expected = [line] + ([ci_android.EMPTY_ERROR] if status else [])
    assert done.stdout.splitlines() == expected
    assert done.stderr == ""
    assert summary.read_text() == f"{PRIOR}### Android unit tests\n{line} ({count} result files)\n", "appended, never rewritten"


def step(name: str) -> list[str]:
    """One step of android.yml, its `- name:` line through the line before the next step."""
    lines = WORKFLOW.read_text().splitlines()
    start = next(number for number, text in enumerate(lines) if text.strip() == f"- name: {name}")
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = next(
        (n for n in range(start + 1, len(lines)) if lines[n].strip() and len(lines[n]) - len(lines[n].lstrip()) <= indent),
        len(lines),
    )
    return lines[start:end]


def test_the_workflow_counts_with_one_command_from_the_checkouts_root():
    """The step this script replaced: one command, after any Gradle outcome, from the workspace root (no
    `working-directory`), so `scripts/` resolves and the default root is the checkout. No inline Python is
    left in the workflow to drift from the script."""
    body = [text.strip() for text in step("Every test ran") if not text.strip().startswith("#")]
    assert "if: always()" in body, "it counts after a red test step too"
    assert "run: python3 scripts/ci_android.py" in body
    assert not any(text.startswith("working-directory:") for text in body)
    assert "<<'EOF'" not in WORKFLOW.read_text() and "import xml" not in WORKFLOW.read_text()


def test_an_unreadable_result_is_red_and_named_and_the_rest_still_counts(tmp_path):
    root = plant(
        tmp_path / "checkout",
        {
            "TEST-a.xml": suite("a", tests=4, failures=0, errors=0, skipped=0),
            "TEST-b.xml": '<?xml version="1.0"?>\n<testsuite name="b" tests="3"',  # Gradle stopped mid-write
            "TEST-c.xml": suite("c", tests="many"),
        },
    )
    summary = summary_file(tmp_path, "summary.md")
    done = run([sys.executable, str(SCRIPT), "--root", str(root)], cwd=tmp_path, summary=summary)
    assert done.returncode == 1
    out = done.stdout.splitlines()
    assert out[0] == "4 tests, 0 failures, 0 errors, 0 skipped"
    assert [text.split("::")[1] for text in out[1:]] == [
        f"error file={RESULTS_DIR}/TEST-b.xml",
        f"error file={RESULTS_DIR}/TEST-c.xml",
    ]
    assert ci_android.EMPTY_ERROR not in out, "a run with tests is not empty"
    assert summary.read_text().endswith("4 tests, 0 failures, 0 errors, 0 skipped (3 result files, 2 unreadable)\n")


def test_off_ci_the_summary_is_skipped_and_the_verdict_is_the_same(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    root = plant(tmp_path / "checkout", {"TEST-a.xml": suite("a", tests=2)})
    assert ci_android.main(["--root", str(root)]) == 0
    captured = capsys.readouterr()
    assert captured.out == "2 tests, 0 failures, 0 errors, 0 skipped\n"
    assert "no run summary written" in captured.err
    empty = plant(tmp_path / "empty", {})
    assert ci_android.main(["--root", str(empty)]) == 1


def test_the_default_root_is_this_checkout():
    assert ci_android.ROOT == ROOT
    assert ci_android.RESULTS.startswith("android/"), "read from the checkout's root, as the step's cwd was"
