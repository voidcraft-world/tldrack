"""This Mac's GPU, read in-process from the I/O Registry: ctypes into IOKit and CoreFoundation.

Every graphics accelerator publishes a `PerformanceStatistics` dictionary on its IOAccelerator
entry; `ioreg -c IOAccelerator` prints the same one. Reading it is a registry lookup, tens of
microseconds, so it rides the 2 s sample like the CPU and memory calls beside it (`mac.py` says
why nothing here forks). What the two numbers mean: probe.py.

A Mac without the frameworks, without an accelerator, or with a driver that publishes other
names reads as "no GPU" (None): the row then draws no GPU readout, never a zero.
"""

from __future__ import annotations

import ctypes

from devices_plugin.iokit import IO_MAIN_PORT_DEFAULT, KERN_SUCCESS, Frameworks, frameworks, io_object_t
from devices_plugin.probe import Gpu

ACCELERATOR_CLASS = b"IOAccelerator"
STATISTICS_KEY = b"PerformanceStatistics"
UTILIZATION_KEY = b"Device Utilization %"
MEMORY_KEY = b"In use system memory"


def accelerators(fw: Frameworks) -> list[tuple[int | None, int | None]]:
    """`(utilisation %, bytes in use)` of every accelerator that publishes statistics."""
    iterator = io_object_t(0)
    # The matching dictionary is consumed by the call: it is never released here.
    matching = fw.iokit.IOServiceMatching(ACCELERATOR_CLASS)
    if fw.iokit.IOServiceGetMatchingServices(IO_MAIN_PORT_DEFAULT, matching, ctypes.byref(iterator)) != KERN_SUCCESS:
        return []
    found: list[tuple[int | None, int | None]] = []
    try:
        while entry := fw.iokit.IOIteratorNext(iterator.value):
            try:
                statistics = fw.iokit.IORegistryEntryCreateCFProperty(entry, fw.string(STATISTICS_KEY), None, 0)
                if not statistics:
                    continue
                try:
                    if fw.cf.CFGetTypeID(statistics) == fw.dictionary_type:
                        pct, used = (fw.dictionary_value(statistics, key) for key in (UTILIZATION_KEY, MEMORY_KEY))
                        found.append((_int(pct), _int(used)))
                finally:
                    fw.cf.CFRelease(statistics)
            finally:
                fw.iokit.IOObjectRelease(entry)
    finally:
        fw.iokit.IOObjectRelease(iterator.value)
    return found


def _int(value: int | bool | None) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def fold(accelerators: list[tuple[int | None, int | None]]) -> Gpu | None:
    """Several accelerators as one readout: the busiest one's utilisation, their memory summed (probe.py)."""
    pcts = [pct for pct, _used in accelerators if pct is not None]
    if not pcts:
        return None
    used = [used for _pct, used in accelerators if used is not None]
    return Gpu(pct=float(min(max(0, *pcts), 100)), mem_used=sum(used) if used else None)


def read_gpu() -> Gpu | None:
    """One sample of this Mac's GPU, or None when it reports none."""
    fw = frameworks()
    return fold(accelerators(fw)) if fw is not None else None
