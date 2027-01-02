"""Read-only inspection. Only a deliberate live read can request a fresh process tree.

Capture is a separate opt-in. Keep the projected view and the scalars that decided a flag,
never a snapshot row, hook body, command, path or process dump. Replay evaluates just that
decision with its original clock inputs. No table read, session lookup, wake or notification.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlencode

import click
from voidcraft_world_bridge.shape import typed

from tldrack import agent_index, mission_cli
from tldrack.activity import TOOL_ZONES, ZONES
from tldrack.features import INCIDENT_CAPTURE, SESSION_INSPECTOR, FeatureSwitches
from tldrack.lead import stall
from tldrack.snapshot import SESSION_NAME_RE
from tldrack.state_arbiter import StateArbiter, correction, index_verdict
from tldrack.stuck import NO_PROGRESS, REPEAT_FAILURE, stuck_reading

MAX_INCIDENTS = 16
CONFLICT_SECONDS = 30
KINDS = {
    REPEAT_FAILURE: "Repeated command failure",
    NO_PROGRESS: "No progress",
    "stall": "LEAD wake stalled",
    "conflict": "Hook and index disagree",
}
PROGRAMS = frozenset(
    [
        "bash",
        "zsh",
        "sh",
        "python",
        "python3",
        "node",
        "npm",
        "npx",
        "pnpm",
        "yarn",
        "uv",
        "pytest",
        "vitest",
        "jest",
        "cargo",
        "rustc",
        "go",
        "git",
        "make",
        "java",
        "ruby",
        "bun",
        "deno",
        "tsc",
    ]
)
TOOLS = frozenset(TOOL_ZONES) | {"Bash", "Agent", "Task", "Monitor", "AskUserQuestion", "Workflow", "Shell"}


def hook_reason(event: str, reported: str, state: str) -> str:
    if reported != state:
        return "The turn ended with work processes or delegated tasks still open."
    if event == "PermissionRequest" and state == "busy":
        return "A permission request is under automatic review."
    if event == "Stop" and state == "busy":
        return "The turn ended with no pull request for its work, and the agent was asked to open one."
    if state == "attention":
        return "The agent requested input or permission to continue."
    return {
        "PreToolUse": "The agent started a tool call.",
        "PostToolUse": "A tool returned and the turn is still open.",
        "UserPromptSubmit": "The agent received a prompt and started a turn.",
        "Stop": "The agent finished its turn.",
        "StopFailure": "The turn ended with an error.",
        "Interrupt": "The turn was interrupted.",
        "SessionStart": "The session started.",
        "SessionEnd": "The agent exited.",
    }.get(event, f"{event} reported {state}.")


def process_paths(entry: agent_index.IndexEntry) -> list[str]:
    """Start at the same proven work wrappers as the arbiter. Emit bounded paths of known program names only."""
    try:
        text = agent_index.read_process_table()
        if not text or not entry.proc_start or agent_index.process_started(entry.pid) != entry.proc_start:
            return []
        children: dict[int, list[tuple[int, str]]] = defaultdict(list)
        for pid, parent, command in agent_index.parse_ps_table(text):
            if parent == entry.pid and agent_index.WORK_CHILD_MARKER not in command:
                continue
            name = command.partition(" ")[0].rsplit("/", 1)[-1]
            children[parent].append((pid, name if name in PROGRAMS else "process"))
    except (ValueError, OSError):
        return []
    paths: list[str] = []

    def descend(pid: int, seen: set[int], path: list[str]) -> None:
        if len(paths) >= 8:
            return
        if not children.get(pid) or len(path) >= 6:
            paths.append(" → ".join(path))
            return
        for child, name in children[pid]:
            if child not in seen:
                descend(child, seen | {child}, [*path, name])

    for pid, _ in children[entry.pid]:
        descend(pid, {entry.pid, pid}, ["shell job"])
    return paths


def identity(row: dict) -> str:
    return (row.get("lineage") or {}).get("id") or f"{row['session']}:{row.get('created_at')}"


def chain(rows: list[dict], row: dict) -> list[dict]:
    """Ancestry uses the immutable stamp. A sibling working in parallel is never a caller."""
    parents = {identity(item): item for item in rows if item.get("lineage") and item.get("live")}
    path: list[dict] = []
    seen: set[str] = set()
    while identity(row) not in seen and len(path) < 12:
        seen.add(identity(row))
        worker = row.get("worker")
        role = "LEAD" if row.get("lead") else "Session"
        if worker:
            role = f"Step {str(worker['step'])[:64]}"
        state = row.get("state") if row.get("live") else "ended"
        path.append({"label": role, "detail": f"{row['session']} · {state}"})
        parent = (row.get("lineage") or {}).get("parent_id")
        if not parent:
            break
        if parent not in parents:
            path.append({"label": "Parent", "detail": "Session unavailable"})
            break
        row = parents[parent]
    return list(reversed(path))


def age(now: float, stamp: float) -> str:
    seconds = max(0, int(now - stamp))
    return f"{seconds}s ago" if seconds < 60 else f"{seconds // 60}m ago"


def describe(rows: list[dict], row: dict, report: dict, arbiter: StateArbiter, agents: int, *, live_read: bool) -> dict:
    name = row["session"]
    state = row.get("state") or "unknown"
    frames = chain(rows, row)
    evidence: list[dict] = []

    def fact(label: str, value: str) -> None:
        evidence.append({"label": label, "value": value})

    def frame(label: str, detail: str) -> None:
        frames.append({"label": label, "detail": detail})

    view = {"session": name, "state": state, "frames": frames, "evidence": evidence}
    if not row.get("live"):
        return {**view, "state": "ended", "reason": "The session is no longer live."}
    now = time.time()
    if report.get("state") != state:
        report = {}
    reason = report.get("reason") or "No verified state report is available."
    if report:
        fact("Last update", f"{report['source']} · {age(now, report['updated'])}")
        if report.get("hook"):
            event, previous, at = report["hook"]
            fact("Last hook", f"{event} · {previous} · {age(now, at)}")
    entry, count, unbacked, sampled = arbiter.observation(name)
    if entry is not None and sampled is not None:
        fact("Session index", f"{entry.state} · checked {age(now, sampled)}")
        if entry.state == "free" and count is None:
            fact("Reconciliation", "Process check unavailable. Idle correction deferred.")
        elif report:
            pending, explanation = correction(report, entry, now, count or 0, unbacked)
            fact("Reconciliation", f"Pending check · {pending}" if pending else explanation)
    else:
        fact("Session index", "Unavailable")
    fact("Work processes", str(count) if count is not None else "Unavailable")
    if agents:
        fact("Open background tasks", str(agents))
    activity = row.get("activity") or {}
    if activity and state in {"busy", "attention", "background"}:
        tool = activity.get("tool")
        zone = activity.get("zone")
        frame("Last activity", f"{tool if tool in TOOLS else 'Tool'} · {zone if zone in ZONES else 'other'}")
    if live_read and entry and count:
        for path in process_paths(entry):
            frame("Process", path)
    if agents:
        frame("Delegated work", f"{agents} open background tasks")
    if state == "attention":
        frame("Waiting", "Operator input requested")
    lead = row.get("lead") or {}
    if lead.get("hold"):
        frame("LEAD", "Run on hold")
    if lead.get("open_decisions"):
        frame("Decisions", f"{lead['open_decisions']} open")
    if wake := lead.get("stalled"):
        frame("Wake", f"{wake['events']} unheard · waiting began {age(now, wake['since'])}")
        fact("Wake delivery", wake["paged"])
        reason_code = wake.get("reason")
        if reason_code in (
            stall.NO_LEAD,
            stall.MID_TURN,
            stall.NOT_QUEUED,
            stall.NOT_TRIED,
            stall.AWAITING_RECEIPT,
            stall.WAIT_HOLDS,
            stall.HELD,
        ):
            fact("Wake held", reason_code)
    for child in rows:
        if (
            child.get("live")
            and (child.get("lineage") or {}).get("parent_id") == identity(row)
            and child.get("state") in {"attention", "busy", "background"}
        ):
            frame("Child", f"{child['session']} · {child['state']}")
            if len(frames) >= 32:
                break
    stuck = row.get("stuck") or {}
    if stuck.get("kind") == REPEAT_FAILURE:
        fact("Stuck check", f"Same command failed {stuck['count']} times")
    elif stuck.get("kind") == NO_PROGRESS:
        fact("Stuck check", f"No hooks for {stuck['seconds'] // 60} minutes")
    return {**view, "reason": reason}


@dataclass(frozen=True)
class Conflict:
    """A newer hook held against an old index. Keep only the arbiter's numerical inputs and state words."""

    indexed: str
    status_at: float
    wall_at: float
    checked: float
    count: int
    unbacked: bool

    def persists(self, state: str) -> bool:
        if self.checked - max(self.status_at, self.wall_at) < CONFLICT_SECONDS:
            return False
        entry = agent_index.IndexEntry("", self.indexed, self.status_at, None, None, 0, "")
        if index_verdict(entry, self.count, self.unbacked) == state:
            return False
        change, _ = correction({"state": state, "wall_at": self.wall_at}, entry, self.checked, self.count, self.unbacked)
        return change is None and not (state == "background" and self.indexed == "busy")


@dataclass(frozen=True)
class Incident:
    key: str
    owner: str
    at: float
    kind: str
    view: dict
    inputs: tuple[float, float] | Conflict

    def summary(self) -> dict:
        return {"id": self.key, "at": self.at, "kind": KINDS[self.kind]}

    def replay(self) -> dict:
        if isinstance(self.inputs, Conflict):
            computed = "conflict" if self.inputs.persists(self.view["state"]) else ""
        elif self.kind == "stall":
            elapsed, threshold = self.inputs
            # Zero is the effective start (later of deliverability and the oldest wake).
            _, edge = stall.advance(
                {"free_since": 0}, {"since": 0, "event": 1}, unheard={1}, deliverable=True, now=elapsed, threshold=threshold
            )
            computed = "stall" if edge == "opened" else ""
        else:
            failures, quiet = self.inputs
            reading = stuck_reading(self.view["state"], int(failures), quiet)
            computed = reading["kind"] if reading else ""
        return {
            **self.view,
            "recording": True,
            "incidents": [],
            "replay": {"recorded": KINDS[self.kind], "computed": KINDS.get(computed, "No flag"), "match": computed == self.kind},
        }


class Diagnostics:
    def __init__(
        self,
        switches: FeatureSwitches,
        render: Callable[[list[dict], dict, bool], dict],
        arbiter: StateArbiter,
        report: Callable[[str], dict],
    ) -> None:
        self.arbiter = arbiter
        self.report = report
        self.switches = switches
        self.render = render
        self._lock = threading.Lock()
        self._items: deque[Incident] = deque(maxlen=MAX_INCIDENTS)
        self._active: set[tuple[str, str, float]] = set()

    def clear_if_off(self) -> None:
        with self._lock:
            if not self.switches.on(INCIDENT_CAPTURE):
                self._items.clear()
                self._active.clear()

    def conflict(self, row: dict) -> Conflict | None:
        if row.get("state_source") != "hook":
            return None
        name = row["session"]
        entry, count, unbacked, checked = self.arbiter.observation(name)
        if entry is None or checked is None or count is None or entry.state == row["state"]:
            return None
        report = self.report(name)
        if not report.get("hook") or report["state"] != row["state"] or report["source"] != "hook":
            return None
        case = Conflict(entry.state, entry.status_at, report["wall_at"], checked, count, unbacked)
        return case if case.persists(row["state"]) else None

    def observe(self, rows: list[dict], inputs: dict[str, tuple[int, float]], threshold: float) -> None:
        """Piggyback on snapshots. Only project a view when an episode first appears."""
        with self._lock:
            if not self.switches.on(INCIDENT_CAPTURE):
                return
            active = set()
            for row in rows:
                if not row["live"]:
                    continue
                flags: list[tuple[str, float, tuple[float, float] | Conflict]] = []
                if case := self.conflict(row):
                    flags.append(("conflict", 0, case))
                if row.get("stuck") and row["session"] in inputs:
                    flags.append((row["stuck"]["kind"], 0, inputs[row["session"]]))
                stalled = (row.get("lead") or {}).get("stalled")
                if stalled:
                    opened = stalled["opened_at"]
                    flags.append(("stall", opened, (opened - stalled["since"], threshold)))
                for kind, stamp, values in flags:
                    key = (identity(row), kind, stamp)
                    active.add(key)
                    if key not in self._active:
                        view = self.render(rows, row, False)
                        self._items.appendleft(Incident(secrets.token_hex(8), key[0], time.time(), kind, view, values))
            self._active = active

    def query(self, query: dict, get_rows: Callable[[], list[dict]]) -> tuple[int, dict]:
        live = self.switches.on(SESSION_INSPECTOR)
        recording = self.switches.on(INCIDENT_CAPTURE)

        def error(status: int, message: str) -> tuple[int, dict]:
            return status, {"ok": False, "error": message}

        if not live and not recording:
            return error(403, "Session diagnostics are off in Settings.")
        if set(query) not in ({"session"}, {"incident"}) or len(next(iter(query.values()))) != 1:
            return error(400, "Choose one session or incident.")
        if "incident" in query:
            key = query["incident"][0]
            if not recording:
                return error(403, "Incident capture is off.")
            if not re.fullmatch("[a-f0-9]{16}", key):
                return error(400, "Invalid incident ID.")
            with self._lock:
                item = next((i for i in self._items if i.key == key), None)
            return (200, item.replay()) if item else error(404, "This incident is no longer available.")
        name = query["session"][0]
        if not SESSION_NAME_RE.fullmatch(name):
            return error(400, "Invalid session name.")
        rows = get_rows()
        row = next((r for r in rows if r["session"] == name), None)
        with self._lock:
            items = list(self._items) if recording else []
        recent = list(dict.fromkeys(i.view["session"] for i in items))
        if not row and name not in recent:
            return error(404, "Unknown session.")

        def belongs(i: Incident) -> bool:
            if row and row.get("live"):
                return i.owner == identity(row)
            return i.view["session"] == name

        view = (
            self.render(rows, row, True)
            if row and live
            else {
                "session": name,
                "state": "ended" if not row else row.get("state") or "unknown",
                "reason": "Live inspector is off." if not live else "The session is no longer live.",
                "frames": [],
                "evidence": [],
            }
        )
        return 200, {
            **view,
            "recording": recording,
            "recent_sessions": recent,
            "incidents": [i.summary() for i in items if belongs(i)],
        }


def print_view(query: dict, as_json: bool) -> None:
    result = typed(
        mission_cli.call("/diagnostics?" + urlencode(query), missing="Restart the bridge to enable diagnostics."), dict, {}
    )
    if as_json:
        click.echo(json.dumps(result))
        if (result.get("replay") or {}).get("match") is False:
            raise click.exceptions.Exit(1)
        return
    click.echo(f"{result['session']} · {result['state']}  {result['reason']}")
    for group, key in (("frames", "detail"), ("evidence", "value")):
        for item in result[group]:
            click.echo(f"  {item['label']}  {item[key]}")
    for item in result.get("instructions", []):
        click.echo(f"  Instruction loads · {item['reason']}  {item['count']}")
    for incident in result["incidents"]:
        click.echo(f"  {incident['kind']}  tldrack replay {incident['id']}")
    if replay := result.get("replay"):
        click.echo(f"Recorded {replay['recorded']} · computed {replay['computed']}")
        if not replay["match"]:
            raise click.exceptions.Exit(1)


@click.command("inspect")
@click.argument("session")
@click.option("--json", "as_json", is_flag=True)
def inspect_command(session: str, as_json: bool) -> None:
    """Explain SESSION's state and list retained incidents."""
    print_view({"session": session}, as_json)


@click.command("replay")
@click.argument("incident")
@click.option("--json", "as_json", is_flag=True)
def replay_command(incident: str, as_json: bool) -> None:
    """Recheck an incident without running any work."""
    print_view({"incident": incident}, as_json)
