"""The `bridge` case: where the bridge's time goes, for the four answers a rack page polls, and what the bridge costs while it runs.

    python3 scripts/speed.py --machine <label> --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case bridge
    python3 scripts/speed_bridge.py          # where the time of the newest block went, beside the plan's first estimates

EACH RUN HAS TWO HALVES on one busy rack (`speed_fixture.py`).

1. ACCEPTANCE, on the bridge as it ships.

   Once, before all else: the FIRST SWEEP. The first read of the worktree route sets off a `git status` of every tree. It is over when the
   route knows of each whether it is dirty (`first_sweep_seconds`, `first_sweep_cpu`), so no window holds it.
   LATER sweeps come round by themselves, about once a minute here, and one window has one and the next has not. A sweep launches a git for
   each tree, so hold two windows' git launches or `children` CPU to each other only beside `launched_by_sweep`.

   Then four windows of `WINDOW_SECONDS`:

   - `quiet`: nobody reads and no agent works. What is left is what the bridge does by itself: its sweeps and its monitors;
   - `idle`: a page is open. It holds `/events` and the four routes are read in turn;
   - `busy`: the same, while agents send hooks (`speed_fixture.Bursts`);
   - `mutation`: the same, while each route's own data changes: a star, a plan, a merge setting, a commit in a worktree.

2. PROFILE, on the same rack with its bridge started again through `speed_probe.py`: one `busy` window. A number from this half is
   never held to one from the other. What the probe itself costs a read is `<route>_probe_cost`.

A READ is one request on a connection of its own, on the clock from before the connect to the end of the answer. In the profiled half its
time is cut at the bridge's own marks, and the pieces add up to the whole:

- `arrive`: connect, accept, the thread for it and the request's first line;
- `build`: the functions that make the answer, with their children and their SQL;
- `encode`: `json.dumps`, and the hash of a route that revalidates;
- `send`: the writes to the socket;
- `unattributed`: the rest of the handler, which no span covers: the guards, the headers, waits for the interpreter between spans;
- `deliver`: from the handler's end to the reader's last byte.

`unattributed` is a label and is printed. A read that the bridge's marks do not cover, or whose pieces do not add up, is an `unlabelled_gaps`
and fails the run. `<route>_cpu` is the CPU of the request's own thread; the rest of its time it waited, for a child, for a lock or for the
interpreter.

`/plugin/worktree/state` is asked twice each time: plainly, and with the `ETag` it gave last. So a raw 200 and a 304 are timed side by side
(`worktree_state_revalidated`). Its git half is kept for four seconds. `worktree_state_cold` is the build of a read that ran git again,
`worktree_state_unchanged` of one that did not.

`/plans` is asked again each time as a page asks that wants less (`bridge/tldrack/plans.py` § the smaller answers): `plans_list` is the light
list, `plans_unchanged` the same question with the revision it gave. A bridge from before them sends every plan whole to the first and gives no
revision for the second. So the same harness on both sides of that change holds the list to what the page got for the same question.

A STALE READ is an answer that began longer after a change than its route may take to show it, and does not show it. The bridge
answers a star, a plan and a merge setting from its own memory or store, so the next read must. A commit is git's, and the route may be
`WORKTREE_LAG_SECONDS` behind.

CPU AND MEMORY come from the kernel's own accounts (`Accounts`), as milliseconds of CPU per second of the clock: 1000 is one core.
`children` is every process under the bridge, the ended ones too: the kernel adds a child's time to its parent's account when the parent
reaps it. `tmux` is the server that holds the rows, which is no child of the bridge.

LAUNCHES are counted twice. `launched_*` is exact: the probe hears each one in the bridge. `sampled_*` is what a look at the bridge's children every
`LOOK_SECONDS` catches, on a bridge that is not instrumented. It is a LOWER BOUND, since a child that lives less than a look is missed.
One that was seen only before it became its own program is `unnamed`.
The probe's notes are for a little longer than the window (`noted_seconds`), so `launch_coverage` holds the one rate to the other.

THE CONTRACT COUNTERS (`CONTRACT_COUNTERS`). The first three hold the light list to the plans whole, once, while nothing changes (`map_list`):
the plans with a row in it, the fields that are missing or say something else, and the rows that carry a whole plan. The rest are for
changes that are not made yet. They read `not reported` until `speed_probe.CONTRACTS` names where the product counts them.

Stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import itertools
import json
import os
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import dev_rack
import speed
import speed_cases
import speed_fixture
import speed_probe
from speed_cases import P95_SAMPLES_MIN, Case, Metric, Trial
from speed_fixture import BusyRack, said_by, until

PROBE = Path(speed_probe.__file__).resolve()

#: The four routes, by the name their numbers have here.
ROUTES = {
    "snapshot": "/snapshot",
    "lead_state": "/lead/state",
    "plans": "/plans",
    "worktree_state": "/plugin/worktree/state",
}
REVALIDATED = "worktree_state"
#: `/plans`, asked for the light list. It is no route of its own: its reads have their own name and no pieces.
LISTED = "plans_list"
LIST_PATH = "/plans?list=1"
#: Each field of a row in the light list, and where a whole plan has it.
LIST_FIELDS: dict[str, tuple[str, ...]] = {
    **{name: (name,) for name in ("key", "path", "directory", "synced_at", "followers", "has_page", "completed_at")},
    "title": ("plan", "title"),
    "progress": ("view", "progress"),
}
WINDOWS = ("quiet", "idle", "busy", "mutation")
READ_WINDOWS = WINDOWS[1:]
PIECES = ("arrive", "build", "encode", "send", "unattributed", "deliver")
KINDS = ("git", "tmux", "ps", "other")
#: A child that was seen, and only before it became the program it was started for.
UNNAMED = "unnamed"

WINDOW_SECONDS = 40.0
#: A window goes on until each route has the reads a p95 needs, but never past this.
WINDOW_MAX_SECONDS = 150.0
#: The four routes are each read once in this time.
ROUND_SECONDS = 1.7
#: After a start and after the fill: the bridge judges each worktree it has not seen before, once.
SETTLE_SECONDS = 15.0
FIRST_SWEEP_SECONDS = 180.0
LOOK_SECONDS = 0.02
MEMORY_LOOK_SECONDS = 0.5
CHANGE_SECONDS = 2.0
WORKTREE_LAG_SECONDS = 10.0
READ_TIMEOUT = 60.0
#: Two clocks' marks on one line may cross by this much and still be read as touching.
CLOCK_GRAIN_NS = 50_000
PARSE_TIMES = 20

#: The functions that the profile names one by one: the metric, the span's label (`speed_probe.TARGETS`), the route.
PROFILED = (
    ("state_view", "state_view", "lead_state"),
    ("live", "_live", "lead_state"),
    ("groups", "_groups", "lead_state"),
    ("reviews_of", "_reviews_of", "lead_state"),
    ("mirrored_steps", "_mirrored_steps", "lead_state"),
    ("annotate", "plan_link.annotate", "lead_state"),
    ("plan_lookups", "PlanStore.plan_for_path", "lead_state"),
    ("worktree_build", "worktree _state", "worktree_state"),
)
#: The thread that asks git of every tree whether it is dirty.
SWEEPER = "worktree-dirty"
#: A read of the worktree route that has this span ran git again: its cache had nothing to give.
CACHE_MISS = "worktree cache miss"

#: What a change under contract counts of itself: the smaller plan list, and a reuse that runs in shadow beside the full build.
CONTRACT_COUNTERS = (
    "plans_mapped",
    "plan_fields_lost",
    "plan_full_bodies",
    "shadow_reads",
    "shadow_mismatches",
    "unbounded_caches",
)

#: What the plan guessed from one look at the operator's own busy rack, to be held to what is measured here. `(what, the guess, metric, unit)`.
ESTIMATES = (
    ("the bridge and its children", "about 400 ms/s", "cpu:busy", "ms/s"),
    ("commands in 40 s", "at least 128", "launches:all", ""),
    ("git in 40 s", "50", "launches:git", ""),
    ("tmux in 40 s", "19", "launches:tmux", ""),
    ("ps in 40 s", "16", "launches:ps", ""),
    ("/lead/state, time", "340 ms, worst 1900", "lead_state_busy", "ms"),
    ("/lead/state, size", "216 KB", "lead_state_bytes", "KB"),
    ("/plans, time", "13 to 20 ms", "plans_busy", "ms"),
    ("/plans, size", "2300 KB", "plans_bytes", "KB"),
    ("/snapshot, time", "50 ms", "snapshot_busy", "ms"),
    ("/snapshot, size", "68 KB", "snapshot_bytes", "KB"),
    ("/plugin/worktree/state, time", "37 ms", "worktree_state_busy", "ms"),
    ("/plugin/worktree/state, size", "798 KB", "worktree_state_bytes", "KB"),
    ("/plugin/worktree/state, written as JSON", "about 2 ms", "worktree_state_encode", "ms"),
    ("/plugin/worktree/state, parsed by Node", "under 2 ms", "worktree_state_parse", "ms"),
)


# -- the kernel's accounts -------------------------------------------------------


@dataclass(frozen=True)
class Account:
    """One process: the CPU seconds of its own threads, those of the children it has reaped, and its resident bytes."""

    own: float
    reaped: float
    rss: int


class Accounts:
    """What the kernel holds of a process. macOS answers by `proc_pid_rusage`, in ticks of the machine's clock; Linux in `/proc`."""

    def __init__(self) -> None:
        self.mac = sys.platform == "darwin"
        if self.mac:
            self._lib = ctypes.CDLL("/usr/lib/libproc.dylib")
            base = (ctypes.c_uint32 * 2)()
            ctypes.CDLL(None).mach_timebase_info(ctypes.byref(base))
            self._second = base[1] / base[0] * 1e9
        else:
            self._second = float(os.sysconf("SC_CLK_TCK"))
            self._page = os.sysconf("SC_PAGE_SIZE")

    def of(self, pid: int) -> Account | None:
        """The account of `pid`, or None: it has ended, or it is not this user's."""
        if self.mac:
            # `struct rusage_info_v4` (<sys/resource.h>): a 16 byte uuid, then 64 bit numbers.
            told = (ctypes.c_uint64 * 64)()
            if self._lib.proc_pid_rusage(pid, 4, ctypes.byref(told)) != 0:
                return None
            user, system, resident, child_user, child_system = (told[2 + n] for n in (0, 1, 6, 10, 11))
            return Account((user + system) / self._second, (child_user + child_system) / self._second, resident)
        try:
            # After the name, which is in brackets and may hold anything: field 3 of proc(5) onwards.
            fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()
        except OSError:
            return None
        own, reaped = (sum(int(fields[n]) for n in pair) / self._second for pair in ((11, 12), (13, 14)))
        return Account(own, reaped, int(fields[21]) * self._page)

    def children(self, pid: int) -> list[int]:
        """The live children of `pid`."""
        if self.mac:
            found = (ctypes.c_int * 1024)()
            count = self._lib.proc_listchildpids(pid, found, ctypes.sizeof(found))
            return [found[n] for n in range(max(count, 0))]
        listed: list[int] = []
        for task in Path(f"/proc/{pid}/task").glob("*/children"):
            with contextlib.suppress(OSError):
                listed += map(int, task.read_text().split())
        return listed

    def program(self, pid: int) -> str:
        """The name of the program `pid` runs now, or nothing once it has ended."""
        if self.mac:
            path = ctypes.create_string_buffer(4096)
            return os.path.basename(os.fsdecode(path.value)) if self._lib.proc_pidpath(pid, path, 4096) > 0 else ""
        try:
            return os.path.basename(os.readlink(f"/proc/{pid}/exe"))
        except OSError:
            return ""

    def below(self, pid: int) -> list[int]:
        """Every live process under `pid`."""
        found, todo = [], self.children(pid)
        while todo:
            one = todo.pop()
            if one not in found:
                found.append(one)
                todo += self.children(one)
        return found

    def spent_below(self, pid: int) -> float:
        """The CPU seconds of everything that ever ran under `pid`: what it has reaped, and what its live processes used so far. The
        difference of two of these is exact, except for a process that left the family or was never waited for."""
        head = self.of(pid)
        if head is None:
            raise speed.SpeedError("the bridge went away during the measure")
        live = [account for account in map(self.of, self.below(pid)) if account is not None]
        return head.reaped + sum(account.own + account.reaped for account in live)


def kind_of(name: str) -> str:
    """The kind a command is counted under: git, tmux and ps by themselves, the rest together. Pure."""
    program = name.partition(" ")[0]
    if not program:
        return UNNAMED
    return program if program in KINDS else "other"


@dataclass
class Spent:
    """What the bridge used in one window."""

    seconds: float = 0.0
    bridge: float = 0.0
    children: float = 0.0
    tmux: float = 0.0
    sampler: float = 0.0
    bridge_rss: int = 0
    children_rss: int = 0
    launches: Counter[str] = field(default_factory=Counter)

    def rate(self, who: str) -> float:
        """CPU milliseconds of `who` in each second of the window."""
        return 1000 * float(getattr(self, who)) / self.seconds

    @property
    def total(self) -> float:
        return self.rate("bridge") + self.rate("children") + self.rate("tmux")


class Meter:
    """The accounts of a bridge and of the rows' tmux server while a `with` block runs, and a look at the bridge's children every
    `LOOK_SECONDS`. Its own CPU is `sampler`."""

    def __init__(self, bridge: int, tmux: int | None, accounts: Accounts | None = None, *, look: float = LOOK_SECONDS) -> None:
        self.bridge, self.tmux, self.look = bridge, tmux, look
        self.accounts = accounts or Accounts()
        self.spent = Spent()
        self._own_program = self.accounts.program(bridge)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="speed-meter")

    def _own(self, pid: int | None) -> float:
        account = self.accounts.of(pid) if pid is not None else None
        return account.own if account is not None else 0.0

    def _marks(self) -> tuple[float, float, float, float]:
        return time.monotonic(), self._own(self.bridge), self.accounts.spent_below(self.bridge), self._own(self.tmux)

    def _run(self) -> None:
        """A child is one launch, named by the first program it was seen as that is not the bridge's own: between its fork and its
        exec it still runs that one."""
        before = set(self.accounts.children(self.bridge))
        seen: dict[int, str] = {}
        memory_due = 0.0
        while not self._stop.is_set():
            now = set(self.accounts.children(self.bridge))
            before &= now  # a pid that was let go may come back as a new child
            for pid in now - before:
                if not seen.get(pid):
                    program = self.accounts.program(pid)
                    seen[pid] = "" if program == self._own_program else program
            for pid in [pid for pid in seen if pid not in now]:
                self.spent.launches[kind_of(seen.pop(pid))] += 1
            if time.monotonic() >= memory_due:
                memory_due = time.monotonic() + MEMORY_LOOK_SECONDS
                self._weigh()
            self._stop.wait(self.look)
        for name in seen.values():
            self.spent.launches[kind_of(name)] += 1
        self.spent.sampler = time.thread_time()

    def _weigh(self) -> None:
        head = self.accounts.of(self.bridge)
        if head is not None:
            self.spent.bridge_rss = max(self.spent.bridge_rss, head.rss)
        below = [account.rss for account in map(self.accounts.of, self.accounts.below(self.bridge)) if account is not None]
        self.spent.children_rss = max(self.spent.children_rss, sum(below))

    def __enter__(self) -> Spent:
        self._began = self._marks()
        self._thread.start()
        return self.spent

    def __exit__(self, kind: object, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(30)
        if self.accounts.of(self.bridge) is None:
            if kind is None:
                raise speed.SpeedError("the bridge went away during the measure")
            return
        ended = self._marks()
        spent = self.spent
        spent.seconds, spent.bridge, spent.children, spent.tmux = (b - a for a, b in zip(self._began, ended))


# -- one read --------------------------------------------------------------------


@dataclass(frozen=True)
class Read:
    """One answer, whole, and when it came, on the clock every process here shares."""

    number: str
    route: str
    began_ns: int
    first_ns: int
    ended_ns: int
    status: int
    etag: str | None
    body: bytes

    @property
    def total_ms(self) -> float:
        return (self.ended_ns - self.began_ns) / 1e6

    @property
    def first_byte_ms(self) -> float:
        return (self.first_ns - self.began_ns) / 1e6


def read_route(port: int, route: str, number: str, etag: str | None = None, *, path: str | None = None) -> Read:
    """GET `route` on a connection of its own, and read to its end. The answer is taken apart after the clock has stopped."""
    lines = [f"GET {path or ROUTES[route]} HTTP/1.1", f"Host: 127.0.0.1:{port}", f"{speed_probe.READ_HEADER}: {number}"]
    lines += [f"If-None-Match: {etag}"] if etag else []
    request = "\r\n".join([*lines, "Connection: close", "", ""]).encode()
    chunks: list[bytes] = []
    began = time.monotonic_ns()
    with socket.create_connection(("127.0.0.1", port), timeout=READ_TIMEOUT) as sock:
        sock.sendall(request)
        chunks.append(sock.recv(1 << 18))
        first = time.monotonic_ns()
        while chunks[-1]:
            chunks.append(sock.recv(1 << 18))
        ended = time.monotonic_ns()
    head, _, body = b"".join(chunks).partition(b"\r\n\r\n")
    status_line, *rest = head.decode("latin-1").split("\r\n")
    headers = {name.lower(): value.strip() for name, _, value in (line.partition(":") for line in rest)}
    words = status_line.split()
    status = int(words[1]) if len(words) > 1 and words[1].isdigit() else 0
    if status == 200 and len(body) != int(headers.get("content-length", -1)):
        raise OSError(f"{route} ended after {len(body)} bytes of {headers.get('content-length')}")
    return Read(number, route, began, first, ended, status, headers.get("etag"), body)


# -- the light list ----------------------------------------------------------------


def title_in(body: Any, path: str) -> str | None:
    """The title of the plan at `path` in an answer to `LIST_PATH`, a light list or every plan whole; None when nothing moved. Pure."""
    row = next((row for row in body.get("plans") or () if row["path"] == path), None)
    return None if row is None else str(row["title"] if "title" in row else row["plan"]["title"])


def map_list(whole: Any, listed: Any) -> dict[str, int]:
    """The light list held to every plan whole. A whole plan in the list loses no field and counts as a full body. Pure."""
    rows = {row["key"]: row for row in listed["plans"]}
    lost = bodies = 0
    for plan in whole["plans"]:
        row = rows.get(plan["key"], {})
        if "plan" in row:
            bodies += 1
            continue
        for name, (first, *rest) in LIST_FIELDS.items():
            value = plan[first]
            for step in rest:
                value = value[step]
            lost += name not in row or row[name] != value
    mapped = sum(plan["key"] in rows for plan in whole["plans"])
    return {"plans_mapped": mapped, "plan_fields_lost": lost, "plan_full_bodies": bodies}


# -- changes, and whether an answer shows them --------------------------------------


@dataclass
class Change:
    """Something that was changed, and how an answer of its route shows it. `after_ns`: a read that began later must."""

    route: str
    after_ns: int
    shown: Callable[[Any], bool]


class Changes:
    """Changes to each route's own data, one every `CHANGE_SECONDS`, made as the rack's own clients make them."""

    def __init__(self, busy: BusyRack) -> None:
        self.busy = busy
        self.count = 0
        self.stale: list[str] = []
        self.pending: dict[str, Change] = {}
        self._operator = busy.client.operator()
        self._plan = speed_fixture.make_plan(1, busy.spec, "")
        self._lead = f"{speed_fixture.PREFIX}lead"
        self._star = sorted(busy.agents)[0]
        # A tree the plugin lists as its own, with no session that commits there.
        self._branch = list(busy.repository.trees)[busy.spec.rows + 1]
        self._ahead = self._ahead_now()
        self._make = itertools.cycle((self.star, self.plan, self.merge_setting, self.commit))
        self._on = False

    def _ahead_now(self) -> int:
        rows = self.busy.client.need(ROUTES[REVALIDATED])["worktrees"]
        return int(next(row["ahead"] for row in rows if row["branch"] == self._branch))

    def _changed(self, route: str, shown: Callable[[Any], bool], lag: float = 0.0) -> None:
        self.pending[route] = Change(route, time.monotonic_ns() + int(lag * 1e9), shown)
        self.count += 1

    def star(self) -> None:
        self._on = on = not self._on
        self.busy.client.need("/session-star", {"session": self._star, "starred": on})

        def shown(body: Any) -> bool:
            return next(row.get("starred") for row in body["sessions"] if row["session"] == self._star) is on

        self._changed("snapshot", shown)

    def plan(self) -> None:
        title = f"Changed {self.count}"
        path = self.busy.plan_paths[1]
        self.busy.client.need("/plan", {"path": path, "plan": {**self._plan, "title": title}})
        self._changed("plans", lambda body: next(p["plan"]["title"] for p in body["plans"] if p["path"] == path) == title)
        # One change, and two answers that owe it.
        self.pending[LISTED] = Change(LISTED, time.monotonic_ns(), lambda body: title_in(body, path) == title)

    def merge_setting(self) -> None:
        mode = "auto" if self._mode_now() == "manual" else "manual"
        self.busy.client.need("/lead/merge-mode", {"lead": self._lead, "merge": mode}, self._operator)
        run = self.busy.lead_run
        self._changed("lead_state", lambda body: next(r["merge"] for r in body["runs"] if r["id"] == run) == mode)

    def _mode_now(self) -> str:
        return str(self.busy.client.need(f"/lead/state?session={self._lead}")["merge"])

    def commit(self) -> None:
        if REVALIDATED in self.pending:
            return  # its answer may lag, and a second commit would hide whether it showed the first
        tree = self.busy.repository.trees[self._branch]
        speed_fixture.git_in(self.busy.root, tree, "commit", "-q", "--allow-empty", "-m", f"Change {self.count}")
        self._ahead += 1
        wanted = self._ahead
        self._changed(
            REVALIDATED,
            lambda body: next(row["ahead"] for row in body["worktrees"] if row["branch"] == self._branch) == wanted,
            WORKTREE_LAG_SECONDS,
        )

    def make_next(self) -> None:
        next(self._make)()

    def check(self, read: Read) -> None:
        """Hold an answer to the last change of its route. One that may still lag settles the change only when it shows it."""
        change = self.pending.get(read.route)
        if change is None or read.status != 200:
            return
        if change.shown(json.loads(read.body)):
            del self.pending[read.route]
        elif read.began_ns >= change.after_ns:
            del self.pending[read.route]
            self.stale.append(f"{read.route}: a change was not in a read that began after it had to be")


# -- the reader --------------------------------------------------------------------


class Page:
    """What an open rack page asks of the bridge: `/events`, held open, and the four routes, one read after another."""

    def __init__(self, rack: dev_rack.Rack, numbers: Iterator[int]) -> None:
        self.rack, self.numbers = rack, numbers
        self.reads: list[Read] = []
        self.raw: list[Read] = []
        self.revalidated: list[Read] = []
        self.listed: list[Read] = []
        self.unchanged: list[Read] = []
        self.failed: list[tuple[str, str]] = []
        self.etag: str | None = None
        self._stream: socket.socket | None = None

    def _drain(self, reader: Any) -> None:
        with contextlib.suppress(OSError, ValueError):
            while reader.read1(1 << 16):
                pass

    def __enter__(self) -> Page:
        self._stream, reader, code = speed.open_stream(self.rack)
        if code != 200:
            raise speed.SpeedError(f"GET /events answered {code}")
        self._stream.settimeout(None)
        threading.Thread(target=self._drain, args=(reader,), daemon=True, name="speed-events").start()
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._stream is not None:
            with contextlib.suppress(OSError):
                self._stream.shutdown(socket.SHUT_RDWR)
            self._stream.close()

    def ask(self, route: str, etag: str | None = None, *, path: str | None = None) -> Read | None:
        try:
            read = read_route(self.rack.status_port, route, str(next(self.numbers)), etag, path=path)
        except OSError as exc:
            self.failed.append((route, f"{type(exc).__name__}: {exc}"))
            return None
        if read.status not in (200, 304):
            self.failed.append((route, f"answered {read.status}"))
            return None
        return read

    def ask_round(self, check: Callable[[Read], None]) -> Iterator[None]:
        """Read each route once, a pause to the next after each."""
        for route in ROUTES:
            read = self.ask(route)
            if read is not None:
                self.reads.append(read)
                check(read)
                if route == REVALIDATED:
                    again = self.ask(route, read.etag)
                    if again is not None:
                        (self.revalidated if again.status == 304 else self.raw).append(again)
                        check(again)
                if route == "plans":
                    self._ask_for_less(check)
            yield

    def _ask_for_less(self, check: Callable[[Read], None]) -> None:
        """The light list, then the same with the revision it gave. Nothing changes between the two: one thread makes both and the changes."""
        read = self.ask(LISTED, path=LIST_PATH)
        if read is None:
            return
        self.listed.append(read)
        check(read)
        revision = json.loads(read.body).get("revision")
        again = self.ask(LISTED, path=f"{LIST_PATH}&known={revision}") if revision else None
        if again is not None:
            (self.unchanged if json.loads(again.body).get("unchanged") else self.listed).append(again)

    def of(self, route: str) -> list[Read]:
        return [read for read in self.reads if read.route == route]


def read_for(page: Page, seconds: float, changes: Changes | None = None) -> None:
    """Read the four routes in turn for `seconds`, and on until each has the reads its p95 needs."""
    began = time.monotonic()
    due = change_due = began
    while True:
        for _ in page.ask_round(changes.check if changes is not None else lambda _read: None):
            now = time.monotonic()
            if changes is not None and now >= change_due and now - began < seconds:
                changes.make_next()
                change_due = now + CHANGE_SECONDS
            due = max(due + ROUND_SECONDS / len(ROUTES), time.monotonic())
            time.sleep(max(due - time.monotonic(), 0))
        took = time.monotonic() - began
        enough = min(len(page.of(route)) for route in ROUTES) >= P95_SAMPLES_MIN
        if (took >= seconds and enough) or took >= WINDOW_MAX_SECONDS:
            return


# -- the profiled half ----------------------------------------------------------------


@dataclass(frozen=True)
class Timeline:
    """A read cut at the bridge's marks. The pieces, in milliseconds, add up to `total`."""

    read: Read
    pieces: dict[str, float]
    cpu: float
    noted: Mapping[str, Any]

    def span(self, label: str) -> float:
        """The time of the read under this label, 0 when it was not called."""
        return float((self.noted["spans"].get(label) or (0, 0, 0, 0))[1]) / 1e6

    def count(self, kind: str) -> int:
        return sum(self.noted[kind].values())


def timeline(read: Read, noted: Mapping[str, Any]) -> Timeline | str:
    """`read` cut into its pieces, or why that cannot be done: such a read is a gap without a label. Pure."""
    marks = [read.began_ns, noted["began_ns"], noted["ended_ns"], read.ended_ns]
    # The handler may return a moment after the last byte was read; the reader waits for the close, which comes after both.
    for before, after in itertools.pairwise(marks):
        if after < before - CLOCK_GRAIN_NS:
            return "the bridge's marks are not inside the reader's"
    began, handled, answered, ended = marks
    inside = {name: noted["pieces"].get(name, 0) for name in speed_probe.PIECES}
    rest = answered - handled - sum(inside.values())
    if rest < -CLOCK_GRAIN_NS:
        return "the spans are longer than the handler"
    nanoseconds = {"arrive": handled - began, **inside, "unattributed": rest, "deliver": ended - answered}
    pieces = {name: nanoseconds[name] / 1e6 for name in PIECES}
    if abs(sum(pieces.values()) - read.total_ms) > 0.001:
        return "the pieces do not add up"
    return Timeline(read, pieces, noted["cpu_ns"] / 1e6, noted)


class Probed:
    """What `speed_probe.py` writes under the rack's root."""

    def __init__(self, root: Path) -> None:
        self.folder = root / speed_probe.FOLDER

    def totals(self) -> dict[str, Any]:
        """The notes as they are from now on: written after this was asked."""
        asked = time.monotonic_ns()

        def fresh() -> dict[str, Any] | None:
            try:
                body = json.loads((self.folder / speed_probe.TOTALS).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            return body if body["at_ns"] > asked + int(speed_probe.FLUSH_SECONDS * 1e9) else None

        return dict(until("the probe writes its notes", fresh))

    def reads(self) -> dict[str, dict[str, Any]]:
        with (self.folder / speed_probe.READS).open(encoding="utf-8") as file:
            return {record["read"]: record for record in map(json.loads, file)}


def between(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """What each context did between two totals: launches, statements, CPU and the time of each span. Pure."""
    out: dict[str, Any] = {}
    for context, notes in after["contexts"].items():
        earlier = before["contexts"].get(context) or {"launches": {}, "statements": {}, "spans": {}, "cpu_ns": 0}
        gained = {
            kind: {name: n - earlier[kind].get(name, 0) for name, n in notes[kind].items() if n > earlier[kind].get(name, 0)}
            for kind in ("launches", "statements")
        }
        spans = {
            label: [a - b for a, b in zip(numbers, earlier["spans"].get(label) or (0, 0, 0, 0))]
            for label, numbers in notes["spans"].items()
        }
        found = {**gained, "spans": {k: v for k, v in spans.items() if v[0]}, "cpu_ns": notes["cpu_ns"] - earlier["cpu_ns"]}
        if any(found.values()):
            out[context] = found
    return out


def launches_by_kind(contexts: Mapping[str, Any]) -> Counter[str]:
    found: Counter[str] = Counter()
    for notes in contexts.values():
        for name, n in notes["launches"].items():
            found[kind_of(name)] += n
    return found


def probed_argv(argv: Sequence[str], *, launches_only: bool = False) -> list[str]:
    """The rack's CLI with `speed_probe.py` in front of the double. Pure."""
    at = list(argv).index(str(speed_fixture.REVIEW_DOUBLE))
    return [*argv[:at], str(PROBE), *([speed_probe.LAUNCHES_ONLY] if launches_only else []), *argv[at:]]


def start_probed(busy: BusyRack, *, launches_only: bool = False) -> None:
    """Stop this rack's bridge, and only it, and start it again on the same root through the probe. The rows' tmux server stays, and
    with it their panes; what the bridge held in memory is told again."""
    rack = busy.rack
    busy.require_own()
    kill = [*rack.tldrack, "kill", "--port", str(rack.port), "--status-port", str(rack.status_port)]
    ran = subprocess.run(kill, env=rack.env(), capture_output=True, text=True, timeout=60, check=False)
    held = dev_rack._wait_ports_free(rack)
    if held:
        raise speed.SpeedError(f"the bridge did not stop for the profile: {'; '.join(held)} ({ran.stderr.strip()[-200:]})")
    # `dev_rack.start` takes a fresh root alone. This is its `up` on the root that is there, held to the same lock and the same proof.
    ports = ["--port", str(rack.port), "--status-port", str(rack.status_port)]
    up = probed_argv(busy.product.argv("up"), launches_only=launches_only)
    argv = [*up, *ports, "--no-open", "--no-build", "--start-dir", str(busy.repository.main)]
    with dev_rack.start_lock(rack.port, rack.status_port, busy.root, say=lambda _line: None):
        ran = subprocess.run(argv, env=rack.env(), capture_output=True, text=True, timeout=120, check=False)
    if ran.returncode != 0:
        raise speed.SpeedError(f"the probed bridge did not start: {(ran.stderr or ran.stdout).strip()[-400:]}")
    busy.require_own()
    speed_fixture.check_doubles(rack)
    until("the rows are back", lambda: set(busy.agents) <= set(busy.client.rows()))
    for agent in busy.agents.values():
        agent.work()
    wanted = speed_fixture.expected_counts(busy.spec)
    until("the rack holds the whole fixture again", lambda: speed_fixture.count_rack(busy.client, busy.repository.main) == wanted)


# -- the browser's half of JSON ----------------------------------------------------------

PARSE = """\
const {readFileSync} = require("node:fs");
const out = {};
for (const [name, file] of JSON.parse(process.argv[1])) {
  const text = readFileSync(file, "utf8");
  out[name] = Array.from({length: Number(process.argv[2])}, () => {
    const began = process.hrtime.bigint();
    JSON.parse(text);
    return Number(process.hrtime.bigint() - began) / 1e6;
  });
}
console.log(JSON.stringify(out));
"""


def parse_times(bodies: Mapping[str, Path], times: int = PARSE_TIMES) -> dict[str, list[float]]:
    """How long the engine that a page runs on takes to parse each answer, in milliseconds."""
    argv = ["node", "-e", PARSE, json.dumps([[name, str(path)] for name, path in bodies.items()]), str(times)]
    return dict(json.loads(said_by(argv)))


# -- the case ----------------------------------------------------------------------------


def bridge_pid(rack: dev_rack.Rack) -> int:
    pid = dev_rack._listener_pid(rack.status_port)
    if pid is None:
        raise speed.SpeedError("the bridge's process cannot be named")
    return pid


def tmux_pid(busy: BusyRack) -> int:
    return int(busy.tmux("display-message", "-p", "#{pid}").strip())


@contextlib.contextmanager
def traffic(trial: Trial, window: str) -> Iterator[Changes | None]:
    """The agents of a window, and in `mutation` what changes the routes' data."""
    if window in ("quiet", "idle"):
        yield None
        return
    changes = Changes(trial.busy) if window == "mutation" else None
    with trial.busy.bursts() as bursts:
        yield changes
    trial.count("late_bursts", bursts.late)
    trial.count("hooks_refused", len(bursts.refused))
    if changes is not None:
        trial.count("changes", changes.count)


def measure_window(trial: Trial, window: str, meter: Meter, numbers: Iterator[int]) -> tuple[Page, Spent]:
    """One window: its traffic, its reads and its accounts."""
    page = Page(trial.busy.rack, numbers)
    with traffic(trial, window) as changes:
        if window == "quiet":
            with meter as spent:
                time.sleep(WINDOW_SECONDS)
        else:
            with page, meter as spent:
                read_for(page, WINDOW_SECONDS, changes)
    if changes is not None:
        trial.count("stale_reads", len(changes.stale))
    return page, spent


def first_sweep(busy: BusyRack, meter: Meter) -> Spent:
    """Set off the plugin's first look at every tree, and wait until it is over."""
    route = ROUTES[REVALIDATED]
    with meter as spent:
        until(
            "each tree is known to be dirty or clean",
            lambda: all(tree["dirty"] is not None for tree in busy.client.need(route)["worktree_trees"]),
            FIRST_SWEEP_SECONDS,
        )
    return spent


def report_reads(trial: Trial, window: str, page: Page) -> None:
    for read in page.reads:
        trial.observe(f"{read.route}_{window}", read.total_ms)
        trial.observe(f"{read.route}_{window}_first_byte", read.first_byte_ms)
        trial.observe(f"{read.route}_bytes", len(read.body))
    for read in page.revalidated:
        trial.observe(f"{REVALIDATED}_revalidated", read.total_ms)
    for name, reads in ((LISTED, page.listed), ("plans_unchanged", page.unchanged)):
        for read in reads:
            trial.observe(name, read.total_ms)
            trial.observe(f"{name}_bytes", len(read.body))
    trial.count("asked_again", len(page.raw) + len(page.revalidated))
    trial.count("answered_304", len(page.revalidated))
    for route, why in page.failed:
        trial.miss(f"{route}_{window}", why)
    for route in ROUTES:
        if len(page.of(route)) < P95_SAMPLES_MIN:
            trial.miss(f"{route}_{window}", f"only {len(page.of(route))} reads in {WINDOW_MAX_SECONDS:.0f} s")


def report_spent(trial: Trial, window: str, spent: Spent) -> None:
    for who in ("bridge", "children", "tmux"):
        trial.observe(f"{who}_cpu_{window}", spent.rate(who))
    trial.observe("window_seconds", spent.seconds)
    trial.observe("sampler_cpu", spent.rate("sampler"))
    trial.observe("bridge_rss", spent.bridge_rss / 1e6)
    trial.observe("children_rss", spent.children_rss / 1e6)
    for kind in (*KINDS, UNNAMED):
        trial.count(f"sampled_{kind}_{window}", spent.launches[kind])


def report_profile(
    trial: Trial, page: Page, spent: Spent, noted: Mapping[str, Any], gained: Mapping[str, Any], seconds: float
) -> None:
    """The profiled window: each read's pieces, the named functions, and the launches the bridge itself counted in `seconds`."""
    trial.count("unlabelled_gaps", 0)
    gaps: Counter[str] = Counter()
    lines: list[Timeline] = []
    for read in [*page.reads, *page.raw, *page.revalidated, *page.listed, *page.unchanged]:
        record = noted.get(read.number)
        cut: Timeline | str = timeline(read, record) if record is not None else "the bridge has no record of the read"
        if isinstance(cut, str):
            gaps[cut] += 1
            trial.count("unlabelled_gaps")
        else:
            lines.append(cut)
    plain_reads = {read.number for read in page.reads}
    whole = [line for line in lines if line.read.number in plain_reads]
    for line in whole:
        route = line.read.route
        for name, value in line.pieces.items():
            trial.observe(f"{route}_{name}", value)
        trial.observe(f"{route}_cpu", line.cpu)
        trial.observe(f"{route}_queries", line.count("statements"))
        trial.observe(f"{route}_launches", line.count("launches"))
        if route == "lead_state":
            trial.observe("prof_run_stores", line.noted["groups"].get("stores", 0) / 1e6)
        for metric, label, of in PROFILED:
            if of == route:
                trial.observe(f"prof_{metric}", line.span(label))
    for line in lines:
        if line.read.route == REVALIDATED:
            cold = CACHE_MISS in line.noted["spans"]
            trial.observe(f"{REVALIDATED}_{'cold' if cold else 'unchanged'}", line.pieces["build"])
            trial.count("worktree_reads")
            trial.count("worktree_misses", int(cold))
    for route in ROUTES:
        profiled = [read.total_ms for read in page.of(route)]
        plain = trial.samples[f"{route}_busy"]
        if profiled and plain:
            trial.observe(f"{route}_probe_cost", statistics.median(profiled) - statistics.median(plain))
    launched = launches_by_kind(gained)
    for kind in KINDS:
        trial.count(f"launched_{kind}", launched[kind])
    trial.count("launched_by_sweep", launches_by_kind({SWEEPER: gained[SWEEPER]} if SWEEPER in gained else {}).total())
    for kind in (*KINDS, UNNAMED):
        trial.count(f"sampled_{kind}_profile", spent.launches[kind])
    if launched.total():
        trial.observe("launch_coverage", 100 * (spent.launches.total() / spent.seconds) / (launched.total() / seconds))
    trial.observe("noted_seconds", seconds)
    said = {
        "seconds": seconds,
        "cpu": {who: spent.rate(who) for who in ("bridge", "children", "tmux")},
        "gaps": dict(gaps),
        "contexts": dict(gained),
        "routes": {route: spans_of([line for line in whole if line.read.route == route]) for route in ROUTES},
    }
    trial.private_file("attribution.json").write_text(json.dumps(said, indent=1), encoding="utf-8")


def routes_timed(samples: Mapping[str, Sequence[float]]) -> int:
    """How many of the routes have the reads a p95 needs in each window that reads, and a profiled read cut into every piece. Pure."""
    return sum(
        all(len(samples.get(f"{route}_{window}", ())) >= P95_SAMPLES_MIN for window in READ_WINDOWS)
        and all(samples.get(f"{route}_{piece}") for piece in PIECES)
        for route in ROUTES
    )


def spans_of(lines: Sequence[Timeline]) -> dict[str, Any]:
    """What a mean read of a route did: each span's calls, time, own time and own CPU in milliseconds, and its statements. Pure."""
    if not lines:
        return {"reads": 0, "spans": {}, "statements": {}, "launches": {}}
    spans: dict[str, list[float]] = {}
    counts: dict[str, Counter[str]] = {"statements": Counter(), "launches": Counter()}
    for line in lines:
        for label, numbers in line.noted["spans"].items():
            held = spans.setdefault(label, [0.0] * 4)
            held[:] = [a + b for a, b in zip(held, numbers)]
        for kind, counter in counts.items():
            counter.update(line.noted[kind])
    n = len(lines)
    mean = {label: [calls / n, *(value / n / 1e6 for value in times)] for label, (calls, *times) in spans.items()}
    return {"reads": n, "spans": mean, **{kind: {k: v / n for k, v in counter.items()} for kind, counter in counts.items()}}


def run_bridge(trial: Trial) -> None:
    busy, numbers = trial.busy, itertools.count(1)
    accounts = Accounts()
    trial.condition("window", f"{WINDOW_SECONDS:.0f} s")
    trial.condition("round", f"{ROUND_SECONDS} s")
    trial.count("stale_reads", 0)

    def meter() -> Meter:
        return Meter(bridge_pid(busy.rack), tmux_pid(busy), accounts)

    swept = first_sweep(busy, meter())
    trial.observe("first_sweep_seconds", swept.seconds)
    trial.observe("first_sweep_cpu", swept.bridge + swept.children)
    time.sleep(SETTLE_SECONDS)
    totals: dict[str, float] = {}
    for window in WINDOWS:
        page, spent = measure_window(trial, window, meter(), numbers)
        report_spent(trial, window, spent)
        totals[window] = spent.total
        if window != "quiet":
            report_reads(trial, window, page)
        if window == "idle":
            asked = sum(map(len, (page.reads, page.raw, page.revalidated, page.listed, page.unchanged)))
            for counter, n in map_list(json.loads(page.of("plans")[-1].body), json.loads(page.listed[-1].body)).items():
                trial.count(counter, n)
            trial.observe("cpu_per_read", (totals["idle"] - totals["quiet"]) * spent.seconds / max(asked, 1))
            bodies = {route: trial.private_file(f"{route}.json") for route in ROUTES}
            for route, path in bodies.items():
                path.write_bytes(page.of(route)[-1].body)
            for route, times in parse_times(bodies).items():
                for took in times:
                    trial.observe(f"{route}_parse", took)
            for path in bodies.values():
                path.unlink()
    trial.observe("sweep_cpu", totals["quiet"])

    start_probed(busy)
    probed = Probed(busy.root)
    started = probed.totals()
    first_sweep(busy, meter())
    time.sleep(SETTLE_SECONDS)
    before = probed.totals()
    trial.count("first_sweep_launches", launches_by_kind(between(started, before)).total())
    page, spent = measure_window(trial, "busy", meter(), numbers)
    after = probed.totals()
    trial.count("probe_missing", len(after["missing"]))
    for counter, value in after["contracts"].items():
        trial.count(counter, value - before["contracts"].get(counter, 0))
    for route, why in page.failed:
        trial.miss(f"{route}_build", why)
    seconds = (after["at_ns"] - before["at_ns"]) / 1e9
    report_profile(trial, page, spent, probed.reads(), between(before, after), seconds)
    trial.count("routes_timed", routes_timed(trial.samples))


def metrics() -> Iterator[Metric]:
    for route, path in ROUTES.items():
        for window in READ_WINDOWS:
            yield Metric(f"{route}_{window}", f"GET {path}, whole, in the {window} window")
            yield Metric(f"{route}_{window}_first_byte", "the same read to its first byte", primary=False)
        yield Metric(f"{route}_bytes", "the body of the answer", "B", primary=False)
        for piece in PIECES:
            yield Metric(f"{route}_{piece}", f"the {piece} piece of a profiled read")
        yield Metric(f"{route}_cpu", "the CPU of the request's own thread in a profiled read")
        yield Metric(f"{route}_queries", "SQL statements of a read", "statements", primary=False)
        yield Metric(f"{route}_launches", "child processes a read starts itself", "launches", primary=False)
        yield Metric(f"{route}_parse", "JSON.parse of the answer in Node", primary=False)
        yield Metric(f"{route}_probe_cost", "the median profiled read less the median plain one", primary=False)
    yield Metric(f"{REVALIDATED}_revalidated", "the same route when it answers 304", primary=False)
    yield Metric(f"{REVALIDATED}_cold", "its build when it runs git again", primary=False)
    yield Metric(f"{REVALIDATED}_unchanged", "its build off what it holds", primary=False)
    yield Metric(LISTED, f"GET {LIST_PATH}, whole, in the windows that read")
    yield Metric(f"{LISTED}_bytes", "the body of the answer", "B")
    yield Metric("plans_unchanged", "the same with the revision it gave, when nothing moved", primary=False)
    yield Metric("plans_unchanged_bytes", "the body of the answer", "B", primary=False)
    for metric, label, _route in PROFILED:
        yield Metric(f"prof_{metric}", f"{label}, with what it calls, in a read")
    yield Metric("prof_run_stores", "the run, inbox and review stores in a read of /lead/state")
    for window in WINDOWS:
        for who in ("bridge", "children", "tmux"):
            yield Metric(f"{who}_cpu_{window}", f"CPU of {who} in the {window} window", "ms/s")
    yield Metric("sweep_cpu", "CPU of all three with nobody reading and no agent at work", "ms/s")
    yield Metric("first_sweep_seconds", "from the first read of the worktree route until each tree is known", "s", primary=False)
    yield Metric("first_sweep_cpu", "CPU of the bridge and its children in that time", "s", primary=False)
    yield Metric("cpu_per_read", "CPU of all three for one read: idle less quiet, over the reads", primary=False)
    yield Metric("bridge_rss", "the bridge's largest resident size of a window", "MB")
    yield Metric("children_rss", "the same of all its live children together", "MB", primary=False)
    yield Metric("window_seconds", "how long a CPU window was", "s", primary=False)
    yield Metric("noted_seconds", "how long the probe's notes of the profiled window are for", "s", primary=False)
    yield Metric("sampler_cpu", "CPU of the look at the children, which is outside every number above", "ms/s", primary=False)
    yield Metric("launch_coverage", "sampled launches of the counted ones", "%", "higher", primary=False)


CASE = Case(
    name="bridge",
    run=run_bridge,
    metrics=tuple(metrics()),
    counters=(
        *(f"sampled_{kind}_{window}" for window in (*WINDOWS, "profile") for kind in (*KINDS, UNNAMED)),
        *(f"launched_{kind}" for kind in KINDS),
        "routes_timed",
        "launched_by_sweep",
        *("asked_again", "answered_304", "worktree_reads", "worktree_misses"),
        *("changes", "late_bursts", "hooks_refused", "probe_missing", "first_sweep_launches"),
        *CONTRACT_COUNTERS,
    ),
    must_be_zero=("unlabelled_gaps", "stale_reads"),
    files=("scripts/speed_probe.py",),
)


# -- where the time went ---------------------------------------------------------------------


def median_of(block: speed_cases.Block, metric: str) -> float | None:
    values = [value for trial in block.trials for value in trial.samples.get(metric) or []]
    return statistics.median(values) if values else None


def measured(block: speed_cases.Block, what: str) -> float | None:
    """The number an estimate is held to: a metric's median, or a window's CPU, or the launches the bridge counted, for a whole
    window: their mean, since a sweep is in some windows and not in others."""
    if what == "cpu:busy":
        parts = [median_of(block, f"{who}_cpu_busy") for who in ("bridge", "children")]
        return None if None in parts else sum(part or 0 for part in parts)
    if what.startswith("launches:"):
        kind = what.partition(":")[2]
        wanted = KINDS if kind == "all" else (kind,)
        each = [[trial.counters.get(f"launched_{one}") for one in wanted] for trial in block.trials]
        times = [trial.samples.get("noted_seconds") for trial in block.trials]
        whole = [
            sum(n or 0 for n in counts) / t[0] * WINDOW_SECONDS for counts, t in zip(each, times) if t and None not in counts
        ]
        return statistics.fmean(whole) if whole else None
    return median_of(block, what)


def estimate_lines(block: speed_cases.Block) -> list[str]:
    out = ["The plan's first estimates, and what is measured here (the median; of launches the mean):"]
    for what, guess, metric, unit in ESTIMATES:
        value = measured(block, metric)
        said = "not measured" if value is None else f"{value / 1000 if unit == 'KB' else value:.2f} {unit}".rstrip()
        out.append(f"  {what}: {guess} -> {said}")
    out.append(
        f"  The guesses are of another rack. Here each route is read every {ROUND_SECONDS} s, oftener than a page does, and the"
    )
    out.append("  one LEAD run is smaller than the operator's: hold a count to who asked, and a time to what it is made of.")
    return out


def attribution_lines(runs: Sequence[Mapping[str, Any]], top: int = 12) -> list[str]:
    """The mean read of each route by what it did, then who launched and who computed. Over all runs. Pure."""
    out: list[str] = []
    for route, path in ROUTES.items():
        told = [run["routes"][route] for run in runs if run["routes"][route]["reads"]]
        out.append(f"{path}: {sum(one['reads'] for one in told)} profiled reads")
        labels = {label for one in told for label in one["spans"]}
        mean = {
            label: [statistics.fmean((one["spans"].get(label) or [0] * 4)[n] for one in told) for n in range(4)]
            for label in labels
        }
        for label, (calls, took, own, cpu) in sorted(mean.items(), key=lambda item: -item[1][2])[:top]:
            out.append(f"  {label}: {own:.2f} ms of its own ({cpu:.2f} CPU), {took:.2f} with what it calls, {calls:.1f} calls")
        statements = Counter[str]()
        for one in told:
            statements.update(one["statements"])
        if statements:
            most = ", ".join(f"{name} {n / len(told):.1f}" for name, n in statements.most_common(8))
            out.append(f"  statements a read: {statements.total() / len(told):.1f}, most: {most}")
    seconds = sum(run["seconds"] for run in runs)
    launches: Counter[tuple[str, str]] = Counter()
    cpu_of: Counter[str] = Counter()
    for run in runs:
        for context, notes in run["contexts"].items():
            cpu_of[context] += notes["cpu_ns"]
            for name, n in notes["launches"].items():
                launches[context, name] += n
    out.append(f"Launches in {WINDOW_SECONDS:.0f} s, by who asked:")
    out += [f"  {context}: {name} {n / seconds * WINDOW_SECONDS:.1f}" for (context, name), n in launches.most_common(2 * top)]
    out.append("CPU of the bridge's threads that was noted, a lower bound for one that never ends:")
    out += [f"  {context}: {n / 1e6 / seconds:.2f} ms/s" for context, n in cpu_of.most_common(top)]
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Where the bridge's time went in the newest block of the `bridge` case.")
    parser.add_argument("--store", type=Path, help="the private store (default: the one speed.py keeps)")
    args = parser.parse_args(argv)
    store = speed_cases.Store(speed_cases.store_dir(args.store))
    blocks, _unread = store.blocks("bridge")
    if not blocks:
        print("speed-bridge: no block of the bridge case yet", file=sys.stderr)
        return 1
    block = blocks[0]
    runs = [
        json.loads(path.read_text(encoding="utf-8")) for path in sorted(store.private_dir(block).glob("run-*-attribution.json"))
    ]
    print(f"bridge at {block.commit[:12]}: {len(block.trials)} runs, " + ("whole" if block.whole else "NOT whole"))
    print("\n".join([*estimate_lines(block), *(attribution_lines(runs) if runs else ["no attribution was kept"])]))
    return 0


if __name__ == "__main__":
    sys.modules["speed_bridge"] = sys.modules["__main__"]
    sys.exit(main())
