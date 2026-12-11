"""scripts/ci_bridge_logs.py: the one reporter of a failed job's bridge logs, in install.yml's mode and
journeys.yml's, writes what each workflow's own Bash loop wrote, byte for byte.

    uvx --from pytest==9.2.0 pytest -q tests/test_ci_bridge_logs.py

Nothing here starts a bridge. Each case lays out bridge logs where the two jobs leave them (the first run's
root under RUNNER_TEMP, dev-rack and journey roots under a stand-in for /tmp), and a root that may hold
`ui/output/e2e/`. Both Bash loops are kept below word for word and run in GitHub's own `bash` beside the
script, on the same fixture: stdout, stderr, the exit status and the summary bytes must agree. Only `/tmp`
is rewritten, to the case's stand-in, which the script takes as `--tmp`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci_bridge_logs.py"
WORKFLOWS = ROOT / ".github" / "workflows"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import ci_bridge_logs  # noqa: E402
import test_workflows  # noqa: E402

#: install.yml's `The bridge's log` step before scripts/ci_bridge_logs.py, as it ran there: the parity
#: reference. A revert of the commit that switched the workflow puts exactly this back in it.
OLD_INSTALL = r"""shopt -s nullglob
for log in "$RUNNER_TEMP/first-run"/state/bridge-*.log /tmp/dev-rack-*/state/bridge-*.log; do
  echo "::group::$log"
  cat "$log"
  echo "::endgroup::"
  {
    echo "### $SYSTEM: \`$(basename "$log")\`"
    echo '```'
    tail -n 80 "$log"
    echo '```'
  } >> "$GITHUB_STEP_SUMMARY"
done
"""
#: journeys.yml's `The evidence` step before scripts/ci_bridge_logs.py, the same way.
OLD_JOURNEY = r"""shopt -s nullglob
echo "::group::ui/output/e2e"
ls -la ui/output/e2e || true
echo "::endgroup::"
for log in /tmp/tldrack-e2e-*/state/bridge-*.log; do
  echo "::group::$log"
  cat "$log"
  echo "::endgroup::"
  {
    echo "### \`$log\`"
    echo '```'
    tail -n 60 "$log"
    echo '```'
  } >> "$GITHUB_STEP_SUMMARY"
done
"""
OLD = {"install": OLD_INSTALL, "journey": OLD_JOURNEY}
#: GitHub's own `shell: bash` on a Linux runner, the shell the old steps ran in.
GITHUB_BASH = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c"]


def log_text(lines: int, tag: str = "bridge") -> bytes:
    """A bridge log of `lines` lines, each different, with a tab, a carriage return and bytes past ASCII."""
    return b"".join(f"{tag} {n:04d}\tGET /snapshot 200 ✓\r ok\n".encode() for n in range(lines))


@dataclass
class Layout:
    """A case's logs, by where the jobs leave them: path below the root it names -> bytes."""

    runner_temp: dict[str, bytes]
    tmp: dict[str, bytes]
    e2e_output: dict[str, bytes] | None = None  # ui/output/e2e's files; None: no such directory


#: Several roots and several logs per root, named so byte order is the C locale's order, plus files beside
#: them that are not logs. Lengths around both tails: short, empty, exactly 60 and 80, one past, and long.
MANY = Layout(
    runner_temp={
        "first-run/state/bridge-7681.log": log_text(200, "first"),
        "first-run/state/bridge-7682.log": log_text(80, "first-80"),
        "first-run/state/bridge.pid": b"4242\n",
        "first-run/state/notes.log": log_text(5, "not a bridge log"),
    },
    tmp={
        "dev-rack-B/state/bridge-7781.log": log_text(81, "dev-B"),
        "dev-rack-a/state/bridge-7781.log": log_text(3, "dev-a"),
        "dev-rack-a/state/bridge-7791.log": b"",
        "dev-rack-a/other/bridge-1.log": log_text(4, "not in state"),
        "tldrack-e2e-Q1/state/bridge-7781.log": log_text(60, "e2e-Q1"),
        "tldrack-e2e-a7/state/bridge-7781.log": log_text(61, "e2e-a7"),
        "tldrack-e2e-a7/state/bridge-7782.log": log_text(500, "e2e-a7-long"),
        "tldrack-e2e-zz/state/bridge-1.log": b"\n\n\n",
        "tldrack-e2e-zz/state/ttyd.log": log_text(9, "not a bridge log"),
    },
    e2e_output={"journey-1.png": b"\x89PNG", "trace.zip": b"PK"},
)
CASES = {
    "no logs at all": Layout(runner_temp={}, tmp={}),
    "many logs, short, empty and long": MANY,
    "many logs and no e2e output": Layout(MANY.runner_temp, MANY.tmp, None),
    "only the dev rack's": Layout(runner_temp={}, tmp={"dev-rack-x/state/bridge-7781.log": log_text(1)}),
    "only the first run's": Layout(runner_temp={"first-run/state/bridge-7682.log": log_text(1000)}, tmp={}),
}


def lay_out(tmp_path: Path, layout: Layout) -> dict[str, str]:
    """The layout on disk under `tmp_path`, and the environment the steps ran with."""
    roots = {"runner": tmp_path / "runner", "tmp": tmp_path / "tmp", "root": tmp_path / "root"}
    for where in roots.values():
        where.mkdir()
    for base, files in (("runner", layout.runner_temp), ("tmp", layout.tmp)):
        for name, data in files.items():
            (roots[base] / name).parent.mkdir(parents=True, exist_ok=True)
            (roots[base] / name).write_bytes(data)
    if layout.e2e_output is not None:
        output = roots["root"] / "ui" / "output" / "e2e"
        output.mkdir(parents=True)
        for name, data in layout.e2e_output.items():
            (output / name).write_bytes(data)
            os.utime(output / name, (1_700_000_000, 1_700_000_000))
    # The C locale, as on the runner: bash sorts a glob's matches by it, and `ls` prints in it.
    return {**os.environ, "LC_ALL": "C", "RUNNER_TEMP": str(roots["runner"]), "SYSTEM": "linux"}


@dataclass(frozen=True)
class Ran:
    code: int
    stdout: bytes
    stderr: bytes
    summary: bytes


def reported(argv: list[str], tmp_path: Path, env: dict[str, str], summary: Path) -> Ran:
    env = {**env, "GITHUB_STEP_SUMMARY": str(summary)}
    done = subprocess.run(argv, cwd=tmp_path / "root", env=env, capture_output=True, check=False)
    return Ran(done.returncode, done.stdout, done.stderr, summary.read_bytes() if summary.exists() else b"")


def both(tmp_path: Path, mode: str, layout: Layout) -> tuple[Ran, Ran]:
    env = lay_out(tmp_path, layout)
    tmp = str(tmp_path / "tmp")
    old = reported([*GITHUB_BASH, OLD[mode].replace("/tmp/", f"{tmp}/")], tmp_path, env, tmp_path / "old.md")
    new = reported([sys.executable, str(SCRIPT), mode, "--tmp", tmp], tmp_path, env, tmp_path / "new.md")
    return old, new


needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="the old steps are Bash")


@needs_bash
@pytest.mark.parametrize("mode", ["install", "journey"])
@pytest.mark.parametrize("name", list(CASES))
def test_the_script_reports_what_the_old_loop_reported_byte_for_byte(tmp_path, name, mode):
    old, new = both(tmp_path, mode, CASES[name])
    assert new == old
    assert new.code == 0


@needs_bash
def test_each_mode_reports_its_own_logs_with_its_own_heading_and_tail(tmp_path):
    """What the fixtures above hold, said out loud: which logs each mode takes, in what order, how many of
    each one's lines reach the summary, and the listing only journeys takes."""
    for mode in ("install", "journey"):
        (tmp_path / mode).mkdir()
    _, install = both(tmp_path / "install", "install", MANY)
    _, journey = both(tmp_path / "journey", "journey", MANY)

    def groups(ran: Ran) -> list[str]:
        return [line[len("::group::") :] for line in ran.stdout.decode().splitlines() if line.startswith("::group::")]

    runner, tmp = tmp_path / "install" / "runner", tmp_path / "install" / "tmp"
    assert groups(install) == [
        f"{runner}/first-run/state/bridge-7681.log",
        f"{runner}/first-run/state/bridge-7682.log",
        f"{tmp}/dev-rack-B/state/bridge-7781.log",
        f"{tmp}/dev-rack-a/state/bridge-7781.log",
        f"{tmp}/dev-rack-a/state/bridge-7791.log",
    ], "the first run's logs, then the dev racks', each pattern in byte order"
    tmp = tmp_path / "journey" / "tmp"
    assert groups(journey) == [
        "ui/output/e2e",
        f"{tmp}/tldrack-e2e-Q1/state/bridge-7781.log",
        f"{tmp}/tldrack-e2e-a7/state/bridge-7781.log",
        f"{tmp}/tldrack-e2e-a7/state/bridge-7782.log",
        f"{tmp}/tldrack-e2e-zz/state/bridge-1.log",
    ]
    install_summary = install.summary.decode()
    assert "### linux: `bridge-7681.log`\n```\nfirst 0120\t" in install_summary, "the last 80 of 200 lines"
    assert "first 0119\t" not in install_summary
    assert install_summary.count("### linux: `") == 5
    journey_summary = journey.summary.decode()
    assert f"### `{tmp}/tldrack-e2e-a7/state/bridge-7782.log`\n```\ne2e-a7-long 0440\t" in journey_summary
    assert "e2e-a7-long 0439\t" not in journey_summary, "the last 60 of 500 lines"
    assert "e2e-a7 0000\t" not in journey_summary and "e2e-a7 0001\t" in journey_summary, "60 of 61"
    assert "e2e-Q1 0000\t" in journey_summary, "all 60 of 60"
    assert "journey-1.png" in journey.stdout.decode(), "the listing names the evidence files"
    assert "not a bridge log" not in install.stdout.decode() + journey.stdout.decode()


@needs_bash
@pytest.mark.parametrize("mode", ["install", "journey"])
def test_a_summary_is_appended_to_never_replaced(tmp_path, mode):
    env = lay_out(tmp_path, MANY)
    for side in ("old.md", "new.md"):
        (tmp_path / side).write_text("## an earlier step\n")
    tmp = str(tmp_path / "tmp")
    old = reported([*GITHUB_BASH, OLD[mode].replace("/tmp/", f"{tmp}/")], tmp_path, env, tmp_path / "old.md")
    new = reported([sys.executable, str(SCRIPT), mode, "--tmp", tmp], tmp_path, env, tmp_path / "new.md")
    assert new == old
    assert new.summary.startswith(b"## an earlier step\n### ")


@needs_bash
@pytest.mark.parametrize("mode", ["install", "journey"])
def test_a_last_line_with_no_newline_gets_one_before_each_marker(tmp_path, mode):
    """Where the script parts from the old loops on purpose: `cat` and `tail` left the last line open, so
    `::endgroup::` and the closing fence joined it, and GitHub closed neither the group nor the block."""
    log = {"install": "dev-rack-x/state/bridge-7781.log", "journey": "tldrack-e2e-x/state/bridge-7781.log"}[mode]
    old, new = both(tmp_path, mode, Layout(runner_temp={}, tmp={log: log_text(3) + b"partial"}))
    assert b"partial::endgroup::\n" in old.stdout and b"partial```\n" in old.summary
    assert new.stdout == old.stdout.replace(b"partial::endgroup::", b"partial\n::endgroup::")
    assert new.summary == old.summary.replace(b"partial```", b"partial\n```")


TAIL_INPUTS = [b"", b"\n", b"\n\n\n", b"a", b"a\n", b"a\nb", b"a\nb\n", b"\r\n\r\n", log_text(10), log_text(10) + b"x"]


@pytest.mark.skipif(shutil.which("tail") is None, reason="compared with tail itself")
@pytest.mark.parametrize("count", [0, 1, 2, 3, 9, 10, 11, 60, 80])
@pytest.mark.parametrize("data", TAIL_INPUTS, ids=range(len(TAIL_INPUTS)))
def test_last_lines_is_tail(data, count):
    tail = subprocess.run(["tail", "-n", str(count)], input=data, capture_output=True, check=True).stdout
    assert ci_bridge_logs.last_lines(data, count) == tail


def test_a_root_with_glob_characters_is_read_as_a_literal(tmp_path, monkeypatch, capsysbinary):
    """Bash quotes `$RUNNER_TEMP`, so a `[` in it names a directory and never a character class."""
    runner = tmp_path / "run[1]"
    (runner / "first-run" / "state").mkdir(parents=True)
    (runner / "first-run" / "state" / "bridge-1.log").write_bytes(b"one\n")
    decoy = tmp_path / "run1" / "first-run" / "state"
    decoy.mkdir(parents=True)
    (decoy / "bridge-1.log").write_bytes(b"decoy\n")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("RUNNER_TEMP", str(runner))
    monkeypatch.setenv("SYSTEM", "macos")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert ci_bridge_logs.main(["install", "--tmp", str(tmp_path / "no-tmp")]) == 0
    out = capsysbinary.readouterr().out
    assert out == f"::group::{runner}/first-run/state/bridge-1.log\none\n::endgroup::\n".encode()
    assert summary.read_bytes() == b"### macos: `bridge-1.log`\n```\none\n```\n"


EVIDENCE_STEPS = [
    ("install", "install.yml", "The bridge's log", "failure()"),
    (
        "journey",
        "journeys.yml",
        "The evidence",
        "always() && (steps.judge.outcome == 'failure' || steps.ran.outcome == 'failure')",
    ),
]


def workflow_step(workflow: str, name: str) -> test_workflows.Step:
    text = (WORKFLOWS / workflow).read_text()
    (step,) = [step for step in test_workflows.steps(text) if "name" in step.tree and step.tree["name"].value == name]
    return step


@pytest.mark.parametrize(("mode", "workflow", "step", "condition"), EVIDENCE_STEPS)
def test_each_evidence_step_runs_the_reporter_in_its_mode_under_its_condition(mode, workflow, step, condition):
    found = workflow_step(workflow, step)
    assert test_workflows.run_lines(found) == [f"python3 scripts/ci_bridge_logs.py {mode}"]
    assert found.tree["if"].value == condition
    assert "working-directory" not in found.tree, "from the root, where `ui/output/e2e` is"
    assert "continue-on-error" not in found.tree
    assert "nullglob" not in (WORKFLOWS / workflow).read_text(), "no loop of its own is left"


@pytest.mark.parametrize(
    ("workflow", "step"), [("install.yml", "Upload the bridge's log"), ("journeys.yml", "The screenshots and traces")]
)
def test_each_upload_still_fires_only_on_failure(workflow, step):
    assert workflow_step(workflow, step).tree["if"].value == "failure()"


def test_the_install_mode_reads_the_system_the_job_names():
    jobs = test_workflows.outline((WORKFLOWS / "install.yml").read_text())["jobs"]
    assert jobs.children["install"].children["env"].children["SYSTEM"].value == "${{ matrix.system }}"
