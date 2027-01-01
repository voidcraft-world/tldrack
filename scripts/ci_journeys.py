"""The browser journeys in CI: one job's share of them run, timed, and read into a verdict.

    python3 scripts/ci_journeys.py run --shard 1/6        # that share, one journey after another
    python3 scripts/ci_journeys.py verdict --shard 1/6    # the journeys failed: into the run summary, exit 1 on any
    python3 scripts/ci_journeys.py ran --shard 1/6        # every journey of the share ran, and the sanitize half: exit 1 otherwise
    python3 scripts/ci_journeys.py budget --shard 1/6 --seconds 240   # what each journey took: exit 1 past the budget
    python3 scripts/ci_journeys.py weigh --run <id>       # the times the shares are dealt by, read with `gh` from a green run

Run from the root, where `ui/tests/e2e/*.e2e.ts` is the inventory of journeys the tree holds. It reads two
environment variables the workflow sets: `RESULTS`, the directory the runs wrote (`journeys.xml` and
`journeys.exit`, `sanitize.xml` and `sanitize.exit`: each run's junit report and the exit status of its
`timeout` call), and `GITHUB_STEP_SUMMARY`, the run summary it appends to.

THE SHARDS. CI runs the journeys as jobs side by side, each on its own runner: every journey starts a rack on the same two
ports, so two on one machine would collide. `deal` gives each journey, the longest first, to the share with the least to do, by
the seconds in `journey-seconds.json`, so the shares end together and a longer journey or a new one finds the room there is. A
hash of the path left one share at twice another's time. Every job deals the same tree by the same file, so each journey is in
exactly one share, and each job's `ran` holds its own: together they hold the tree. A journey with no time yet counts as the
middle one. Times that are old only make the shares less even. Without `--shard` a mode reads the tree whole.

`run` gives each journey a `node --test` of its own, with the flags of `ui`'s `test:e2e` script, and rewrites `journeys.xml` and
`journeys.times.json` as each one ends. Node writes its junit report only at the very end, so one run of them all, stopped at
its limit, said that no journey ran; stopped here, it keeps what ended and names the one it was in. The first journey builds the
page and the others serve that build (`ui/tests/e2e/harness.ts` `PAGE_ENV`).

`budget` is a step of its own, never the verdict's: report mode forgives a failed journey, not a share that has outgrown its job.
The number and its why: owned by docs/TESTING.md § Budgets.

Two modes judge what the runs reported, because a journey that fails and a journey that did not run are different things:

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
runs both on the same fixtures): the mode is checked, so a word that is no mode is a usage
error instead of the `ran` check, and no mode at all is a usage error instead of an `IndexError`. Every
stream, status and summary byte is otherwise the same.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from pathlib import Path

from projects import Shard, over_budget

#: The journeys the tree holds, from the root.
E2E = Path("ui/tests/e2e")
JOURNEY_GLOB = "*.e2e.ts"
#: The directory every rack of one run serves its page from: owned by ui/tests/e2e/harness.ts `PAGE_ENV`.
PAGE_ENV = "TLDRACK_E2E_PAGE"
#: What `run` keeps of its times, in RESULTS: `took`, seconds per journey, and `cut`, the one it was stopped in.
TIMES = "journeys.times.json"
#: The seconds each journey took in CI: what `deal` weighs it by, and `weigh` writes.
SECONDS = Path(__file__).resolve().with_name("journey-seconds.json")
#: A journey's line of `budget`'s table, in the log of its job.
TIMED = re.compile(r"\| `([\w.-]+\.e2e\.ts)` \| (\d+) \|")


def deal(names: Sequence[str], count: int, seconds: Mapping[str, float]) -> list[list[str]]:
    """The journeys as `count` shares that take about as long as each other (module docstring, THE SHARDS)."""
    middle = statistics.median(seconds.values()) if seconds else 1
    shares: list[list[str]] = [[] for _ in range(count)]
    load = [0.0] * count
    for name in sorted(names, key=lambda name: (-seconds.get(name, middle), name)):
        least = load.index(min(load))
        shares[least].append(name)
        load[least] += seconds.get(name, middle)
    return [sorted(share) for share in shares]


def share(shard: Shard | None) -> list[str]:
    """The journeys of `shard`, or all the tree holds, by file name."""
    names = sorted(path.name for path in E2E.glob(JOURNEY_GLOB))
    return deal(names, shard.count, json.loads(SECONDS.read_text()))[shard.index - 1] if shard else names


def logs_of(run: str) -> str:
    """What the journeys' jobs of a run printed. Job by job: `gh` refuses the log of a run with as many jobs as the gate's."""

    def gh(*args: str) -> str:
        return subprocess.run(["gh", "run", "view", *args], capture_output=True, text=True, check=True).stdout

    jobs = json.loads(gh(run, "--json", "jobs"))["jobs"]
    return "".join(gh("--job", str(job["databaseId"]), "--log") for job in jobs if "journeys (" in job["name"])


def weigh(log: str) -> int:
    """Write the times a run's log holds, and keep the last one of a journey it does not name."""
    timed = {name: int(seconds) for name, seconds in TIMED.findall(log)}
    if not timed:
        print("no journey's time in that log: give it a run of ci.yml whose journeys ran", file=sys.stderr)
        return 1
    known = json.loads(SECONDS.read_text()) | timed
    kept = {name: known[name] for name in share(None) if name in known}
    SECONDS.write_text(json.dumps(kept, indent=2) + "\n")
    print(f"{SECONDS.name}: {len(kept)} journeys, {len(timed)} of them timed in this run")
    return 0


def journey_command(name: str, report: Path) -> list[str]:
    """`ui`'s `test:e2e` script for one journey, with its junit report beside the log's."""
    script = json.loads(Path("ui/package.json").read_text())["scripts"]["test:e2e"]
    *head, files = shlex.split(script)
    if files != f"tests/e2e/{JOURNEY_GLOB}":
        raise ValueError(f"ui/package.json: test:e2e ends in {files!r}, not the journeys' glob")
    log = ["--test-reporter=spec", "--test-reporter-destination=stdout"]
    return [*head, *log, "--test-reporter=junit", f"--test-reporter-destination={report}", f"tests/e2e/{name}"]


def stopped(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


def run(names: Sequence[str], results: Path) -> int:
    """Each journey in turn, and what they left in `results` (module docstring); 1 when any failed."""
    signal.signal(signal.SIGTERM, stopped)  # `timeout`'s: the journey it stops is recorded, not lost
    results.mkdir(parents=True, exist_ok=True)
    report = ET.Element("testsuites")
    took: dict[str, float] = {}
    code = 0

    def keep(cut: str | None) -> None:
        ET.ElementTree(report).write(results / "journeys.xml", encoding="utf-8", xml_declaration=True)
        (results / TIMES).write_text(json.dumps({"took": took, "cut": cut}))

    with tempfile.TemporaryDirectory(prefix="tldrack-journeys-") as made:
        env = {**os.environ, PAGE_ENV: str(Path(made, "page"))}
        for name in names:
            own = Path(made, f"{name}.xml")
            began = time.monotonic()
            cut: str | None = name
            try:
                if subprocess.run(journey_command(name, own), cwd="ui", env=env, check=False).returncode != 0:
                    code = 1
                cut = None
            finally:
                took[name] = round(time.monotonic() - began, 1)
                try:
                    report.extend(ET.parse(own).getroot())
                except (OSError, ET.ParseError):
                    pass  # it wrote none: `ran` says that it did not run
                keep(cut)
            print(f"{name}: {took[name]:.0f} s", flush=True)
    return code


def budget(results: Path, shard: Shard | None, seconds: float) -> tuple[list[str], bool]:
    """(summary lines, red): what each journey took, slowest first, and whether together they took too long."""
    label = f"journeys {shard}" if shard else "journeys"
    try:
        kept = json.loads((results / TIMES).read_text())
    except (OSError, ValueError):
        return [f"- {label}: no times, so its journeys did not run"], True
    took, cut = kept["took"], kept["cut"]
    lines = [f"## {label}: {sum(took.values()):.0f} s of a budget of {seconds:.0f} s", "", "| journey | seconds |", "|---|---|"]
    for name, one in sorted(took.items(), key=lambda item: -item[1]):
        lines.append(f"| `{name}` | {one:.0f}{' (stopped here)' if name == cut else ''} |")
    if cut:
        lines += ["", f"- {label} was stopped in `{cut}`: a journey that hangs, or a share too long for its limit"]
    over = over_budget(label, sum(took.values()), seconds)
    if over:
        lines += ["", "- deal the shares again by newer times: `python3 scripts/ci_journeys.py weigh --run <a green run's id>`"]
    return lines, over or cut is not None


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
    parser.add_argument(
        "mode",
        choices=("run", "verdict", "ran", "budget", "weigh"),
        help="run them, judge what failed, did not run or took too long, or read their times from a run's log",
    )
    parser.add_argument("--shard", type=Shard.parse, metavar="K/N", help="that share of the journeys (default: all)")
    parser.add_argument("--seconds", type=float, help="with budget: the most the share may take")
    parser.add_argument("--run", metavar="ID", help="with weigh: the CI run whose times to take")
    given = parser.parse_args(argv)
    if (given.mode == "budget") != (given.seconds is not None):
        parser.error("--seconds goes with budget, and budget needs it")
    if (given.mode == "weigh") != (given.run is not None):
        parser.error("--run goes with weigh, and weigh needs it")
    if given.run:
        return weigh(logs_of(given.run))
    results = Path(os.environ["RESULTS"])
    in_tree = share(given.shard)
    if given.shard and not in_tree:
        parser.error(f"shard {given.shard} holds no journey: run fewer")
    if given.mode == "run":
        return run(in_tree, results)
    quiet = ""
    if given.mode == "budget":
        lines, bad = budget(results, given.shard, given.seconds)
    else:
        lines, bad, quiet = judge(given.mode, results, in_tree)
    text = "\n".join(lines) + "\n" if lines else ""
    print(text or quiet)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        summary.write(text)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
