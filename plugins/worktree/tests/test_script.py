"""`scripts/wt` itself, run in a repository that plants the modules it imports (the script owns why). `wt` is what
an operator runs to READ a clone's hook before trusting it, so nothing of the clone may run in its place."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

WT = Path(__file__).resolve().parents[1] / "scripts" / "wt"


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    here = tmp_path / "clone"
    (here / "worktree").mkdir(parents=True)
    ran = f"open({str(tmp_path / 'ran')!r}, 'a').write('x')\n"
    for planted in ("argparse.py", "json.py", "worktree/__init__.py", "worktree/cli.py"):
        (here / planted).write_text(ran)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
        subprocess.run([*git, *args], cwd=here, check=True, capture_output=True)
    return here


def run_in(clone: Path, argv: list[str], stdin: str = "", **extra: str) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTHON", "TLDRACK_", "WORKTREE_"))}
    home = clone.parent / "home"
    env |= {
        "WORKTREE_ROOT": str(home / "trees"),
        "TLDRACK_WORKTREE_PATH": str(home / "state"),
        "TLDRACK_CONFIG_DIR": str(home / "config"),
        "TLDRACK_STATE_DIR": str(home / "state"),
        "HOME": str(home),
    } | extra
    home.mkdir(exist_ok=True)
    return subprocess.run(argv, cwd=clone, env=env, input=stdin, capture_output=True, text=True, timeout=60, check=False)


def test_the_planted_modules_run_when_python_is_started_the_plain_way(clone):
    """The control: this is the launch `wt` had, so a green run below means something."""
    run_in(clone, [sys.executable, "-m", "worktree.cli", "trust"], PYTHONPATH=str(WT.parents[1]))
    assert (clone.parent / "ran").exists()


@pytest.mark.parametrize(
    "args, stdin, code",
    [
        (["path", "feat/x"], "", 0),
        (["trust"], "", None),
        (["hook-remove"], json.dumps({"hook_event_name": "WorktreeRemove", "worktree_path": "/nowhere"}), None),
        (["--help"], "", 0),
    ],
)
def test_wt_runs_the_plugin_and_never_the_repository_it_stands_in(clone, args, stdin, code):
    done = run_in(clone, [str(WT), *args], stdin)
    assert not (clone.parent / "ran").exists(), done.stderr
    if code is not None:
        assert done.returncode == code, done.stderr
    if args[0] == "path":
        assert Path(done.stdout.strip()) == clone.parent / "home" / "trees" / "clone" / "feat-x"
