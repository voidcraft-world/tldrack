"""A day of every device's vitals: what the office's graphs are drawn from, and how fast a battery moves.

── ONE POINT PER CHECK, NO SAMPLER OF ITS OWN ────────────────────────────────
A point is recorded by each vitals check (vitals.py), and only then: a minute apart while the
DEVICES section is open, five while it is closed, none while no rack page is open. So keeping a
history costs nothing the checks did not already spend, and a gap in a graph is time nobody was
looking. Points closer than `MIN_STEP_SECONDS` are not kept (this machine is read every few
seconds), and points older than `SPAN_SECONDS` are dropped.

── WHAT A POINT HOLDS ─────────────────────────────────────────────────────────
Wall-clock seconds, then `FIELDS`: CPU busy over the time since the previous point and memory used
as percentages, swap used in bytes, battery charge and disk used as percentages, the CPU's
temperature in °C; then whether a charger was connected. None is "not reported".

── A BATTERY'S RATE IS READ OFF ITS OWN POINTS ───────────────────────────────
`pct_per_h` is the slope of the charge over the trailing run of points that share one charger
state, up to `RATE_WINDOW_SECONDS` back, once that run spans `RATE_MIN_SECONDS`: a percent a
point is too coarse to call over less. Unplugging starts a new run, so a rate never averages
charging with draining.

── IT OUTLIVES A RESTART ──────────────────────────────────────────────────────
A bridge restarts on every update, and a graph that starts empty each time is a graph of the last
restart. The points are written to `devices-history.json` in the bridge's state directory (the
`TLDRACK_STATE_DIR` the bridge exports to its plugins), at most every `SAVE_SECONDS` and at close,
by an atomic replace. A missing or unreadable file is an empty history. With no state directory
nothing is written.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import astuple, dataclass
from pathlib import Path

FIELDS = ("cpu", "ram", "swap", "battery", "disk", "temp")
SPAN_SECONDS = 86_400.0
MIN_STEP_SECONDS = 50.0
#: A day at the open section's cadence, with room: a cap, so a wrong clock cannot grow it without end.
MAX_POINTS = 2_000
RATE_WINDOW_SECONDS = 3_600.0
RATE_MIN_SECONDS = 600.0
SAVE_SECONDS = 600.0
FILE_NAME = "devices-history.json"
FILE_VERSION = 1
STATE_DIR_ENV = "TLDRACK_STATE_DIR"
#: The most buckets a reader may ask for, and the fewest.
MAX_BUCKETS, MIN_BUCKETS = 288, 12


@dataclass(frozen=True)
class Point:
    t: float
    cpu: float | None = None
    ram: float | None = None
    swap: float | None = None
    battery: float | None = None
    disk: float | None = None
    temp: float | None = None
    ac: bool | None = None


def default_path() -> Path | None:
    """The bridge's state directory's file, or None outside a bridge (module header)."""
    root = os.environ.get(STATE_DIR_ENV)
    return Path(root) / FILE_NAME if root else None


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _point(raw: object) -> Point | None:
    """A stored point, read as untrusted: the file is ours, but a disk or a hand can break it."""
    if not isinstance(raw, list) or len(raw) != len(FIELDS) + 2:
        return None
    t = _finite(raw[0])
    if t is None:
        return None
    cpu, ram, swap, battery, disk, temp = (_finite(value) for value in raw[1:-1])
    ac = raw[-1] if isinstance(raw[-1], bool) else None
    return Point(t, cpu=cpu, ram=ram, swap=swap, battery=battery, disk=disk, temp=temp, ac=ac)


class History:
    """Every device's points by name, and which alias they were read from (module header)."""

    def __init__(self, path: Path | None = None, *, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._points: dict[str, list[Point]] = {}
        self._aliases: dict[str, str | None] = {}
        self._dirty = False
        self._saved_at = clock()
        self._load()

    # -- writing --------------------------------------------------------------------------------
    def record(self, name: str, alias: str | None, point: Point) -> bool:
        """Keep `point` unless the last one is under `MIN_STEP_SECONDS` old. A device re-pointed at
        another alias starts over: the old machine's day is not the new one's."""
        with self._lock:
            if self._aliases.get(name, alias) != alias:
                self._points.pop(name, None)
            self._aliases[name] = alias
            points = self._points.setdefault(name, [])
            if points and point.t - points[-1].t < MIN_STEP_SECONDS:
                return False
            points.append(point)
            cutoff = point.t - SPAN_SECONDS
            while points and (points[0].t < cutoff or len(points) > MAX_POINTS):
                points.pop(0)
            self._dirty = True
        self.save()
        return True

    def save(self, *, force: bool = False) -> None:
        """Write the file when something changed and `SAVE_SECONDS` have passed, or now with `force`."""
        if self._path is None:
            return
        with self._lock:
            now = self._clock()
            if not self._dirty or (not force and now - self._saved_at < SAVE_SECONDS):
                return
            body = {
                "version": FILE_VERSION,
                "devices": {
                    name: {"alias": self._aliases.get(name), "points": [list(astuple(point)) for point in points]}
                    for name, points in self._points.items()
                },
            }
            self._dirty, self._saved_at = False, now
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            partial = self._path.with_name(f".{self._path.name}.{os.getpid()}.tmp")
            partial.write_text(json.dumps(body, separators=(",", ":")), encoding="utf-8")
            os.chmod(partial, 0o600)
            os.replace(partial, self._path)
        except OSError:
            with self._lock:
                self._dirty = True  # tried again on the next point

    def _load(self) -> None:
        if self._path is None:
            return
        try:
            body = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        devices = body.get("devices") if isinstance(body, dict) and body.get("version") == FILE_VERSION else None
        if not isinstance(devices, dict):
            return
        cutoff = self._clock() - SPAN_SECONDS
        for name, device in devices.items():
            if not isinstance(name, str) or not isinstance(device, dict) or not isinstance(device.get("points"), list):
                continue
            points = sorted(
                (point for point in map(_point, device["points"]) if point is not None and point.t >= cutoff), key=lambda p: p.t
            )
            alias = device.get("alias")
            self._points[name] = points[-MAX_POINTS:]
            self._aliases[name] = alias if isinstance(alias, str) else None

    # -- reading --------------------------------------------------------------------------------
    def last(self, name: str) -> Point | None:
        with self._lock:
            points = self._points.get(name)
            return points[-1] if points else None

    def battery_rate(self, name: str) -> float | None:
        """Percent an hour, positive while charging (module header); None until a run is long enough."""
        with self._lock:
            points = [point for point in self._points.get(name, []) if point.battery is not None]
        if len(points) < 2:
            return None
        newest = points[-1]
        run = [newest]
        for point in reversed(points[:-1]):
            if point.ac != newest.ac or newest.t - point.t > RATE_WINDOW_SECONDS:
                break
            run.append(point)
        oldest = run[-1]
        span = newest.t - oldest.t
        if span < RATE_MIN_SECONDS:
            return None
        return round((newest.battery - oldest.battery) * 3600 / span, 1)  # type: ignore[operator]

    def series(self, name: str, *, span_s: float, buckets: int, now: float | None = None) -> dict[str, list[float | None]]:
        """`FIELDS` as `buckets` equal slices of the last `span_s` seconds, oldest first: each the mean of
        the points in it, None where it holds none."""
        end = self._clock() if now is None else now
        with self._lock:
            points = list(self._points.get(name, []))
        return bucket_series(points, span_s=span_s, buckets=buckets, end=end)


def bucket_series(points: Iterable[Point], *, span_s: float, buckets: int, end: float) -> dict[str, list[float | None]]:
    """Average each reported field independently across equal time slices, oldest first."""
    step = span_s / buckets
    start = end - span_s
    sums = {field: [0.0] * buckets for field in FIELDS}
    counts = {field: [0] * buckets for field in FIELDS}
    for point in points:
        # A point stamped at `end` itself closes the last bucket rather than opening one past it.
        index = min(math.floor((point.t - start) / step), buckets - 1) if point.t <= end else buckets
        if not 0 <= index < buckets:
            continue
        for field in FIELDS:
            value = getattr(point, field)
            if value is not None:
                sums[field][index] += value
                counts[field][index] += 1
    out: dict[str, list[float | None]] = {}
    for field in FIELDS:
        digits = 0 if field == "swap" else 1
        out[field] = [
            round(total / count, digits) if count else None for total, count in zip(sums[field], counts[field], strict=True)
        ]
    return out
