"""How full a device's disk is: which volume, what "free" means, and how a `df` row reads.

A disk is one part of each device's slow vitals check, beside its battery and temperature: when a
check runs and what it costs is owned by vitals.py — see the note there.

── WHICH DISK, AND WHAT "FREE" IS ────────────────────────────────────────────
The volume that holds the home directory: where worktrees, caches and the rack's own data grow.
`free` is what an unprivileged process can still write (`statvfs`'s `f_bavail`, `df`'s
"Available"), and `total − free` is everything it cannot, whoever holds it: another APFS volume
in the same container, a filesystem's root reserve. On macOS this is `df`'s number; Finder's
"available" reads higher, because it counts purgeable space the system may give back.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

#: `<1024-blocks> <used> <available> <capacity>%` of a `df -P` row, wherever they sit in it.
DF_ROW_RE = re.compile(r"\s(\d+)\s+(\d+)\s+(\d+)\s+\d+%(?:\s|$)")


@dataclass(frozen=True)
class DiskReading:
    """One volume, in bytes (module header: which volume, and what free is)."""

    total: int
    free: int


def read_local_disk(path: Path | None = None) -> DiskReading:
    """This machine's home volume, from one `statvfs` call. Raises OSError when it cannot be read."""
    stats = os.statvfs(path or Path.home())
    return DiskReading(total=stats.f_blocks * stats.f_frsize, free=stats.f_bavail * stats.f_frsize)


def parse_df(text: str | None) -> DiskReading | None:
    """`df -Pk <path>`: `<filesystem> <1024-blocks> <used> <available> <capacity>% <mount>`.

    Read by its run of numbers, so a filesystem or mount name with spaces in it shifts nothing.
    The last row that reads wins (the header is not one). None when none does.
    """
    for line in reversed((text or "").splitlines()):
        match = DF_ROW_RE.search(line)
        if match:
            blocks, available = int(match.group(1)), int(match.group(3))
            if 0 < blocks >= available:
                return DiskReading(total=blocks * 1024, free=available * 1024)
    return None


def used_pct(reading: DiskReading) -> float | None:
    return round((reading.total - reading.free) * 100 / reading.total, 1) if reading.total > 0 else None
