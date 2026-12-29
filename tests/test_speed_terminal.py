"""scripts/speed_terminal.py and its stand-in, ui/tests/e2e/speed_keys.py: what the `terminals` case declares, what it takes back after a
launch, and what the stand-in says it read. No browser and no rack: how a press is timed is held by `ui/tests/unit/speed-terminal.test.ts`,
`session-switch.e2e.ts` and `new-session.e2e.ts`."""

from __future__ import annotations

import json
import os
import pty
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed_cases
import speed_terminal
from speed_cases import CaseError

ROOT = Path(__file__).resolve().parents[1]
DRIVER = speed_terminal.DRIVER.read_text(encoding="utf-8")
STAND_IN = ROOT / "ui/tests/e2e/speed_keys.py"


# -- what the case declares --------------------------------------------------------


def test_the_registry_finds_the_case_and_each_path_has_both_times_in_both_scenes():
    case = speed_terminal.CASE
    assert speed_cases.REGISTRY["terminals"][0] == "speed_terminal"
    named = {metric.name for metric in case.metrics if metric.primary}
    for path in ("switch_cold", "switch_return", "new", "tree"):
        assert {f"{path}_{part}_{scene}" for part in ("shown", "key") for scene in ("3d", "flat")} <= named
    assert "keys_wrong_pane" in case.must_be_zero


def test_the_case_and_its_driver_name_the_same_parts():
    body = DRIVER[DRIVER.index("export function parts_of") : DRIVER.index("export interface Opened")]
    parts = set(re.findall(r"\['(\w+)', ", body)) | set(re.findall(r"(\w+): \w+ - pressed", body))
    assert parts == set(speed_terminal.PARTS)


def test_every_file_that_decides_how_it_is_measured_is_in_the_harness():
    files = set(speed_terminal.CASE.files)
    assert all((ROOT / name).is_file() for name in files)
    used = re.findall(r"from '(\.[^']+)'", DRIVER)
    assert {str((speed_terminal.DRIVER.parent / name).resolve().relative_to(ROOT)) for name in used} <= files
    assert {"scripts/speed_browser.py", "ui/tests/e2e/speed_keys.py", "ui/tests/e2e/speed-terminal.ts"} <= files


def test_both_ends_agree_on_how_many_letters_stay_on_the_screen():
    [here], [there] = (
        re.findall(r"^const SHOWN = (\d+);", DRIVER, re.MULTILINE),
        re.findall(r"^SHOWN = (\d+)", STAND_IN.read_text(encoding="utf-8"), re.MULTILINE),
    )
    assert here == there


def test_the_headline_counts_only_the_paths_that_have_both_times_in_every_run():
    whole = {
        f"{path}_{part}_{scene}": [1.0] for path in speed_terminal.PATHS for part in ("shown", "key") for scene in ("3d", "flat")
    }

    def block(*trials: tuple[dict[str, list[float]], dict[str, float]]) -> Any:
        return SimpleNamespace(trials=[SimpleNamespace(samples=samples, counters=counters) for samples, counters in trials])

    clean = {"keys_wrong_pane": 0.0}
    assert speed_terminal.headline(block((whole, clean), (whole, clean))).startswith(
        "  3 paths x 2 runs with both times (switch, new, tree), 0 wrong"
    )
    assert "2 paths x 2 runs" in speed_terminal.headline(block((whole, clean), ({**whole, "new_key_3d": []}, clean)))
    assert "(switch, new, tree), 3 wrong" in speed_terminal.headline(block((whole, {"keys_wrong_pane": 3.0}), (whole, clean)))
    assert "? wrong" in speed_terminal.headline(block((whole, {}), (whole, clean)))


# -- a launch is taken back --------------------------------------------------------


@pytest.fixture
def busy(tmp_path: Path) -> Any:
    main = tmp_path / "work" / "main"
    main.mkdir(parents=True)

    def git(*args: str) -> str:
        ran = subprocess.run(["git", "-C", str(main), *args], check=True, capture_output=True, text=True)
        return ran.stdout

    git("init", "-q", "-b", "main")
    git("-c", "user.name=T", "-c", "user.email=t", "commit", "-q", "--allow-empty", "-m", "first")
    for name in ("kept", "made"):
        git("worktree", "add", "-q", "-b", f"feat/{name}", str(tmp_path / "trees" / name))
    asked: list[str] = []
    return SimpleNamespace(
        root=tmp_path,
        git=git,
        asked=asked,
        client=SimpleNamespace(need=lambda path, _body: asked.append(path)),
        repository=SimpleNamespace(main=main, trees={"feat/kept": tmp_path / "trees" / "kept"}),
    )


def test_a_launch_is_taken_back_with_its_tree_and_its_branch(busy: Any):
    speed_terminal.forget(busy, "one", None)
    (busy.root / "trees" / "made" / "new.txt").write_text("not committed", encoding="utf-8")
    speed_terminal.forget(busy, "two", str(busy.root / "trees" / "made"))
    assert busy.asked == ["/kill-session?session=one", "/kill-session?session=two"]
    assert not (busy.root / "trees" / "made").exists()
    assert "feat/made" not in busy.git("branch") and "feat/kept" in busy.git("branch")


@pytest.mark.parametrize("tree", ["trees/kept", "work/main", "."])
def test_no_tree_but_one_that_a_launch_made_is_ever_removed(busy: Any, tree: str):
    with pytest.raises(CaseError, match="not one that a launch made"):
        speed_terminal.forget(busy, "one", str(busy.root / tree))
    assert (busy.root / "trees" / "kept").is_dir() and (busy.root / "trees" / "made").is_dir()


# -- the stand-in ------------------------------------------------------------------


class Pane:
    """The stand-in in a terminal of its own."""

    def __init__(self, folder: Path) -> None:
        self.log = folder / "7.jsonl"
        self.main, side = pty.openpty()
        env = {"TMUX_PANE": "%7", "PATH": os.environ["PATH"]}
        self.program = subprocess.Popen(
            [sys.executable, "-I", str(STAND_IN), str(folder)],
            stdin=side,
            stdout=side,
            stderr=side,
            env=env,
            start_new_session=True,
        )
        os.close(side)
        os.set_blocking(self.main, False)
        self.screen = ""

    def type(self, keys: bytes) -> None:
        os.write(self.main, keys)

    def lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def until(self, look: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 15
        while not look():
            assert time.monotonic() < deadline, (self.lines(), self.screen)
            try:
                self.screen += os.read(self.main, 65536).decode("utf-8", "ignore")
            except BlockingIOError:
                time.sleep(0.01)

    def letters(self) -> str:
        return "".join(line["letters"] for line in self.lines() if line["kind"] == "read")


@pytest.fixture
def pane(tmp_path: Path) -> Any:
    opened: list[Pane] = []

    def start() -> Pane:
        opened.append(Pane(tmp_path))
        return opened[-1]

    yield start
    for one in opened:
        one.program.kill()
        one.program.wait()
        os.close(one.main)


def test_it_names_its_pane_and_shows_the_keys_it_logged(pane: Any):
    one = pane()
    one.until(lambda: any(line["kind"] == "ready" for line in one.lines()))
    before = time.time_ns()
    one.type(b"abc")
    one.until(lambda: "read abc" in one.screen)
    began, ready, *reads = one.lines()
    assert (began["kind"], ready["kind"]) == ("began", "ready") and began["at"] <= ready["at"]
    assert f"stand-in 7 {began['token']}" in one.screen
    assert one.letters() == "abc" and all(before <= line["at"] <= time.time_ns() for line in reads)


def test_keys_typed_before_it_took_the_terminal_are_kept_and_nothing_is_run(pane: Any, tmp_path: Path):
    (tmp_path / "delay").write_text("0.5", encoding="utf-8")
    one = pane()
    one.until(lambda: any(line["kind"] == "began" for line in one.lines()))
    one.type(b"ab")
    one.until(lambda: one.letters() == "ab")
    one.type(b"\r; touch ran\r\x03\x1b[A")  # not one of them is the end of it, and only letters it knows are kept
    one.type(b"p")
    one.until(lambda: one.letters().endswith("p"))
    assert one.letters() == "abochanp" and not (tmp_path / "ran").exists()
    assert one.program.poll() is None


def test_ctrl_u_forgets_what_was_read(pane: Any):
    one = pane()
    one.until(lambda: any(line["kind"] == "ready" for line in one.lines()))
    one.type(b"abc\x15de")
    one.until(lambda: "read de" in one.screen and one.lines()[-1]["kind"] == "read")
    assert "cleared" in [line["kind"] for line in one.lines()]
