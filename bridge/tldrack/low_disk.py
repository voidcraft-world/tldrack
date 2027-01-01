"""One phone push when this machine's disk runs low, before something fails on it.

The DEVICES rows show a low disk to whoever is looking at the rack (`ui/src/engine/terminal/device-readout.ts`).
This is for when nobody is: the notifier's own timer reads the free space, one `statvfs` a tick.

- **An edge, not a level.** One push as the free space falls under the floor, and one more, at high priority, under
  `URGENT_SHARE` of it. Neither comes again until the space is back over `REARM_SHARE` of the floor, so a build that
  writes and deletes around the line is one push.
- **What was said outlives a restart** (`low-disk.json`). A bridge restarts many times a day, and a low disk stays low.
- **A push that failed is tried again**, `RETRY_SECONDS` later. Only one that was sent is remembered.
- **The floor** is `low_disk_gb` in `notify.json`: 50 GB, or a tenth of a disk smaller than 500 GB. `0` turns it off.

A message holds two sizes and nothing else: no path, no machine name.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Literal, NamedTuple

from tldrack import paths
from tldrack.atomic_store import atomic_write
from tldrack.sinks import PRIORITY_DEFAULT, PRIORITY_HIGH

GB = 1000**3
DEFAULT_FLOOR_GB = 50
DEFAULT_FLOOR_SHARE = 0.1
URGENT_SHARE = 0.3
REARM_SHARE = 1.2
RETRY_SECONDS = 1800.0
LOW_DISK_FILE = "low-disk.json"

Level = Literal["ok", "low", "urgent"]
RANK: dict[Level, int] = {"ok": 0, "low": 1, "urgent": 2}


class Space(NamedTuple):
    total: int
    free: int


def read_space() -> Space:
    """The volume that holds the home directory: where worktrees, caches and the rack's own data grow."""
    usage = shutil.disk_usage(Path.home())
    return Space(usage.total, usage.free)


def parse_floor_gb(raw: object) -> float | None:
    """`low_disk_gb` as written: a number of GB, 0 for off. None, the default floor, for anything else."""
    return float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) and 0 <= raw < 1e6 else None


def floor_bytes(total: int, floor_gb: float | None) -> float:
    return min(DEFAULT_FLOOR_GB * GB, total * DEFAULT_FLOOR_SHARE) if floor_gb is None else floor_gb * GB


def level_of(free: int, floor: float, said: Level) -> Level:
    """How low the disk is, given what was last said: a level is left only once the space is well clear of it."""
    if free < floor * URGENT_SHARE:
        return "urgent"
    if free < floor:
        return "urgent" if said == "urgent" and free < floor * URGENT_SHARE * REARM_SHARE else "low"
    return "low" if said != "ok" and free < floor * REARM_SHARE else "ok"


class LowDiskWatch:
    """What was last said about the disk, and whether there is something new to say."""

    def __init__(self, path: Path | None = None, read: Callable[[], Space] = read_space) -> None:
        self._path = path or paths.state_file(LOW_DISK_FILE)
        self._read = read
        self._said = self._load()
        self._retry_at = 0.0

    def tick(self, now: float, floor_gb: float | None, send: Callable[[str, str, int], bool]) -> bool:
        """One look. True when a push went out. `send` takes a title, a body and a priority."""
        try:
            space = self._read()
        except OSError:
            return False
        level = level_of(space.free, floor_bytes(space.total, floor_gb), self._said)
        if RANK[level] <= RANK[self._said]:
            self._remember(level)
            return False
        if now < self._retry_at:
            return False
        title = (
            f"Disk almost full · {space.free / GB:.0f} GB left"
            if level == "urgent"
            else f"Disk low · {space.free / GB:.0f} GB left"
        )
        if not send(title, f"of {space.total / GB:.0f} GB", PRIORITY_HIGH if level == "urgent" else PRIORITY_DEFAULT):
            self._retry_at = now + RETRY_SECONDS
            return False
        self._retry_at = 0.0
        self._remember(level)
        return True

    def _remember(self, level: Level) -> None:
        if level != self._said:
            self._said = level
            atomic_write(self._path, json.dumps({"said": level}) + "\n", "low-disk state")

    def _load(self) -> Level:
        try:
            said = json.loads(self._path.read_text())["said"]
        except (OSError, ValueError, KeyError, TypeError):
            return "ok"
        return said if said in RANK else "ok"
