"""scripts/ci_apt.py: CI's apt guard fetches exactly what the line installs, in short attempts and then one
the step's own limit bounds, then runs the line as written.

    uvx --from pytest==9.2.0 pytest -q tests/test_ci_apt.py

No test here touches apt or sudo: every call the guard makes goes through `subprocess.run`, replaced here
by a recorder that answers with the exit codes a case needs.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ci_apt  # noqa: E402
import first_run  # noqa: E402

README_STEPS = first_run.plan(first_run.quickstart_commands(first_run.README.read_text()))


def readme_apt_packages(tools: list[str] | None = None) -> list[str]:
    """The packages the README's Linux line installs through apt, by first_run's own table."""
    line = first_run.install_line(README_STEPS, "linux", tools)
    return [package for part in first_run.install_table(line) if part.manager == "apt-get" for package in part.packages]


def test_the_readme_linux_line_fetches_what_first_runs_table_installs():
    line = first_run.install_line(README_STEPS, "linux")
    args = ci_apt.apt_args(line)
    assert [arg for arg in args if not arg.startswith("-")] == readme_apt_packages()
    assert "-y" in args, "the line's own options travel with its packages"


def test_the_journeys_subset_fetches_its_part_only():
    tools = ["tmux", "ttyd", "zsh", "uv"]
    args = ci_apt.apt_args(first_run.install_line(README_STEPS, "linux", tools))
    assert [arg for arg in args if not arg.startswith("-")] == readme_apt_packages(tools)
    assert "nodejs" not in args


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("sudo apt-get install -y --no-install-recommends zsh", ["-y", "--no-install-recommends", "zsh"]),
        ("sudo apt-get update && sudo apt-get install -y tmux ttyd && curl -LsSf https://x | sh", ["-y", "tmux", "ttyd"]),
        ("sudo apt install -y tmux; sudo apt-get install zsh", ["-y", "tmux", "zsh"]),
        ("brew install tmux ttyd node uv", []),
        ("sudo apt-get update", []),
    ],
    ids=["options", "readme-shape", "two-installs", "brew", "update-only"],
)
def test_apt_args_reads_every_install_and_nothing_else(line, expected):
    assert ci_apt.apt_args(line) == expected


def test_the_configuration_sets_each_option_once():
    lines = ci_apt.CONF_TEXT.splitlines()
    keys = [line.split()[0] for line in lines]
    assert keys == ["Acquire::Retries", "Acquire::http::Timeout", "Acquire::https::Timeout"]
    assert ci_apt.CONF.parent == Path("/etc/apt/apt.conf.d")


class Recorder:
    """Stands in for `subprocess.run`: records each argv, answers each with the next exit code given."""

    def __init__(self, codes: list[int]):
        self.codes = list(codes)
        self.calls: list[list[str]] = []

    def __call__(self, argv, **_kwargs):
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(argv, self.codes.pop(0))


@pytest.fixture
def summary(tmp_path, monkeypatch):
    path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(path))
    monkeypatch.setattr(ci_apt.os, "geteuid", lambda: 1000)
    return path


def fetch_calls(recorder: Recorder) -> list[list[str]]:
    return [argv for argv in recorder.calls if "timeout" in argv]


def test_a_healthy_fetch_takes_one_attempt_under_the_wall_clock(monkeypatch, summary):
    recorder = Recorder([0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    assert ci_apt.fetch(["-y", "zsh"])
    (argv,) = recorder.calls
    assert argv[:2] == ["sudo", "timeout"] and str(ci_apt.ATTEMPT_SECONDS) in argv
    assert "--download-only" in argv[argv.index("-c") + 1], "only a download-only run is safe to stop"
    assert argv[-2:] == ["-y", "zsh"]
    assert "attempt 1 of 3" in summary.read_text()


def test_slow_attempts_are_retried_and_the_last_runs_to_the_steps_own_limit(monkeypatch, summary, capsys):
    recorder = Recorder([124, 137, 0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    assert ci_apt.fetch(["-y", "zsh"])
    assert len(recorder.calls) == ci_apt.ATTEMPTS == 3
    early, last = recorder.calls[:-1], recorder.calls[-1]
    assert all(argv[1] == "timeout" for argv in early), "every attempt but the last stops at ATTEMPT_SECONDS"
    assert "timeout" not in last and last[:3] == ["sudo", "sh", "-c"], "a slow fetch that would finish, finishes"
    out = capsys.readouterr().out
    assert out.count("::warning::") == 2 and "a slow mirror" in out
    written = summary.read_text()
    assert "runs until the step's own timeout-minutes" in written, "said before the last attempt, in case it is stopped"
    assert "fetched `zsh`" in written and "attempt 3 of 3" in written


def test_a_last_attempt_that_errors_fails_naming_the_mirror(monkeypatch, summary, capsys):
    recorder = Recorder([124, 124, 100])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    assert not ci_apt.fetch(["-y", "zsh"])
    assert len(recorder.calls) == ci_apt.ATTEMPTS
    assert "::error::apt: the Ubuntu mirror is down or refusing" in capsys.readouterr().out
    assert "exit 100" in summary.read_text() and "not this change" in summary.read_text()


def test_run_configures_then_fetches_then_runs_the_line_unchanged(monkeypatch, summary):
    line = "sudo apt-get update && sudo apt-get install -y zsh"
    recorder = Recorder([0, 0, 0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    monkeypatch.setattr(ci_apt.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert ci_apt.run(line) == 0
    configure, fetch, ran = recorder.calls
    assert configure == ["sudo", "tee", str(ci_apt.CONF)]
    assert "timeout" in fetch
    assert ran == ["bash", "-c", line]


def test_run_stops_before_the_line_when_no_attempt_fetched(monkeypatch, summary):
    recorder = Recorder([0, 124, 124, 100])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    monkeypatch.setattr(ci_apt.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert ci_apt.run("sudo apt-get install -y zsh") == 1
    assert ["bash", "-c", "sudo apt-get install -y zsh"] not in recorder.calls


@pytest.mark.parametrize(
    ("line", "apt_present"),
    [("brew install tmux ttyd node uv", False), ("sudo apt-get install -y zsh", False), ("echo hi", True)],
    ids=["macos", "no-apt-on-the-host", "no-install-in-the-line"],
)
def test_a_line_with_nothing_to_guard_is_only_run(monkeypatch, summary, line, apt_present):
    recorder = Recorder([5])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    monkeypatch.setattr(ci_apt.shutil, "which", lambda name: f"/usr/bin/{name}" if apt_present else None)
    assert ci_apt.run(line) == 5, "the step's exit is the line's"
    assert recorder.calls == [["bash", "-c", line]]


def test_the_cli_prints_the_args_one_per_line(capsys):
    assert ci_apt.main(["args", "sudo apt-get install -y tmux zsh"]) == 0
    assert capsys.readouterr().out.split() == ["-y", "tmux", "zsh"]
