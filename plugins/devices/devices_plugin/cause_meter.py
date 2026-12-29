"""Which kind of work this machine's CPU goes to: each process's CPU time between two samples, summed by cause.

── WHY NOT `ps`'S PERCENT ──────────────────────────────────────────────────────
`%cpu` is an average over a process's life on macOS: a build that has just started reads near zero, and a
browser that was busy yesterday reads busy now. CPU TIME only grows, so its growth between two samples is what
the process used between them, exactly. What a cause is: causes.py.

── A PROCESS THAT ENDS ─────────────────────────────────────────────────────────
Its last seconds are in no listing. Its parent's ended-children counter (cpu_times.py) has them, together with
all it used before, so the part already counted is taken off. What is left goes first to the processes that ended,
each up to the rate it was last seen running at, then to the parent's cause: work that came and went unseen
is counted as its parent's. The counter is read BEFORE the listing, so a child can be gone from the listing and
not in the counter yet: what could not be taken off is owed for one more sample.

── NOTHING IS HIDDEN ───────────────────────────────────────────────────────────
The machine's own busy count over the same interval is the total. What no process accounts for (the kernel, a
process of another user that ended) is `unseen`, and is part of `other`.

── THE WINDOW ──────────────────────────────────────────────────────────────────
Every number is a mean over the last `WINDOW_SECONDS`, so the readout does not jump with each sample. A gap
(nobody looking, a lid closed) starts the window again: a delta never spans one.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from typing import NamedTuple

from devices_plugin.causes import CAUSES, OTHER, Own, Patterns, cause_of, own_cause
from devices_plugin.cpu_times import ProcessTimes, read_process_times
from devices_plugin.mac import read_ticks
from devices_plugin.probe import Ticks, busy_cores
from devices_plugin.sessions import Process

WINDOW_SECONDS = 60.0
#: Samples further apart than this are not neighbours.
MAX_GAP_SECONDS = 30.0
#: An answer older than this is not "the last minute" any more.
STALE_SECONDS = 45.0
#: `ps` prints a process's age in whole seconds.
AGE_SLACK_SECONDS = 2.0
#: Sessions listed under one cause. The rest are counted, so a cut is never silent.
MAX_CAUSE_SESSIONS = 8
#: Less than this rounds to nothing on screen.
MIN_CORES = 0.005


class _Seen(NamedTuple):
    """One process at the last sample."""

    ppid: int
    own_s: float
    children_s: float | None
    cause: str | None
    session: str | None
    #: Cores over the last interval: what an ending process may claim of what its parent inherited.
    rate: float
    #: Its parent ended and it was handed to init: `cause` and `session` are what it was started for.
    adopted: bool = False


class _Interval(NamedTuple):
    elapsed: float
    busy: float | None
    #: CPU seconds by (cause, session).
    used: dict[tuple[str, str | None], float]


class CauseMeter:
    """`begin` just before the process listing, `add` with it; `snapshot` from any thread."""

    def __init__(
        self,
        patterns: Patterns | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        times: Callable[[], Mapping[int, ProcessTimes]] = read_process_times,
        ticks: Callable[[], tuple[Ticks | None, int | None]] = read_ticks,
    ) -> None:
        self._patterns = patterns or {}
        self._clock = clock
        self._read_times = times
        self._read_ticks = ticks
        self._seen: dict[int, _Seen] = {}
        #: What a command says about itself, for the commands of the last listing.
        self._own: dict[str, Own] = {}
        self._owed: dict[int, float] = {}
        self._window: deque[_Interval] = deque()
        self._begun: tuple[float, Mapping[int, ProcessTimes], Ticks | None, int | None] | None = None
        self._last: tuple[float, Ticks | None] | None = None
        #: Replaced whole, never changed: a reader needs no lock.
        self._answer: tuple[float, dict] | None = None

    def begin(self) -> None:
        ticks, cores = self._read_ticks()
        self._begun = (self._clock(), self._read_times(), ticks, cores)

    def add(self, processes: Mapping[int, Process], panes: Mapping[int, str]) -> None:
        if self._begun is None:
            return
        now, times, ticks, cores = self._begun
        self._begun = None
        before = self._last
        self._last = (now, ticks)
        since = None if before is None else now - before[0]
        elapsed = since if since is not None and 0 < since <= MAX_GAP_SECONDS else None
        same = {pid: seen for pid, process in processes.items() if (seen := self._same(process, since)) is not None}
        owners = self._resolve(processes, panes, same)
        used = self._count(processes, times, owners, same, elapsed)
        if elapsed is None or before is None:
            self._window.clear()
            self._owed.clear()
            self._answer = None
            return
        self._window.append(_Interval(elapsed, busy_cores(before[1], ticks, cores), used))
        while sum(interval.elapsed for interval in self._window) - self._window[0].elapsed >= WINDOW_SECONDS:
            self._window.popleft()
        self._answer = (now, _fold(self._window))

    def snapshot(self) -> dict | None:
        """The last answer and its age; None before two samples, and once it is old."""
        answer = self._answer
        if answer is None:
            return None
        age = max(0.0, self._clock() - answer[0])
        return None if age > STALE_SECONDS else {**answer[1], "age_s": round(age, 1)}

    # -- whose it is -------------------------------------------------------------------------------
    def _same(self, process: Process, since: float | None) -> _Seen | None:
        """What was seen of this very process: a pid younger than the interval was handed out again."""
        seen = self._seen.get(process.pid)
        if seen is None or since is None:
            return None
        if process.ended:
            return seen
        return seen if process.age_s is not None and process.age_s + AGE_SLACK_SECONDS >= since else None

    def _resolve(
        self, processes: Mapping[int, Process], panes: Mapping[int, str], same: Mapping[int, _Seen]
    ) -> dict[int, tuple[str | None, str | None]]:
        """Each process's `(cause, session)`, parents first."""
        own = {
            command: self._own.get(command) or own_cause(command, self._patterns)
            for command in {p.command for p in processes.values()}
        }
        self._own = own
        owners: dict[int, tuple[str | None, str | None]] = {}
        for start in processes:
            path: list[int] = []
            on_path: set[int] = set()
            pid = start
            # `on_path` stops a cycle, which a pid recycled while `ps` was listing could fake.
            while pid in processes and pid not in owners and pid not in on_path:
                on_path.add(pid)
                path.append(pid)
                pid = processes[pid].ppid
            for pid in reversed(path):
                process = processes[pid]
                above, session = owners.get(process.ppid, (None, None))
                parent = processes.get(process.ppid)
                seen = same.get(pid)
                if seen is not None and process.ended:
                    owners[pid] = (seen.cause, seen.session)
                    continue
                if seen is not None and _adopted(seen, process):
                    above, session = seen.cause, seen.session
                elif parent is not None and own[parent.command].tmux:
                    above = None
                if pid in panes:
                    above, session = None, panes[pid]
                owners[pid] = (cause_of(process.command, own[process.command], above), session)
        return owners

    # -- how much ----------------------------------------------------------------------------------
    def _count(
        self,
        processes: Mapping[int, Process],
        times: Mapping[int, ProcessTimes],
        owners: Mapping[int, tuple[str | None, str | None]],
        same: Mapping[int, _Seen],
        elapsed: float | None,
    ) -> dict[tuple[str, str | None], float]:
        """CPU seconds since the last sample by `(cause, session)`, and this sample remembered for the next."""
        used: dict[tuple[str, str | None], float] = defaultdict(float)
        now_seen: dict[int, _Seen] = {}
        inherited: dict[int, float] = {}
        for pid, process in processes.items():
            time_of = times.get(pid)
            own_s = time_of.own_s if time_of is not None and time_of.own_s is not None else process.cpu_s
            if own_s is None:
                continue
            children_s = None if time_of is None else time_of.children_s
            cause, session = owners[pid]
            seen = same.get(pid)
            if seen is not None:
                own_s = max(own_s, seen.own_s)  # an ended process nobody waited for yet reads as zero
            elif children_s is None:
                children_s = 0.0  # started after the counters were read: it has inherited nothing
            spent = rate = 0.0
            if elapsed is not None:
                if seen is not None:
                    spent = max(0.0, own_s - seen.own_s)
                    if children_s is not None and seen.children_s is not None:
                        inherited[pid] = max(0.0, children_s - seen.children_s)
                elif process.age_s is not None and process.age_s <= elapsed + AGE_SLACK_SECONDS:
                    # New since the last sample: all it has is this interval's.
                    spent = own_s
                    inherited[pid] = children_s or 0.0
                rate = seen.rate if seen is not None and process.ended else spent / elapsed
                used[cause or OTHER, session] += spent
            adopted = seen is not None and _adopted(seen, process)
            now_seen[pid] = _Seen(process.ppid, own_s, children_s, cause, session, rate, adopted)
        if elapsed is not None:
            self._count_ended(now_seen, inherited, elapsed, used)
        self._seen = now_seen
        return dict(used)

    def _count_ended(
        self,
        now_seen: Mapping[int, _Seen],
        inherited: Mapping[int, float],
        elapsed: float,
        used: dict[tuple[str, str | None], float],
    ) -> None:
        """Share out what each parent inherited from children that ended (module header)."""
        ended: dict[int, list[_Seen]] = defaultdict(list)
        for pid, seen in self._seen.items():
            if pid in now_seen:
                continue
            # A whole branch can end at once: its time is with the nearest ancestor still here.
            above, steps = seen.ppid, 0
            while above not in now_seen and above in self._seen and steps < len(self._seen):
                above, steps = self._seen[above].ppid, steps + 1
            ended[above].append(seen)
        owed: dict[int, float] = {}
        for pid, amount in inherited.items():
            counted = sum(seen.own_s + (seen.children_s or 0.0) for seen in ended.get(pid, ()))
            left = amount - counted - self._owed.get(pid, 0.0)
            if left < 0:
                owed[pid] = min(-left, counted)  # for one sample: a parent that never waits owes nothing
                continue
            claims = [(seen, seen.rate * elapsed) for seen in ended.get(pid, ()) if seen.rate > 0]
            wanted = sum(claim for _seen, claim in claims)
            scale = min(1.0, left / wanted) if wanted else 0.0
            for seen, claim in claims:
                used[seen.cause or OTHER, seen.session] += claim * scale
            parent = now_seen[pid]
            used[parent.cause or OTHER, parent.session] += left - wanted * scale
        self._owed = owed


def _adopted(seen: _Seen, process: Process) -> bool:
    return seen.adopted or seen.ppid != process.ppid


def _fold(window: deque[_Interval]) -> dict:
    """The window's mean, largest cause first. Names, numbers and session names: nothing else gets in here."""
    elapsed = sum(interval.elapsed for interval in window)
    metered = [interval for interval in window if interval.busy is not None]
    busy = (
        sum((interval.busy or 0.0) * interval.elapsed for interval in metered) / sum(i.elapsed for i in metered)
        if metered
        else None
    )
    totals = dict.fromkeys(CAUSES, 0.0)
    sessions: dict[str, dict[str, float]] = {cause: defaultdict(float) for cause in CAUSES}
    for interval in window:
        for (cause, session), seconds in interval.used.items():
            totals[cause] += seconds / elapsed
            if session is not None:
                sessions[cause][session] += seconds / elapsed
    unseen = None if busy is None else max(0.0, busy - sum(totals.values()))
    totals[OTHER] += unseen or 0.0
    rows = []
    for cause, cores in sorted(totals.items(), key=lambda item: (-item[1], item[0])):
        ranked = sorted(((n, c) for n, c in sessions[cause].items() if c >= MIN_CORES), key=lambda item: (-item[1], item[0]))
        rows.append(
            {
                "cause": cause,
                "cores": round(cores, 2),
                "sessions": [{"session": name, "cores": round(used, 2)} for name, used in ranked[:MAX_CAUSE_SESSIONS]],
                "more": max(0, len(ranked) - MAX_CAUSE_SESSIONS),
            }
        )
    return {
        "window_s": round(elapsed, 1),
        "busy": None if busy is None else round(busy, 2),
        "unseen": None if unseen is None else round(unseen, 2),
        "causes": rows,
    }
