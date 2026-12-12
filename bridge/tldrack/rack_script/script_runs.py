"""The bridge's half of the script runner: who may run, and a ring of the runs it was told about.

The runner itself is `cli.py`, in the agent's shell; the package docstring maps the parts. The
bridge runs nothing and reads no script. It answers three routes, each behind the Host and Origin
guards every route has:

- `POST /script-runs/start {timeout_s, source, script_bytes}` asks to run. The caller is its pane
  (`X-VC-Pane`), resolved by the bridge, never a name the body sent. Allowed, the run is recorded
  and gets its id: **201** `{ok, run}`. Refused: **403** with `code` `runner_off` (the rack's switch),
  `session_off` (this session is not in the trial) or `no_pane` (not called from an agent's pane);
  **429** `busy` past `MAX_RUNNING` runs at once; **400** a body outside the contract.
- `POST /script-runs/end {run, outcome, exit_code, signal, seconds, result_bytes, stdout_bytes,
  stderr_bytes}` records how it ended. Only the pane that started a run ends it (a rename keeps the
  pane, so it keeps the run); a second end is a **409**, an unknown run a **404**.
- `GET /script-runs[?limit=N]` is the ring, newest first, behind the rack's switch.
- `GET /script-runs/access` is the start's yes or no and nothing else, asked by `tldrack run` before
  it prints the API (`--api`) or reads a script: **200** `{ok, session}`, or the start's own 403.

ONE DOOR. `RunnerAccess` is the only thing asked whether the runner is on. Production builds
`trial.RunnerSwitch`: the rack's `script_runner` switch, then the asking session's own opt-in, both
read at every ask (`trial.py` owns why each, and why the opt-in is bound to lineage). A store built
with no access is `RunnerOff`, so a test-built handler refuses like a fresh install. A run that ENDS
after the switch went off is still recorded: the end finishes a record, it runs nothing.

METADATA ONLY. A record is counts, times and a closed outcome word. No script text, no result, no
log line and no path reaches the bridge: those stay in the run's scratch directory, on the machine
and in the account that ran it (`cli.py` § Where a run's files go).

EVERY RUN ENDS IN THE RECORD. The CLI ends every run it started: `ok`, `error`, `timeout` (killed at
its deadline) or `killed` (the CLI itself was interrupted, and took the run's process group down
first). A CLI that could not say so (it was SIGKILLed, the bridge restarted between start and end)
leaves a run that is read as `lost` once its deadline and `LOST_GRACE_SECONDS` have passed, so no
row reads as running forever. A late end still lands and replaces `lost` with what happened.

THE RING is in memory, `RECENT_MAX` runs. It starts empty at a bridge restart, as the status store
does; the trial's comparison reads the session ledger, never this. When it is full the oldest
FINISHED run makes room, so a run still going is never forgotten before its end arrives.
"""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable, Mapping
from threading import Lock
from typing import Any, Protocol

from voidcraft_world_bridge.shape import typed

#: How long a run may take: the default, and the bound every timeout stays under.
DEFAULT_TIMEOUT_SECONDS = 100
MAX_TIMEOUT_SECONDS = 600
#: The largest script a run takes, in UTF-8 bytes.
MAX_SCRIPT_BYTES = 256 * 1024
#: Runs held at once, rack-wide: a loop that starts runs cannot fill the machine with Node.
MAX_RUNNING = 8
RECENT_MAX = 50
#: How long past its deadline an unended run is still believed to be ending (the CLI's kill grace
#: and its end call fit well inside), before it reads as `lost`.
LOST_GRACE_SECONDS = 30
#: The longest a reported duration may claim: the bound plus the grace, with room.
MAX_SECONDS = MAX_TIMEOUT_SECONDS + 120
#: Where a script came from.
SOURCES = ("file", "stdin")
#: How a run ended, as the CLI reports it; `LOST` is the bridge's own word for a run nobody ended.
OK, ERROR, TIMEOUT, KILLED = "ok", "error", "timeout", "killed"
OUTCOMES = (OK, ERROR, TIMEOUT, KILLED)
LOST = "lost"
#: Refusal words (`code` in a refusal), which the CLI turns into its sentence and exit status.
RUNNER_OFF, SESSION_OFF, NO_PANE, BUSY = "runner_off", "session_off", "no_pane", "busy"
#: Request bodies are a handful of small fields.
BODY_MAX_BYTES = 4096

RUN_ID = re.compile(r"^sr-[0-9a-f]{12}$")
SIGNAL_NAME = re.compile(r"^SIG[A-Z0-9]{2,10}$")
START_KEYS = frozenset({"timeout_s", "source", "script_bytes"})
END_KEYS = frozenset({"run", "outcome", "exit_code", "signal", "seconds", "result_bytes", "stdout_bytes", "stderr_bytes"})


class RunnerAccess(Protocol):
    """Whether the runner is on: for the rack (`rack_on`, the recent-runs read), and for one session
    (`session_on`, asked at every start). The one seam the switches plug into."""

    def rack_on(self) -> bool: ...

    def session_on(self, session: str) -> bool: ...


class RunnerOff:
    """The runner is off: every install's answer until the operator switches it on."""

    def rack_on(self) -> bool:
        return False

    def session_on(self, session: str) -> bool:
        return False


def timeout_error(value: object) -> str | None:
    """Why `value` is not a run's timeout, or None when it is one: a whole number of seconds,
    positive and under `MAX_TIMEOUT_SECONDS`. The CLI and the route both ask this one rule."""
    if isinstance(value, bool) or not isinstance(value, int):
        return "timeout must be a whole number of seconds"
    if not 0 < value < MAX_TIMEOUT_SECONDS:
        return f"timeout must be more than 0 and under {MAX_TIMEOUT_SECONDS} seconds"
    return None


def _count(value: object, ceiling: int) -> int | None:
    """A non-negative whole number no larger than `ceiling`, else None."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= ceiling:
        return None
    return value


def refusal(status: int, code: str, error: str) -> tuple[int, dict]:
    return status, {"ok": False, "code": code, "error": error}


def bad(error: str) -> tuple[int, dict]:
    return 400, {"ok": False, "error": error}


class ScriptRuns:
    """The access decision and the recent-runs ring. Thread-safe: request threads share one."""

    def __init__(
        self,
        access: RunnerAccess | None = None,
        *,
        clock: Callable[[], float] = time.time,
        recent_max: int = RECENT_MAX,
        max_running: int = MAX_RUNNING,
    ) -> None:
        self.access: RunnerAccess = access if access is not None else RunnerOff()
        self._clock = clock
        self._recent_max = recent_max
        self._max_running = max_running
        self._lock = Lock()
        #: Oldest first. Each holds the wire fields and, under `_pane`, the pane that may end it.
        self._runs: list[dict[str, Any]] = []

    # ── the routes' three answers: (status, body) ───────────────────────────────────────────

    def allowed(self, caller: tuple[str, str] | None) -> tuple[int, dict]:
        """May `caller` (`(pane, session)` as the bridge resolved it, or None) run a script now? The
        start's first answer, and `GET /script-runs/access`'s whole one: 200 `{ok, session}` or a refusal."""
        if not self.access.rack_on():
            return refusal(403, RUNNER_OFF, "the script runner is off for this rack")
        if caller is None:
            return refusal(403, NO_PANE, "run scripts from an agent's pane: the bridge could not tell which session asks")
        session = caller[1]
        if not self.access.session_on(session):
            return refusal(403, SESSION_OFF, f"the script runner is off for {session}: it was not launched into the trial")
        return 200, {"ok": True, "session": session}

    def start(self, caller: tuple[str, str] | None, body: Mapping[str, Any]) -> tuple[int, dict]:
        """`caller` is `(pane, session)` as the bridge resolved it, or None."""
        status, answer = self.allowed(caller)
        if status != 200 or caller is None:
            return status, answer
        pane, session = caller
        if set(body) - START_KEYS:
            return bad(f"unknown fields: {', '.join(sorted(set(body) - START_KEYS))}")
        timeout = body.get("timeout_s")
        why = timeout_error(timeout)
        if why is not None:
            return bad(why)
        source = typed(body.get("source"), str, "")
        if source not in SOURCES:
            return bad(f"source must be one of {', '.join(SOURCES)}")
        script_bytes = _count(body.get("script_bytes"), MAX_SCRIPT_BYTES)
        if not script_bytes:
            return bad(f"script_bytes must be 1 to {MAX_SCRIPT_BYTES}")
        assert isinstance(timeout, int)  # timeout_error passed it
        now = self._clock()
        with self._lock:
            running = sum(1 for run in self._runs if self._outcome(run, now) is None)
            if running >= self._max_running:
                return refusal(429, BUSY, f"{running} scripts are running on this rack: wait for one to end")
            run = {
                "id": f"sr-{secrets.token_hex(6)}",
                "session": session,
                "source": source,
                "script_bytes": script_bytes,
                "timeout_s": timeout,
                "started_at": now,
                "ended_at": None,
                "outcome": None,
                "seconds": None,
                "exit_code": None,
                "signal": None,
                "result_bytes": None,
                "stdout_bytes": None,
                "stderr_bytes": None,
                "_pane": pane,
            }
            self._make_room(now)
            self._runs.append(run)
            return 201, {"ok": True, "run": self._view(run, now)}

    def end(self, caller: tuple[str, str] | None, body: Mapping[str, Any]) -> tuple[int, dict]:
        if caller is None:
            return refusal(403, NO_PANE, "only the pane that started a run can end it")
        fields = self._end_fields(body)
        if isinstance(fields, str):
            return bad(fields)
        run_id = fields.pop("run")
        now = self._clock()
        with self._lock:
            run = next((run for run in self._runs if run["id"] == run_id and run["_pane"] == caller[0]), None)
            if run is None:
                return 404, {"ok": False, "error": f"no run {run_id} started from this pane"}
            if run["outcome"] is not None:
                return 409, {"ok": False, "error": f"{run_id} already ended", "run": self._view(run, now)}
            run.update(fields, ended_at=now)
            return 200, {"ok": True, "run": self._view(run, now)}

    def recent(self, limit: object = None) -> tuple[int, dict]:
        if not self.access.rack_on():
            return refusal(403, RUNNER_OFF, "the script runner is off for this rack")
        count = self._recent_max if limit is None else _count(limit, self._recent_max)
        if not count:
            return bad(f"limit must be 1 to {self._recent_max}")
        now = self._clock()
        with self._lock:
            runs = [self._view(run, now) for run in reversed(self._runs[-count:])]
        return 200, {"ok": True, "runs": runs, "max": self._recent_max}

    # ── the parts ───────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _end_fields(body: Mapping[str, Any]) -> dict[str, Any] | str:
        """The end's fields, checked, or why not."""
        if set(body) - END_KEYS:
            return f"unknown fields: {', '.join(sorted(set(body) - END_KEYS))}"
        run_id = typed(body.get("run"), str, "")
        if not RUN_ID.fullmatch(run_id):
            return "run must be a run id"
        outcome = typed(body.get("outcome"), str, "")
        if outcome not in OUTCOMES:
            return f"outcome must be one of {', '.join(OUTCOMES)}"
        exit_code = body.get("exit_code")
        if exit_code is not None and (
            isinstance(exit_code, bool) or not isinstance(exit_code, int) or not -255 <= exit_code <= 255
        ):
            return "exit_code must be a process exit status or null"
        signal = body.get("signal")
        if signal is not None and not (isinstance(signal, str) and SIGNAL_NAME.fullmatch(signal)):
            return "signal must be a signal name or null"
        seconds = body.get("seconds")
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 <= seconds <= MAX_SECONDS:
            return f"seconds must be 0 to {MAX_SECONDS}"
        counts: dict[str, int | None] = {}
        for key, optional in (("result_bytes", True), ("stdout_bytes", False), ("stderr_bytes", False)):
            value = body.get(key)
            counts[key] = None if value is None and optional else _count(value, 2**53)
            if counts[key] is None and not (value is None and optional):
                return f"{key} must be a byte count"
        return {
            "run": run_id,
            "outcome": outcome,
            "exit_code": exit_code,
            "signal": signal,
            "seconds": round(float(seconds), 3),
            **counts,
        }

    def _outcome(self, run: Mapping[str, Any], now: float) -> str | None:
        """The run's outcome, `LOST` for one past its deadline and grace that nobody ended, None while it runs."""
        if run["outcome"] is not None:
            return run["outcome"]
        return LOST if now > run["started_at"] + run["timeout_s"] + LOST_GRACE_SECONDS else None

    def _view(self, run: Mapping[str, Any], now: float) -> dict[str, Any]:
        return {**{key: value for key, value in run.items() if not key.startswith("_")}, "outcome": self._outcome(run, now)}

    def _make_room(self, now: float) -> None:
        """Hold the ring under its size: the oldest finished run goes first, a running one only if nothing finished."""
        while len(self._runs) >= self._recent_max:
            finished = next((i for i, run in enumerate(self._runs) if self._outcome(run, now) is not None), 0)
            del self._runs[finished]
