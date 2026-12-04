"""CI's apt guard: an install line run so that a slow Ubuntu mirror gets fresh connections early, and a
mirror that stays slow stops its own step, by name, instead of the job at its ceiling.

    python3 scripts/ci_apt.py run "<install line>"    # in a workflow step: configure apt, fetch, run the line
    python3 scripts/ci_apt.py args "<install line>"   # what the line's `apt-get install` is given, one per line

Every workflow step that installs from apt does it through `run`, and carries a `timeout-minutes` of its own:
docs/TESTING.md § The layout owns the rule, and `tests/test_workflows.py` holds it. The line itself is never
edited. It is the README's (`scripts/first_run.py --install-line`) or a step's own, and it runs as written,
by `bash -c`, after three things:

1. APT IS CONFIGURED ONCE FOR THE JOB: one file under /etc/apt/apt.conf.d/ (`CONF`), so a connection that
   goes silent errors in seconds instead of minutes and apt retries it, the runner's mirror list
   (`mirror+file:`) moving on to its next mirror. Every apt call after it in the job reads the same file.
2. WHAT THE LINE INSTALLS IS FETCHED ALONE (`apt-get install --download-only`, with the line's own options),
   in up to `ATTEMPTS` attempts. Every attempt but the last stops at `ATTEMPT_SECONDS`; the last is not
   stopped here, and runs until the step's own `timeout-minutes`. The why is measured, over the jobs GitHub
   cancelled at their ten minutes on 2026-12-03 and the green runs beside them: `apt-get update` was never
   the slow part, and no fetch ever went silent. The archive fetch from the runner's first mirror ran at
   56-122 kB/s where a healthy fetch runs at 1.5-50 MB/s, with nothing between. apt has no floor on speed,
   so a trickle never trips its timeouts: only a wall clock stops it. A stopped attempt keeps every package
   it finished and resumes its partial one, and a new attempt opens new connections; in one measured job
   the same mirror went from 62 kB/s to 1.5 MB/s a minute later. So the early attempts are short, to buy
   new connections, and the last is long, because a slow fetch that would finish must finish: a red check
   costs a new push and a whole CI cycle, and a slow green costs nothing. Stopping is safe here and only
   here: a download-only run never reaches dpkg, so nothing is left half unpacked.
3. THE LINE RUNS, finds its packages in apt's cache, and unpacks them.

A line with no `apt-get install` in it (the macOS line, through brew) is only run. The seconds each phase
took go to the log and the run summary, so a slow mirror reads as one in the summary.

What this does not fix: a mirror too slow to finish inside the step's limit still fails the job, as it
did before; only now the step that met it fails, by name, with the summary saying apt was on its last
attempt, instead of a job cancelled at its ceiling. The step's limit is the one budget (each workflow's
step comment says how its number was chosen), and it sits under the job's, so a fetch that would have
passed before still passes.

Stdlib only: it runs before anything is installed.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

#: The one apt configuration file a job gets. A higher number than the image's own files, so it wins.
CONF = Path("/etc/apt/apt.conf.d/80-tldrack-ci-fail-fast")
#: A connection with no byte for 20 seconds is an error, and an error is retried three times, each retry
#: free to take the mirror list's next mirror.
CONF_TEXT = 'Acquire::Retries "3";\nAcquire::http::Timeout "20";\nAcquire::https::Timeout "20";\n'
ATTEMPTS = 3
#: Every attempt but the last. A healthy fetch of the largest line CI runs (46 MB) took 10 seconds, and a
#: slow one never finished in 60: two early stops cost a slow fetch about two minutes of the step's budget
#: in the worst case, and nothing fetched is lost.
ATTEMPT_SECONDS = 60
#: After the wall clock's TERM, how long apt has to stop before KILL.
KILL_AFTER_SECONDS = 5
#: `timeout`'s exit when it stopped the command (124), or killed it after the grace (128 + 9).
TIMED_OUT = (124, 137)

INSTALL_RE = re.compile(r"\bapt(?:-get)?\s+install\s+([^&|;]*)")
FETCH = 'apt-get -q update && apt-get -q -y install --download-only "$@"'


def apt_args(line: str) -> list[str]:
    """Everything each `apt-get install` (or `apt install`) of the line is given, options and packages, in
    the line's order: the fetch asks for exactly what the line will install, with the same options."""
    found: list[str] = []
    for match in INSTALL_RE.finditer(line):
        found += shlex.split(match.group(1))
    return found


def as_root(argv: Sequence[str]) -> list[str]:
    return list(argv) if os.geteuid() == 0 else ["sudo", *argv]


def note(text: str) -> None:
    """One line to the log and, on a runner, the run summary."""
    print(text, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write(f"- {text}\n")


def configure() -> None:
    """Write `CONF` (the module docstring owns why). The same file every time, so a second step rewrites it
    unchanged."""
    subprocess.run(as_root(["tee", str(CONF)]), input=CONF_TEXT, text=True, stdout=subprocess.DEVNULL, check=True)


def fetch(args: Sequence[str]) -> bool:
    """Fetch what `apt-get install <args>` installs: short attempts, then one the step's own limit bounds.
    True once one attempt finished."""
    packages = " ".join(arg for arg in args if not arg.startswith("-"))
    first = time.monotonic()
    for attempt in range(1, ATTEMPTS + 1):
        last = attempt == ATTEMPTS
        if last and attempt > 1:
            # Written before it starts: if the step's limit stops it, this is the summary's last word.
            note(
                f"apt fetch attempt {attempt} of {ATTEMPTS} for `{packages}` began after {time.monotonic() - first:.0f} s "
                "of a slow mirror, and runs until the step's own timeout-minutes"
            )
        started = time.monotonic()
        bound = [] if last else ["timeout", f"--kill-after={KILL_AFTER_SECONDS}", str(ATTEMPT_SECONDS)]
        code = subprocess.run(as_root([*bound, "sh", "-c", FETCH, "sh", *args]), check=False).returncode
        seconds = time.monotonic() - started
        if code == 0:
            note(f"apt fetched `{packages}` in {seconds:.0f} s, attempt {attempt} of {ATTEMPTS}")
            return True
        if last:
            break
        why = f"ran out its {ATTEMPT_SECONDS} s: a slow mirror" if code in TIMED_OUT else f"failed (exit {code})"
        print(f"::warning::apt fetch attempt {attempt} of {ATTEMPTS} {why}; what it fetched is kept", flush=True)
    note(
        f"apt could not fetch `{packages}`: its last attempt failed (exit {code}) after "
        f"{time.monotonic() - first:.0f} s in all. The Ubuntu mirror is down or refusing, which is the runner's "
        "network and not this change. Re-run the job."
    )
    print("::error::apt: the Ubuntu mirror is down or refusing (the run summary has each attempt)", flush=True)
    return False


def run(line: str) -> int:
    """Configure apt, fetch what the line installs, then run the line as written. Its exit is the line's."""
    args = apt_args(line)
    guarded = bool(args) and shutil.which("apt-get") is not None
    if guarded:
        configure()
        if not fetch(args):
            return 1
    started = time.monotonic()
    code = subprocess.run(["bash", "-c", line], check=False).returncode
    if guarded:
        note(f"the install line ran in {time.monotonic() - started:.0f} s (exit {code}), its packages already fetched")
    return code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("verb", choices=("run", "args"))
    parser.add_argument("line", help="the install line, as one argument")
    given = parser.parse_args(argv)
    if given.verb == "args":
        print("\n".join(apt_args(given.line)))
        return 0
    return run(given.line)


if __name__ == "__main__":
    sys.exit(main())
