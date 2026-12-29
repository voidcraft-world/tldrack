"""CPU seconds per process that `ps` does not print: above all, what each parent's ENDED children used.

A process that starts and ends between two samples is in neither `ps` listing. The kernel still adds its CPU
time to the parent that waits for it, so that counter is the only trace a two-second compile leaves. Read
in-process, no fork: `proc_pid_rusage` on macOS (this user's processes only: the kernel refuses the rest),
`/proc/<pid>/stat` on Linux (every process, and its own time finer than `ps`'s whole seconds).
What is done with it: `cause_meter.py`.
"""

from __future__ import annotations

import ctypes
import os
import platform
from functools import lru_cache
from typing import NamedTuple

RUSAGE_INFO_V1 = 1
KERN_SUCCESS = 0
#: Room for pids that appear between the kernel counting them and listing them.
_SPARE_PIDS = 256


class ProcessTimes(NamedTuple):
    #: The process's own CPU seconds; None where `ps` already says it precisely.
    own_s: float | None
    #: CPU seconds of its ended children, and theirs.
    children_s: float


class RusageInfoV1(ctypes.Structure):
    """`struct rusage_info_v1` (<sys/resource.h>), field for field. Its times are Mach ticks."""

    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64)
        for name in (
            "user_time",
            "system_time",
            "pkg_idle_wkups",
            "interrupt_wkups",
            "pageins",
            "wired_size",
            "resident_size",
            "phys_footprint",
            "proc_start_abstime",
            "proc_exit_abstime",
            "child_user_time",
            "child_system_time",
            "child_pkg_idle_wkups",
            "child_interrupt_wkups",
            "child_pageins",
            "child_elapsed_abstime",
        )
    ]


class _Timebase(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


class _LibProc:
    """libproc's two calls, bound once, and the length of a Mach tick."""

    def __init__(self) -> None:
        system = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        system.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        system.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        base = _Timebase()
        if system.mach_timebase_info(ctypes.byref(base)) != KERN_SUCCESS or not base.denom:
            raise OSError("mach_timebase_info failed")
        self.lib = system
        self.tick_s = base.numer / base.denom / 1e9

    def pids(self) -> list[int]:
        room = self.lib.proc_listallpids(None, 0) + _SPARE_PIDS
        buffer = (ctypes.c_int * room)()
        count = self.lib.proc_listallpids(buffer, ctypes.sizeof(buffer))
        return list(buffer[: max(count, 0)])

    def children_s(self, pid: int) -> float | None:
        info = RusageInfoV1()
        if self.lib.proc_pid_rusage(pid, RUSAGE_INFO_V1, ctypes.byref(info)) != 0:
            return None
        return (info.child_user_time + info.child_system_time) * self.tick_s


@lru_cache(maxsize=1)
def _libproc() -> _LibProc:
    return _LibProc()


def _read_mac() -> dict[int, ProcessTimes]:
    libproc = _libproc()
    times = {}
    for pid in libproc.pids():
        children = libproc.children_s(pid)
        if children is not None:
            times[pid] = ProcessTimes(None, children)
    return times


def parse_stat(line: str, tick_s: float) -> ProcessTimes | None:
    """`/proc/<pid>/stat`. The name is in brackets and may hold anything, so fields count from the last one."""
    fields = line.rpartition(")")[2].split()
    try:
        utime, stime, cutime, cstime = (int(field) for field in fields[11:15])
    except ValueError:
        return None
    return ProcessTimes((utime + stime) * tick_s, (cutime + cstime) * tick_s)


def _read_linux(proc: str = "/proc") -> dict[int, ProcessTimes]:
    tick_s = 1 / os.sysconf("SC_CLK_TCK")
    times = {}
    for name in os.listdir(proc):
        if not name.isdigit():
            continue
        try:
            with open(f"{proc}/{name}/stat", encoding="utf-8", errors="replace") as stat:
                parsed = parse_stat(stat.read(), tick_s)
        except OSError:  # it ended since the listing
            continue
        if parsed is not None:
            times[int(name)] = parsed
    return times


def read_process_times() -> dict[int, ProcessTimes]:
    """Every process this user may ask about. Empty where neither source exists: the meter then goes by `ps` alone."""
    system = platform.system()
    try:
        if system == "Darwin":
            return _read_mac()
        if system == "Linux":
            return _read_linux()
    except (OSError, AttributeError):  # a kernel without the call costs the short-lived processes, not the readout
        pass
    return {}
