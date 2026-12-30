"""How this plugin starts what it asks git and tmux again and again, and that everything else is started as it was."""

import os
import subprocess

import pytest

from worktree import create as create_mod
from worktree.listing import list_worktrees
from worktree.short_commands import is_short_read


@pytest.fixture
def programs(tmp_path, monkeypatch):
    """`git`, `tmux` and `nice` as shell scripts, first on PATH."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")

    def write(body: str, name: str = "git") -> None:
        (folder / name).write_text(f"#!/bin/sh\n{body}\n")
        (folder / name).chmod(0o755)

    write('echo "$@"')
    write('echo "$@"', "tmux")
    return write


@pytest.fixture
def spawned(monkeypatch):
    """The names of the programs started without a fork, in order."""
    if not getattr(subprocess, "_USE_POSIX_SPAWN", False):
        pytest.skip("this Python always forks here")
    started: list[str] = []
    spawn = os.posix_spawn

    def noted(path, *rest, **more):
        started.append(os.path.basename(path))
        return spawn(path, *rest, **more)

    monkeypatch.setattr(os, "posix_spawn", noted)
    return started


@pytest.mark.parametrize(
    ("command", "short"),
    [
        (["git", "--no-optional-locks", "-C", "/a", "status", "--porcelain"], True),
        (["git", "-C", "/a", "-c", "core.quotePath=false", "for-each-ref"], True),
        (["git", "-C", "status", "fetch", "--prune", "origin"], False),  # a directory of that name
        (["git", "-C", "/a", "push", "origin", "status"], False),
        (["git", "-C", "/a", "worktree", "add", "/b"], False),
        (["git", "-C", "/a", "log"], False),
        (["tmux", "capture-pane", "-p"], True),
        (["tmux", "new-session", "-d"], False),
        (["claude", "-p"], False),
        (["git"], False),
    ],
)
def test_only_a_read_that_is_soon_over_is_short(command, short):
    assert is_short_read(command) is short


def test_the_sweeps_are_started_without_a_fork(programs, spawned, tmp_path):
    assert create_mod.run_bounded(["git", "-C", "/a", "status"], 10) == (0, "-C /a status\n", "")
    assert create_mod.run_bounded(["tmux", "has-session", "-t", "=x"], 10)[0] == 0
    programs("echo 'worktree /a'")
    assert [row["path"] for row in list_worktrees(tmp_path)] == ["/a"]
    assert spawned == ["git", "tmux", "git"]


def test_what_is_not_short_is_started_as_before(programs, spawned, tmp_path):
    programs('shift 2; exec "$@"', "nice")
    assert create_mod.run_bounded(["git", "-C", "/a", "fetch"], 10) == (0, "-C /a fetch\n", "")
    assert create_mod.run_bounded(["git", "status"], 10, cwd=tmp_path) == (0, "status\n", "")
    with create_mod.low_priority():
        assert create_mod.run_bounded(["git", "status"], 10) == (0, "status\n", "")
    assert spawned == []


def test_a_short_read_hands_the_child_no_file_and_leaves_none_open(programs):
    programs("ls /dev/fd")
    alone = create_mod.run_bounded(["git", "status"], 10)
    pairs = [os.pipe() for _ in range(20)]
    try:
        before = len(os.listdir("/dev/fd"))
        assert [create_mod.run_bounded(["git", "status"], 10) for _ in range(5)] == [alone] * 5
        assert len(os.listdir("/dev/fd")) == before
    finally:
        for end in (end for pair in pairs for end in pair):
            os.close(end)


def test_a_short_read_keeps_the_meaning_of_env_input_and_bytes(programs, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "git").write_text('#!/bin/sh\necho "$ONLY"; /bin/cat; exit 3\n')
    (other / "git").chmod(0o755)
    env = {"PATH": str(other), "ONLY": "this"}
    assert create_mod.run_bounded(["git", "status"], 10, env=env, input="\udcff") == (3, "this\n\udcff", "")


def test_a_missing_program_and_a_hang_read_as_they_did(programs, tmp_path, monkeypatch):
    programs("exec sleep 30")
    assert create_mod.run_bounded(["git", "status"], 1) == (-1, "", "`git` timed out after 1s")
    monkeypatch.setattr("worktree.listing.PROBE_TIMEOUT_SECONDS", 0.2)
    assert list_worktrees(tmp_path) == []
    monkeypatch.setenv("PATH", str(tmp_path))
    code, _out, said = create_mod.run_bounded(["git", "status"], 1)
    assert code == -1 and said.startswith("could not run git (FileNotFoundError: ")
    assert list_worktrees(tmp_path) == []
