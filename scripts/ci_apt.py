"""CI's apt guard: an install line run so that a slow Ubuntu mirror gets fresh connections early and then the
image's next mirror, and a mirror list that stays slow stops its own step, by name, instead of the job at its
ceiling.

    python3 scripts/ci_apt.py run "<install line>"    # in a workflow step: configure apt, fetch, run the line
    python3 scripts/ci_apt.py args "<install line>"   # what the line's `apt-get install` is given, one per line

Every workflow step that installs from apt does it through `run`, and carries a `timeout-minutes` of its own:
docs/TESTING.md § The layout owns the rule, and `tests/test_workflows.py` holds it. The line itself is never
edited. It is the README's (`scripts/first_run.py --install-line`) or a step's own, and it runs as written,
by `bash -c`, after three things:

1. APT IS CONFIGURED ONCE FOR THE JOB: one file under /etc/apt/apt.conf.d/ (`CONF`), so a connection that
   goes silent errors in seconds instead of minutes, and an error moves to the next mirror after one retry.
   Every apt call after it in the job reads the same file.
2. WHAT THE LINE INSTALLS IS FETCHED ALONE (`apt-get install --download-only`, with the line's own options),
   in up to `ATTEMPTS` attempts. Every attempt but the last stops at a wall clock sized to the fetch
   (`attempt_seconds`, at most `ATTEMPT_SECONDS`); the last is not
   stopped here, and runs until the step's own `timeout-minutes`. The why is measured, over the jobs GitHub
   cancelled at their ten minutes on 2026-12-03 and the green runs beside them: `apt-get update` was never
   the slow part, and no fetch ever went silent. The archive fetch from the runner's first mirror ran at
   56-122 kB/s where a healthy fetch runs at 1.5-50 MB/s, with nothing between. apt has no floor on speed,
   so a trickle never trips its timeouts: only a wall clock stops it. A stopped attempt keeps every package
   it finished and resumes its partial one (apt's cache is by file name and hash, not by mirror), so the
   early attempts are short and the last is long, because a slow fetch that would finish must finish: a
   red check costs a new push and a whole CI cycle, and a slow green costs nothing. Stopping is safe here
   and only here: a download-only run never reaches dpkg, so nothing is left half unpacked.
3. THE LINE RUNS, finds its packages in apt's cache, and unpacks them.

The guard writes under /etc (step 1's file, and the mirror list below) only on a CI runner (`on_ci_runner`):
anywhere else, such as a person's own Ubuntu machine, it changes nothing there, retries as before on the
same mirrors, and says so.

AN ATTEMPT AFTER A SLOW ONE ASKS ANOTHER MIRROR. The runner image's sources name one mirror list
(`mirror+file:`, read from the sources here, never a host written into this repository): the cloud's own
mirror, then the public archive, then the security archive, each line a `priority:` tag. apt's mirror method
(methods/mirror.cc) sends every file to the lowest priority first, ties at random, and offers the others
only when that one fails: a mirror that is slow never fails, so a new connection to it is all a retry of
the same list buys, and in run 47269014875 all three attempts fetched 46 MB at under 20 kB/s from the
first mirror, until the step's limit. So each slow attempt's mirror is moved last (`mirror_order`), the
priorities rewritten to say so, and the list written back in place before the next attempt. In place,
because the list's path is part of the sources' URI and so of every index file's name in apt's lists: a
copy at another path would need every index fetched again, where the same path needs only the
`apt-get update` each attempt already runs, which revalidates them against the new first mirror and counts
in that attempt's seconds. The rewrite is the job's: a runner lives one job, and every later apt call in it,
the guard's or a step's own, keeps the slow mirror last. A list of one mirror, or sources that name no list,
has nothing to move to: the retry asks again on new connections, as before, and the log says so.

A line with no `apt-get install` in it (the macOS line, through brew) is only run. The seconds each phase
took, and the mirror each attempt asked first, go to the log, and the summary carries the attempts that
matter, so a slow mirror reads as one in the summary.

What this does not fix: every mirror of the list slow at once (the runner's own network) still fails the job
as it did before, and so does a mirror list of one; only now the step that met it fails, by name, with the
summary saying apt was on its last attempt and which mirror it asked, instead of a job cancelled at its
ceiling. The step's limit is the one budget (each workflow's step comment says how its number was chosen),
and it sits under the job's, so a fetch that would have passed before still passes.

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
from collections.abc import Iterable, Sequence
from pathlib import Path

#: The one apt configuration file a job gets. apt reads apt.conf.d in C-locale name order and the last value
#: of a key wins; the runner image sets these keys in its own `zz-retries`, so this name sorts after it.
CONF = Path("/etc/apt/apt.conf.d/zzz-tldrack-ci")
#: A connection with no byte for 20 seconds is an error. apt spends an error's every retry on the same mirror
#: before it takes the list's next one (apt-pkg/acquire-worker.cc, HandleFailure), with a growing delay
#: between, so one retry: a mirror that errors twice is left for the next.
CONF_TEXT = 'Acquire::Retries "1";\nAcquire::http::Timeout "20";\nAcquire::https::Timeout "20";\n'
ATTEMPTS = 3
#: The most an early attempt gets: a healthy fetch of the largest line CI runs (46 MB) took 10 seconds, and a
#: slow one never finished in 60. Two early stops cost a slow fetch at most two minutes of the step's budget,
#: and nothing fetched is lost.
ATTEMPT_SECONDS = 60
#: An early attempt's time is sized to its fetch (`attempt_seconds`): this for the attempt's `apt-get update`
#: (5.4 MB of indexes took 1 s, from a mirror whose archive fetch was stalled), and what apt says it will
#: fetch at `FLOOR_BYTES_PER_SECOND`. The floor sits between the rates measured: healthy fetches ran at
#: 1.5-50 MB/s, slow ones at 56-122 kB/s, and the two runs that failed with this guard at 18 kB/s and less
#: (47269014875) and at no finished file in 180 s (47270307112's zsh step, 5 MB). A small step's budget is
#: small (3 minutes for zsh), so a 5 MB fetch gets 30 s an attempt where the 46 MB line gets 60.
UPDATE_SECONDS = 20
FLOOR_BYTES_PER_SECOND = 500_000
#: After the wall clock's TERM, how long apt has to stop before KILL.
KILL_AFTER_SECONDS = 5
#: `timeout`'s exit when it stopped the command (124), or killed it after the grace (128 + 9).
TIMED_OUT = (124, 137)

#: Where apt reads its sources, for the `mirror+file:` lists they name. apt reads `sources.list`, and the
#: `.list` and `.sources` files of `sources.list.d`.
SOURCES = (Path("/etc/apt/sources.list"), Path("/etc/apt/sources.list.d"))
SOURCE_SUFFIXES = (".list", ".sources")
MIRROR_FILE_RE = re.compile(r"mirror\+file:(/[^\s\]]+)")
#: A mirror list line: its URI, then after a tab its tags, `priority:N` among them.
PRIORITY_RE = re.compile(r"^priority:(\d*)")
UNTAGGED = sys.maxsize
#: Said whenever the guard leaves /etc alone because it is not on a runner (`on_ci_runner`).
NOT_A_RUNNER = "not a CI runner (GITHUB_ACTIONS is not `true`): nothing under /etc is changed"

INSTALL_RE = re.compile(r"\bapt(?:-get)?\s+install\s+([^&|;]*)")
FETCH = 'apt-get -q update && apt-get -q -y install --download-only "$@"'
#: A `--print-uris` line: the quoted URI, the file name, its size in bytes, its hash.
PRINT_URI_RE = re.compile(r"^'[^']+' \S+ (\d+) ")


def apt_args(line: str) -> list[str]:
    """Everything each `apt-get install` (or `apt install`) of the line is given, options and packages, in
    the line's order: the fetch asks for exactly what the line will install, with the same options."""
    found: list[str] = []
    for match in INSTALL_RE.finditer(line):
        found += shlex.split(match.group(1))
    return found


def mirror_files(sources: Iterable[Path] = ()) -> list[Path]:
    """Each mirror list the apt sources name (`mirror+file:<path>`) and that exists, once, in the order
    named."""
    found: list[Path] = []
    for source in sources or SOURCES:
        files = sorted(source.iterdir()) if source.is_dir() else [source]
        for file in files:
            if not file.is_file() or (source.is_dir() and file.suffix not in SOURCE_SUFFIXES):
                continue
            for line in file.read_text(errors="replace").splitlines():
                if line.lstrip().startswith("#"):
                    continue
                for match in MIRROR_FILE_RE.finditer(line):
                    path = Path(match.group(1).rstrip("/"))
                    if path not in found and path.is_file():
                        found.append(path)
    return found


def priority(line: str) -> int:
    """A mirror line's `priority:` tag, as apt reads it: after the first tab, digits (none read as 0); a line
    with no tag sorts last."""
    _, tab, tags = line.partition("\t")
    for tag in tags.split() if tab else ():
        if match := PRIORITY_RE.match(tag):
            return int(match.group(1) or 0)
    return UNTAGGED


def apt_order(text: str) -> list[str]:
    """A mirror list's lines in the order apt asks them: lowest priority first. apt breaks a tie at random for
    each file, so for a tie the list's own order stands in."""
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    return sorted(lines, key=priority)


def mirror_order(lines: Sequence[str], slow: int) -> list[str]:
    """The order for the attempt after `slow` slow ones: each slow attempt asked the first mirror, which goes
    last. Once every mirror was slow the order comes round to the image's again."""
    turn = slow % len(lines) if lines else 0
    return [*lines[turn:], *lines[:turn]]


def uri(line: str) -> str:
    return line.partition("\t")[0]


def mirror_text(lines: Sequence[str]) -> str:
    """The list written back: each line with its other tags, and a priority that says its place."""
    out = ["# The image's mirror list, its order rewritten for this job by scripts/ci_apt.py: a slow mirror last."]
    for place, line in enumerate(lines, start=1):
        _, tab, tags = line.partition("\t")
        kept = [tag for tag in tags.split() if not PRIORITY_RE.match(tag)] if tab else []
        out.append("\t".join([uri(line), *kept, f"priority:{place}"]))
    return "\n".join(out) + "\n"


class Mirrors:
    """The image's mirror lists, and the order this job asks them in."""

    def __init__(self, sources: Iterable[Path] = ()):
        self.lists = {path: apt_order(path.read_text(errors="replace")) for path in mirror_files(sources)}
        self.writable = on_ci_runner()

    def first(self, slow: int) -> str:
        """Which mirror the attempt after `slow` slow ones asks first, for the log."""
        if not self.writable:
            slow = 0
        firsts = [uri(mirror_order(lines, slow)[0]) for lines in self.lists.values() if lines]
        return ", ".join(firsts) if firsts else "the mirror its sources name"

    def move_on(self, slow: int) -> str:
        """After the `slow`th slow attempt, write each list with its slow mirror last. What it did, for the
        log."""
        if not self.writable:
            return f"{NOT_A_RUNNER}, so the next asks the same mirror on new connections"
        movable = {path: lines for path, lines in self.lists.items() if len(lines) > 1}
        for path, lines in movable.items():
            subprocess.run(
                as_root(["tee", str(path)]),
                input=mirror_text(mirror_order(lines, slow)),
                text=True,
                stdout=subprocess.DEVNULL,
                check=True,
            )
        if movable:
            return f"the next asks {self.first(slow)}"
        if self.lists:
            return "the image's mirror list has one mirror, so the next asks it again on new connections"
        return "apt's sources name no `mirror+file:` list, so the next asks the same mirror on new connections"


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


def planned_bytes(args: Sequence[str]) -> int | None:
    """What `apt-get install <args>` would fetch, in bytes, by the image's own index files (a day or two old:
    a size to budget by, not to verify). None when apt will not say."""
    done = subprocess.run(
        as_root(["apt-get", "-qq", "--print-uris", "install", *args]), capture_output=True, text=True, check=False
    )
    sizes = [int(match.group(1)) for line in done.stdout.splitlines() if (match := PRINT_URI_RE.match(line))]
    return sum(sizes) if done.returncode == 0 and sizes else None


def attempt_seconds(size: int | None) -> int:
    """An early attempt's wall clock for a fetch of `size` bytes (the constants above own why), at most
    `ATTEMPT_SECONDS`; the cap when the size is unknown."""
    if size is None:
        return ATTEMPT_SECONDS
    return min(ATTEMPT_SECONDS, UPDATE_SECONDS + -(-size // FLOOR_BYTES_PER_SECOND))


def fetch(args: Sequence[str]) -> bool:
    """Fetch what `apt-get install <args>` installs: short attempts, then one the step's own limit bounds.
    True once one attempt finished."""
    packages = " ".join(arg for arg in args if not arg.startswith("-"))
    mirrors = Mirrors()
    size = planned_bytes(args)
    seconds_each = attempt_seconds(size)
    planned = "an unknown size" if size is None else f"{size / 1e6:.1f} MB"
    print(f"apt will fetch {planned} for `{packages}`: each early attempt gets {seconds_each} s", flush=True)
    slow = 0
    first = time.monotonic()
    for attempt in range(1, ATTEMPTS + 1):
        last = attempt == ATTEMPTS
        asks = mirrors.first(slow)
        if last and attempt > 1:
            # Written before it starts: if the step's limit stops it, this is the summary's last word.
            note(
                f"apt fetch attempt {attempt} of {ATTEMPTS} for `{packages}` began after {time.monotonic() - first:.0f} s "
                f"of a slow mirror, and runs until the step's own timeout-minutes, asking {asks} first"
            )
        else:
            print(f"apt fetch attempt {attempt} of {ATTEMPTS} asks {asks} first", flush=True)
        started = time.monotonic()
        bound = [] if last else ["timeout", f"--kill-after={KILL_AFTER_SECONDS}", str(seconds_each)]
        code = subprocess.run(as_root([*bound, "sh", "-c", FETCH, "sh", *args]), check=False).returncode
        seconds = time.monotonic() - started
        if code == 0:
            note(f"apt fetched `{packages}` in {seconds:.0f} s, attempt {attempt} of {ATTEMPTS}")
            return True
        if last:
            break
        if code in TIMED_OUT:
            slow += 1
            why = f"ran out its {seconds_each} s: a slow mirror; {mirrors.move_on(slow)}"
        else:
            # An error is not the mirror's speed, and apt already offered the item to the list's other mirrors.
            why = f"failed (exit {code})"
        print(f"::warning::apt fetch attempt {attempt} of {ATTEMPTS} {why}; what it fetched is kept", flush=True)
    note(
        f"apt could not fetch `{packages}`: its last attempt failed (exit {code}) after "
        f"{time.monotonic() - first:.0f} s in all. The Ubuntu mirror is down or refusing, which is the runner's "
        "network and not this change. Re-run the job."
    )
    print("::error::apt: the Ubuntu mirror is down or refusing (the run summary has each attempt)", flush=True)
    return False


def on_ci_runner() -> bool:
    """Whether this is a CI runner, the one place the guard writes under /etc: GitHub sets GITHUB_ACTIONS to
    `true` on every runner. Anywhere else (a person's own Ubuntu machine) the guard changes nothing there."""
    return os.environ.get("GITHUB_ACTIONS") == "true"


def run(line: str) -> int:
    """Configure apt (on a CI runner only), fetch what the line installs, then run the line as written. Its
    exit is the line's."""
    args = apt_args(line)
    guarded = bool(args) and shutil.which("apt-get") is not None
    if guarded:
        if on_ci_runner():
            configure()
        else:
            note(
                f"{NOT_A_RUNNER}: apt keeps this machine's own settings and mirror order, and a slow attempt is retried as before"
            )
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
