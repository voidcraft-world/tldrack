"""Rented machines in DEVICES: what the operator's own cloud tool says of them, and its start and stop.

This plugin knows no cloud. The operator names three commands in the `cloud` setting (README § Settings) and
switches CLOUD MACHINES on, on the Settings page. `list` prints the readout, `start` and `stop` act, and what a
start may cost, or whether it is allowed at all, is that tool's to decide. The wire: owned by
`schemas/src/cloud-host.ts` — see the note there.

── WHEN `list` RUNS ──────────────────────────────────────────────────────────
Only when a GET finds the last answer too old, on a thread of its own, so a GET never waits for it: after
`OPEN_SECONDS` while the DEVICES section is open, and after `CLOSED_SECONDS` while it is closed, a rack page is
on screen and a machine is not `off` or a command runs. Nothing is rented and nobody looks: nothing runs. One read
is nobody's GET: the one after a `start` or `stop` ends, so what it did shows at once.

── A FAILED READ KEEPS THE LAST ONE ──────────────────────────────────────────
A machine that costs money must not vanish because one read timed out. The machines stay, with their age, `error`
says why the newest read failed, and `can_start` is false: the spend is not known.

── ONE COMMAND AT A TIME ─────────────────────────────────────────────────────
A press while a `start` or a `stop` runs is refused, whichever it is for. The command gets nothing from the page.
It writes its errors to a file and not to a pipe, so a bridge that ends does not break it halfway.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from voidcraft_world_bridge.local_llm.hosts import RemoteHost, alias_problem
from voidcraft_world_bridge.shape import typed

from devices_plugin.operator_command import ERROR_MAX, Argv, Run, amount, ask, failure, text_label
from devices_plugin.sampler import terminate
from devices_plugin.settings import CloudCommands

#: The bridge's switch (`bridge/tldrack/features.py` `CLOUD_HOSTS`).
FEATURE = "cloud_hosts"
CLOUD_STATES = ("off", "launching", "live", "reclaiming", "stopping", "failed")
CLOUD_VERBS = ("start", "stop")
#: A machine in one of these answers ssh. One being reclaimed still does, for its last minutes.
SAMPLED_STATES = frozenset({"live", "reclaiming"})
OPEN_SECONDS = 15.0
#: A closed section is read once a minute (`ui/src/agent-rack/devices-client.ts`): a little under it, so a
#: poll that lands a moment early does not skip a minute.
CLOSED_SECONDS = 55.0
#: A `list` may ask a cloud several things in a row.
LIST_TIMEOUT_SECONDS = 60.0
#: A `start` waits for a machine to boot, and a `stop` may bring its work home first.
ACTION_TIMEOUT_SECONDS = 1800.0
MACHINES_MAX = 16
STDERR_TAIL_BYTES = 4096

UNREAD: dict = {"machines": [], "usd_limit": None, "usd_total": None, "can_start": False, "why_not": None}


def _when(value: object) -> str | None:
    """An ISO 8601 time with its zone, as UTC to the second; None for anything else. A time without a zone is
    a guess, and a countdown must not be one."""
    try:
        at = datetime.fromisoformat(typed(value, str, "").replace("Z", "+00:00"))
        return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if at.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _machine(raw: object) -> dict | None:
    """One machine from its documented fields alone; None without a name a host may have. A state this version
    does not know reads as `failed`: it asks for a look, where any other guess would hide a machine."""
    if not isinstance(raw, dict) or alias_problem(raw.get("name")):
        return None
    state, ssh = raw.get("state"), raw.get("ssh")
    return {
        "name": raw["name"],
        "provider": text_label(raw.get("provider")),
        "state": state if isinstance(state, str) and state in CLOUD_STATES else "failed",
        "type": text_label(raw.get("type")),
        "region": text_label(raw.get("region")),
        "ssh": None if alias_problem(ssh) else ssh,
        "started_at": _when(raw.get("started_at")),
        "ends_at": _when(raw.get("ends_at")),
        "reclaim_at": _when(raw.get("reclaim_at")),
        "usd_per_h": amount(raw.get("usd_per_h")),
        "usd_spent": amount(raw.get("usd_spent")),
    }


def parse_cloud(text: str) -> dict | None:
    """The object `list` printed, whole or on its last line (a banner may come first); None when it is not one."""
    lines = text.strip().splitlines()
    raw = None
    for candidate in (text, lines[-1] if lines else ""):
        try:
            raw = json.loads(candidate)
            break
        except (ValueError, RecursionError):
            continue
    if not isinstance(raw, dict) or not isinstance(raw.get("machines"), list) or len(raw["machines"]) > MACHINES_MAX:
        return None
    machines = [machine for machine in map(_machine, raw["machines"]) if machine is not None]
    if len(machines) != len(raw["machines"]):
        return None  # one without a usable name: left out, it would cost money unseen
    can_start = raw.get("can_start") is True
    return {
        "machines": machines,
        "usd_limit": amount(raw.get("usd_limit")),
        "usd_total": amount(raw.get("usd_total")),
        "can_start": can_start,
        "why_not": None if can_start else text_label(raw.get("why_not"), ERROR_MAX),
    }


def read_cloud(argv: Argv, run: Run | None = None) -> dict:
    """One run of `list`: its readout, or `{"error": why}`."""
    return ask(argv, parse_cloud, "cloud readout", LIST_TIMEOUT_SECONDS, run)


def run_action(argv: Argv, timeout: float = ACTION_TIMEOUT_SECONDS) -> str | None:
    """Run `start` or `stop` to its end. None when it worked, else why it did not."""
    name = Path(argv[0]).name
    try:
        with tempfile.TemporaryFile() as said:
            proc: subprocess.Popen[str] = subprocess.Popen(  # noqa: S603 — the operator's own command, a list, never a shell line
                argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=said, text=True, start_new_session=True
            )
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                terminate(proc)
                return f"{name} did not end in {timeout / 60:g} min, and was stopped"
            if code == 0:
                return None
            said.seek(max(0, said.seek(0, 2) - STDERR_TAIL_BYTES))
            return failure(argv, code, said.read().decode("utf-8", "replace"))
    except OSError as error:
        return f"{name}: {error.strerror or error}"[:ERROR_MAX]


def _thread(name: str, work: Callable[[], None]) -> None:
    threading.Thread(target=work, name=f"devices-cloud-{name}", daemon=True).start()


class CloudReader:
    """The last readout, refreshed behind the reader's back, and the one command that may be running."""

    def __init__(
        self,
        commands: CloudCommands,
        *,
        read: Callable[[Argv], dict] = read_cloud,
        act: Callable[[Argv], str | None] = run_action,
        clock: Callable[[], float] = time.monotonic,
        spawn: Callable[[str, Callable[[], None]], None] = _thread,
    ) -> None:
        """Everything past `commands` is a seam for tests; `spawn` runs work off the caller's thread."""
        self._commands = commands
        self._read = read
        self._act = act
        self._clock = clock
        self._spawn = spawn
        self._lock = threading.Lock()
        self._last: dict = dict(UNREAD)
        self._read_at: float | None = None
        self._error: str | None = None
        self._asked_at: float | None = None
        self._busy = False
        #: Something changed while a read was out: that read may predate it, so another follows.
        self._again = False
        #: The newest press: its verb, its error, and when it began (while it runs) or ended.
        self._verb: str | None = None
        self._acting = False
        self._action_error: str | None = None
        self._action_at = 0.0
        self._closed = False

    # -- the readout ---------------------------------------------------------------------------
    def latest(self, max_age: float) -> dict:
        """The readout, and a fresh read behind it when the last is older than `max_age` seconds. Never waits."""
        with self._lock:
            due = self._asked_at is None or self._clock() - self._asked_at >= max_age
        if due:
            self._refresh()
        return self.readout()

    def latest_closed(self) -> dict:
        """The readout for a closed section: read again only while a machine is not off (a failed one may still
        cost money) or a command runs (module header)."""
        with self._lock:
            running = self._acting or any(machine["state"] != "off" for machine in self._last["machines"])
        return self.latest(CLOSED_SECONDS) if running else self.readout()

    def readout(self) -> dict:
        """What the routes serve as `cloud`: a readout in the shape of `CloudStatusSchema`."""
        with self._lock:
            now = self._clock()
            action = None
            if self._verb is not None:
                action = {
                    "verb": self._verb,
                    "state": "running" if self._acting else "failed" if self._action_error else "done",
                    "age_s": round(now - self._action_at, 1),
                    "error": self._action_error,
                }
            failed = {"can_start": False, "why_not": self._error} if self._error else {}
            return {
                **self._last,
                **failed,
                "age_s": None if self._read_at is None else round(now - self._read_at, 1),
                "error": self._error,
                "action": action,
            }

    def hosts(self) -> list[RemoteHost]:
        """The machines to sample as compute hosts: those that answer ssh and say under which alias, one a name."""
        with self._lock:
            hosts: dict[str, RemoteHost] = {}
            for machine in self._last["machines"]:
                if machine["ssh"] and machine["state"] in SAMPLED_STATES:
                    hosts.setdefault(machine["name"], RemoteHost(name=machine["name"], ssh=machine["ssh"]))
            return list(hosts.values())

    def _refresh(self) -> None:
        """Start a read, unless one is out."""
        with self._lock:
            if self._busy or self._closed:
                return
            self._busy, self._asked_at = True, self._clock()
        self._spawn("list", self._read_until_settled)

    def _read_until_settled(self) -> None:
        again = True
        while again:
            try:
                answer = self._read(self._commands.list_argv)
            except Exception as error:  # noqa: BLE001 — a broken read costs one answer, never the reader
                answer = {"error": f"the list command could not be read: {type(error).__name__}"}
            with self._lock:
                self._error = answer.get("error")
                if self._error is None:
                    self._last, self._read_at = answer, self._clock()
                again, self._again = self._again and not self._closed, False
                self._busy = again
                if again:
                    self._asked_at = self._clock()

    # -- start and stop ------------------------------------------------------------------------
    def press(self, verb: str) -> str | None:
        """Run `verb`'s command once, on a thread of its own. None when it started, else why it did not."""
        argv = {"start": self._commands.start_argv, "stop": self._commands.stop_argv}[verb]
        with self._lock:
            if self._closed:
                return "the bridge is stopping"
            if self._acting:
                return f"{self._verb} is still running"
            self._verb, self._acting, self._action_error, self._action_at = verb, True, None, self._clock()
        self._spawn(verb, lambda: self._run_action(argv))
        return None

    def _run_action(self, argv: Argv) -> None:
        try:
            error = self._act(argv)
        except Exception as failed:  # noqa: BLE001 — the press must end, or every later one is refused
            error = f"the command could not be run: {type(failed).__name__}"
        with self._lock:
            self._acting, self._action_error, self._action_at = False, error, self._clock()
            self._again = self._busy
        self._refresh()

    def running(self) -> str | None:
        """The verb whose command runs now."""
        with self._lock:
            return self._verb if self._acting else None

    def close(self) -> None:
        """No read or command starts after this. One that runs goes on by itself (module header)."""
        with self._lock:
            self._closed = True
