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
  arenas settle in the warm-up; a real leak after it is steady.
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

WHAT A SHORT RUN PROVES. `--minutes 5` at the default rate ends 70 agents at about 130 seconds, which
leaves 17 samples, 10 seconds apart, over the last 160 seconds. That judges every count that should
not move at all: a refused stream, a descriptor or a thread that leaks once per round reads as
hundreds an hour against a standard error under one (the planted break below read +1,079 ± 0.7 an
hour), and a leaked row passes the ceiling. It judges no memory, and no slope of the rows or bytes
(§ A LONG WINDOW): over those 160 seconds, on this Mac at a load average near 20, the standard error of
the bridge's memory slope was 1.0 MiB an hour in one run and 8.1 in the next, against a tolerance of
2. Those, and a count that leaks slower than about one an hour, need the twelve hours.

The planted break: `EventBroker.unregister` (`bridge/tldrack/events.py`) made to do nothing, as a
scratch edit on a sealed rack. Every closed reader then stays counted, the broker refuses the 17th, and
`rack.events_refused` grows.

Stdlib only, like `scripts/dev_rack.py`: `/proc` on Linux; `footprint`, `ps` and `lsof` on macOS.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shlex
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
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


def call(rack: dev_rack.Rack, method: str, path: str, body: object = None) -> tuple[int, bytes]:
    """One request with no Origin, as the CLI and the hook relay send; (status, body). Never raises
    on an HTTP status; a socket failure is status 0."""
    data = None if body is None else json.dumps(body).encode()
    headers = {} if data is None else {"Content-Type": "application/json"}
    request = urllib.request.Request(_url(rack, path), data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (OSError, ValueError):
        return 0, b""


def snapshot(rack: dev_rack.Rack) -> tuple[dict, int]:
    """`/snapshot` and its size in bytes."""
    code, raw = call(rack, "GET", "/snapshot")
    if code != 200:
        raise SoakError(f"/snapshot answered {code}")
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise SoakError("/snapshot did not answer an object")
    return body, len(raw)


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


@dataclass
class Tally:
    """What the churn did, across rounds; `events_refused` is a sampled series, the rest the report."""

    agents: int = 0
    readers: int = 0
    events_refused: int = 0
    polls: int = 0
    failures: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def add(self, **counts: int) -> None:
        with self.lock:
            for key, value in counts.items():
                setattr(self, key, getattr(self, key) + value)

    def fail(self, what: str) -> None:
        with self.lock:
            self.failures.append(what)

    def report(self) -> dict[str, object]:
        with self.lock:
            return {
                "agents": self.agents,
                "readers": self.readers,
                "events_refused": self.events_refused,
                "polls": self.polls,
                "failures": len(self.failures),
                "first_failures": self.failures[:5],
            }


def fake_agent(rack: dev_rack.Rack, name: str, seq: int, tally: Tally) -> None:
    """One agent's whole life: spawn, one turn of hooks in order, a rename, a kill."""

    def expect(code: int, ok: Sequence[int], what: str) -> bool:
        if code in ok:
            return True
        tally.fail(f"{what} answered {code}")
        return False

    code, _ = call(rack, "POST", "/spawn", {"name": name, "profile": dev_rack.SHELL_PROFILE["id"]})
    if not expect(code, (201,), f"spawn {name}"):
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
            code = speed.post_hook(rack, name, event, body)
        except OSError:
            code = 0
        expect(code, (200,), f"hook {event} on {name}")
    renamed = f"{name}-r"
    code, _ = call(rack, "POST", "/rename-session", {"session": name, "name": renamed})
    target = renamed if expect(code, (200,), f"rename {name}") else name
    code, _ = call(rack, "POST", f"/kill-session?session={target}")
    expect(code, (200,), f"kill {target}")
    tally.add(agents=1)


class EventsReader:
    """One reader of `/events` on `scripts/speed.py` `open_stream`'s raw socket: it opens, reads the
    first frame's first line, and holds until `close`, which another thread may call to end a read."""

    def __init__(self, rack: dev_rack.Rack, timeout: float = speed.READY_SECONDS) -> None:
        self.rack, self.timeout = rack, timeout
        self.sock: socket.socket | None = None
        self.reader: BinaryIO | None = None

    def open(self) -> int:
        try:
            self.sock, self.reader, code = speed.open_stream(self.rack, timeout=self.timeout)
            if code == 200:
                self.reader.readline()  # `event: snapshot`: the stream is really open
        except OSError:
            code = 0
        if code != 200:
            self.close()
        return code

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
                    self.tally.fail(f"the page's /events answered {code}")
                self.stopping.wait(PAGE_POLL_SECONDS)
                continue
            try:
                while not self.stopping.is_set() and reader.read_line():
                    pass
            except OSError:
                pass  # a heartbeat-less gap past the timeout, or the stop: open again
            finally:
                reader.close()

    def _poll(self) -> None:
        while not self.stopping.wait(PAGE_POLL_SECONDS):
            with self.quiet:
                code, _ = call(self.rack, "GET", "/snapshot")
            if code == 200:
                self.tally.add(polls=1)
            else:
                self.tally.fail(f"the page's /snapshot poll answered {code}")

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
            tally.fail(f"/events answered {code}")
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
    """A series' least-squares line after the warm-up, per hour."""

    slope: float
    stderr: float
    median: float
    points: int
    tolerance: float
    #: False when the window is too short to judge this kind (module docstring § A LONG WINDOW).
    judged: bool = True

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


def fits(samples: Sequence[Mapping[str, float]], warmup: float) -> dict[str, Fit]:
    """Every series' line after `warmup` seconds, in units per hour."""
    after = [row for row in samples if row["t"] >= warmup]
    out = {}
    for name in series_names(after):
        points = [(row["t"] / 3600.0, float(row[name])) for row in after if name in row]
        if len(points) < 2:
            continue
        ts, ys = zip(*points)
        slope, stderr = fit_line(ts, ys)
        median = statistics.median(ys)
        span = (ts[-1] - ts[0]) * 3600.0
        judged = name.rsplit(".", 1)[-1] not in LONG_WINDOW_KINDS or span >= LONG_WINDOW_SPAN
        out[name] = Fit(slope, stderr, median, len(points), tolerance_for(name, median), judged)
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
    return row


def soak_sessions_on_default_server() -> list[str]:
    """Sessions named like ours on the REAL default tmux server: must stay none (the seal held)."""
    return [name for name in dev_rack.default_server_sessions() if name.startswith(SESSION_PREFIX)]


def run(
    seconds: float,
    *,
    rate: float = DEFAULT_RATE,
    readers: int = DEFAULT_READERS,
    options: speed.RackOptions | None = None,
    say: Callable[[str], None] = print,
) -> dict[str, object]:
    """Start a sealed rack, churn it for `seconds`, stop it; the whole result."""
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
        code, _ = call(rack, "POST", "/spawn", {"name": KEEPER_SESSION, "profile": dev_rack.SHELL_PROFILE["id"]})
        if code != 201:
            raise SoakError(f"the keeper session could not be spawned ({code})")
        page = Page(rack, tally, quiet)
        page.start()
        started = time.monotonic()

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
    leaked = [name for name in soak_sessions_on_default_server() if name not in before]
    warmup = warmup_end(samples, seconds, agents)
    lines = verdict(samples, warmup, ceilings)
    with tally.lock:
        failures = list(tally.failures)
    if failures:
        lines.append(f"the churn failed {len(failures)}×: {'; '.join(failures[:5])}")
    if leaked:
        lines.append(f"the seal broke: the default tmux server gained {', '.join(leaked)}")
    return {
        "flat": not lines,
        "verdict": lines,
        "seconds": seconds,
        "warmup": warmup if math.isfinite(warmup) else None,
        "warmup_agents": agents,
        "ceilings": ceilings,
        "period": period,
        "churn": tally.report(),
        "fits": {name: asdict(line) | {"grows": line.grows} for name, line in fits(samples, warmup).items()},
        "samples": samples,
    }


def verdict_line(result: Mapping) -> str:
    churned = result["churn"]
    span = f"{result['seconds'] / 60:.1f} min, {churned['agents']} agents, {churned['readers']} readers"
    unjudged = sorted(name for name, line in result["fits"].items() if not line["judged"])
    held = f"; not judged, the window is under {LONG_WINDOW_SPAN / 60:.0f} min: {', '.join(unjudged)}" if unjudged else ""
    if result["flat"]:
        return f"soak: flat ({span}, {len(result['samples'])} samples, warm-up {result['warmup'] / 60:.1f} min{held})"
    return f"soak: NOT FLAT ({span}): " + "; ".join(result["verdict"])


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
        result = run(seconds, rate=args.rate, readers=args.readers, options=options, say=say)
    except (SoakError, speed.SpeedError, dev_rack.RackError) as exc:
        print(f"soak: could not run: {exc}")
        return 1
    print(json.dumps(result, indent=2) if args.json else verdict_line(result))
    return 0 if result["flat"] else 1


if __name__ == "__main__":
    sys.exit(main())
