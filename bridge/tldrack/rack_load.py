"""How much CPU and memory the rack's own processes use, read once a minute.

ONLY WHAT TLDRACK ADDS. The agents run under the tmux server, which is not the bridge's child, so they are never in
these numbers. What is: the bridge and everything it started, in four PARTS.

- `bridge`: the process this runs in.
- `terminal`: ttyd and the `tmux attach` clients behind the page's panes.
- `laya`: the local model's server, while it runs (it stops itself when idle).
- `helpers`: every other child, for as long as it lives: `ps`, `git`, `tmux`, `claude -p`, the ledger ingest, a plugin's.

The page itself runs in the operator's browser, which no process table can split by tab: it is not counted.

CPU IS COUNTED, NOT GUESSED. `%cpu` in `ps` is a decaying average, and a child that lives for 50 ms between two looks is
in neither. So CPU is the difference of two totals. The bridge's own is `getrusage(RUSAGE_SELF)`. A helper's is the
kernel's count for children already reaped (`RUSAGE_CHILDREN`) plus what the living ones have used: when one ends, its
time moves from the second to the first and the sum does not jump.

MEMORY is resident size. Pages that two processes share are in both, so a sum reads a little high.
"""

from __future__ import annotations

import os
import re
import resource
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from tldrack.rack_stats import PartLoad

PARTS = ("bridge", "terminal", "laya", "helpers")
SAMPLE_SECONDS = 60
PS_TIMEOUT_SECONDS = 10
PS_ARGV = ["ps", "-A", "-ww", "-o", "pid=,ppid=,rss=,time=,command="]
TIME_RE = re.compile(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)")
#: The local model's server runs from its own environment, under the plugin's `runtime` directory (plugins/laya).
LAYA_RE = re.compile(r"/laya/runtime/")


@dataclass(frozen=True)
class Process:
    pid: int
    ppid: int
    rss_bytes: int
    cpu_s: float
    command: str


def cpu_seconds(text: str) -> float | None:
    """`ps`'s TIME: macOS's `MM:SS.ss` (the minutes run past 60) or Linux's `[DD-]HH:MM:SS`. Pure."""
    found = TIME_RE.fullmatch(text)
    if found is None:
        return None
    days, hours, minutes, seconds = found.groups()
    return int(days or 0) * 86400 + int(hours or 0) * 3600 + int(minutes) * 60 + float(seconds)


def parse_ps(text: str) -> list[Process]:
    """`PS_ARGV`'s output; a line of another shape is skipped. Pure."""
    found: list[Process] = []
    for line in text.splitlines():
        fields = line.split(None, 4)
        if len(fields) < 4 or not all(field.isdigit() for field in fields[:3]):
            continue
        cpu_s = cpu_seconds(fields[3])
        if cpu_s is not None:
            command = fields[4] if len(fields) == 5 else ""
            found.append(Process(int(fields[0]), int(fields[1]), int(fields[2]) * 1024, cpu_s, command))
    return found


def _part_of(command: str) -> str:
    if os.path.basename(command.split(None, 1)[0] if command else "") == "ttyd":
        return "terminal"
    return "laya" if LAYA_RE.search(command) else "helpers"


def by_part(processes: list[Process], bridge: int) -> dict[str, list[Process]]:
    """The bridge and its descendants, each in its part. A child is in its parent's part, except under the bridge. Pure."""
    children: dict[int, list[Process]] = {}
    for process in processes:
        children.setdefault(process.ppid, []).append(process)
    found: dict[str, list[Process]] = {part: [] for part in PARTS}
    found["bridge"] = [process for process in processes if process.pid == bridge]
    waiting = [(child, _part_of(child.command)) for child in children.get(bridge, []) if child.pid != bridge]
    seen = {bridge}
    while waiting:
        process, part = waiting.pop()
        if process.pid in seen:
            continue
        seen.add(process.pid)
        found[part].append(process)
        waiting += [(child, part) for child in children.get(process.pid, [])]
    return found


def _used(now: list[Process], before: dict[int, float]) -> float:
    """What these processes used since `before`. A pid that now has less is another process: all of its time is new."""
    return sum(p.cpu_s - before[p.pid] if before.get(p.pid, 0.0) <= p.cpu_s and p.pid in before else p.cpu_s for p in now)


class LoadMeter:
    """Turns two looks at the process table into one interval. The first look has no interval: its answer is None."""

    def __init__(self) -> None:
        self._before: tuple[float, float, float, dict[int, float]] | None = None

    def read(self, processes: list[Process], bridge: int, *, at: float, own_s: float, reaped_s: float) -> list[PartLoad] | None:
        parts = by_part(processes, bridge)
        # A process under ttyd is reaped by ttyd, so its time never reaches `reaped_s` and has no place in this sum.
        children_s = reaped_s + sum(p.cpu_s for part in ("laya", "helpers") for p in parts[part])
        held = {p.pid: p.cpu_s for part in ("terminal", "laya") for p in parts[part]}
        before, self._before = self._before, (at, own_s, children_s, held)
        if before is None or at <= before[0]:
            return None
        used = {part: _used(parts[part], before[3]) for part in ("terminal", "laya")}
        used["bridge"] = own_s - before[1]
        used["helpers"] = children_s - before[2] - used["laya"]
        return [
            PartLoad(
                part,
                cpu_s=max(0.0, used[part]),
                wall_s=at - before[0],
                rss_bytes=sum(p.rss_bytes for p in parts[part]),
                processes=len(parts[part]),
            )
            for part in PARTS
        ]


def _cpu_of(who: int) -> float:
    usage = resource.getrusage(who)
    return usage.ru_utime + usage.ru_stime


def list_processes() -> list[Process] | None:
    try:
        done = subprocess.run(PS_ARGV, capture_output=True, text=True, errors="replace", timeout=PS_TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_ps(done.stdout) if done.returncode == 0 else None


class LoadSampler:
    """The timer. `enabled` is the operator's switch, asked on each tick; `on_load` gets each interval's parts."""

    def __init__(
        self,
        on_load: Callable[[list[PartLoad]], None],
        *,
        enabled: Callable[[], bool] = lambda: True,
        processes: Callable[[], list[Process] | None] = list_processes,
        interval: float = SAMPLE_SECONDS,
    ) -> None:
        self._on_load = on_load
        self._enabled = enabled
        self._processes = processes
        self._interval = interval
        self._meter = LoadMeter()
        self._stop = threading.Event()
        self._latest: tuple[float, list[PartLoad]] | None = None

    def start(self) -> None:
        threading.Thread(target=self._run, name="rack-load", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def latest(self) -> tuple[float, list[PartLoad]] | None:
        """The last interval and when it ended (wall clock), or None: off, or the first minute."""
        return self._latest

    def tick(self) -> None:
        if not self._enabled():
            self._meter, self._latest = LoadMeter(), None
            return
        found = self._processes()
        if found is None:
            return
        parts = self._meter.read(
            found,
            os.getpid(),
            at=time.monotonic(),
            own_s=_cpu_of(resource.RUSAGE_SELF),
            reaped_s=_cpu_of(resource.RUSAGE_CHILDREN),
        )
        if parts is not None:
            self._latest = (time.time(), parts)
            self._on_load(parts)

    def _run(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001 — a statistic never takes its thread down; the next minute tries again
                pass
            if self._stop.wait(self._interval):
                return


def load_row(part: PartLoad) -> dict[str, object]:
    """One part of the last interval, as `GET /stats` serves it."""
    percent = round(100 * part.cpu_s / part.wall_s, 2) if part.wall_s > 0 else None
    return {"part": part.part, "cpu_percent": percent, "rss_bytes": part.rss_bytes, "processes": part.processes}


def machine() -> dict[str, int | None]:
    """The whole machine, to read a part against."""
    try:
        memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        memory = 0
    return {"cores": os.cpu_count(), "memory_bytes": memory if memory > 0 else None}
