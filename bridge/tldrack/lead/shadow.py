"""Observe an ordinary merge wake without changing what the lead sees or deciding anything for it.

One sample is the waking news behind a wait handoff or a pane's status read, not one per PR. A
wait's cursor covers that whole batch for measurement alone. Status can then attach its rendered
byte count without counting the wake twice. A second wake, a re-arm, stopping, ending the run or
a bridge restart retires an unanswered choice. Only the first successful deliberate lead action
counts: a read, a worker, an automatic batch or a refusal is never evidence of agreement.

Only aggregate integers live on disk. The denominator includes every proposal, even across a lost
turn: no_action is the residual after matches, different actions and pending choices. Timing is the
elapsed interval to the completed action, including whatever else the lead did in the meantime.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from tldrack.lead import advance
from tldrack.lead.runs import LeadError, LeadRuns

ACTIONS = frozenset(
    {"step", "spawn", "tell", "drop", "escalate", "close", "merge", "abandon", "nudge", "cap", "base", "hold", "resume"}
)


@dataclass
class Choice:
    verb: str
    step: str
    started: float
    status_bytes: int = 0


@dataclass
class Trial:
    through: int
    choice: Choice | None = None


class LeadShadow:
    def __init__(self, runs: LeadRuns, monotonic: Callable[[], float]) -> None:
        self.runs = runs
        self._now = monotonic
        self._lock = threading.Lock()
        self._active: dict[str, Trial] = {}
        self._errors = 0

    def start(self, run_id: str) -> None:
        with self._lock:
            if run_id not in self._active:
                last = self.runs.history(run_id, limit=1)
                self._active[run_id] = Trial(last[0]["id"] if last else 0)

    def stop(self, run_id: str) -> None:
        with self._lock:
            self._active.pop(run_id, None)

    def active(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._active

    def _add(self, counts: Mapping[str, int]) -> bool:
        try:
            with self.runs.db.write() as conn:
                conn.executemany(
                    "INSERT INTO lead_shadow_counts(metric, value) VALUES (?, ?) "
                    "ON CONFLICT(metric) DO UPDATE SET value = value + excluded.value",
                    counts.items(),
                )
        except sqlite3.Error:
            # The primary operation already succeeded. Never tell the lead to retry it for a metric.
            self._errors += 1
            return False
        return True

    def _observe(self, trial: Trial, run: Mapping, news: Sequence[Mapping], view: Mapping) -> str | None:
        """Called under the lock. No writes here: status still owns its transaction."""
        fresh = [e for e in news if e["id"] > trial.through]
        if not fresh:
            return None
        trial.through = max(e["id"] for e in fresh)
        trial.choice = None
        if not any(e["kind"] == "merged" for e in fresh):
            return None
        preview = advance.preview(run, view, news)
        if not preview["actions"]:
            return "stop." + preview["stop_code"]
        first = preview["actions"][0]
        trial.choice = Choice(first["verb"], first["step"], self._now())
        return "eligible"

    def _count(self, trial: Trial, metric: str | None) -> None:
        if metric and not self._add({metric: 1}):
            trial.choice = None

    def handoff(self, run: Mapping, view: Callable[[], Mapping]) -> None:
        """The normal wait is about to return a merge, before any acknowledgement."""
        try:
            # The view may inspect a worktree. No lock or database transaction spans that check.
            snapshot = view()
            news = self.runs.unwoken(run["id"])
        except (LeadError, OSError, sqlite3.Error):
            with self._lock:
                self._errors += 1
            return
        with self._lock:
            trial = self._active.get(run["id"])
            if trial:
                self._count(trial, self._observe(trial, run, news, snapshot))

    def take_for_status(self, run: Mapping, view: Mapping) -> tuple[list[dict], Choice | None]:
        """A pane may never use a background wait. Include events a typed wake already covered."""
        run_id = run["id"]
        if not self.active(run_id):
            return self.runs.take_undelivered(run_id), None
        with self._lock:
            trial = self._active.get(run_id)
            if trial is None:
                return self.runs.take_undelivered(run_id), None
            metric = None

            def before(events: list[dict]) -> None:
                nonlocal metric
                metric = self._observe(trial, run, [e for e in events if e["wakes"]], view)

            events = self.runs.take_undelivered(run_id, before=before)
            self._count(trial, metric)
            return events, trial.choice

    def rearm(self, run_id: str) -> None:
        with self._lock:
            if trial := self._active.get(run_id):
                trial.choice = None

    def accepted(self, run_id: str, verb: str, payload: Mapping) -> None:
        if verb not in ACTIONS and not (verb == "scope" and payload.get("ask")):
            return
        with self._lock:
            trial = self._active.get(run_id)
            if not trial or not trial.choice:
                return
            choice, trial.choice = trial.choice, None
            override = any(payload.get(key) for key in ("follow_up", "respawn", "open_pr"))
            if override or (verb, payload.get("step")) != (choice.verb, choice.step):
                self._add({"diverged": 1})
                return
            self._add(
                {
                    "matched": 1,
                    "matched_status_bytes": choice.status_bytes,
                    "matched_elapsed_ms": max(0, round((self._now() - choice.started) * 1000)),
                }
            )

    def report(self, run_id: str | None) -> dict:
        with self._lock, self.runs.db.read() as conn:
            counts = dict(conn.execute("SELECT metric, value FROM lead_shadow_counts"))
            pending = sum(t.choice is not None for t in self._active.values())
            stops = {k.removeprefix("stop."): v for k, v in counts.items() if k.startswith("stop.")}
            eligible, matched, diverged = (counts.get(k, 0) for k in ("eligible", "matched", "diverged"))
            return {
                "ok": True,
                "active": run_id in self._active,
                "merge_wakes": eligible + sum(stops.values()),
                "stopped": sum(stops.values()),
                "stop_reasons": stops,
                "eligible": eligible,
                "matched": matched,
                "diverged": diverged,
                "pending": pending,
                "no_action": eligible - pending - matched - diverged,
                "matched_status_bytes": counts.get("matched_status_bytes", 0),
                "matched_elapsed_ms": counts.get("matched_elapsed_ms", 0),
                "recording_errors": self._errors,
            }
