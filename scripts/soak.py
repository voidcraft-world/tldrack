"""The soak: hours of churn on a sealed rack, and counts that must stay flat while it runs.

    python3 scripts/soak.py                  # 12 hours (the weekly run, on a Linux host)
    python3 scripts/soak.py --minutes 5      # a short run
    python3 scripts/soak.py --json           # the verdict, every slope and every sample, as JSON

One verdict line, exit 0 when flat and 1 when a series grows, a process restarted or the churn itself
failed. Never on a pull request: `docs/TESTING.md` owns where each kind runs.

WHAT IT DOES. A sealed rack (`scripts/dev_rack.py` owns the seal: its own ports, directories and tmux
server), started and stopped by `scripts/speed.py` `sealed_rack`, which waits out another agent's run
on the shared dev ports and proves the bridge is the one it started (`require_own`). Which bridge is
soaked: owned by `scripts/speed.py` § WHICH BRIDGE — see the note there. Ownership is proved again
before every sample and at the end, so no number is ever another rack's. On the rack:

- **churn** (`churn`): rounds of fake agents. Each makes a shell session through `POST /spawn` (the
  door the rack's `+ NEW` and a LEAD use, so the spawn's own bookkeeping is churned too), posts
  the hooks one turn sends, in order (`SessionStart`, `UserPromptSubmit`, a tool's `PreToolUse` and
  `PostToolUse` a few times, `Stop`), is renamed and is killed: what a rack sees all day. Beside them,
  readers of `/events` open, read and drop, and for the whole run one page holds `/events` open and
  polls `/snapshot` every `PAGE_POLL_SECONDS`, as the rack page does. Every name and prompt is invented.
- **samples** (`sample`), taken between rounds, when nothing the churn opened is still open: the
  memory, the open file count and the thread count of the bridge, of ttyd and of the sealed tmux
  server, plus what the rack itself counts (`rack_counts`). Each process is read twice and a
  count keeps the smaller read (`at_rest`), so a bridge loop's passing shell-out is not a sample.
- **the verdict** (`verdict`): the least-squares slope of each series after the warm-up, per hour.

WHY SAMPLE BETWEEN ROUNDS. A sample taken mid-round counts whatever the churn holds at that instant,
up to a dozen sockets and threads, and that noise would hide a leak of one per round for hours. At a
round's end every session the round made is killed and every reader it opened is dropped, so a healthy
rack is back where it was: what is still there is what leaked. The page's own poll waits for a sample
(`quiet`), so it never lands in one either.

WHAT FLAT MEANS. A series grows when its slope after the warm-up exceeds `TOLERANCE_PER_HOUR` by more
than twice the slope's standard error (`grows`): the error term is what lets a noisy flat series
pass in a short run, and it shrinks as a run gets longer, so twelve hours sees a slow leak five minutes
cannot. The tolerances are per series kind, decided here:

- `mem_kb`: 2 MiB an hour, or 2% of the series' median an hour if that is more. A Python process's
  resident size settles later than the warm-up of a short run, so its slope has a window of its own
  (§ MEMORY SETTLES LATER); a real leak after it is steady.
- `fds` and `threads`: 2 an hour. Sampled at rest, a healthy count does not move at all.
- `snapshot_rows`: never above the keeper plus the bridge's `ENDED_ROWS_MAX`, on any sample of any run
  (`row_ceiling`): that is the bound the bridge keeps, so one row past it is a leak, however short the
  run. Over a long window, also 1 an hour (§ A LONG WINDOW).
- `snapshot_bytes`: 1 KiB an hour, or 2% of the median, over a long window. The bytes follow the rows.
- `events_refused`: 1 an hour. The churn never holds more streams than `events.MAX_SSE_CLIENTS`
  allows, so a refused reader means the bridge still counts streams that closed long ago.

WHICH MEMORY. On Linux, `VmRSS` from `/proc/<pid>/status`. On macOS, `phys_footprint` from
`footprint`, which ships with the system, never `ps`'s RSS: the Mac compresses an idle process's pages
and RSS drops with them, then climbs back as they are touched. A five-minute run on this Mac read the
bridge's RSS falling from 54 to 38 MiB with nothing changed, and the climb back afterward read as a
leak of 13 MiB an hour in a tmux server the churn never touched. The footprint counts compressed pages,
so compression does not move it.

A process whose pid changes between samples restarted, and that is named too: a restart resets every
count, and would hide the very leak that caused it.

THE WARM-UP is counted in fake agents as well as in time, because what it waits for is filled by
agents, not by the clock. The bridge keeps a row for each ended session up to its newest
`ENDED_ROWS_MAX` (`bridge/tldrack/main.py`), so `rack.snapshot_rows` climbs toward the keeper plus
that many and then stays under it; its transition ring keeps 100 entries (`history.py` `DEFAULT_MAXLEN`), about
three for each agent, and its closed list 20 (`closed_sessions.py` `CLOSED_MAX`). Until all three are
full the rows, the bytes of `/snapshot` and the bridge's memory climb by design. The ended rows are
the largest bound, so the warm-up waits for `ENDED_ROWS_MAX` plus `WARMUP_MARGIN` ended agents
(`warmup_agents`), read from the bridge's own source, never a second literal: a bound the bridge
raises moves the warm-up with it, and a bridge without the constant is refused, because then its ended
rows have no bound and the rows series could never be flat. The margin is 20: four rounds at a short
run's pace (5 agents a round), so the rows have stood at their bound for 40 seconds before the first
sample the slope reads, and the closed list's whole bound again. The warm-up ends at the first sample
after that many agents, and never before a fifth of the run or `MIN_WARMUP`; the time part stops at
`MAX_WARMUP` (`warmup_end`). Each sample carries `churn.agents` for this, a column no tolerance reads.

A LONG WINDOW: MEMORY AND THE ROWS. Two kinds of series are bounded but not still, so a slope over a
few minutes reads their wobble as a trend.

- A Python bridge's memory is a sawtooth: in a 15-minute run on this Mac its footprint climbed about
  4 MiB over two to four minutes and dropped back, again and again, around a flat middle (40 to 44 MiB,
  slope −0.4 ± 5.6 MiB an hour over 13 minutes). A window that holds one rising leg fits a line of tens
  of MiB an hour with a small error.
- The rows, once the bound is reached, wander under it: on the bridge that bounds them, two 5-minute
  runs held between 31 and 39 rows after the warm-up, moving by up to 8 between samples, never at the
  keeper plus 50. Over 160 seconds that wander fit −155 ± 27 an hour in one run and +46 ± 17 in the
  next. The bytes of `/snapshot` follow the rows.

So these kinds (`LONG_WINDOW_KINDS`) are judged by their slope only when the samples after the warm-up
span `LONG_WINDOW_SPAN`, several of those cycles; a shorter run names them as not judged, and is never
called flat on them. The rows are still held to their ceiling on every sample, which is exact and needs
no window: a leaked row climbs past it within `ENDED_ROWS_MAX` agents.

MEMORY SETTLES LATER. The warm-up waits for the bridge's bounds to fill, but its resident size keeps
settling after them, and on Linux that takes about 25 minutes. Two 30-minute runs of a healthy tree on
an 8-CPU Linux host ended their warm-up at 6 minutes (the agent count was reached at 2.3); the bridge's
VmRSS then bent and stopped, 62,288 KiB at 6 minutes, 63,592 at 15, 64,108 at 23 and 64,460 at 29 in
one run, +1,372 KiB from 6 to 15 minutes, +608 from 15 to 23 and +48 from 23 to 29 in the other. A
straight line through that bend reads +5,522 ± 374 and +4,980 ± 453 KiB an hour, a leak against 2,048,
that is not there: a 1-hour run of the same tree read +773 ± 34, flat (64.3 MB at 11 minutes, 65.1 MB
at 59). A real leak does not bend: step 5.6's 2-hour run of one read VmRSS 54.1 MB at 7 minutes, 58.6
at 31 and 75.0 at 119, a steady +11,191 ± 160 an hour.

So memory's slope reads only samples from `MEMORY_SETTLE` (30 minutes) into the run on, or from the
warm-up's end if that is later, and those must still span `LONG_WINDOW_SPAN` (`window_start`): memory
is judged in a run of 50 minutes or more. A shorter run says "not judged: the run is too short for
memory" (`TOO_SHORT_FOR_MEMORY`), never flat on it and never a leak; its line from the warm-up on is
kept in the JSON as evidence, marked not judged. A floor in time, rather than a test that the slope is
no longer falling, because the floor is the same for every run and moves no long one: the warm-up of a
run of 2.5 hours or more already ends at `MAX_WARMUP`, which the floor does not pass, so a 12-hour run's
window is unchanged. A curvature test would read the slope's own noise, and could call a leak that
varies its pace "still settling". On those runs: the 1-hour run reads +687 ± 46 from 30 minutes (judged,
flat), step 5.6's leak +11,202 ± 182 (judged, NOT FLAT). Thirty, not 25, because one 30-minute run still
climbed 352 KiB between 23 and 29 minutes. The cost is named: a run under 50 minutes cannot tell a leak
from settling, so it judges no memory at all.

WHAT A SHORT RUN PROVES. `--minutes 5` at the default rate ends 70 agents at about 130 seconds, which
leaves 17 samples, 10 seconds apart, over the last 160 seconds. That judges every count that should
not move at all: a refused stream, a descriptor or a thread that leaks once per round reads as
hundreds an hour against a standard error under one (the planted break below read +1,079 ± 0.7 an
hour), and a leaked row passes the ceiling. It judges no memory, and no slope of the rows or bytes
(§ A LONG WINDOW): over those 160 seconds, on this Mac at a load average near 20, the standard error of
the bridge's memory slope was 1.0 MiB an hour in one run and 8.1 in the next, against a tolerance of
2. Those, and a count that leaks slower than about one an hour, need the twelve hours.

WHEN IT IS NOT FLAT, the run keeps its evidence, because the sealed rack's root goes when the rack stops.

- On Linux, pass `--stacks` to try one native thread trace with peadar/pstack after a failed verdict.
  The tracer may pause the sealed bridge. It gets five seconds and only the permissions it already
  has. An absent or incompatible tracer, denied access or timeout leaves the verdict alone. Only the
  local `result.json` gets frame names (up to 32 threads × 16 frames), never arguments, source paths,
  thread names or the tracer's raw output. The normal soak never runs a tracer.
- A churn request that got no answer is recorded by kind (`failure_kind`): `timed out` (no answer in
  `HTTP_TIMEOUT`), `refused` (nothing listened), `reset or closed early` (the bridge dropped the
  connection), or the HTTP status it did answer. Each failure carries its route, its round and its
  seconds into the run. The JSON keeps the first `FAILURES_KEPT` of them whole and counts every one by
  route and kind (`failures_by`), and says how many it did not keep: a run of thousands still counts
  them all. The verdict line counts them by route and kind.
- Each sample also holds the machine's 1-minute load average and CPU count (`host.load_1m`,
  `host.cpus`), so a failure can be set beside the load at that minute. Evidence only: no tolerance
  reads them.
- Before the rack stops, every `*.log` under its root (the bridge's `state/bridge-<status port>.log`,
  into which ttyd writes too, and any other a rack writes) is copied to `<state>/soak/<UTC time>/rack/`,
  beside the whole result as `result.json` (`keep_evidence`). `<state>` is the state directory
  `scripts/weekly.py` `state_dir` resolves, on the machine the soak ran on. The JSON names the directory
  (`kept`) and so does the verdict line, both as `<state>/soak/<UTC time>`, never with a home path:
  a weekly run keeps that line and its JSON in its `soak.log` (weekly.py § WHAT IS KEPT). A flat run
  keeps nothing. A kept log is local evidence: it never goes into a commit or a pull request.
- A log is copied whole up to `LOG_COPY_MAX`; past it, its first and last halves of that, cut at line
  ends, with one line between them counting the bytes left out (`copy_capped`): the first traceback and
  the end of the run are what a reader needs. The JSON's `kept.left_out` names each log that was cut.
- Only the newest `KEEP_RUNS` kept runs stay: each new one removes the older ones (`prune_kept`), and
  only directories in the keep folder named like a kept run, never a link and never anything else.

HOW LARGE ONE KEPT RUN IS: an estimate, not a measure (no sealed rack was free to run when this was
written). A healthy bridge writes nothing per request: the core silences the access log, and the
spawn, hook, rename and kill routes print nothing, so its log is its start and ttyd's, a few KiB. What
grows it is a request that raises inside the bridge: `socketserver`'s `handle_error` prints a traceback
of about 2 KiB for each one. A 12-hour run at the default rate sends about 380 requests a minute (30
agents of 12 requests each, the page's 20 polls, 3 readers), about 275,000 in all. So the log is a few
KiB on a run whose failures are all on the client's side, about 300 KiB for step 5.6's 140 failures if
each left a traceback, and about 550 MiB at worst, every request raising, which `LOG_COPY_MAX` cuts to
32 MiB. `result.json` adds about 0.5 KiB a sample (720 in 12 hours: about 340 KiB) and about 0.15 KiB a
failure kept whole (at most 75 KiB). One kept 12-hour run is therefore under 1 MiB unless the bridge
itself is raising, and never much over 32 MiB; `KEEP_RUNS` of them stay, so the folder never holds much
over 130 MiB.

The planted break: `EventBroker.unregister` (`bridge/tldrack/events.py`) made to do nothing, as a
scratch edit on a sealed rack. Every closed reader then stays counted, the broker refuses the 17th, and
`rack.events_refused` grows.

Stdlib only, like `scripts/dev_rack.py`: `/proc` on Linux; `footprint`, `ps` and `lsof` on macOS.
"""

from __future__ import annotations

import argparse
import errno
import http.client
import json
import math
import os
import re
import shlex
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import BinaryIO

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_rack  # noqa: E402
import speed  # noqa: E402

#: The page's poll of `/snapshot`: `ui/src/config/terminal-status-flags.ts` `poll_interval_ms`.
PAGE_POLL_SECONDS = 3.0
#: The session that lives the whole run: the sealed tmux server exits with its last session, and a
#: server that comes and goes between rounds would be a new pid each sample.
KEEPER_SESSION = "soak-keeper"
SESSION_PREFIX = "soak-"
#: Default churn: fake agents a minute, and readers of `/events` opened per round.
DEFAULT_RATE = 30.0
DEFAULT_READERS = 3
#: A sample at most every this many seconds and at least every SAMPLE_MAX; about 30 in a short run.
SAMPLE_MIN, SAMPLE_MAX = 10.0, 60.0
MIN_WARMUP, MAX_WARMUP = 60.0, 30 * 60.0
#: The span the samples after the warm-up must cover before these kinds' slopes are judged
#: (module docstring § A LONG WINDOW).
LONG_WINDOW_SPAN = 20 * 60.0
LONG_WINDOW_KINDS = frozenset({"mem_kb", "snapshot_rows", "snapshot_bytes"})
#: Memory's slope reads only samples from this many seconds into a run on, however early the warm-up ends,
#: and still over `LONG_WINDOW_SPAN` (module docstring § MEMORY SETTLES LATER). Never past `MAX_WARMUP`, so a
#: long run's window is where its warm-up ends.
MEMORY_SETTLE = 30 * 60.0
MEMORY_KINDS = frozenset({"mem_kb"})
#: Why a series is not judged (`Fit.held`), as the verdict line names it.
WINDOW_UNDER_SPAN = f"the window is under {LONG_WINDOW_SPAN / 60:.0f} min"
TOO_SHORT_FOR_MEMORY = (
    f"the run is too short for memory (judged from {MEMORY_SETTLE / 60:.0f} min on, over {LONG_WINDOW_SPAN / 60:.0f} min)"
)
#: The rows a sample may hold beside the ended ones: the keeper, the only session alive between rounds.
LIVE_BETWEEN_ROUNDS = 1
#: Ended agents past the bridge's `ENDED_ROWS_MAX` before the warm-up ends (module docstring § THE WARM-UP).
WARMUP_MARGIN = 20
#: Where the bridge being soaked defines `ENDED_ROWS_MAX`: the checkout's own, as `speed.default_tldrack` runs it.
BRIDGE_MAIN = speed.ROOT / "bridge" / "tldrack" / "main.py"
ENDED_ROWS_RE = re.compile(r"^ENDED_ROWS_MAX(?:\s*:\s*int)?\s*=\s*(\d+)\s*(?:#.*)?$", re.MULTILINE)
#: The fewest samples after the warm-up a verdict is drawn from.
MIN_POINTS = 5
SETTLE_SECONDS = 1.0
HTTP_TIMEOUT = 15.0
#: The bridge's idle heartbeat on `/events`: `bridge/tldrack/events.py` `HEARTBEAT_SECONDS`.
HEARTBEAT_SECONDS = 15.0
#: Two reads of each process this far apart make one sample (`at_rest`); the counts it takes the least of.
REST_GAP = 0.5
REST_COUNTS = frozenset({"fds", "threads"})
#: Tool events per fake turn: a PreToolUse and a PostToolUse each.
TOOL_CALLS = 3
#: The churn failures a run keeps whole; past it each is still counted (module docstring § WHEN IT IS NOT FLAT).
FAILURES_KEPT = 500
#: The kinds of a request that got no HTTP answer (`failure_kind`).
TIMED_OUT, REFUSED, CLOSED = "timed out", "refused", "reset or closed early"
#: Under the state directory: where a run that is not flat keeps its evidence.
KEEP_FOLDER = "soak"
#: The newest kept runs that stay; an older one goes when a new one is kept (module docstring § WHEN IT IS
#: NOT FLAT). Four is a month of weekly runs: enough to tell a failure that recurs from one that happened once.
KEEP_RUNS = 4
#: The most of one log a kept run copies whole; past it, its first and last halves and one line saying how
#: much was left out between them (`copy_capped`). 32 MiB is thirty times the largest kept run the module
#: docstring estimates short of a bridge that raises on every request, so in practice a log is copied whole,
#: and it bounds the worst case (§ HOW LARGE ONE KEPT RUN IS) at 32 MiB a log, `KEEP_RUNS` times over.
LOG_COPY_MAX = 32 * 1024 * 1024
#: A kept run's directory name: its UTC time, and a suffix when two were kept in one second.
KEPT_RUN_RE = re.compile(r"^(\d{8}T\d{6}Z)(?:-(\d+))?$")

#: Per series kind (the name after the last dot): (absolute per hour, share of the median per hour).
#: The why of each: the module docstring § WHAT FLAT MEANS.
TOLERANCE_PER_HOUR: dict[str, tuple[float, float]] = {
    "mem_kb": (2048.0, 0.02),
    "fds": (2.0, 0.0),
    "threads": (2.0, 0.0),
    "snapshot_rows": (1.0, 0.0),
    "snapshot_bytes": (1024.0, 0.02),
    "events_refused": (1.0, 0.0),
}
PROCESSES = ("bridge", "ttyd", "tmux")

# Invented for this harness: no prompt here comes from a real session.
PROMPTS = (
    "sort the marbles in the blue jar by size",
    "count the lighthouses on the imaginary coast",
    "rename every teapot in the inventory to its colour",
    "draw the kite route over the meadow twice",
)
TOOLS = (
    ("Bash", {"command": "ls"}),
    ("Read", {"file_path": "notes.txt"}),
    ("Grep", {"pattern": "pebble"}),
)


class SoakError(RuntimeError):
    """The soak could not run: no rack, or a process it measures could not be found."""


# -- reading a process -----------------------------------------------------------


def parse_proc_status(text: str) -> dict[str, int]:
    """`/proc/<pid>/status` → `mem_kb` and `threads`. Pure."""
    found: dict[str, int] = {}
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key == "VmRSS":
            found["mem_kb"] = int(value.split()[0])
        elif key == "Threads":
            found["threads"] = int(value.split()[0])
    if set(found) != {"mem_kb", "threads"}:
        raise SoakError(f"/proc status text lacks VmRSS or Threads (read {sorted(found)})")
    return found


def parse_footprint(text: str) -> int:
    """`footprint -f bytes --noCategories -p <pid>` (macOS) → its `phys_footprint` in KiB. Pure."""
    for line in text.splitlines():
        key, _, value = line.strip().partition(":")
        if key == "phys_footprint":
            number, _, unit = value.strip().partition(" ")
            if unit.strip() == "B" and number.isdigit():
                return int(number) // 1024
    raise SoakError("footprint output has no phys_footprint line in bytes")


def count_ps_threads(text: str) -> int:
    """`ps -M -p <pid>` (macOS) → its thread count: one line per thread under a header. Pure."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines or not lines[0].split() or lines[0].split()[0] != "USER":
        raise SoakError("ps -M output has no header line")
    return len(lines) - 1


def count_lsof_fds(text: str) -> int:
    """`lsof -F f -p <pid>` → the numbered descriptors (`f3`), not `cwd`, `txt` or mapped files. Pure."""
    return sum(1 for line in text.splitlines() if line[:1] == "f" and line[1:].isdigit())


def _run(argv: Sequence[str]) -> str:
    try:
        ran = subprocess.run(list(argv), capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SoakError(f"{argv[0]} failed: {exc}") from exc
    if ran.returncode != 0:
        raise SoakError(f"{shlex.join(argv)} exited {ran.returncode}: {ran.stderr.strip()[:200]}")
    return ran.stdout


def sample(pid: int) -> dict[str, int]:
    """The memory (KiB, module docstring § WHICH MEMORY), the open file count and the thread count of `pid`."""
    proc = Path(f"/proc/{pid}")
    if proc.is_dir():  # Linux
        try:
            found = parse_proc_status((proc / "status").read_text())
            found["fds"] = len(os.listdir(proc / "fd"))
        except OSError as exc:
            raise SoakError(f"pid {pid} could not be read from /proc: {exc}") from exc
        return found
    return {
        "mem_kb": parse_footprint(_run(["footprint", "-f", "bytes", "--noCategories", "-p", str(pid)])),
        "fds": count_lsof_fds(_run(["lsof", "-n", "-P", "-F", "f", "-p", str(pid)])),
        "threads": count_ps_threads(_run(["ps", "-M", "-p", str(pid)])),
    }


def at_rest(first: Mapping[str, int], second: Mapping[str, int]) -> dict[str, int]:
    """Two reads of one process `REST_GAP` apart → one sample. A count is the smaller of the two: a
    descriptor or thread a background loop holds for a moment is gone by the second read, and a leaked
    one is in both. Memory is the second read as it is. Pure."""
    return {key: min(first[key], second[key]) if key in REST_COUNTS else second[key] for key in second}


# -- talking to the rack ---------------------------------------------------------


def _url(rack: dev_rack.Rack, path: str) -> str:
    return f"http://127.0.0.1:{rack.status_port}{path}"


#: What a request to the rack can raise instead of answering: a socket's error, an HTTP exchange cut
#: short (`http.client` raises those apart from `OSError`), or a bad URL or body.
NO_ANSWER = (OSError, http.client.HTTPException, ValueError)


def failure_kind(exc: BaseException) -> str:
    """Why a request got no HTTP answer (module docstring § WHEN IT IS NOT FLAT). urllib wraps a failed
    connect in `URLError`, whose `reason` is the socket's own error, so that is what is read. Pure."""
    seen = exc
    while isinstance(seen, urllib.error.URLError) and isinstance(seen.reason, BaseException):
        seen = seen.reason
    if isinstance(seen, TimeoutError):
        return TIMED_OUT
    if isinstance(seen, ConnectionRefusedError):
        return REFUSED
    if isinstance(seen, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, http.client.HTTPException)):
        return CLOSED
    if isinstance(seen, OSError) and seen.errno:
        return f"socket error {errno.errorcode.get(seen.errno, seen.errno)}"
    return f"raised {type(seen).__name__}"


@dataclass(frozen=True)
class Reply:
    """One request's outcome: the HTTP status (0 when none came), the body, and why none came."""

    status: int
    body: bytes = b""
    failure: str = ""

    @property
    def kind(self) -> str:
        """The failure's kind: why no answer came, or the status that did."""
        return self.failure or f"HTTP {self.status}"


def call(rack: dev_rack.Rack, method: str, path: str, body: object = None) -> Reply:
    """One request with no Origin, as the CLI and the hook relay send. Never raises: an HTTP status is
    the reply's, and a request that got none carries its kind (`failure_kind`)."""
    data = None if body is None else json.dumps(body).encode()
    headers = {} if data is None else {"Content-Type": "application/json"}
    try:
        request = urllib.request.Request(_url(rack, path), data=data, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as resp:
            return Reply(resp.status, resp.read())
    except urllib.error.HTTPError as exc:
        try:
            return Reply(exc.code, exc.read())
        except NO_ANSWER:
            return Reply(exc.code)  # the status came; its body was cut short
    except NO_ANSWER as exc:
        return Reply(0, failure=failure_kind(exc))


def snapshot(rack: dev_rack.Rack) -> tuple[dict, int]:
    """`/snapshot` and its size in bytes."""
    reply = call(rack, "GET", "/snapshot")
    if reply.status != 200:
        raise SoakError(f"/snapshot: {reply.kind}")
    body = json.loads(reply.body)
    if not isinstance(body, dict):
        raise SoakError("/snapshot did not answer an object")
    return body, len(reply.body)


def tmux_server_pid(rack: dev_rack.Rack) -> int:
    """The sealed tmux server's pid, asked through the keeper session (never the default server:
    `rack.env()` carries the sealed `TMUX_TMPDIR`)."""
    out = subprocess.run(
        ["tmux", "display-message", "-p", "-t", f"={KEEPER_SESSION}:", "#{pid}"],
        capture_output=True,
        text=True,
        env=rack.env(),
        timeout=15,
        check=False,
    )
    try:
        return int(out.stdout.strip())
    except ValueError as exc:
        raise SoakError(f"the sealed tmux server did not answer: {out.stderr.strip()[:200]}") from exc


def process_pids(rack: dev_rack.Rack, body: Mapping) -> dict[str, int]:
    """The bridge, ttyd and sealed tmux server pids. The bridge's is read twice, from `/snapshot` and
    from who listens on the status port, and the two must agree: a sample of the wrong process says
    nothing about this rack."""
    bridge = body.get("bridge") if isinstance(body.get("bridge"), dict) else {}
    ttyd = bridge.get("ttyd") if isinstance(bridge.get("ttyd"), dict) else {}
    pids = {"bridge": bridge.get("pid"), "ttyd": ttyd.get("pid")}
    for name, pid in pids.items():
        if not isinstance(pid, int) or pid <= 1:
            raise SoakError(f"/snapshot names no {name} pid")
    listener = dev_rack._listener_pid(rack.status_port)
    if listener is not None and listener != pids["bridge"]:
        raise SoakError(f"/snapshot says bridge pid {pids['bridge']}, but pid {listener} holds :{rack.status_port}")
    return {**pids, "tmux": tmux_server_pid(rack)}


def rack_counts(body: Mapping, size: int) -> dict[str, int]:
    """What the rack itself counts: its rows and the bytes of its answer."""
    rows = body.get("sessions") if isinstance(body.get("sessions"), list) else []
    return {"snapshot_rows": len(rows), "snapshot_bytes": size}


# -- churn -------------------------------------------------------------------------


@dataclass(frozen=True)
class Failure:
    """One churn request that failed: its route (method and path, no query), its kind (`Reply.kind`),
    the round it fell in, its seconds into the run, and which request it was."""

    route: str
    kind: str
    round: int
    t: float
    what: str = ""


@dataclass
class Tally:
    """What the churn did, across rounds; `events_refused` is a sampled series, the rest the report.
    `round` is the round under way, set by `churn`; `started` is when the run's clock began."""

    agents: int = 0
    readers: int = 0
    events_refused: int = 0
    polls: int = 0
    round: int = 0
    started: float = field(default_factory=time.monotonic)
    failures: list[Failure] = field(default_factory=list)
    failures_by: Counter[tuple[str, str]] = field(default_factory=Counter)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def add(self, **counts: int) -> None:
        with self.lock:
            for key, value in counts.items():
                setattr(self, key, getattr(self, key) + value)

    def fail(self, route: str, kind: str, what: str = "") -> None:
        """Count a failure by route and kind, and keep it whole while under `FAILURES_KEPT`."""
        with self.lock:
            self.failures_by[(route, kind)] += 1
            if len(self.failures) < FAILURES_KEPT:
                at = round(time.monotonic() - self.started, 3)
                self.failures.append(Failure(route, kind, self.round, at, what))

    def report(self) -> dict[str, object]:
        with self.lock:
            failed = sum(self.failures_by.values())
            by_route: dict[str, dict[str, int]] = {}
            for (route, kind), count in sorted(self.failures_by.items(), key=lambda item: (-item[1], item[0])):
                by_route.setdefault(route, {})[kind] = count
            return {
                "agents": self.agents,
                "readers": self.readers,
                "events_refused": self.events_refused,
                "polls": self.polls,
                "failures": failed,
                "failures_by": dict(sorted(by_route.items(), key=lambda item: -sum(item[1].values()))),
                "failures_kept": [asdict(failure) for failure in self.failures],
                "failures_not_kept": failed - len(self.failures),
                "failures_bound": FAILURES_KEPT,
            }


def failure_summary(by_route: Mapping[str, Mapping[str, int]]) -> str:
    """`Tally.report`'s `failures_by` as one clause of the verdict: each route, then each kind's count,
    in the order the report holds them (most first). Pure."""
    return "; ".join(
        f"{route}: " + ", ".join(f"{count} {kind}" for kind, count in kinds.items()) for route, kinds in by_route.items()
    )


def fake_agent(rack: dev_rack.Rack, name: str, seq: int, tally: Tally) -> None:
    """One agent's whole life: spawn, one turn of hooks in order, a rename, a kill."""

    def expect(reply: Reply, ok: int, route: str, what: str) -> bool:
        if reply.status == ok:
            return True
        tally.fail(route, reply.kind, what)
        return False

    reply = call(rack, "POST", "/spawn", {"name": name, "profile": dev_rack.SHELL_PROFILE["id"]})
    if not expect(reply, 201, "POST /spawn", f"spawn {name}"):
        return
    tool, tool_input = TOOLS[seq % len(TOOLS)]
    turn: list[tuple[str, dict]] = [
        ("SessionStart", {"source": "startup"}),
        ("UserPromptSubmit", {"prompt": PROMPTS[seq % len(PROMPTS)]}),
    ]
    for _ in range(TOOL_CALLS):
        turn += [("PreToolUse", {"tool_name": tool, "tool_input": tool_input}), ("PostToolUse", {"tool_name": tool})]
    turn.append(("Stop", {}))
    for event, payload in turn:
        body = {"session_id": f"{name}-conversation", "hook_event_name": event, **payload}
        try:
            reply = Reply(speed.post_hook(rack, name, event, body))
        except NO_ANSWER as exc:
            reply = Reply(0, failure=failure_kind(exc))
        expect(reply, 200, "POST /hook", f"hook {event} on {name}")
    renamed = f"{name}-r"
    reply = call(rack, "POST", "/rename-session", {"session": name, "name": renamed})
    target = renamed if expect(reply, 200, "POST /rename-session", f"rename {name}") else name
    expect(call(rack, "POST", f"/kill-session?session={target}"), 200, "POST /kill-session", f"kill {target}")
    tally.add(agents=1)


class EventsReader:
    """One reader of `/events` on `scripts/speed.py` `open_stream`'s raw socket: it opens, reads the
    first frame's first line, and holds until `close`, which another thread may call to end a read."""

    def __init__(self, rack: dev_rack.Rack, timeout: float = speed.READY_SECONDS) -> None:
        self.rack, self.timeout = rack, timeout
        self.sock: socket.socket | None = None
        self.reader: BinaryIO | None = None
        #: Why the last `open` got no status line (`failure_kind`); empty when one came.
        self.failure = ""

    def open(self) -> int:
        self.failure = ""
        try:
            self.sock, self.reader, code = speed.open_stream(self.rack, timeout=self.timeout)
            if code == 0:
                self.failure = CLOSED  # the connection closed before a status line
            elif code == 200:
                self.reader.readline()  # `event: snapshot`: the stream is really open
        except NO_ANSWER as exc:
            code, self.failure = 0, failure_kind(exc)
        if code != 200:
            self.close()
        return code

    def kind(self, code: int) -> str:
        """The last `open`'s failure, as `Reply.kind` names one."""
        return Reply(code, failure=self.failure).kind

    def read_line(self) -> bytes:
        return self.reader.readline() if self.reader is not None else b""

    def close(self) -> None:
        sock, reader, self.sock, self.reader = self.sock, self.reader, None, None
        if sock is not None:
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            sock.close()
        if reader is not None:
            with suppress(OSError):
                reader.close()


class Page:
    """What a rack page does all run long: one `/events` stream held open and drained, and a
    `/snapshot` poll every `PAGE_POLL_SECONDS` that waits while a sample is taken (`quiet`)."""

    def __init__(self, rack: dev_rack.Rack, tally: Tally, quiet: threading.Lock) -> None:
        self.rack, self.tally, self.quiet = rack, tally, quiet
        self.stopping = threading.Event()
        self.stream: EventsReader | None = None
        self.threads = [
            threading.Thread(target=self._stream, name="soak-page-events", daemon=True),
            threading.Thread(target=self._poll, name="soak-page-poll", daemon=True),
        ]

    def _stream(self) -> None:
        while not self.stopping.is_set():
            reader = self.stream = EventsReader(self.rack, timeout=2 * HEARTBEAT_SECONDS)
            code = reader.open()
            if code != 200:
                if code == 503:
                    self.tally.add(events_refused=1)
                else:
                    self.tally.fail("GET /events", reader.kind(code), "the page's stream")
                self.stopping.wait(PAGE_POLL_SECONDS)
                continue
            try:
                while not self.stopping.is_set() and reader.read_line():
                    pass
            except NO_ANSWER:
                pass  # a heartbeat-less gap past the timeout, or the stop: open again
            finally:
                reader.close()

    def _poll(self) -> None:
        while not self.stopping.wait(PAGE_POLL_SECONDS):
            with self.quiet:
                reply = call(self.rack, "GET", "/snapshot")
            if reply.status == 200:
                self.tally.add(polls=1)
            else:
                self.tally.fail("GET /snapshot", reply.kind, "the page's poll")

    def start(self) -> None:
        for thread in self.threads:
            thread.start()

    def stop(self) -> None:
        self.stopping.set()
        if self.stream is not None:
            self.stream.close()  # ends a read blocked between heartbeats
        for thread in self.threads:
            thread.join(timeout=2 * HEARTBEAT_SECONDS + 5)


def churn_round(rack: dev_rack.Rack, index: int, agents: int, readers: int, tally: Tally) -> None:
    """One round: `readers` streams open, `agents` fake agents live and die side by side, the streams
    see their events and drop. Returns when every one of them is gone."""
    opened = [EventsReader(rack) for _ in range(readers)]
    for reader in opened:
        code = reader.open()
        if code == 200:
            tally.add(readers=1)
        elif code == 503:
            tally.add(events_refused=1)
        else:
            tally.fail("GET /events", reader.kind(code), f"a reader in round {index}")
    workers = [
        threading.Thread(target=fake_agent, args=(rack, f"{SESSION_PREFIX}{index}-{i}", index * agents + i, tally))
        for i in range(agents)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    for reader in opened:
        reader.close()


def churn(
    rack: dev_rack.Rack,
    rate: float,
    *,
    seconds: float,
    period: float,
    readers: int = DEFAULT_READERS,
    between: Callable[[int], None] = lambda index: None,
    tally: Tally | None = None,
) -> Tally:
    """Fake agents at `rate` a minute for `seconds`, in rounds every `period` seconds, each round
    with `readers` streams beside it. `between(index)` runs after each round has settled (and once
    before the first): where the samples are taken."""
    tally = tally or Tally()
    per_round = max(1, round(rate * period / 60.0))
    if readers + 1 >= speed.SSE_CLIENTS:  # the page holds one stream; the broker's cap is the rest
        raise SoakError(f"{readers} readers a round, beside the page's own, would reach the broker's cap of {speed.SSE_CLIENTS}")
    start = time.monotonic()
    between(0)
    index = 0
    while time.monotonic() - start < seconds:
        index += 1
        with tally.lock:
            tally.round = index
        began = time.monotonic()
        churn_round(rack, index, per_round, readers, tally)
        time.sleep(SETTLE_SECONDS)
        between(index)
        rest = period - (time.monotonic() - began)
        if rest > 0:
            time.sleep(min(rest, max(0.0, seconds - (time.monotonic() - start))))
    return tally


# -- the verdict ----------------------------------------------------------------------


@dataclass
class Fit:
    """A series' least-squares line over its window, per hour. The window starts where the warm-up ends, or
    for memory at `MEMORY_SETTLE` if that is later (`window_start`)."""

    slope: float
    stderr: float
    median: float
    points: int
    tolerance: float
    #: False when the window is too short to judge this kind (module docstring § A LONG WINDOW and
    #: § MEMORY SETTLES LATER); `held` then says which.
    judged: bool = True
    #: Seconds into the run where the window starts.
    start: float = 0.0
    #: Why the series is not judged: `WINDOW_UNDER_SPAN` or `TOO_SHORT_FOR_MEMORY`; empty when it is.
    held: str = ""

    @property
    def grows(self) -> bool:
        return self.judged and self.slope - 2.0 * self.stderr > self.tolerance


def tolerance_for(series: str, median: float) -> float:
    """The flat band per hour of `series` (`<process>.<kind>` or `rack.<kind>`)."""
    absolute, share = TOLERANCE_PER_HOUR[series.rsplit(".", 1)[-1]]
    return max(absolute, share * abs(median))


def fit_line(ts: Sequence[float], ys: Sequence[float]) -> tuple[float, float]:
    """The least-squares slope of ys over ts, and its standard error. Pure."""
    n = len(ts)
    mean_t, mean_y = sum(ts) / n, sum(ys) / n
    sxx = sum((t - mean_t) ** 2 for t in ts)
    if sxx == 0:
        return 0.0, math.inf
    slope = sum((t - mean_t) * (y - mean_y) for t, y in zip(ts, ys)) / sxx
    if n < 3:
        return slope, math.inf
    residual = sum((y - mean_y - slope * (t - mean_t)) ** 2 for t, y in zip(ts, ys))
    return slope, math.sqrt(residual / (n - 2) / sxx)


def series_names(samples: Sequence[Mapping[str, float]]) -> list[str]:
    names = {key for row in samples for key in row if key != "t" and not key.endswith(".pid")}
    return sorted(name for name in names if name.rsplit(".", 1)[-1] in TOLERANCE_PER_HOUR)


def window_start(name: str, warmup: float) -> float:
    """Where the slope of `name` starts reading, in seconds: the warm-up's end, and for memory never
    before `MEMORY_SETTLE` (module docstring § MEMORY SETTLES LATER)."""
    return max(warmup, MEMORY_SETTLE) if name.rsplit(".", 1)[-1] in MEMORY_KINDS else warmup


def fits(samples: Sequence[Mapping[str, float]], warmup: float) -> dict[str, Fit]:
    """Every series' line over its window (`window_start`), in units per hour. A series with two samples
    after the warm-up is always here: memory whose own window holds fewer is fitted from the warm-up on,
    as evidence, and not judged."""
    after = [row for row in samples if row["t"] >= warmup]
    out = {}
    for name in series_names(after):
        kind = name.rsplit(".", 1)[-1]
        start = window_start(name, warmup)
        points = [(row["t"] / 3600.0, float(row[name])) for row in after if name in row and row["t"] >= start]
        if len(points) < 2 and start > warmup:
            start = warmup
            points = [(row["t"] / 3600.0, float(row[name])) for row in after if name in row]
        if len(points) < 2:
            continue
        ts, ys = zip(*points)
        slope, stderr = fit_line(ts, ys)
        median = statistics.median(ys)
        short = (ts[-1] - ts[0]) * 3600.0 < LONG_WINDOW_SPAN or start < window_start(name, warmup)
        held = ""
        if kind in MEMORY_KINDS and short:
            held = TOO_SHORT_FOR_MEMORY
        elif kind in LONG_WINDOW_KINDS and short:
            held = WINDOW_UNDER_SPAN
        out[name] = Fit(slope, stderr, median, len(points), tolerance_for(name, median), not held, start, held)
    return out


def verdict(samples: Sequence[Mapping[str, float]], warmup: float, ceilings: Mapping[str, float] | None = None) -> list[str]:
    """One line per series that grows after `warmup` seconds, per series that passes its ceiling on
    any sample (`ceilings`, warm-up included: a bound holds from the start), and per process that
    restarted; empty when the run is flat. Too few samples after the warm-up is a line too: a soak that
    measured nothing never reads as flat."""
    lines = []
    for name, ceiling in (ceilings or {}).items():
        over = [row for row in samples if row.get(name, 0) > ceiling]
        if over:
            worst = max(over, key=lambda row: row[name])
            lines.append(
                f"{name} passes its ceiling of {ceiling:g} on {len(over)} samples (worst {worst[name]:g} at {worst['t'] / 60:.1f} min)"
            )
    if math.isinf(warmup):
        return [*lines, "the warm-up never ended: too few agents ended (module docstring § THE WARM-UP)"]
    after = [row for row in samples if row["t"] >= warmup]
    if len(after) < MIN_POINTS:
        return [*lines, f"only {len(after)} samples after the {warmup / 60:.1f} min warm-up (needs {MIN_POINTS}): run longer"]
    for name, line in fits(samples, warmup).items():
        if line.grows:
            lines.append(f"{name} grows {line.slope:+,.1f}/h ± {line.stderr:,.1f} (flat is within {line.tolerance:,.1f}/h)")
    for proc in sorted({key[: -len(".pid")] for row in samples for key in row if key.endswith(".pid")}):
        pids = [row[f"{proc}.pid"] for row in samples if f"{proc}.pid" in row]
        changes = sum(1 for a, b in zip(pids, pids[1:]) if a != b)
        if changes:
            lines.append(f"{proc} restarted {changes}× (pid {int(pids[0])} → {int(pids[-1])})")
    return lines


def ended_rows_max(main_py: Path = BRIDGE_MAIN) -> int:
    """The bridge's `ENDED_ROWS_MAX`, read from its source (module docstring § THE WARM-UP). Refuses a
    bridge that does not define it."""
    try:
        found = ENDED_ROWS_RE.search(main_py.read_text())
    except OSError as exc:
        raise SoakError(f"the bridge's source could not be read for ENDED_ROWS_MAX: {exc}") from exc
    if found is None:
        raise SoakError(f"{main_py.name} defines no ENDED_ROWS_MAX: its ended rows have no bound, so a soak could never be flat")
    return int(found.group(1))


def warmup_agents(main_py: Path = BRIDGE_MAIN) -> int:
    """The ended agents the warm-up waits for: `ENDED_ROWS_MAX` plus `WARMUP_MARGIN`."""
    return ended_rows_max(main_py) + WARMUP_MARGIN


def row_ceiling(main_py: Path = BRIDGE_MAIN) -> int:
    """The most rows a sample between rounds may hold: the keeper and the bridge's ended rows."""
    return LIVE_BETWEEN_ROUNDS + ended_rows_max(main_py)


def warmup_end(samples: Sequence[Mapping[str, float]], seconds: float, agents: int) -> float:
    """Where the warm-up of a run `seconds` long ends, in seconds (module docstring § THE WARM-UP):
    the later of its time part and the first sample after `agents` agents ended. A run that never
    ended that many has no end to its warm-up, and `verdict` then finds no samples after it."""
    by_time = min(MAX_WARMUP, max(MIN_WARMUP, seconds / 5.0))
    by_count = next((row["t"] for row in samples if row.get("churn.agents", 0) >= agents), math.inf)
    return max(by_time, by_count)


def period_for(seconds: float) -> float:
    return min(SAMPLE_MAX, max(SAMPLE_MIN, seconds / 30.0))


# -- the run ------------------------------------------------------------------------------


def host_load(
    loadavg: Callable[[], tuple[float, float, float]] = os.getloadavg, cpus: Callable[[], int | None] = os.cpu_count
) -> dict[str, float]:
    """The machine's 1-minute load average and CPU count, as a sample's `host.` columns: evidence beside a
    failure, never judged (module docstring § WHEN IT IS NOT FLAT). A machine that reads neither gives none."""
    row: dict[str, float] = {}
    with suppress(OSError):
        row["host.load_1m"] = round(loadavg()[0], 2)
    count = cpus()
    if count:
        row["host.cpus"] = count
    return row


def take_sample(rack: dev_rack.Rack, started: float, tally: Tally) -> dict[str, float]:
    """One row: seconds since the start, each process's three counts and pid, the rack's counts."""
    speed.require_own(rack)
    body, size = snapshot(rack)
    row: dict[str, float] = {"t": round(time.monotonic() - started, 3)}
    pids = process_pids(rack, body)
    first = {name: sample(pid) for name, pid in pids.items()}
    time.sleep(REST_GAP)
    for name, pid in pids.items():
        row[f"{name}.pid"] = pid
        for key, value in at_rest(first[name], sample(pid)).items():
            row[f"{name}.{key}"] = value
    for key, value in rack_counts(body, size).items():
        row[f"rack.{key}"] = value
    with tally.lock:
        row["rack.events_refused"] = tally.events_refused
        row["churn.agents"] = tally.agents
    row.update(host_load())
    return row


def state_dir() -> Path:
    """The rack's state directory on this machine: owned by `scripts/weekly.py` `state_dir` — see the note
    there. Imported when called, since weekly.py imports this file."""
    import weekly  # noqa: PLC0415

    return weekly.state_dir()


def kept_runs(under: Path) -> list[Path]:
    """The kept runs' directories in `under`, oldest first: only a directory named like one
    (`KEPT_RUN_RE`), never a link, never anything else there."""
    found = []
    for path in under.iterdir() if under.is_dir() else []:
        named = KEPT_RUN_RE.match(path.name)
        if named and not path.is_symlink() and path.is_dir():
            found.append(((named.group(1), int(named.group(2) or 1)), path))
    return [path for _, path in sorted(found)]


def prune_kept(under: Path, keep: int) -> list[str]:
    """Remove all but the newest `keep` kept runs in `under`; returns why any could not go."""
    failed = []
    for old in kept_runs(under)[:-keep] if keep > 0 else []:
        try:
            shutil.rmtree(old)  # removes a link inside the run, never what it points at
        except OSError as exc:
            failed.append(f"{old.name}: {exc}")
    return failed


def copy_capped(source: Path, copy: Path, cap: int) -> int:
    """Copy `source` to `copy` whole when it holds at most `cap` bytes; past that, its first half and its
    last half of `cap`, each cut at a line's end where one is near, with one line between them saying how
    many bytes were left out. The first part holds the first failure's traceback, the last part the end of
    the run. Reads only the bytes there when it starts: a bridge still writing grows the file meanwhile.
    Returns the bytes left out (0 when copied whole)."""
    with source.open("rb") as src:
        size = os.fstat(src.fileno()).st_size
        if size <= cap:
            copy.write_bytes(src.read(size))
            return 0
        head = src.read(cap // 2)
        src.seek(size - (cap - cap // 2))
        tail = src.read(cap - cap // 2)
    if b"\n" in head[:-1]:
        head = head[: head.rindex(b"\n") + 1]
    if b"\n" in tail[:-1]:
        tail = tail[tail.index(b"\n") + 1 :]
    left_out = size - len(head) - len(tail)
    note = f"[soak.py left out {left_out:,} bytes of this log here: a log past {cap:,} bytes keeps its first and last parts]\n"
    lead = b"" if not head or head.endswith(b"\n") else b"\n"
    copy.write_bytes(head + lead + note.encode() + tail)
    return left_out


def native_frames(output: bytes) -> list[list[str]]:
    """Keep only plain function symbols from pstack's numbered native frames, innermost first."""
    threads: list[list[str]] = []
    for line in output.splitlines():
        if line.startswith(b"#0 "):
            if len(threads) >= 32:
                break
            threads.append([])
        if threads and len(threads[-1]) < 16:
            match = re.match(rb"^#[0-9]+ +0x[0-9a-fA-F]+ in ([a-zA-Z_][a-zA-Z_0-9]{0,95})[*!%]*\(", line)
            if match:
                threads[-1].append(match[1].decode("ascii"))
    return [stack for stack in threads if stack]


def bridge_stacks(rack: dev_rack.Rack, sampled_pid: float | None) -> dict:
    """Best effort after a failed verdict. Recheck the sealed listener against the last sample
    immediately before tracing. No PID from a command line, agent or live rack is a target."""
    if sys.platform != "linux":
        return {"status": "unsupported"}
    try:
        dev_rack.refuse_live_ports(rack.port, rack.status_port)
        dev_rack.require_own(rack)
        pid = dev_rack._listener_pid(rack.status_port)
        if pid is None or pid <= 1 or pid != sampled_pid:
            return {"status": "unverified"}
        trace = subprocess.run(
            ["pstack", "-s", "-n", "-M", "16", str(pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except dev_rack.RackError:
        return {"status": "unverified"}
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except OSError:
        return {"status": "unavailable"}
    frames = native_frames(trace.stdout) if trace.returncode == 0 else []
    return {"status": "captured", "threads": frames} if frames else {"status": "unavailable"}


def keep_evidence(root: Path, under: Path, result: Mapping[str, object], stamp: str | None = None) -> dict[str, object]:
    """Copy every `*.log` under a sealed rack's `root` into a fresh `<under>/<UTC time>/rack/`, and the
    whole `result` beside it as `result.json`, then remove all but the newest `KEEP_RUNS` there; what was
    kept, named from `under`'s parent (module docstring § WHEN IT IS NOT FLAT). Walks without following a
    link: a log is the rack's own file. Refuses an `under` that is a link: what it removes is its own."""
    stamp = stamp or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    if under.is_symlink():
        raise OSError(f"{under.name} is a link, and a soak keeps and removes only in its own folder")
    under.mkdir(parents=True, exist_ok=True)
    # Past the highest suffix of this second already here, never into a gap a removed run left: a reused
    # name would sort as the oldest and be the next removed.
    taken = [KEPT_RUN_RE.match(path.name) for path in under.iterdir()]
    first = 1 + max((int(m.group(2) or 1) for m in taken if m and m.group(1) == stamp), default=0)
    for attempt in range(first, first + 1000):
        where = under / (stamp if attempt == 1 else f"{stamp}-{attempt}")
        try:
            where.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise OSError(f"no fresh directory for {stamp} under {under}")
    files: list[str] = []
    left_out: dict[str, int] = {}
    for folder, _, names in sorted(os.walk(root, followlinks=False)):
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix != ".log" or path.is_symlink() or not path.is_file():
                continue
            copy = where / "rack" / path.relative_to(root)
            copy.parent.mkdir(parents=True, exist_ok=True)
            name = copy.relative_to(where).as_posix()
            cut = copy_capped(path, copy, LOG_COPY_MAX)
            if cut:
                left_out[name] = cut
            files.append(name)
    kept: dict[str, object] = {
        "dir": where.relative_to(under.parent).as_posix(),
        "files": files,
        "left_out": left_out,
        "runs_kept": KEEP_RUNS,
    }
    (where / "result.json").write_text(json.dumps({**result, "kept": kept}, indent=2) + "\n")
    not_removed = prune_kept(under, KEEP_RUNS)
    if not_removed:
        kept["not_removed"] = not_removed
    return kept


def soak_sessions_on_default_server() -> list[str]:
    """Sessions named like ours on the REAL default tmux server: must stay none (the seal held)."""
    return [name for name in dev_rack.default_server_sessions() if name.startswith(SESSION_PREFIX)]


def run(
    seconds: float,
    *,
    rate: float = DEFAULT_RATE,
    readers: int = DEFAULT_READERS,
    options: speed.RackOptions | None = None,
    keep_under: Path | None = None,
    stacks: bool = False,
    say: Callable[[str], None] = print,
) -> dict[str, object]:
    """Start a sealed rack, churn it for `seconds`, stop it; the whole result. A run that is not flat
    keeps the rack's logs under `keep_under` before the rack's root goes (`keep_evidence`), by default
    `<state>/soak`, resolved only then: a flat run reads and writes nothing there."""
    options = options or speed.RackOptions()
    # Before the rack: a bridge with no bound is refused without starting one.
    agents, ceilings = warmup_agents(), {"rack.snapshot_rows": float(row_ceiling())}
    period = period_for(seconds)
    samples: list[dict[str, float]] = []
    tally = Tally()
    quiet = threading.Lock()
    with speed.sealed_rack(options, say=say) as rack:
        # Read once the rack is up and before it holds a session: a refused start reads nothing.
        before = soak_sessions_on_default_server()
        reply = call(rack, "POST", "/spawn", {"name": KEEPER_SESSION, "profile": dev_rack.SHELL_PROFILE["id"]})
        if reply.status != 201:
            raise SoakError(f"the keeper session could not be spawned ({reply.kind})")
        page = Page(rack, tally, quiet)
        page.start()
        started = tally.started = time.monotonic()

        def between(index: int) -> None:
            with quiet:
                samples.append(take_sample(rack, started, tally))
            if index % 10 == 0:
                say(f"soak: round {index}, {samples[-1]['t'] / 60:.1f} min, {tally.report()['agents']} agents so far")

        try:
            churn(rack, rate, seconds=seconds, period=period, readers=readers, between=between, tally=tally)
        finally:
            page.stop()
        speed.require_own(rack)  # and at the end: every sample was this rack's
        # The verdict is drawn while the rack still stands: a run that is not flat keeps its logs, and
        # its root goes when this block ends. A session leaked to the default server stays there either way.
        leaked = [name for name in soak_sessions_on_default_server() if name not in before]
        warmup = warmup_end(samples, seconds, agents)
        lines = verdict(samples, warmup, ceilings)
        churned = tally.report()
        if churned["failures"]:
            lines.append(f"the churn failed {churned['failures']}×: {failure_summary(churned['failures_by'])}")
        if leaked:
            lines.append(f"the seal broke: the default tmux server gained {', '.join(leaked)}")
        result: dict[str, object] = {
            "flat": not lines,
            "verdict": lines,
            "seconds": seconds,
            "warmup": warmup if math.isfinite(warmup) else None,
            "warmup_agents": agents,
            "ceilings": ceilings,
            "period": period,
            "churn": churned,
            "fits": {name: asdict(line) | {"grows": line.grows} for name, line in fits(samples, warmup).items()},
            "samples": samples,
            "kept": None,
        }
        if lines:
            try:
                local = result.copy()
                if stacks and not leaked:
                    evidence = bridge_stacks(rack, samples[-1].get("bridge.pid") if samples else None)
                    local["bridge_stacks"] = evidence
                    say(f"soak: native stacks {evidence['status']}")
                result["kept"] = keep_evidence(Path(rack.root), keep_under or state_dir() / KEEP_FOLDER, local)
                say(f"soak: the rack's logs are kept in <state>/{result['kept']['dir']}")
            except OSError as exc:
                lines.append(f"the rack's logs could not be kept: {exc}")
    return result


def verdict_line(result: Mapping) -> str:
    churned = result["churn"]
    span = f"{result['seconds'] / 60:.1f} min, {churned['agents']} agents, {churned['readers']} readers"
    # A result written before `held` existed names only the window (module docstring § A LONG WINDOW).
    unjudged: dict[str, list[str]] = {}
    for name, line in sorted(result["fits"].items()):
        if not line["judged"]:
            unjudged.setdefault(line.get("held") or WINDOW_UNDER_SPAN, []).append(name)
    held = "".join(f"; not judged: {why}: {', '.join(names)}" for why, names in unjudged.items())
    if result["flat"]:
        return f"soak: flat ({span}, {len(result['samples'])} samples, warm-up {result['warmup'] / 60:.1f} min{held})"
    kept = result.get("kept")
    where = f" — the rack's logs are kept in <state>/{kept['dir']}" if isinstance(kept, Mapping) else ""
    return f"soak: NOT FLAT ({span}): " + "; ".join(result["verdict"]) + where


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Churn a sealed rack and check that its counts stay flat.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    length = parser.add_mutually_exclusive_group()
    length.add_argument("--hours", type=float, default=12.0, help="how long (default 12)")
    length.add_argument("--minutes", type=float, help="how long, for a short run")
    parser.add_argument("--rate", type=float, default=DEFAULT_RATE, help="fake agents a minute (default %(default)s)")
    parser.add_argument("--readers", type=int, default=DEFAULT_READERS, help="/events readers a round (default %(default)s)")
    parser.add_argument("--stacks", action="store_true", help="on Linux, try pstack on the sealed bridge after a failed verdict")
    parser.add_argument("--json", action="store_true", help="print the whole result as JSON")
    parser.add_argument("--port", type=int, default=dev_rack.DEV_PORT)
    parser.add_argument("--status-port", type=int, default=dev_rack.DEV_STATUS_PORT)
    parser.add_argument("--tldrack", help="the CLI, split like a shell line (default: scripts/speed.py `default_tldrack`)")
    args = parser.parse_args(argv)
    seconds = (args.minutes * 60.0) if args.minutes is not None else args.hours * 3600.0
    if seconds <= 0 or args.rate <= 0 or args.readers < 0:
        parser.error("the length and the rate must be positive, the readers zero or more")

    def say(line: str) -> None:
        print(line, file=sys.stderr, flush=True)

    try:
        # Before any wait on a held port: the live rack's ports are refused, never waited for.
        dev_rack.refuse_live_ports(args.port, args.status_port)
        tldrack = shlex.split(args.tldrack) if args.tldrack else speed.default_tldrack()
        # Named, never as its path: a weekly run's log is kept, and the checkout sits under a home directory.
        own = tldrack == [str(speed.CHECKOUT_TLDRACK)]
        which = "this checkout's own" if own else Path(tldrack[0]).name
        say(f"soak: the bridge is {which}")
        options = speed.RackOptions(tldrack=tldrack, port=args.port, status_port=args.status_port)
        result = run(seconds, rate=args.rate, readers=args.readers, options=options, stacks=args.stacks, say=say)
    except (SoakError, speed.SpeedError, dev_rack.RackError) as exc:
        print(f"soak: could not run: {exc}")
        return 1
    print(json.dumps(result, indent=2) if args.json else verdict_line(result))
    return 0 if result["flat"] else 1


if __name__ == "__main__":
    sys.exit(main())
