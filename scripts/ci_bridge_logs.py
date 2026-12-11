"""A failed CI job's bridge logs: each one whole into the job log, and its tail into the run summary.

    python3 scripts/ci_bridge_logs.py install   # install.yml's `The bridge's log`, from the root
    python3 scripts/ci_bridge_logs.py journey   # journeys.yml's `The evidence`, from the root

One reporter, two modes, because two jobs leave bridge logs in different places and a reader of each wants
a different amount of them:

- `install`: `$RUNNER_TEMP/first-run/state/bridge-*.log`, then `/tmp/dev-rack-*/state/bridge-*.log`; each
  headed `### $SYSTEM: <file name>` (the name in backticks), with its last 80 lines.
- `journey`: `ls -la ui/output/e2e` first, grouped; then `/tmp/tldrack-e2e-*/state/bridge-*.log`, each headed
  `### <path>` (the path in backticks), with its last 60 lines.

Install's first run and dev rack each write one log, named by its own root, so the file name is enough; the
journeys harness writes one rack root per journey, and only the full path says which. The journeys mode
lists `ui/output/e2e` first because that is where a failed journey's screenshots and traces sit, and in
report mode nothing uploads them (journeys.yml's header says why).

Each log goes to stdout between `::group::<path>` and `::endgroup::`, so the job log folds it; its last
lines go to `$GITHUB_STEP_SUMMARY` under the mode's heading in a fenced block. Patterns expand in the order
the list gives them, each one's matches in byte order (bash's `nullglob` expansion under the Linux runner's
C.UTF-8 locale); none at all prints nothing and passes. A log is read as bytes and written as bytes: a bridge log may
hold anything a terminal sent it. The exit is 0: this is evidence for a step already red, never a verdict.

Where this differs from the two Bash loops it replaced (kept in `tests/test_ci_bridge_logs.py`, which runs
them beside this on the same fixtures): a log whose last line has no newline gets one before
`::endgroup::` and before the closing fence. Bash's `cat` and `tail` left that line unterminated, so the
marker joined it and GitHub neither closed the group nor the code block. Every other byte, on stdout and in
the summary, is the same.
"""

from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO


@dataclass(frozen=True)
class Mode:
    """Where one job's bridge logs are, and how its summary shows each."""

    patterns: tuple[str, ...]  # format strings over `runner_temp` and `tmp`, expanded in this order
    heading: Callable[[str, str], str]  # (path, system) -> the summary line above the tail
    tail: int  # lines of each log into the summary
    listing: str | None = None  # a directory `ls -la` lists, grouped, before any log


MODES = {
    "install": Mode(
        patterns=("{runner_temp}/first-run/state/bridge-*.log", "{tmp}/dev-rack-*/state/bridge-*.log"),
        heading=lambda path, system: f"### {system}: `{os.path.basename(path)}`",
        tail=80,
    ),
    "journey": Mode(
        patterns=("{tmp}/tldrack-e2e-*/state/bridge-*.log",),
        heading=lambda path, system: f"### `{path}`",
        tail=60,
        listing="ui/output/e2e",
    ),
}


def logs(mode: Mode, runner_temp: str, tmp: str) -> list[str]:
    """Every log the mode's patterns match: pattern by pattern, each one's matches in byte order."""
    found: list[str] = []
    for pattern in mode.patterns:
        # Bash quotes both roots, so a glob character in either is a literal: escaped here for the same.
        where = pattern.format(runner_temp=glob.escape(runner_temp), tmp=glob.escape(tmp))
        found += sorted(glob.glob(where), key=os.fsencode)
    return found


def last_lines(data: bytes, count: int) -> bytes:
    """`tail -n count` of `data`: its last `count` lines, a final line without a newline counted as one."""
    if count <= 0 or not data:
        return b""
    end = len(data) - 1 if data.endswith(b"\n") else len(data)
    start = end
    for _ in range(count):
        start = data.rfind(b"\n", 0, start)
        if start < 0:
            return data
    return data[start + 1 :]


def terminated(data: bytes) -> bytes:
    """`data` ending in a newline, so the marker written after it starts a line of its own."""
    return data if not data or data.endswith(b"\n") else data + b"\n"


def report(mode: Mode, runner_temp: str, tmp: str, system: str, out: BinaryIO, summary: BinaryIO) -> None:
    """The mode's listing, then each log whole into `out` and its tail into `summary`."""
    if mode.listing is not None:
        out.write(f"::group::{mode.listing}\n".encode())
        out.flush()  # `ls` writes to the same stream: the marker lands first
        subprocess.run(["ls", "-la", mode.listing], check=False)
        out.write(b"::endgroup::\n")
    for path in logs(mode, runner_temp, tmp):
        data = Path(path).read_bytes()
        out.write(f"::group::{path}\n".encode() + terminated(data) + b"::endgroup::\n")
        fence = b"```\n"
        summary.write(f"{mode.heading(path, system)}\n".encode() + fence + terminated(last_lines(data, mode.tail)) + fence)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("mode", choices=sorted(MODES), help="which job's logs, and how much of each")
    parser.add_argument("--tmp", default="/tmp", help=argparse.SUPPRESS)  # the tests' stand-in for /tmp
    given = parser.parse_args(argv)
    mode = MODES[given.mode]
    with open(os.environ["GITHUB_STEP_SUMMARY"], "ab") as summary:
        report(mode, os.environ.get("RUNNER_TEMP", ""), given.tmp, os.environ.get("SYSTEM", ""), sys.stdout.buffer, summary)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
