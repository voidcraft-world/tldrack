"""The browser journeys' judge: what the journeys workflow's two runs wrote, read into a verdict.

    python3 scripts/ci_journeys.py verdict   # the journeys failed: into the run summary, exit 1 on any
    python3 scripts/ci_journeys.py ran       # every journey ran, and the sanitize half ran: exit 1 otherwise

Run from the root, where `ui/tests/e2e/*.e2e.ts` is the inventory of journeys the tree holds. It reads two
environment variables the workflow sets: `RESULTS`, the directory the runs wrote (`journeys.xml` and
`journeys.exit`, `sanitize.xml` and `sanitize.exit`: each run's junit report and the exit status of its
`timeout` call), and `GITHUB_STEP_SUMMARY`, the run summary it appends to.

Two modes, because a journey that fails and a journey that did not run are different things:

- `verdict` judges what ran. A journey is one file, and it fails when any of its steps does. The summary
  gets one table row per journey, a line per failed step, and the sanitize test's counts. A sanitize skip is
  a failure here: that test skips its browser half where it cannot launch a browser, so in CI a skip means
  the half never ran. Report mode keeps this step green with `continue-on-error` (docs/TESTING.md § The
  layout, rule 5).
- `ran` judges what did not run, and is red in every mode: a journey file in the tree with no report, a
  journeys run that exited non-zero with no failing step (a `timeout`, or a file that did not load), no
  sanitize report, or a sanitize run that exited non-zero with no failing test. A missing exit file reads as
  `None`; an empty one as 1.

Where this differs from the generated `judge.py` it replaced (kept in `tests/test_ci_journeys.py`, which
runs both on the same fixtures): the mode is checked, so a word other than `verdict` or `ran` is a usage
error instead of the `ran` check, and no mode at all is a usage error instead of an `IndexError`. Every
stream, status and summary byte is otherwise the same.
"""

from __future__ import annotations

import argparse
import os
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path

#: The journeys the tree holds, from the root.
E2E = Path("ui/tests/e2e")
JOURNEY_GLOB = "*.e2e.ts"


def read_run(results: Path, name: str) -> tuple[list[ET.Element], dict[str, str], int | None]:
    """The run's test cases, the suite name per file, and its exit code (None: no exit file)."""
    exit_file = results / f"{name}.exit"
    code = int(exit_file.read_text().strip() or "1") if exit_file.exists() else None
    try:
        root = ET.parse(results / f"{name}.xml").getroot()
    except (OSError, ET.ParseError):
        return [], {}, code
    names: dict[str, str] = {}
    for suite in root.iter("testsuite"):
        for case in suite.iter("testcase"):
            names.setdefault(Path(case.get("file", "")).name, suite.get("name", ""))
    return list(root.iter("testcase")), names, code


def failed(case: ET.Element) -> bool:
    return case.find("failure") is not None


def failure_line(case: ET.Element) -> str:
    failure = case.find("failure")
    assert failure is not None
    return " ".join((failure.get("message") or failure.text or "").split())[:300]


def judge(mode: str, results: Path, in_tree: Sequence[str]) -> tuple[list[str], bool, str]:
    """(summary lines, red, what to print when there are none) for one mode over one run's files."""
    # A journey is one file: it fails when any of its steps does.
    cases, names, code = read_run(results, "journeys")
    journeys: dict[str, list[ET.Element]] = {}
    for case in cases:
        journeys.setdefault(Path(case.get("file") or case.get("name", "?")).name, []).append(case)
    failing = sorted(file for file, steps in journeys.items() if any(failed(step) for step in steps))
    sanitize, _, sanitize_code = read_run(results, "sanitize")
    skipped = [case.get("name") for case in sanitize if case.find("skipped") is not None]
    broken = [case for case in sanitize if failed(case)]

    lines: list[str] = []
    bad = False
    if mode == "verdict":
        lines.append(f"## Browser journeys: {len(failing)} of {len(journeys)} journeys failed")
        lines += ["", "| journey | file | result |", "|---|---|---|"]
        for file in sorted(journeys):
            result = "✖ failed" if file in failing else "✔ passed"
            lines.append(f"| {names.get(file) or '?'} | `{file}` | {result} |")
        for file in failing:
            lines += [f"- `{file}` at **{step.get('name')}**: {failure_line(step)}" for step in journeys[file] if failed(step)]
        lines += ["", f"## markdown-sanitize.test.ts: {len(sanitize)} tests, {len(broken)} failed, {len(skipped)} skipped"]
        lines += [f"- failed: {case.get('name')}: {failure_line(case)}" for case in broken]
        # It skips its browser half where it cannot launch one: here that half never ran in CI.
        lines += [f"- skipped, so its browser half did not run: {name}" for name in skipped]
        bad = bool(failing or broken or skipped)
    else:
        missing = sorted(set(in_tree) - set(journeys))
        if missing:
            lines.append(f"- {len(missing)} of {len(in_tree)} journeys did not run: {', '.join(missing)} (exit {code})")
        if code != 0 and not failing:
            lines.append(f"- the journeys exited {code} with no failing step reported: a timeout, or a file that did not load")
        if not sanitize:
            lines.append(f"- markdown-sanitize.test.ts wrote no report (exit {sanitize_code})")
        if sanitize and sanitize_code != 0 and not broken:
            lines.append(f"- markdown-sanitize.test.ts exited {sanitize_code} with no failing test reported")
        if lines:
            bad = True
            lines.insert(0, "## Browser journeys did not all run")
    quiet = f"every journey ran: {len(journeys)} of {len(in_tree)}; the sanitize browser half ran"
    return lines, bad, quiet


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("mode", choices=("verdict", "ran"), help="judge what failed, or what did not run")
    given = parser.parse_args(argv)
    in_tree = sorted(path.name for path in E2E.glob(JOURNEY_GLOB))
    lines, bad, quiet = judge(given.mode, Path(os.environ["RESULTS"]), in_tree)
    text = "\n".join(lines) + "\n" if lines else ""
    print(text or quiet)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        summary.write(text)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
