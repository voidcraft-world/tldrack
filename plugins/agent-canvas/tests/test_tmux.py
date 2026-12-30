"""How this plugin starts tmux: without copying the bridge (bridge/tldrack/short_commands.py), and with the same answers."""

import os
import subprocess

import pytest

from agent_canvas import tmux


@pytest.fixture
def fake_tmux(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    def write(body: str) -> None:
        (tmp_path / "tmux").write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / "tmux").chmod(0o755)

    return write


@pytest.mark.skipif(not getattr(subprocess, "_USE_POSIX_SPAWN", False), reason="this Python always forks here")
def test_a_pane_is_read_without_a_fork(fake_tmux, monkeypatch):
    fake_tmux('echo "$@"')
    started = []
    spawn = os.posix_spawn
    monkeypatch.setattr(os, "posix_spawn", lambda path, *rest, **more: started.append(path) or spawn(path, *rest, **more))
    assert tmux.capture("vc-1") == "capture-pane -p -e -t =vc-1:\n"
    assert [os.path.basename(path) for path in started] == ["tmux"]


def test_a_missing_tmux_and_a_hang_read_as_they_did(fake_tmux, monkeypatch, tmp_path):
    fake_tmux("exec sleep 30")
    assert tmux.run_bounded(["tmux", "list-sessions"], 1) == (-1, "", "timed out after 1s")
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    assert tmux.run_bounded(["tmux", "list-sessions"])[0] == -1
    assert tmux.capture("vc-1") is None and tmux.sessions_by_key() == {}
