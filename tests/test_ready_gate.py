"""The gate before `tldrack lead ready` (.claude/hooks/ready_gate.py): what counts as handing over, and one refusal a commit."""

import importlib.util
import io
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "ready_gate.py"
READY = "tldrack lead ready --title 'A step' --body-file /tmp/body.md"


@pytest.fixture
def gate(tmp_path, monkeypatch):
    """The hook in a checkout of its own, whose two checks are scripts the test decides."""
    spec = importlib.util.spec_from_file_location("ready_gate", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "verify.py").write_text("import sys; print('ruff: F401'); sys.exit(1)\n")
    (repo / ".gitignore").write_text("node_modules\n")
    for tool in module.NODE_TOOLS:
        (repo / tool).mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    commit(repo)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.setattr(module, "HERE", repo)
    monkeypatch.setattr(module, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(module, "ROUTES", ("sh", "-c", "echo routes; exit 1"))
    module.repo = repo
    return module


def git(repo, *args):
    who = ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.test"]
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


def commit(repo):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "work")


def ask(gate, command=READY, cwd=None):
    return gate.judge({"tool_input": {"command": command}, "cwd": str(cwd or gate.repo)})


@pytest.mark.parametrize(
    "command, runs",
    [
        (READY, True),
        ("git commit -qm x && " + READY, True),
        ("cd ui\n" + READY + "\n", True),
        ("A=1 /opt/bin/tldrack lead ready --title x --body-file y", True),
        ("(tldrack lead ready --title x --body-file y)", True),
        ("tldrack lead ready --help", False),
        ("tldrack lead report r.md", False),
        ("grep -rn 'tldrack lead ready' docs", False),
        ("echo tldrack lead ready", False),
        ("git commit -m 'Refuse at\ntldrack lead ready'", False),
        ("echo 'open", False),
    ],
)
def test_only_a_run_of_ready_is_a_hand_over(gate, command, runs):
    assert gate.hands_over(command) is runs


def test_a_failing_commit_is_refused_once_and_the_next_one_is_checked_again(gate):
    said = ask(gate)
    assert said.startswith("not handed over") and "$ python3 scripts/verify.py --source" in said and "ruff: F401" in said
    assert "routes" not in said, "the bridge did not change"
    assert ask(gate) is None, "it may not be this change's failure"
    commit(gate.repo)
    assert "ruff: F401" in ask(gate)


def test_a_passing_commit_goes_and_the_bridge_brings_the_route_test(gate):
    (gate.repo / "scripts" / "verify.py").write_text("")
    commit(gate.repo)
    assert ask(gate) is None
    (gate.repo / "bridge" / "tldrack").mkdir(parents=True)
    (gate.repo / "bridge" / "tldrack" / "main.py").write_text("")
    commit(gate.repo)
    said = ask(gate)
    assert "routes" in said and "verify.py" not in said, "only what failed is shown"


@pytest.mark.parametrize(
    ("script", "refused"),
    [
        ("import sys; '--changed'; print('opened', *sys.argv[1:]); sys.exit(1)", True),
        ("import sys; '--changed'; print('no network'); sys.exit(2)", False),
        ("import sys; print('unknown option'); sys.exit(1)", False),
    ],
    ids=["a-finding", "it-could-not-look", "an-older-branch"],
)
def test_what_the_changed_tests_open_is_asked_where_the_branch_can_say(gate, script, refused):
    (gate.repo / "scripts" / "verify.py").write_text("")
    (gate.repo / "scripts" / "project_reads.py").write_text(script)
    commit(gate.repo)
    said = ask(gate)
    assert (said is not None and "opened --changed origin/main" in said) if refused else said is None


def test_a_long_output_keeps_the_end_that_names_the_failure(gate, monkeypatch):
    (gate.repo / "scripts" / "verify.py").write_text("import sys; print('FIRST' + 'x' * 9000 + 'LAST'); sys.exit(1)\n")
    (gate.repo / "bridge" / "tldrack").mkdir(parents=True)
    (gate.repo / "bridge" / "tldrack" / "main.py").write_text("")
    (gate.repo / "routes.sh").write_text("printf 'BEGIN%09000dEND' 0; exit 1")
    commit(gate.repo)
    monkeypatch.setattr(gate, "ROUTES", ("sh", "routes.sh"))
    said = ask(gate)
    assert "FIRST" in said and "LAST" not in said and "END" in said and "BEGIN" not in said


def test_missing_node_tools_say_how_to_install_them_and_then_the_checks_run(gate):
    tool = gate.repo / gate.NODE_TOOLS[0]
    tool.rmdir()
    assert gate.INSTALL in ask(gate)
    assert ask(gate) is None, "once"
    tool.mkdir()
    assert "ruff: F401" in ask(gate), "installed: the same commit is checked"


def test_what_the_gate_cannot_judge_goes_through(gate, tmp_path, monkeypatch, capsys):
    other = tmp_path / "other"
    (other / "scripts").mkdir(parents=True)
    (other / "scripts" / "verify.py").write_text("raise SystemExit(1)")
    git(other, "init", "-q")
    commit(other)
    assert ask(gate, cwd=other) is None, "another repository's scripts are never run"
    assert ask(gate, cwd=tmp_path / "gone") is None
    (gate.repo / "draft").write_text("")
    assert ask(gate) is None, "`ready` refuses a dirty tree itself"
    (gate.repo / "draft").unlink()
    (gate.repo / "scripts" / "verify.py").write_text("import time; time.sleep(60)\n")
    commit(gate.repo)
    monkeypatch.setattr(gate, "BUDGET_S", 0.2)
    assert ask(gate) is None, "out of time is not a failure"
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert gate.main() == 0 and "ready_gate" in capsys.readouterr().err


def test_a_linked_worktree_of_this_repository_is_judged_by_its_own_head(gate, tmp_path):
    tree = tmp_path / "tree"
    git(gate.repo, "worktree", "add", "-q", "-b", "step", str(tree))
    for tool in gate.NODE_TOOLS:
        (tree / tool).mkdir(parents=True)
    assert "ruff: F401" in ask(gate, cwd=tree)


def test_the_hook_is_wired_with_more_time_than_it_takes(gate):
    hooks = json.loads((ROOT / ".claude" / "settings.json").read_text())["hooks"]["PreToolUse"]
    wired = [
        hook for entry in hooks if entry["matcher"] == "Bash" for hook in entry["hooks"] if "ready_gate.py" in hook["command"]
    ]
    assert len(wired) == 1 and wired[0]["timeout"] > 360
