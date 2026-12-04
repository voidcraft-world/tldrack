"""scripts/ci_apt.py: CI's apt guard fetches exactly what the line installs, in short attempts and then one
the step's own limit bounds, each attempt after a slow one asking the next mirror of the image's list, then
runs the line as written.

    uvx --from pytest==9.2.0 pytest -q tests/test_ci_apt.py

No test here touches apt or sudo: every call the guard makes goes through `subprocess.run`, replaced here
by a recorder that answers with the exit codes a case needs, and the apt sources it reads are a temporary
directory's (none, unless a case writes them), never the host's.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ci_apt  # noqa: E402
import first_run  # noqa: E402

PLANNED_BYTES = ci_apt.planned_bytes  # the real one: the autouse fixture below replaces the module's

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


def test_the_configuration_is_read_last_and_hands_an_error_to_the_next_mirror_after_one_retry():
    # apt reads apt.conf.d in C-locale name order and the last value wins: the image's own `zz-retries`
    # sets these keys too, so the guard's file sorts after it.
    assert sorted(["zz-retries", "99-phased-updates", ci_apt.CONF.name])[-1] == ci_apt.CONF.name
    assert 'Acquire::Retries "1";' in ci_apt.CONF_TEXT.splitlines()


# The shape of the runner image's list (a tab, then tags), with hosts of the reserved `.test` domain.
IMAGE_LIST = (
    "http://first.mirror.test/ubuntu/\tpriority:1\n"
    "https://second.mirror.test/ubuntu/\tpriority:2\n"
    "https://third.mirror.test/ubuntu/\tpriority:3\n"
)
FIRST, SECOND, THIRD = (
    f"{scheme}://{name}.mirror.test/ubuntu/" for scheme, name in (("http", "first"), ("https", "second"), ("https", "third"))
)


def uris(lines: list[str]) -> list[str]:
    return [line.split("\t")[0] for line in lines]


def test_apt_order_is_by_priority_lowest_first_and_an_untagged_line_last():
    text = (
        "# a comment\n\n"
        "https://untagged.mirror.test/ubuntu/\n"
        "https://third.mirror.test/ubuntu/\tarch:amd64 priority:3\n"
        f"{FIRST}\tpriority:1\n"
        f"{SECOND}\tpriority:2\n"
    )
    assert uris(ci_apt.apt_order(text)) == [FIRST, SECOND, THIRD, "https://untagged.mirror.test/ubuntu/"]


@pytest.mark.parametrize(
    ("slow", "expected"),
    [(0, [FIRST, SECOND, THIRD]), (1, [SECOND, THIRD, FIRST]), (2, [THIRD, FIRST, SECOND]), (3, [FIRST, SECOND, THIRD])],
    ids=["attempt-1", "after-one-slow", "after-two-slow", "after-every-mirror-was-slow"],
)
def test_each_slow_attempt_moves_the_mirror_it_asked_last(slow, expected):
    assert uris(ci_apt.mirror_order(ci_apt.apt_order(IMAGE_LIST), slow)) == expected


def test_a_list_of_one_mirror_has_nothing_to_move_to():
    (line,) = ci_apt.apt_order(f"{FIRST}\tpriority:1\n")
    assert ci_apt.mirror_order([line], 1) == [line]
    assert ci_apt.mirror_order([], 1) == []


def test_the_written_list_says_its_order_in_priorities_and_keeps_every_other_tag():
    lines = ci_apt.mirror_order(ci_apt.apt_order(IMAGE_LIST.replace("priority:3", "arch:amd64\tpriority:3")), 1)
    written = ci_apt.mirror_text(lines)
    assert uris(ci_apt.apt_order(written)) == [SECOND, THIRD, FIRST], "apt reads back the order written"
    assert f"{THIRD}\tarch:amd64\tpriority:2" in written.splitlines()
    assert written.startswith("#"), "a comment says who rewrote the image's list"


def write_sources(root: Path, mirror_file: Path) -> Path:
    """An apt sources tree like the runner image's: a deb822 file naming the mirror list, and one-line files."""
    parts = root / "sources.list.d"
    parts.mkdir(parents=True)
    (parts / "ubuntu.sources").write_text(
        f"Types: deb\nURIs: mirror+file:{mirror_file}\nSuites: resolute resolute-updates\nComponents: main universe\n"
    )
    (parts / "microsoft-prod.list").write_text("deb [arch=amd64] https://packages.vendor.test/ubuntu/ resolute main\n")
    (parts / "old.list.disabled").write_text(f"deb mirror+file:{root / 'not-read.txt'} resolute main\n")
    (root / "sources.list").write_text(f"# deb mirror+file:{root / 'commented.txt'} resolute main\n")
    return parts


def test_mirror_files_are_the_lists_apts_own_sources_name(tmp_path):
    mirrors = tmp_path / "apt-mirrors.txt"
    mirrors.write_text(IMAGE_LIST)
    for name in ("not-read.txt", "commented.txt"):
        (tmp_path / name).write_text(IMAGE_LIST)
    parts = write_sources(tmp_path, mirrors)
    (parts / "extra.list").write_text(f"deb [trusted=yes] mirror+file:{mirrors}/ resolute-security main\n")
    (parts / "gone.list").write_text(f"deb mirror+file:{tmp_path / 'missing.txt'} resolute main\n")
    assert ci_apt.mirror_files((tmp_path / "sources.list", parts)) == [mirrors], "named twice, read once"


class Recorder:
    """Stands in for `subprocess.run`: records each argv and its input, answers each with the next exit code
    given."""

    def __init__(self, codes: list[int]):
        self.codes = list(codes)
        self.calls: list[list[str]] = []
        self.inputs: dict[str, str] = {}

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        if kwargs.get("input") is not None:
            self.inputs[argv[-1]] = kwargs["input"]
        return subprocess.CompletedProcess(argv, self.codes.pop(0))


@pytest.fixture(autouse=True)
def no_host_sources(tmp_path, monkeypatch):
    """The guard reads the sources of a directory each case owns, empty unless the case writes them."""
    root = tmp_path / "apt"
    monkeypatch.setattr(ci_apt, "SOURCES", (root / "sources.list", root / "sources.list.d"))
    # What apt says it will fetch is unknown unless a case says it: the early attempts get the cap.
    monkeypatch.setattr(ci_apt, "planned_bytes", lambda _args: None)
    # A CI runner, where the guard may write under /etc: the cases off one unset it.
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    return root


@pytest.mark.parametrize(
    ("size", "expected"),
    [(None, 60), (0, 20), (4_988_000, 30), (46_400_000, 60)],
    ids=["unknown", "nothing-to-fetch", "zsh-5-MB", "readme-line-46-MB"],
)
def test_an_early_attempt_is_sized_to_its_fetch_at_the_floor_rate(size, expected):
    # The zsh step of run 47270307112 (5 MB) and the README's line of run 47269014875 (46 MB).
    assert ci_apt.attempt_seconds(size) == expected


def test_planned_bytes_sums_what_apt_will_fetch(monkeypatch):
    out = (
        "'http://first.mirror.test/ubuntu/pool/main/z/zsh/zsh-common_5.9_all.deb' zsh-common_5.9_all.deb 4168000 SHA512:ab\n"
        "'http://first.mirror.test/ubuntu/pool/main/z/zsh/zsh_5.9_amd64.deb' zsh_5.9_amd64.deb 820000 SHA512:cd\n"
    )
    calls = []

    def answer(argv, **_kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=out)

    monkeypatch.setattr(ci_apt.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(ci_apt.subprocess, "run", answer)
    assert PLANNED_BYTES(["-y", "--no-install-recommends", "zsh"]) == 4_988_000
    (argv,) = calls
    assert "--print-uris" in argv and argv[-3:] == ["-y", "--no-install-recommends", "zsh"]


@pytest.mark.parametrize(
    ("code", "stdout"), [(100, ""), (0, ""), (0, "garbled line\n")], ids=["apt-refused", "nothing", "unreadable"]
)
def test_planned_bytes_unknown_is_none(monkeypatch, code, stdout):
    monkeypatch.setattr(ci_apt.subprocess, "run", lambda argv, **_k: subprocess.CompletedProcess(argv, code, stdout=stdout))
    assert PLANNED_BYTES(["zsh"]) is None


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


@pytest.fixture
def image_list(no_host_sources):
    """The runner image's apt sources: three mirrors in a `mirror+file:` list."""
    mirrors = no_host_sources / "apt-mirrors.txt"
    write_sources(no_host_sources, mirrors)
    mirrors.write_text(IMAGE_LIST)
    return mirrors


def tee_calls(recorder: Recorder) -> list[list[str]]:
    return [argv for argv in recorder.calls if "tee" in argv]


def test_a_slow_attempts_retry_asks_the_next_mirror_of_the_images_list(monkeypatch, summary, capsys, image_list):
    recorder = Recorder([124, 0, 0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    assert ci_apt.fetch(["-y", "zsh"])
    first, tee, second = recorder.calls
    assert "timeout" in first and "timeout" in second
    assert tee == ["sudo", "tee", str(image_list)], "the list the image's sources name, rewritten in place"
    assert uris(ci_apt.apt_order(recorder.inputs[str(image_list)])) == [SECOND, THIRD, FIRST]
    out = capsys.readouterr().out
    assert f"attempt 1 of 3 asks {FIRST}" in out and f"attempt 2 of 3 asks {SECOND}" in out


def test_the_last_attempt_runs_on_a_mirror_that_was_not_slow_and_says_which(monkeypatch, summary, image_list):
    recorder = Recorder([124, 0, 124, 0, 0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    assert ci_apt.fetch(["-y", "zsh"])
    assert len(tee_calls(recorder)) == 2, "one rewrite after each slow attempt"
    assert uris(ci_apt.apt_order(recorder.inputs[str(image_list)])) == [THIRD, FIRST, SECOND]
    assert "timeout" not in recorder.calls[-1]
    assert f"runs until the step's own timeout-minutes, asking {THIRD} first" in summary.read_text()


def test_a_small_fetch_gets_short_early_attempts(monkeypatch, summary, capsys, image_list):
    monkeypatch.setattr(ci_apt, "planned_bytes", lambda _args: 4_988_000)
    recorder = Recorder([124, 0, 0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    assert ci_apt.fetch(["-y", "zsh"])
    first, _tee, second = recorder.calls
    assert first[first.index("timeout") + 2] == "30" and second[second.index("timeout") + 2] == "30"
    assert "ran out its 30 s" in capsys.readouterr().out


def test_an_attempt_that_errors_is_not_slow_and_keeps_the_order(monkeypatch, summary, image_list):
    recorder = Recorder([100, 0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    assert ci_apt.fetch(["-y", "zsh"])
    assert tee_calls(recorder) == [], "apt itself already moved an error to the next mirror"


def test_a_list_of_one_mirror_retries_it_and_says_so(monkeypatch, summary, capsys, image_list):
    image_list.write_text(f"{FIRST}\tpriority:1\n")
    recorder = Recorder([124, 0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    assert ci_apt.fetch(["-y", "zsh"])
    assert tee_calls(recorder) == [] and len(recorder.calls) == 2
    assert "has one mirror" in capsys.readouterr().out


def test_with_no_mirror_list_a_retry_asks_the_same_mirror_and_says_so(monkeypatch, summary, capsys):
    recorder = Recorder([124, 0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    assert ci_apt.fetch(["-y", "zsh"])
    assert tee_calls(recorder) == [] and len(recorder.calls) == 2
    assert "name no `mirror+file:` list" in capsys.readouterr().out


@pytest.mark.parametrize("value", [None, "false", ""], ids=["unset", "false", "empty"])
def test_off_a_ci_runner_nothing_under_etc_changes_and_the_retry_says_so(monkeypatch, summary, capsys, image_list, value):
    # A person running the guard on their own Ubuntu machine: no conf file, no rewritten mirror list.
    if value is None:
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    else:
        monkeypatch.setenv("GITHUB_ACTIONS", value)
    before = image_list.read_text()
    recorder = Recorder([124, 0, 0])
    monkeypatch.setattr(ci_apt.subprocess, "run", recorder)
    monkeypatch.setattr(ci_apt.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert ci_apt.run("sudo apt-get install -y zsh") == 0
    assert tee_calls(recorder) == [], "nothing is written under /etc"
    first, second, ran = recorder.calls
    assert "timeout" in first and "timeout" in second, "the attempts still retry, as before"
    assert ran == ["bash", "-c", "sudo apt-get install -y zsh"]
    assert image_list.read_text() == before
    out = capsys.readouterr().out
    assert "not a CI runner" in out and "the next asks the same mirror on new connections" in out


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
