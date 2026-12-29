"""The full set: which commits it passed on, and what is new since the last one.

`full.yml` runs every check of `ci.yml` whatever changed, once a night when `main` moved and whenever someone starts
it (`gh workflow run full.yml`). A pull request, and the merge after it, run only what the change can break
(`scripts/select_checks.py`), so this run is the one that says a commit is whole. Three callers ask about it:

- its own `due` job (`--due`): is there anything to do tonight, and what is new since the last green run;
- its own `report` job (`--report`): the run was not green, so say which jobs, and which commits could have done it;
- `scripts/release.py`, which tags no commit that has no green full run (`standing`).

A GREEN FULL RUN IS READ FROM ITS JOBS, not from its conclusion. On a night with nothing new the run ends `success`
with its gate skipped: that run proves nothing, so what counts is that `gate / ci-ok` itself succeeded. The newest
run of a commit that ran its gate decides: an advisory published since makes yesterday's green stale.

HOW A RED NIGHT REACHES THE OPERATOR: the way every failed scheduled run of this repository does (`osv.yml`,
`maintenance.yml`), GitHub's own notice, which names this workflow. The `report` job adds what the notice cannot
know: its name holds the pull requests merged since the last green run, and the run summary lists every commit and
every failed job. A run that failed is due again the next night even if `main` did not move: a red that was the
network's goes away by itself, and one that was not is said again.

Stdlib only. It drives `gh` and `git`, which a runner and a maintainer both have.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pack

WORKFLOW = "full.yml"
#: The job of a full run that says it was green: `ci-ok`, inside the job of full.yml that calls ci.yml.
GATE = "gate"
GATE_OK = f"{GATE} / ci-ok"
START = f"gh workflow run {WORKFLOW} --ref main"
#: How many runs back the last green one is looked for: a month of nights.
RUNS_BACK = 30
#: How many merged pull requests the report's name holds. The run summary holds them all.
NAMED = 8
MERGED_RE = re.compile(r"^Merge pull request #(\d+) |\(#(\d+)\)$")

GREEN, RUNNING, RED, NONE = "green", "running", "red", "none"

#: One `gh` call: its arguments in, its output back. It names the repository.
Gh = Callable[..., str]


@dataclass(frozen=True)
class Standing:
    """What the full set says of one commit, and the run that says it."""

    state: str
    run: int | None = None


def gh(*args: str) -> str:
    done = subprocess.run(["gh", *args, "--repo", pack.REPO_SLUG], capture_output=True, text=True, check=False)
    if done.returncode:
        raise RuntimeError(f"gh {' '.join(args[:2])}: {(done.stderr or done.stdout).strip()[-300:]}")
    return done.stdout


def jobs_of(ask: Gh, run: int) -> list[dict]:
    return json.loads(ask("run", "view", str(run), "--json", "jobs"))["jobs"]


def state_of(ask: Gh, run: dict) -> str:
    """One run's state. NONE: a night with nothing to do, whose gate was skipped."""
    if run["status"] != "completed":
        return RUNNING
    ran = {job["name"]: job["conclusion"] for job in jobs_of(ask, run["databaseId"])}
    if ran.get(GATE_OK) == "success":
        return GREEN
    return NONE if run["conclusion"] == "success" else RED


def standing(ask: Gh, commit: str) -> Standing:
    """The newest full run of `commit` that ran its gate (module note)."""
    listed = json.loads(ask("run", "list", "--commit", commit, "--workflow", WORKFLOW, "--json", "databaseId,status,conclusion"))
    for run in listed:
        state = state_of(ask, run)
        if state != NONE:
            return Standing(state, run["databaseId"])
    return Standing(NONE)


def last_green(ask: Gh) -> str | None:
    """The commit of the newest green full run on `main`."""
    fields = "databaseId,status,conclusion,headSha"
    listed = json.loads(
        ask("run", "list", "--branch", "scratch/full-run", "--workflow", WORKFLOW, "--limit", str(RUNS_BACK), "--json", fields)
    )
    return next((run["headSha"] for run in listed if state_of(ask, run) == GREEN), None)


def commits_since(green: str, root: Path = pack.ROOT) -> list[tuple[str, str]]:
    """Every commit of `main` after `green`, newest first, as (short hash, subject)."""
    log = subprocess.run(
        ["git", "log", "--first-parent", "--format=%h%x09%s", f"{green}..HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [(sha, subject) for sha, _, subject in (line.partition("\t") for line in log.splitlines())]


def since(green: str | None, commits: Sequence[tuple[str, str]]) -> str:
    """What is new since the last green run, as a job's name: pull request numbers and hashes, and no other text of
    a commit."""
    if green is None:
        return "no full run was green yet"
    names = []
    for sha, subject in commits:
        merged = MERGED_RE.search(subject)
        names.append(f"#{merged[1] or merged[2]}" if merged else sha)
    more = f" and {len(names) - NAMED} more" if len(names) > NAMED else ""
    return f"since {green[:7]}: {' '.join(names[:NAMED]) or 'no new commit'}{more}"


def why(job: dict) -> str:
    """How a job ended, for a reader who asks whether something broke."""
    if job["conclusion"] == "cancelled" and not any(step.get("conclusion") == "success" for step in job.get("steps") or []):
        return "cancelled before it ran: GitHub gave it no runner, so this is not a broken test. Re-run the failed jobs"
    return str(job["conclusion"])


def report(jobs: Sequence[dict], green: str | None, commits: Sequence[tuple[str, str]]) -> str:
    """The red run as its summary shows it."""
    ended = [job for job in jobs if job["conclusion"] not in ("success", "skipped", None, "") and job["name"] != GATE_OK]
    lines = ["### The full set is red", "", *(f"- **{job['name']}**: {why(job)}" for job in ended)]
    if green is None:
        return "\n".join([*lines, "", "No full run was green yet, so there is no commit to compare with."])
    lines += ["", f"**Commits since the last green run** (`{green[:7]}`)", ""]
    return "\n".join([*lines, *([f"- `{sha}` {subject}" for sha, subject in commits] or ["- none: `main` did not move"])])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    asked = parser.add_mutually_exclusive_group(required=True)
    asked.add_argument("--due", action="store_true", help="CI: is this run to do anything, and what is new")
    asked.add_argument("--report", metavar="RUN", help="CI: what failed in RUN, and the commits since the last green run")
    args = parser.parse_args(argv)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=pack.ROOT, capture_output=True, text=True, check=True).stdout.strip()
    green = last_green(gh)
    commits = commits_since(green) if green else []
    if args.report:
        print(report(jobs_of(gh, int(args.report)), green, commits))
        print(f"::error title=The full set is red::{since(green, commits)}", file=sys.stderr)
        return 1
    scheduled = os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    due = not (scheduled and standing(gh, head).state == GREEN)
    said = {"due": "yes" if due else "no", "since": since(green, commits)}
    print(f"{head[:7]}: " + ("the full set runs" if due else "already green, so there is nothing to do") + f" ({said['since']})")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.writelines(f"{name}={value}\n" for name, value in said.items())
    return 0


if __name__ == "__main__":
    sys.exit(main())
