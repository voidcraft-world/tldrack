"""What TLDRack itself uses: its own model calls, and the CPU and memory of its processes.

The rack's sessions are the operator's work, and `session_costs.py` counts those. This store is the other
side: what the rack adds on top, so "is it worth running?" has a number. `GET /stats` serves both.

── A model call ────────────────────────────────────────────────────────────
One row per headless call the BRIDGE makes, from the few places that make one: `claude_cli.run_agent` (names,
the local-llm agents and Opus's votes beside Laya), `sandboxed_call.run_call` (reviews) and, through `ProfileRegistry.note_call`, the
plugins that run `headless_call` themselves (branch briefs, the coordinator's ranking). The caller names its
`feature`, a closed set here. A row holds counts, a profile id and a model id, and never any text. A call that ended
without a result is a row too, `ok` 0 and its usage unknown: it may have been charged. `list_usd` is the
list-price equivalent the CLI reports, not a charge: these calls run on a subscription (claude_cli.py).

NOT counted: a session TLDRack starts (a LEAD's worker, a lesson's reader). It is a session on the rack, and
its cost is with the other sessions. Nor a command the operator runs in a shell (`tldrack review prove`).

── The load ────────────────────────────────────────────────────────────────
Owned by `rack_load.py`, folded here into one row per hour and part, so ninety days is a few thousand rows.

── The sink ────────────────────────────────────────────────────────────────
`configure` names the store once, at a production start (`main.py` `start_status_server`), as `live_marks.py`
does its lease. Until then `note` does nothing, so no test and no CLI command writes to the operator's file.
A failed write is dropped: a statistic never costs anyone their answer.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from tldrack import paths

STATS_FILE = "rack-stats.sqlite"
KEEP_DAYS = 90
HOUR = 3600
DAY = 24 * HOUR
#: A longer range than this is served by the day: an hour is under a pixel wide there.
HOURLY_DAYS = 7
#: Who asked. A call that names none is `agents`: a program of the operator's, through local-llm.
FEATURES = ("names", "reviews", "lessons", "briefs", "ranking", "agents", "votes")
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    at REAL NOT NULL, day TEXT NOT NULL, feature TEXT NOT NULL, profile TEXT NOT NULL, model TEXT NOT NULL,
    ok INTEGER NOT NULL, input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, list_usd REAL, ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS calls_day ON calls(day);
CREATE TABLE IF NOT EXISTS load (
    hour INTEGER NOT NULL, part TEXT NOT NULL, cpu_s REAL NOT NULL, wall_s REAL NOT NULL,
    rss_sum INTEGER NOT NULL, rss_max INTEGER NOT NULL, samples INTEGER NOT NULL, PRIMARY KEY (hour, part)
);
"""


def resolve_stats_path() -> Path:
    return Path(os.environ.get("TLDRACK_STATS_PATH") or paths.state_file(STATS_FILE))


def day_of(at: float) -> str:
    """The operator's calendar day, as `session_costs.py` counts days."""
    return datetime.fromtimestamp(at).date().isoformat()


def first_day(days: int, now: float) -> str:
    """The first of the last `days` calendar days, today included."""
    return (datetime.fromtimestamp(now).date() - timedelta(days=days - 1)).isoformat()


@dataclass(frozen=True)
class ModelCall:
    feature: str
    profile: str
    model: str
    ok: bool
    input_tokens: int = 0
    output_tokens: int = 0
    list_usd: float | None = None
    ms: int = 0


@dataclass(frozen=True)
class PartLoad:
    """One part of the rack over one interval: the CPU seconds it used in `wall_s`, and its memory at the end of it."""

    part: str
    cpu_s: float
    wall_s: float
    rss_bytes: int
    processes: int


def _whole(value: object) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 2**53 else 0


def _table(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _usd(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e6 else None


def read_result(feature: str, profile: str, asked: str, result: object, init: object = None) -> ModelCall:
    """One call from the CLI's own `result` object (and its `init` event, when it streamed), or a failed call of
    unknown usage when there is none. Pure."""
    if not isinstance(result, dict):
        return ModelCall(feature, profile, asked, ok=False)
    used, by_model = _table(result.get("usage")), _table(result.get("modelUsage"))
    said = init.get("model") if isinstance(init, dict) else next(iter(by_model), None)
    # A model id can end in the client's own note of a longer context, in brackets.
    model = re.sub(r"\[[^\]]*\]$", "", said) if isinstance(said, str) else asked
    return ModelCall(
        feature,
        profile,
        model,
        ok=result.get("is_error") is not True,
        input_tokens=sum(
            _whole(used.get(key)) for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        ),
        output_tokens=_whole(used.get("output_tokens")),
        list_usd=_usd(result.get("total_cost_usd")),
        ms=_whole(result.get("duration_ms")),
    )


class RackStats:
    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time, enabled: Callable[[], bool] = lambda: True):
        self.path = path
        self.enabled = enabled
        self._clock = clock
        self._lock = threading.Lock()
        self._pruned_hour = 0

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """A fresh connection per operation: owned by rack_metrics.py — see the note there."""
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        db = sqlite3.connect(self.path, timeout=2)
        try:
            db.executescript(_SCHEMA)
            with db:
                yield db
        finally:
            db.close()

    def add_call(self, call: ModelCall) -> bool:
        if not self.enabled():
            return False
        if call.feature not in FEATURES:
            raise ValueError(f"unknown feature {call.feature!r}")
        now = self._clock()
        model = call.model if MODEL_RE.fullmatch(call.model) else "unknown"
        row = (
            now,
            day_of(now),
            call.feature,
            call.profile,
            model,
            int(call.ok),
            call.input_tokens,
            call.output_tokens,
            call.list_usd,
            call.ms,
        )
        with self._lock, self._db() as db:
            db.execute("INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
        return True

    def add_load(self, parts: list[PartLoad]) -> None:
        now = self._clock()
        hour = int(now // HOUR) * HOUR
        rows = [(hour, p.part, p.cpu_s, p.wall_s, p.rss_bytes, p.rss_bytes) for p in parts]
        with self._lock, self._db() as db:
            db.executemany(
                "INSERT INTO load VALUES (?, ?, ?, ?, ?, ?, 1) ON CONFLICT (hour, part) DO UPDATE SET"
                " cpu_s = cpu_s + excluded.cpu_s, wall_s = wall_s + excluded.wall_s, rss_sum = rss_sum + excluded.rss_sum,"
                " rss_max = max(rss_max, excluded.rss_max), samples = samples + 1",
                rows,
            )
            if hour != self._pruned_hour:
                db.execute("DELETE FROM load WHERE hour < ?", (now - KEEP_DAYS * DAY,))
                db.execute("DELETE FROM calls WHERE at < ?", (now - KEEP_DAYS * DAY,))
                self._pruned_hour = hour

    def calls(self, days: int) -> list[dict[str, Any]]:
        """Per day, feature, profile and model. `list_usd` sums what was reported, and is None when no call reported any."""
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT day, feature, profile, model, count(*) AS calls, sum(1 - ok) AS failed,"
                " sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens, sum(list_usd) AS list_usd, sum(ms) AS ms"
                " FROM calls WHERE day >= ? GROUP BY day, feature, profile, model ORDER BY day, feature, profile, model",
                (first_day(days, self._clock()),),
            ).fetchall()
        return [dict(row) for row in rows]

    def load(self, days: int) -> dict[str, Any]:
        """`{step, points}`: each part's mean CPU, in percent of one core, and its mean and highest memory, per hour or per
        calendar day (`HOURLY_DAYS`). `at` is the start of the step."""
        since = datetime.fromisoformat(first_day(days, self._clock())).timestamp()
        step = HOUR if days <= HOURLY_DAYS else DAY
        with self._db() as db:
            rows = db.execute(
                "SELECT hour, part, cpu_s, wall_s, rss_sum, rss_max, samples FROM load WHERE hour >= ? ORDER BY hour, part",
                (since,),
            ).fetchall()
        folded: dict[tuple[int, str], list[float]] = {}
        for hour, part, cpu_s, wall_s, rss_sum, rss_max, samples in rows:
            at = hour if step == HOUR else int(datetime.fromisoformat(day_of(hour)).timestamp())
            held = folded.setdefault((at, part), [0.0, 0.0, 0, 0, 0])
            for index, value in enumerate((cpu_s, wall_s, rss_sum)):
                held[index] += value
            held[3] = max(held[3], rss_max)
            held[4] += samples
        points = [
            {
                "at": at,
                "part": part,
                "cpu_percent": round(100 * cpu_s / wall_s, 2) if wall_s > 0 else None,
                "rss_bytes": int(rss_sum // samples),
                "rss_max_bytes": int(rss_max),
            }
            for (at, part), (cpu_s, wall_s, rss_sum, rss_max, samples) in sorted(folded.items())
        ]
        return {"step": step, "points": points}

    def since(self) -> float | None:
        """When the oldest thing still held was recorded, or None: what a page may call "all of it"."""
        with self._db() as db:
            found = [
                db.execute("SELECT min(at) FROM calls").fetchone()[0],
                db.execute("SELECT min(hour) FROM load").fetchone()[0],
            ]
        return min((at for at in found if at is not None), default=None)


# ── the sink ─────────────────────────────────────────────────────────────────

_store: list[RackStats | None] = [None]


def configure(store: RackStats | None) -> None:
    _store[0] = store


def note(call: ModelCall) -> None:
    """Record one call, when a store is configured. Never raises."""
    store = _store[0]
    if store is None:
        return
    try:
        store.add_call(call)
    except (sqlite3.Error, OSError, ValueError):
        pass  # module note: a statistic is dropped, never an answer


def note_json(feature: str, profile: str, asked: str, stdout: object) -> None:
    """Record one `--output-format json` call from what it printed (`ProfileRegistry.note_call`). Never raises."""
    try:
        result = json.loads(stdout) if isinstance(stdout, str) else None
    except (ValueError, RecursionError):
        result = None
    note(read_result(feature, profile, asked, result))


def note_used(feature: str, profile: str, asked: str, used: Mapping[str, Any] | None, *, ok: bool) -> None:
    """Record one sandboxed call from its own usage reading (`sandboxed_call._usage`). Never raises."""
    if used is None:
        note(ModelCall(feature, profile, asked, ok=False))
        return
    note(
        ModelCall(
            feature,
            profile,
            str(used.get("model") or asked),
            ok=ok,
            input_tokens=_whole(used.get("input_tokens")),
            output_tokens=_whole(used.get("output_tokens")),
            list_usd=_usd(used.get("list_usd")),
            ms=_whole(used.get("duration_ms")),
        )
    )
