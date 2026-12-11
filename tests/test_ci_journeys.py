"""scripts/ci_journeys.py: the browser journeys' judge, checked in. It must read the same runs to the same
verdict as the `judge.py` the journeys workflow generated before it, byte for byte.

    uvx --from pytest==9.2.0 pytest -q tests/test_ci_journeys.py

Nothing here runs a browser. Each case writes what the workflow's two runs would have left in `RESULTS` (a
junit report and an exit file per run, either one missing, empty or malformed on purpose) and a fake root
whose `ui/tests/e2e/` is the journey inventory. The workflow's old `The judge's script` step is kept below,
word for word, and runs in Bash to write its `judge.py`; that file and the script then judge the same
fixture in both modes, and must agree on stdout, stderr, exit status and the summary bytes they append.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci_journeys.py"
WORKFLOW = ROOT / ".github" / "workflows" / "journeys.yml"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import ci_journeys  # noqa: E402
import test_workflows  # noqa: E402

#: The journeys workflow's `The judge's script` step before scripts/ci_journeys.py, as it ran there: the
#: parity reference. A revert of the commit that switched the workflow puts exactly this back in it.
OLD_JUDGE_STEP = r'''cat > "$RESULTS/judge.py" <<'PY'
"""`judge.py verdict`: the journeys that failed, into the run summary; exit 1 on any.
`judge.py ran`: every journey file in the tree reported, the runs exited as they reported, and
the sanitize test reported its cases; exit 1 otherwise. What ran and failed is the verdict's,
a sanitize skip included; what did not run is never forgiven."""
import os, sys, xml.etree.ElementTree as ET
from pathlib import Path

results = Path(os.environ["RESULTS"])
in_tree = sorted(p.name for p in Path("ui/tests/e2e").glob("*.e2e.ts"))

def read(name):
    """The run's test cases, the suite name per file, and its exit code (None: no exit file)."""
    exit_file = results / f"{name}.exit"
    code = int(exit_file.read_text().strip() or "1") if exit_file.exists() else None
    try:
        root = ET.parse(results / f"{name}.xml").getroot()
    except (OSError, ET.ParseError):
        return [], {}, code
    names = {}
    for suite in root.iter("testsuite"):
        for case in suite.iter("testcase"):
            names.setdefault(Path(case.get("file", "")).name, suite.get("name", ""))
    return list(root.iter("testcase")), names, code

def failure_line(case):
    failure = case.find("failure")
    return " ".join((failure.get("message") or failure.text or "").split())[:300]

# A journey is one file: it fails when any of its steps does.
cases, names, code = read("journeys")
journeys = {}
for case in cases:
    journeys.setdefault(Path(case.get("file") or case.get("name", "?")).name, []).append(case)
failed = sorted(f for f, steps in journeys.items() if any(s.find("failure") is not None for s in steps))
sanitize, _, sanitize_code = read("sanitize")
skipped = [c.get("name") for c in sanitize if c.find("skipped") is not None]
broken = [c for c in sanitize if c.find("failure") is not None]

lines, bad = [], False
if sys.argv[1] == "verdict":
    lines.append(f"## Browser journeys: {len(failed)} of {len(journeys)} journeys failed")
    lines += ["", "| journey | file | result |", "|---|---|---|"]
    for file in sorted(journeys):
        lines.append(f"| {names.get(file) or '?'} | `{file}` | {'✖ failed' if file in failed else '✔ passed'} |")
    for file in failed:
        for step in journeys[file]:
            if step.find("failure") is not None:
                lines.append(f"- `{file}` at **{step.get('name')}**: {failure_line(step)}")
    lines += ["", f"## markdown-sanitize.test.ts: {len(sanitize)} tests, {len(broken)} failed, {len(skipped)} skipped"]
    lines += [f"- failed: {c.get('name')}: {failure_line(c)}" for c in broken]
    # It skips its browser half where it cannot launch one: here that half never ran in CI.
    lines += [f"- skipped, so its browser half did not run: {name}" for name in skipped]
    bad = bool(failed or broken or skipped)
else:
    missing = sorted(set(in_tree) - set(journeys))
    if missing:
        lines.append(f"- {len(missing)} of {len(in_tree)} journeys did not run: {', '.join(missing)} (exit {code})")
    if code != 0 and not failed:
        lines.append(f"- the journeys exited {code} with no failing step reported: a timeout, or a file that did not load")
    if not sanitize:
        lines.append(f"- markdown-sanitize.test.ts wrote no report (exit {sanitize_code})")
    if sanitize and sanitize_code != 0 and not broken:
        lines.append(f"- markdown-sanitize.test.ts exited {sanitize_code} with no failing test reported")
    if lines:
        bad = True
        lines.insert(0, "## Browser journeys did not all run")

text = "\n".join(lines) + "\n" if lines else ""
print(text or f"every journey ran: {len(journeys)} of {len(in_tree)}; the sanitize browser half ran")
with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
    summary.write(text)
sys.exit(1 if bad else 0)
PY
'''
#: GitHub's own `shell: bash` on a Linux runner, the shell the old step ran in.
GITHUB_BASH = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c"]
MODES = ("verdict", "ran")

#: The journeys a fixture's tree holds, each with the suite name its report gives it.
JOURNEYS = {
    "artifact-preview.e2e.ts": "an artifact previews",
    "new-session.e2e.ts": "+ NEW makes a session",
    "page-loads.e2e.ts": "the page loads",
    "session-switch.e2e.ts": "a switch keeps the pane",
    "typing.e2e.ts": "typing reaches the pane",
}
LONG = "expected 'attach:demo'\n   to equal\t'demo'   " + "and more context " * 30


@dataclass
class Case:
    """One testcase of a junit report: its suite, file and name, and how it ended."""

    suite: str
    file: str | None
    name: str
    failure: str | None = None  # the message attribute, or `text:` then the body with no attribute
    skipped: bool = False


def junit(cases: list[Case]) -> str:
    """A report in the shape node's junit reporter writes: one suite per describe, a `file` on each case."""
    suites: dict[str, list[Case]] = {}
    for case in cases:
        suites.setdefault(case.suite, []).append(case)
    out = ["<?xml version='1.0' encoding='utf-8'?>", "<testsuites>"]
    for suite, members in suites.items():
        out.append(f"  <testsuite name={quoteattr(suite)} tests='{len(members)}'>" if suite else "  <testsuite>")
        for case in members:
            file = f" file={quoteattr(f'/runner/work/ui/tests/e2e/{case.file}')}" if case.file else ""
            out.append(f"    <testcase name={quoteattr(case.name)}{file}>")
            if case.failure is not None and case.failure.startswith("text:"):
                out.append(f"      <failure type='testCodeFailure'>{case.failure[5:]}</failure>")
            elif case.failure is not None:
                out.append(f"      <failure type='testCodeFailure' message={quoteattr(case.failure)}/>")
            if case.skipped:
                out.append("      <skipped type='skipped' message='no browser'/>")
            out.append("    </testcase>")
        out.append("  </testsuite>")
    out.append("</testsuites>")
    return "\n".join(out) + "\n"


def passing(files=tuple(JOURNEYS)) -> list[Case]:
    return [Case(JOURNEYS[file], file, f"{JOURNEYS[file]}: step {n}") for file in files for n in (1, 2)]


SANITIZE = [Case("markdown-sanitize", None, f"sanitize case {n}") for n in range(3)]


@dataclass
class Fixture:
    """What the runs left in RESULTS: each file's text, or None for no file at all."""

    journeys_xml: str | None
    journeys_exit: str | None
    sanitize_xml: str | None = junit(SANITIZE)
    sanitize_exit: str | None = "0\n"
    in_tree: tuple[str, ...] = tuple(JOURNEYS)
    expect: dict[str, int] = field(default_factory=dict)  # mode -> the status both must give


def with_failure(file: str, message: str) -> list[Case]:
    cases = passing()
    (index,) = [n for n, case in enumerate(cases) if case.file == file and case.name.endswith("step 2")]
    cases[index].failure = message
    return cases


CASES = {
    "all ran": Fixture(junit(passing()), "0\n", expect={"verdict": 0, "ran": 0}),
    "a journey failed": Fixture(junit(with_failure("new-session.e2e.ts", LONG)), "1\n", expect={"verdict": 1, "ran": 0}),
    "a failure with only a body": Fixture(
        junit(with_failure("typing.e2e.ts", "text:" + LONG)), "1\n", expect={"verdict": 1, "ran": 0}
    ),
    "two journeys failed": Fixture(
        junit([*with_failure("page-loads.e2e.ts", "boom")[:-2], *with_failure("typing.e2e.ts", "bang")[-2:]]),
        "1\n",
        expect={"verdict": 1, "ran": 0},
    ),
    "a sanitize case failed": Fixture(
        junit(passing()),
        "0\n",
        junit([*SANITIZE[:2], Case("markdown-sanitize", None, "drops a script", failure=LONG)]),
        "1\n",
        expect={"verdict": 1, "ran": 0},
    ),
    "the sanitize browser half skipped": Fixture(
        junit(passing()),
        "0\n",
        junit([SANITIZE[0], *(Case("markdown-sanitize", None, f"browser {n}", skipped=True) for n in (1, 2))]),
        expect={"verdict": 1, "ran": 0},
    ),
    "no journeys report": Fixture(None, "1\n", expect={"verdict": 0, "ran": 1}),
    "a malformed journeys report": Fixture(junit(passing())[:200], "1\n", expect={"verdict": 0, "ran": 1}),
    "no journeys exit file": Fixture(junit(passing()), None, expect={"verdict": 0, "ran": 1}),
    "an empty journeys exit file": Fixture(junit(passing()), "", expect={"verdict": 0, "ran": 1}),
    "a timeout": Fixture(junit(passing(tuple(JOURNEYS)[:3])), "124\n", expect={"verdict": 0, "ran": 1}),
    "a timeout after a failure": Fixture(
        junit(with_failure("new-session.e2e.ts", "boom")[:6]), "124\n", expect={"verdict": 1, "ran": 1}
    ),
    "a journey in the tree with no suite in the report": Fixture(
        junit(passing(tuple(JOURNEYS)[1:])), "0\n", expect={"verdict": 0, "ran": 1}
    ),
    "a suite with no name and a case with no file": Fixture(
        junit([*passing(tuple(JOURNEYS)[1:]), Case("", None, "artifact previews", failure="no file")]),
        "1\n",
        expect={"verdict": 1, "ran": 1},
    ),
    "no sanitize report": Fixture(junit(passing()), "0\n", None, None, expect={"verdict": 0, "ran": 1}),
    "a malformed sanitize report": Fixture(junit(passing()), "0\n", "<testsuites", "1\n", expect={"verdict": 0, "ran": 1}),
    "the sanitize run exited with no failure": Fixture(
        junit(passing()), "0\n", junit(SANITIZE), "1\n", expect={"verdict": 0, "ran": 1}
    ),
    "nothing at all": Fixture(None, None, None, None, in_tree=(), expect={"verdict": 0, "ran": 1}),
}


def lay_out(root: Path, fixture: Fixture) -> tuple[Path, Path]:
    """The fixture on disk: a root holding the journey inventory, and RESULTS beside it."""
    e2e = root / "tree" / "ui" / "tests" / "e2e"
    e2e.mkdir(parents=True)
    for name in (*fixture.in_tree, "harness.ts"):
        (e2e / name).write_text("// a journey\n")
    results = root / "results"
    results.mkdir()
    for name, text in (
        ("journeys.xml", fixture.journeys_xml),
        ("journeys.exit", fixture.journeys_exit),
        ("sanitize.xml", fixture.sanitize_xml),
        ("sanitize.exit", fixture.sanitize_exit),
    ):
        if text is not None:
            (results / name).write_text(text)
    return root / "tree", results


@dataclass(frozen=True)
class Ran:
    code: int
    stdout: str
    stderr: str
    summary: bytes


def judged(argv: list[str], tree: Path, results: Path, summary: Path) -> Ran:
    env = {**os.environ, "RESULTS": str(results), "GITHUB_STEP_SUMMARY": str(summary)}
    done = subprocess.run(argv, cwd=tree, env=env, capture_output=True, text=True, check=False)
    return Ran(done.returncode, done.stdout, done.stderr, summary.read_bytes() if summary.exists() else b"")


def old_judge(tmp_path: Path, results: Path) -> Path:
    """The old step's `judge.py`, written the way the step wrote it: by Bash, into RESULTS."""
    env = {**os.environ, "RESULTS": str(results)}
    subprocess.run([*GITHUB_BASH, OLD_JUDGE_STEP], cwd=tmp_path, env=env, check=True, capture_output=True)
    judge = results / "judge.py"
    moved = tmp_path / "judge.py"  # out of RESULTS, so the two runs read the same directory
    judge.rename(moved)
    return moved


needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="the old step is Bash")


@needs_bash
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", list(CASES))
def test_the_script_judges_what_the_old_judge_judged_byte_for_byte(tmp_path, name, mode):
    fixture = CASES[name]
    tree, results = lay_out(tmp_path, fixture)
    old = judged([sys.executable, str(old_judge(tmp_path, results)), mode], tree, results, tmp_path / "old.md")
    new = judged([sys.executable, str(SCRIPT), mode], tree, results, tmp_path / "new.md")
    assert new == old
    assert new.code == fixture.expect[mode], f"the fixture exercises what it names: {new.stdout}"
    assert new.stderr == ""


@needs_bash
def test_a_summary_is_appended_to_never_replaced(tmp_path):
    """The step summary is one file the whole job writes: each judge adds to what is already there."""
    tree, results = lay_out(tmp_path, CASES["a journey failed"])
    judge = old_judge(tmp_path, results)
    for side, argv in (("old", [sys.executable, str(judge)]), ("new", [sys.executable, str(SCRIPT)])):
        summary = tmp_path / f"{side}.md"
        summary.write_text("## an earlier step\n")
        for mode in MODES:
            judged([*argv, mode], tree, results, summary)
    assert (tmp_path / "new.md").read_bytes() == (tmp_path / "old.md").read_bytes()
    assert (tmp_path / "new.md").read_text().startswith("## an earlier step\n## Browser journeys: 1 of 5")


def test_the_verdict_names_each_journey_and_each_failed_step(tmp_path):
    """What a reader of the run summary sees, read off the script in process."""
    fixture = CASES["a journey failed"]
    _, results = lay_out(tmp_path, fixture)
    lines, bad, _ = ci_journeys.judge("verdict", results, fixture.in_tree)
    assert bad
    assert lines[0] == "## Browser journeys: 1 of 5 journeys failed"
    assert "| + NEW makes a session | `new-session.e2e.ts` | ✖ failed |" in lines
    assert "| the page loads | `page-loads.e2e.ts` | ✔ passed |" in lines
    (failure,) = [line for line in lines if line.startswith("- `new-session")]
    assert failure.startswith("- `new-session.e2e.ts` at **+ NEW makes a session: step 2**: expected 'attach:demo' to equal")
    assert len(failure.split("**: ", 1)[1]) == 300, "one line, whitespace folded, cut at 300"


def test_main_reads_the_tree_from_where_it_runs(tmp_path, monkeypatch, capsys):
    tree, results = lay_out(tmp_path, CASES["all ran"])
    summary = tmp_path / "summary.md"
    monkeypatch.chdir(tree)
    monkeypatch.setenv("RESULTS", str(results))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert ci_journeys.main(["ran"]) == 0
    assert capsys.readouterr().out == "every journey ran: 5 of 5; the sanitize browser half ran\n"
    assert summary.read_text() == "", "a clean `ran` adds nothing to the summary"


@pytest.mark.parametrize("argv", [[], ["verdicts"], ["gate"]])
def test_a_mode_other_than_verdict_or_ran_is_a_usage_error(tmp_path, argv):
    """Where the script parts from the old judge on purpose: that one read any word but `verdict` as `ran`,
    and no word at all as an IndexError."""
    tree, results = lay_out(tmp_path, CASES["all ran"])
    ran = judged([sys.executable, str(SCRIPT), *argv], tree, results, tmp_path / "summary.md")
    assert ran.code == 2
    assert "usage:" in ran.stderr
    assert ran.summary == b""


def workflow_step(name: str) -> test_workflows.Step:
    (step,) = [
        step for step in test_workflows.steps(WORKFLOW.read_text()) if "name" in step.tree and step.tree["name"].value == name
    ]
    return step


def test_both_verdict_steps_run_the_one_checked_in_judge():
    judge, ran = workflow_step("The judge"), workflow_step("Every journey ran")
    assert test_workflows.run_lines(judge) == ["python3 scripts/ci_journeys.py verdict"]
    assert test_workflows.run_lines(ran) == ["python3 scripts/ci_journeys.py ran"]
    assert judge.tree["continue-on-error"].value == "true", "report mode: the verdict keeps the job green"
    assert "if" not in judge.tree
    assert "continue-on-error" not in ran.tree, "what did not run is red in every mode"
    assert ran.tree["if"].value == "always()", "it runs after a red verdict too"
    assert "working-directory" not in judge.tree and "working-directory" not in ran.tree, "from the root"
    assert "judge.py" not in WORKFLOW.read_text(), "nothing generates a judge any more"
