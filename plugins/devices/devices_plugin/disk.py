"""How full each device's disk is: one slow check per device, apart from the samplers.

── WHY IT IS NOT A SAMPLE ────────────────────────────────────────────────────
CPU and memory move by the second, and are sampled only while the DEVICES section is open
(sampler.py). A disk fills over hours, and the day it matters is the day nobody has the section
open. So the check keeps a clock of its own, and the rack can read it through a route that
touches no sampler (`plugin.py`, `/disk`): a closed section still learns that a disk is full.

── WHAT A CHECK COSTS, AND WHEN ONE RUNS ─────────────────────────────────────
A check runs only when a GET asks for a reading newer than the one held, and the asker says how
new: `OPEN_SECONDS` from `/state` (somebody is looking at the rows, and wants to see a cleanup
land), `IDLE_SECONDS` from `/disk` (the section is closed). No GET, no check: a bridge with no
rack page open asks nothing of anyone.

This machine is one `statvfs` call, made in the GET. A compute host is one `ssh … df`, on a
thread of its own, so a GET never waits on a sleeping laptop. A one-shot, not a line on the
host's sample stream: that stream exists only while the section is open, and a `df` that hangs on
a dead mount would stall the CPU and memory readout with it. A one-shot ends by itself, in
`CHECK_TIMEOUT_SECONDS` at the latest, so there is nothing to stop when the plugin closes.

── WHICH DISK, AND WHAT "FREE" IS ────────────────────────────────────────────
The volume that holds the home directory: where worktrees, caches and the rack's own data grow.
`free` is what an unprivileged process can still write (`statvfs`'s `f_bavail`, `df`'s
"Available"), and `total − free` is everything it cannot, whoever holds it: another APFS volume
in the same container, a filesystem's root reserve. On macOS this is `df`'s number; Finder's
"available" reads higher, because it counts purgeable space the system may give back.

── A FAILED CHECK KEEPS THE LAST READING ─────────────────────────────────────
A host that is asleep, or whose ssh stalls, costs no reading: the last one stays with its age,
`error` says why the newest check failed, and it is tried again after `RETRY_SECONDS` at the
most. A machine that stopped answering because its disk filled still says so.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

#: How old a reading may be while the section is open. A minute: a cleanup shows before the
#: operator stops watching, for one short ssh a host a minute.
OPEN_SECONDS = 60.0
#: How old a reading may be while only `/disk` is read (the section is closed).
IDLE_SECONDS = 3600.0
#: This machine's reading is a kernel call, so it is never older than this while anybody asks.
LOCAL_SECONDS = 10.0
#: A failed check is tried again this soon, whatever the asker allows.
RETRY_SECONDS = 300.0
#: The longest a one-shot may take. ssh can stall in its key exchange with no error and no
#: timeout of its own (sampler.py, `FIRST_SAMPLE_SECONDS`).
CHECK_TIMEOUT_SECONDS = 30.0
ERROR_MAX = 200

#: What a host runs. POSIX output (`-P`: one row, never wrapped) in KiB, of the home's volume.
REMOTE_COMMAND = 'df -Pk -- "$HOME"'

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


def df_argv(alias: str, options: tuple[str, ...], ssh: str = "ssh") -> list[str]:
    """The one-shot's argv. The alias rule is the stream's: owned by sampler.py (`ssh_argv`) — see the note there."""
    return [ssh, *options, "--", alias, "sh", "-c", shlex.quote(REMOTE_COMMAND)]


def run_one_shot(argv: list[str], timeout: float = CHECK_TIMEOUT_SECONDS) -> str:
    """`argv`'s stdout. Raises SubprocessError on a non-zero exit, with its last stderr line, and
    when it has not ended after `timeout` (`subprocess.run` kills it then)."""
    try:
        # stdin=DEVNULL and a session of its own: owned by sampler.py (`_popen`) — see the note there.
        done = subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False, start_new_session=True
        )
    except subprocess.TimeoutExpired:
        raise subprocess.SubprocessError(f"no answer in {timeout:g} s: the connection stalled") from None
    if done.returncode != 0:
        lines = [line.strip() for line in done.stderr.splitlines() if line.strip()]
        raise subprocess.SubprocessError(lines[-1] if lines else f"{Path(argv[0]).name} exited ({done.returncode})")
    return done.stdout


@dataclass
class _Entry:
    """What is held for one device. `alias` None is this machine."""

    alias: str | None
    reading: DiskReading | None = None
    read_at: float | None = None
    tried_at: float | None = None
    error: str | None = None
    checking: bool = False


def _thread(name: str, work: Callable[[], None]) -> None:
    threading.Thread(target=work, name=f"devices-disk-{name}", daemon=True).start()


class DiskChecker:
    """The last disk reading of every device, and the checks that renew them (module header)."""

    def __init__(
        self,
        *,
        ssh_options: tuple[str, ...] = (),
        read_local: Callable[[], DiskReading] = read_local_disk,
        run: Callable[[list[str]], str] = run_one_shot,
        clock: Callable[[], float] = time.monotonic,
        spawn: Callable[[str, Callable[[], None]], None] = _thread,
    ) -> None:
        """Everything past `ssh_options` is a seam for tests: `run` returns a one-shot's stdout or
        raises, `spawn` runs a host's check off the caller's thread."""
        self._ssh_options = ssh_options
        self._read_local = read_local
        self._run = run
        self._clock = clock
        self._spawn = spawn
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._closed = False

    def want(self, name: str, alias: str | None, max_age: float) -> None:
        """Ask for `name`'s reading to be no older than `max_age` seconds, and return at once.

        `alias` None is this machine, read here. A host is read on a thread of its own. A check in
        flight, or one recent enough, makes this a no-op. A host re-pointed at another alias
        starts over: the old machine's disk is not the new one's.
        """
        with self._lock:
            entry = self._entries.get(name)
            if entry is None or entry.alias != alias:
                entry = self._entries[name] = _Entry(alias)
            now = self._clock()
            patience = max_age if entry.error is None else min(max_age, RETRY_SECONDS)
            if self._closed or entry.checking or (entry.tried_at is not None and now - entry.tried_at < patience):
                return
            entry.checking, entry.tried_at = True, now
        if alias is None:
            self._check(entry, self._read_local)
        else:
            argv = df_argv(alias, self._ssh_options)
            self._spawn(name, lambda: self._check(entry, lambda: parse_df(self._run(argv))))

    def _check(self, entry: _Entry, read: Callable[[], DiskReading | None]) -> None:
        reading, error = None, None
        try:
            reading = read()
            if reading is None:
                error = "df printed no row to read"
        except Exception as failure:  # noqa: BLE001 — a failed check costs one reading, never the GET or the thread
            error = (str(failure) or type(failure).__name__)[:ERROR_MAX]
        with self._lock:
            if reading is not None:
                entry.reading, entry.read_at = reading, self._clock()
            entry.error, entry.checking = error, False

    def snapshot(self, name: str) -> dict | None:
        """`{"total", "free", "age_s", "error"}`, bytes and seconds: the last reading, and why the
        newest check failed if it did. None until a check has ended."""
        with self._lock:
            entry = self._entries.get(name)
            if entry is None or (entry.reading is None and entry.error is None):
                return None
            reading = entry.reading
            return {
                "total": reading.total if reading else None,
                "free": reading.free if reading else None,
                "age_s": None if entry.read_at is None else round(self._clock() - entry.read_at, 1),
                "error": entry.error,
            }

    def keep(self, names: Iterable[str]) -> None:
        """Forget every device not named: a host removed from the file takes its reading with it."""
        kept = set(names)
        with self._lock:
            for name in [name for name in self._entries if name not in kept]:
                del self._entries[name]

    def close(self) -> None:
        """No check starts after this. One in flight ends by itself (module header)."""
        with self._lock:
            self._closed = True
