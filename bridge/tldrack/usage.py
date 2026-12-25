"""Account-level Claude usage-limit store (the /usage screen data).

Claude Code's statusLine command receives JSON on stdin whose `rate_limits`
carries the 5-hour and weekly windows shown by /usage (Max subscribers only).
statusline.py forwards that raw JSON to POST /usage; this module validates it
and keeps the latest report so /snapshot can expose it to every client.

Account-level, not per-session: the windows are the same for every session on
one ACCOUNT, so within an account the latest report wins. Across accounts it
must not — two Claude accounts (a second one pinned by `CLAUDE_CONFIG_DIR`)
reporting into one slot made every reader flip between them on each statusline
refresh. Reports are therefore keyed by launch profile (profiles.py), resolved
from the statusline payload's `transcript_path`; an unresolvable report keeps
the `None` slot, which is exactly the single slot this store used to be.

── WHY THE PER-ACCOUNT SLOTS PERSIST ───────────────────────────────────────
A report arrives only while a session ON THAT ACCOUNT renders its status line.
The account you most need a reading for is the one you have stopped using
because it is spent — so in memory, its 100% vanished on every bridge restart
and never came back, and the rack's LAUNCH chip showed nothing for exactly the
account it should have warned about. So attributed slots are written to disk
(`usage-limits.json`, beside `session-models.json`) and reloaded at start.

Two rules keep a persisted reading honest:
- **A window past its `resets_at` is dropped on read.** After the reset the
  old percentage describes a window that no longer exists; "unknown" is true,
  "100%" would be a lie. Applied to live slots too — a long-running bridge
  outlives resets just as a restarted one does.
- **`age_seconds` is wall-clock**, from when the WINDOWS last changed. The file
  is written only on a change (the status line refreshes every few seconds),
  so a reloaded age can only overstate how old the reading is, never understate.
The unattributed `None` slot stays in memory: it names no account to keep.

── THE LATEST REPORT IS NOT THE NEWEST READING ─────────────────────────────
Each pane posts the windows of its own last response, so an idle one brings back
an old, lower percentage, and it lands as the latest with a fresh age. That is
harmless on a chip and not where money hangs on it. `highest` is for that: per
account, the most a window was seen used, since inside one window usage only
rises. Its age restarts when a report raises something, which no old one can.

A plan in steady use can stay at one percentage for hours, though, so a report that
only REPEATS the reading makes it young too, when it is known to be new: its
conversation has spent since the bridge last heard from it, so it carries the windows
of a response made after that (`SessionCostStore.risen_since`). The age then runs from
that last word, the earliest the response can be. An idle pane spends nothing, so it
still confirms nothing.

A window that says no `resets_at` is left out: nothing tells it from the next. Kept in
the same file, so another process (`scripts/review_trial.py`) reads it.
"""

from __future__ import annotations

import math
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from collections.abc import Callable

from tldrack import paths
from tldrack.profile_state import profile_entries, serialize_profiles
from tldrack.session_state_file import SessionStateFile

USAGE_WINDOWS = ("five_hour", "seven_day")

USAGE_FILE_VERSION = 1

USAGE_FILE = "usage-limits.json"

_SAME_WINDOW_SECONDS = 60.0

#: How much older than the real one the kept file's confirmed reading may be. A session at work confirms one every few
#: seconds, and the file is not written that often.
CONFIRMED_WRITE_SECONDS = 300.0


def resolve_usage_path() -> Path:
    env_path = os.environ.get("TLDRACK_USAGE_PATH")
    return Path(env_path) if env_path else paths.state_file(USAGE_FILE)


def _parse_resets_at(value: object, window: str) -> float:
    """`resets_at` as epoch seconds. Claude Code has shipped it as a number;
    accept an ISO-8601 string too so a format change doesn't silently drop
    every report. Anything else fails loud."""
    if isinstance(value, bool):
        raise ValueError(f"{window}.resets_at must be a timestamp, not a bool")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError as err:
            raise ValueError(f"{window}.resets_at is not a timestamp") from err
    raise ValueError(f"{window}.resets_at must be a timestamp")


def parse_usage_limits(payload: dict) -> dict:
    """Validated subset of a statusline payload's `rate_limits`.

    Absent `rate_limits` / absent windows are fine (non-subscriber, partial
    data) → {} / partial dict. A window that IS present must be well-formed —
    malformed shapes raise ValueError so garbage is never stored (fail loud,
    like hook_state's narrow matching). Kept per window: used_percentage,
    resets_at (when present).
    """
    rate_limits = payload.get("rate_limits")
    if rate_limits is None:
        return {}
    if not isinstance(rate_limits, dict):
        raise ValueError("rate_limits must be an object")
    windows: dict[str, dict] = {}
    for name in USAGE_WINDOWS:
        window = rate_limits.get(name)
        if window is None:
            continue
        if not isinstance(window, dict):
            raise ValueError(f"{name} must be an object")
        used = window.get("used_percentage")
        if not isinstance(used, (int, float)) or isinstance(used, bool):
            raise ValueError(f"{name}.used_percentage must be a number")
        entry: dict[str, float] = {"used_percentage": float(used)}
        resets_at = window.get("resets_at")
        if resets_at is not None:
            entry["resets_at"] = _parse_resets_at(resets_at, name)
        windows[name] = entry
    return windows


def parse_usage_file(text: str) -> dict[str, dict]:
    """usage-limits.json → `{profile id: {"windows": …, "at": epoch}}`.

    The envelope failing raises (the caller warns and ignores the file); one
    malformed ACCOUNT is dropped alone, through the same `parse_usage_limits`
    that judges a live report, so the file can never hold a shape POST /usage
    would refuse.
    """
    parsed: dict[str, dict] = {}
    for profile, entry in profile_entries(text):
        at = entry.get("at")
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            continue
        try:
            windows = parse_usage_limits({"rate_limits": entry.get("windows")})
        except ValueError:
            continue
        if windows:
            parsed[profile] = {"windows": windows, "at": float(at), "highest": _parse_highest(entry, windows, float(at))}
    return parsed


def _parse_highest(entry: dict, windows: dict[str, dict], at: float) -> dict:
    """An account's kept `highest`. Of a file from before there was one, or a malformed one: its latest report."""
    kept = entry.get("highest")
    try:
        if isinstance(kept, dict) and type(kept.get("at")) in (int, float):
            return _raised(None, parse_usage_limits({"rate_limits": kept.get("windows")}), float(kept["at"]))
    except ValueError:
        pass
    return _raised(None, windows, at)


def _raised(highest: dict | None, windows: dict[str, dict], now: float) -> dict:
    """`highest` with what `windows` adds to it. The same object when that is nothing."""
    kept: dict[str, dict] = dict(highest["windows"]) if highest is not None else {}
    rose = highest is None
    for name, entry in windows.items():
        resets_at, before = entry.get("resets_at"), kept.get(name)
        if resets_at is None or not math.isfinite(entry["used_percentage"]) or resets_at <= now:
            continue
        if before is not None:
            # The same window can be given a second or so apart. A reset is hours away.
            moved = resets_at - before["resets_at"]
            older = moved < -_SAME_WINDOW_SECONDS
            if older or (moved <= _SAME_WINDOW_SECONDS and entry["used_percentage"] <= before["used_percentage"]):
                continue
        kept[name] = entry.copy()
        rose = True
    return {"windows": kept, "at": now} if rose or highest is None else highest


def _confirmed(highest: dict, windows: dict[str, dict], since: float, now: float) -> dict:
    """`highest` as young as `since`, when a report made after it says the same of every window that still runs. The same
    object when it does not: a lower number is another response's, and a window left out is not confirmed."""
    running = {name: entry for name, entry in highest["windows"].items() if entry["resets_at"] > now}
    if not running or since <= highest["at"]:
        return highest
    for name, kept in running.items():
        said = windows.get(name)
        if said is None or said["used_percentage"] != kept["used_percentage"]:
            return highest
        if abs(said.get("resets_at", math.inf) - kept["resets_at"]) > _SAME_WINDOW_SECONDS:
            return highest
    return {**highest, "at": since}


def serialize_usage_file(profiles: dict[str, dict]) -> str:
    return serialize_profiles(profiles, USAGE_FILE_VERSION)


class _UsageFile(SessionStateFile[dict]):
    """The persisted per-account slots. The file, lock and tolerant load are
    owned by `session_state_file.py` — see the note there."""

    def __init__(self, path: Path) -> None:
        super().__init__(
            path,
            parse=parse_usage_file,
            serialize=serialize_usage_file,
            noun="usage reading",
            plural="usage readings",
            file_stem="usage-limits",
        )

    def entries(self) -> dict[str, dict]:
        with self._lock:
            return dict(self._entries)

    def highest_at(self, profile: str) -> float:
        """When the kept `highest` is of; -inf before there is one."""
        with self._lock:
            entry = self._entries.get(profile)
            return entry["highest"]["at"] if entry is not None else -math.inf

    def put(self, profile: str, entry: dict) -> None:
        with self._lock:
            self._entries[profile] = entry
            self._persist_locked()


class UsageLimitsStore:
    """Latest usage-limit report per account (launch profile id, or None).

    With a `path`, attributed slots survive a restart (the header owns why);
    without one — tests, a handler built without a store — it is memory only.
    """

    def __init__(self, path: Path | None = None, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._file = _UsageFile(path) if path is not None else None
        self._lock = threading.Lock()
        self._slots: dict[str | None, tuple[dict[str, dict], float]] = {}
        self._highest: dict[str, dict] = {}
        if self._file is not None:
            for profile, entry in self._file.entries().items():
                self._slots[profile] = (entry["windows"], entry["at"])
                self._highest[profile] = entry["highest"]

    def set(self, windows: dict, profile: str | None = None, *, answered_since: float | None = None) -> None:
        """Keep one report. `answered_since`: it is of a response made after this time; None when that is not known."""
        copy = {name: entry.copy() for name, entry in windows.items()}
        now = self._clock()
        with self._lock:
            previous = self._slots.get(profile)
            changed = previous is None or previous[0] != copy
            # An unchanged reading keeps its timestamp: age = since it last MOVED.
            self._slots[profile] = (copy, now if changed else previous[1])
            highest = None
            if profile is not None:
                highest = _raised(self._highest.get(profile), copy, now)
                if answered_since is not None:
                    highest = _confirmed(highest, copy, min(answered_since, now), now)
                self._highest[profile] = highest
            at = self._slots[profile][1]
        if profile is None or highest is None or self._file is None:
            return
        # What raises `highest` differs from the latest report, or is the first: a change either way.
        if changed or highest["at"] - self._file.highest_at(profile) >= CONFIRMED_WRITE_SECONDS:
            self._file.put(profile, {"windows": copy, "at": at, "highest": highest})

    def _view(self, slot: tuple[dict[str, dict], float]) -> dict | None:
        windows, at = slot
        now = self._clock()
        live = {
            name: entry.copy()
            for name, entry in windows.items()
            if not (isinstance(entry.get("resets_at"), (int, float)) and entry["resets_at"] <= now)
        }
        if not live:
            return None
        live["age_seconds"] = round(max(0.0, now - at), 1)
        return live

    def get(self, profile: str | None = None) -> dict | None:
        """{five_hour?, seven_day?, age_seconds} copy for ONE account, or None
        before its first report (or once every window it had has reset).
        age_seconds lets clients grey out a stale bar."""
        with self._lock:
            slot = self._slots.get(profile)
        return self._view(slot) if slot is not None else None

    def highest(self, profile: str) -> dict | None:
        """As `get`, of the most each window was seen used: the header owns why, and what its age means."""
        with self._lock:
            highest = self._highest.get(profile)
        return self._view((highest["windows"], highest["at"])) if highest is not None else None

    def get_preferred(self, profile: str | None) -> dict | None:
        """The legacy single-slot answer (`usage_limits` on /snapshot): this
        account's report when it has one, else the most recent of any.

        Preferring ONE account is what stops the old readers — the 3D usage
        bar, a native client — flipping between accounts; falling back to the
        latest keeps them showing something on a machine whose default
        account is simply idle.
        """
        with self._lock:
            slot = self._slots.get(profile)
            if slot is None and self._slots:
                slot = max(self._slots.values(), key=lambda pair: pair[1])
        return self._view(slot) if slot is not None else None

    def by_profile(self) -> dict[str, dict]:
        """`{profile id: view}` for every attributed account with a live window."""
        with self._lock:
            slots = [(key, slot) for key, slot in self._slots.items() if key is not None]
        views = ((key, self._view(slot)) for key, slot in slots)
        return {key: view for key, view in views if view is not None}
