"""CI's Android test count: the JUnit XML Gradle wrote, summed, put in the run summary, and a run that executed
no test made red.

    python3 scripts/ci_android.py              # in android.yml's `Every test ran` step, after the Gradle run
    python3 scripts/ci_android.py --root DIR   # the same over another checkout's results (the tests use it)

Gradle prints no total; the JUnit XML holds one per class (`RESULTS`, a file per test class, each a
`<testsuite>` whose `tests`, `failures`, `errors` and `skipped` attributes are its counts, a missing one read
as 0). The totals go to the run summary (`$GITHUB_STEP_SUMMARY`, appended to, never rewritten), so a reader
sees how many ran without opening the log, and the same line goes to stdout.

ONLY AN EMPTY RUN IS RED HERE: no result file, or a total of 0 tests. A task that found no test (a moved
source set, a filter) is green to Gradle and proves nothing. Failures are counted and shown, never failed on:
the test step's own status is the verdict on them, and the step running this one runs `if: always()`, so
this step never stands in for it. No fixed count: the number moves with the suite.

A result file that does not parse (Gradle stopped mid-write) is red too, named in its own `::error::`: its
counts are unknown, so the total would be a guess. The other files are still summed into the summary, with
the unreadable count beside them.

Off CI (no `GITHUB_STEP_SUMMARY`) the summary is skipped, said on stderr, and the verdict is the same, so
`./gradlew testDebugUnitTest` in android/ and then this script gives the line CI would.

Stdlib only: it runs on the runner's own Python, before anything is installed.
"""

from __future__ import annotations

import argparse
import os
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

ROOT = Path(__file__).resolve().parents[1]
#: Where `./gradlew testDebugUnitTest` in android/ writes its JUnit XML, from the checkout's root.
RESULTS = "android/app/build/test-results/testDebugUnitTest/*.xml"
#: The counts summed, in the order the line names them.
KEYS = ("tests", "failures", "errors", "skipped")
TITLE = "### Android unit tests"
EMPTY_ERROR = "::error::no Android unit test ran: no JUnit result, or a total of 0"


def result_files(root: Path) -> list[Path]:
    """Every JUnit XML file of the run, in name order so a log reads the same each time."""
    return sorted(root.glob(RESULTS))


def tally(paths: Sequence[Path]) -> tuple[dict[str, int], list[tuple[Path, str]]]:
    """The summed counts of every file that parses, and each file that does not, with why."""
    counts = dict.fromkeys(KEYS, 0)
    unreadable: list[tuple[Path, str]] = []
    for path in paths:
        try:
            suite = ET.parse(path).getroot()
            found = {key: int(suite.get(key, "0")) for key in KEYS}
        except (ET.ParseError, ValueError, OSError) as error:
            unreadable.append((path, str(error)))
            continue
        for key, value in found.items():
            counts[key] += value
    return counts, unreadable


def count_line(counts: dict[str, int]) -> str:
    return ", ".join(f"{counts[key]} {key}" for key in KEYS)


def summary_text(counts: dict[str, int], files: int, unreadable: int) -> str:
    """The run summary's section: the title, then the line and how many files it was read from."""
    tail = f"{files} result files" + (f", {unreadable} unreadable" if unreadable else "")
    return f"{TITLE}\n{count_line(counts)} ({tail})\n"


def main(argv: Sequence[str] | None = None, out: TextIO | None = None, err: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="the checkout whose results are read (default: this one)")
    args = parser.parse_args(argv)
    out = out or sys.stdout
    err = err or sys.stderr

    paths = result_files(args.root)
    counts, unreadable = tally(paths)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(summary_text(counts, len(paths), len(unreadable)))
    else:
        print("GITHUB_STEP_SUMMARY is not set: no run summary written", file=err)
    print(count_line(counts), file=out)
    for path, why in unreadable:
        print(
            f"::error file={path.relative_to(args.root)}::an Android JUnit result does not parse, so the total is unknown: {why}",
            file=out,
        )
    if not paths or counts["tests"] == 0:
        print(EMPTY_ERROR, file=out)
        return 1
    return 1 if unreadable else 0


if __name__ == "__main__":
    sys.exit(main())
