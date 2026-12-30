"""What a process and the GPU used, and what the machine has left, read without root. Its callers: `decision_perf.py`, and
`kev_live.py`, which waits for room.

- **Memory is the physical footprint**, the figure Activity Monitor shows. A model's weights sit in GPU buffers, which the
  resident set size leaves out: live laya-serve reads 31 MB resident and 4.5 GB of footprint. macOS also keeps the most a
  process ever held, so a peak between two samples is not lost. On Linux both are the resident set, the best /proc has.
- **CPU energy is the process's own**, from the same call (`proc_pid_rusage`, macOS only).
- **GPU time and GPU energy are the whole machine's.** macOS gives neither by process, so they mean one model only while the
  gpu slot is held and the live rack is quiet. The energy comes from IOReport, a private library that Apple may change. A
  missing library, symbol or counter is None, never an estimate.
- **Free memory (`room`) is what a new model takes without pushing another program's memory out**: free pages, file cache and
  purgeable memory. The kernel's own "available" (`kev_server.available_memory_gb`) also counts memory that programs are
  using, which macOS would compress or swap first: on a full 36 GB Mac it said 19 GB while 4.5 GB was free in this sense.
- **Memory pressure is the kernel's own word**, the colour Activity Monitor draws. It stays normal on a Mac that has swapped
  9 GB, so it says that the machine is in trouble, never that there is room.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

from laya_lab import siblings  # noqa: F401  (puts laya_bridge on sys.path)
from laya_bridge import ledger

MB = 1000**2
GB = 1000**3
PROBE_TIMEOUT_S = 2.0

#: `rusage_info_v6` of <sys/resource.h>, as 64-bit words: where each figure is.
RUSAGE_V6 = 6
RUSAGE_WORDS = 64
USER_TIME, SYSTEM_TIME, FOOTPRINT, PEAK_FOOTPRINT, ENERGY_NJ = 2, 3, 9, 30, 42

JOULES = {"mJ": 1e-3, "uJ": 1e-6, "nJ": 1e-9}
GPU_CHANNEL = "GPU Energy"
UTF8 = 0x08000100

PRESSURE = b"kern.memorystatus_vm_pressure_level"
#: Its lowest level. The others are 2, a warning, and 4, critical.
NORMAL_PRESSURE = 1
#: The lines of `vm_stat` that count memory nobody would miss. The file cache holds the speculative pages too.
FREE_PAGES = ("Pages free", "File-backed pages", "Pages purgeable")
BUSY = re.compile(r'"Device Utilization %"=(\d+)')


class Usage(NamedTuple):
    """One process, or several added up."""

    memory_mb: float
    #: The most it ever held. Of several processes, their peaks added up: at or above the true one.
    peak_mb: float
    cpu_s: float
    #: None where the system does not say.
    cpu_j: float | None


def _mach_tick_s(libc: Any) -> float:
    """Seconds per tick of the clock `proc_pid_rusage` counts in."""
    base = (ctypes.c_uint32 * 2)()
    libc.mach_timebase_info(ctypes.byref(base))
    return base[0] / base[1] / 1e9


def _darwin(pid: int) -> Usage | None:
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    found = (ctypes.c_uint64 * RUSAGE_WORDS)()
    if lib.proc_pid_rusage(ctypes.c_int(pid), RUSAGE_V6, ctypes.byref(found)) != 0:
        return None
    ticks = found[USER_TIME] + found[SYSTEM_TIME]
    # An Intel Mac has no energy counter and leaves a 0.
    energy = found[ENERGY_NJ] / 1e9 or None
    return Usage(found[FOOTPRINT] / MB, found[PEAK_FOOTPRINT] / MB, ticks * _mach_tick_s(lib), energy)


def _linux(pid: int) -> Usage | None:
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="ascii", errors="replace")
        times = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace").rpartition(")")[2].split()
    except OSError:
        return None
    held = dict(re.findall(r"^(VmRSS|VmHWM):\s+(\d+) kB$", status, re.MULTILINE))
    if held.keys() != {"VmRSS", "VmHWM"}:  # a process that has ended and is not reaped
        return None
    cpu = (int(times[11]) + int(times[12])) / os.sysconf("SC_CLK_TCK")
    return Usage(int(held["VmRSS"]) * 1024 / MB, int(held["VmHWM"]) * 1024 / MB, cpu, None)


def usage_of(pids: Sequence[int]) -> Usage | None:
    """What `pids` use together. None when there is none, or one of them cannot be read."""
    read = _darwin if sys.platform == "darwin" else _linux
    found = [read(pid) for pid in pids]
    known = [one for one in found if one is not None]
    if not known or len(known) < len(found):
        return None
    energy = [one.cpu_j for one in known if one.cpu_j is not None]
    return Usage(
        sum(one.memory_mb for one in known),
        sum(one.peak_mb for one in known),
        sum(one.cpu_s for one in known),
        sum(energy) if len(energy) == len(known) else None,
    )


class Room(NamedTuple):
    """What the machine has left now. None for a figure that cannot be read."""

    free_gb: float | None
    #: NORMAL_PRESSURE, or more. Always that on Linux, which has no such word.
    pressure: int | None
    #: The last minute's load per core: past 1, something waits for a processor.
    load: float | None


def memory_pressure() -> int | None:
    if sys.platform != "darwin":
        return NORMAL_PRESSURE
    level, size = ctypes.c_int(0), ctypes.c_size_t(ctypes.sizeof(ctypes.c_int))
    try:
        failed = ctypes.CDLL("/usr/lib/libSystem.dylib").sysctlbyname(PRESSURE, ctypes.byref(level), ctypes.byref(size), None, 0)
    except (OSError, AttributeError):
        return None
    return None if failed else level.value


def free_memory_gb() -> float | None:
    """The module note owns what counts as free."""
    try:
        if sys.platform != "darwin":
            held = re.search(r"^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text(encoding="ascii"), re.MULTILINE)
            return None if held is None else int(held[1]) * 1024 / GB
        said = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=PROBE_TIMEOUT_S, check=True).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    page = re.search(r"page size of (\d+) bytes", said)
    pages = [re.search(rf"^{name}:\s+(\d+)\.$", said, re.MULTILINE) for name in FREE_PAGES]
    if page is None or None in pages:
        return None
    return sum(int(found[1]) for found in pages if found is not None) * int(page[1]) / GB


def room() -> Room:
    return Room(free_memory_gb(), memory_pressure(), ledger.load_per_core())


def gpu_busy() -> float | None:
    """The share of its time the GPU is busy now, 0 to 1, whoever keeps it so."""
    if sys.platform != "darwin":
        return None
    argv = ["ioreg", "-r", "-d", "1", "-c", "IOAccelerator"]
    try:
        said = subprocess.run(argv, capture_output=True, text=True, timeout=PROBE_TIMEOUT_S, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = BUSY.search(said)
    return int(found[1]) / 100 if found else None


class GpuEnergy:
    """The GPU's energy counter. `joules()` counts up from an unknown start: only a difference means anything."""

    def __init__(self) -> None:
        self._read: Any = None
        if sys.platform == "darwin":
            try:
                self._open()
            except (OSError, AttributeError):  # no such library, or a symbol is gone
                self._read = None

    def _open(self) -> None:
        core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        report = ctypes.CDLL("/usr/lib/libIOReport.dylib")
        ref, word = ctypes.c_void_p, ctypes.c_uint64

        def bound(library: Any, name: str, returns: Any, *takes: Any) -> Any:
            found = getattr(library, name)
            found.restype, found.argtypes = returns, takes
            return found

        text = bound(core, "CFStringCreateWithCString", ref, ref, ctypes.c_char_p, ctypes.c_uint32)
        spell = bound(core, "CFStringGetCString", ctypes.c_bool, ref, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32)
        value_of = bound(core, "CFDictionaryGetValue", ref, ref, ref)
        count_of = bound(core, "CFArrayGetCount", ctypes.c_long, ref)
        item_at = bound(core, "CFArrayGetValueAtIndex", ref, ref, ctypes.c_long)
        release = bound(core, "CFRelease", None, ref)
        in_group = bound(report, "IOReportCopyChannelsInGroup", ref, ref, ref, word, word, word)
        subscribe = bound(report, "IOReportCreateSubscription", ref, ref, ref, ctypes.POINTER(ref), word, ref)
        sample = bound(report, "IOReportCreateSamples", ref, ref, ref, ref)
        name_of = bound(report, "IOReportChannelGetChannelName", ref, ref)
        unit_of = bound(report, "IOReportChannelGetUnitLabel", ref, ref)
        count_in = bound(report, "IOReportSimpleGetIntegerValue", ctypes.c_int64, ref, ctypes.c_int32)

        def spelled(string: Any) -> str:
            into = ctypes.create_string_buffer(128)
            return into.value.decode(errors="replace").strip() if string and spell(string, into, 128, UTF8) else ""

        channels = in_group(text(None, b"Energy Model", UTF8), None, 0, 0, 0)
        if not channels:
            return
        chosen = ref()
        subscription = subscribe(None, channels, ctypes.byref(chosen), 0, None)
        key = text(None, b"IOReportChannels", UTF8)
        if not subscription or not chosen or not key:
            return

        def read() -> float | None:
            taken = sample(subscription, chosen, None)
            if not taken:
                return None
            try:
                items = value_of(taken, key)
                for at in range(count_of(items) if items else 0):
                    channel = item_at(items, at)
                    if spelled(name_of(channel)) == GPU_CHANNEL:
                        unit = JOULES.get(spelled(unit_of(channel)))
                        return None if unit is None else count_in(channel, 0) * unit
                return None
            finally:
                release(taken)

        self._read = read

    def joules(self) -> float | None:
        return self._read() if self._read is not None else None
