"""The devices plugin: CPU, memory, swap, GPU, disk, battery and temperature of this machine and every compute host.

    GET /state    {"version", "sample_s", "devices": [device, …]}, this machine first, then hosts.json order
    GET /vitals   {"version", "devices": [{"name", "local", "age_s", "error", "disk", "power", "thermal", "load"}, …]}
    GET /disk     {"version", "devices": [{"name", "local", "disk"}, …]}
    GET /history  {"version", "span_s", "step_s", "end", "devices": [{"name", "local", "series", "power", "thermal"}, …]}

    POST /cloud/start, /cloud/stop    the operator's own command, once (cloud_view.py)

What each field means, and the optional `cloud`, `session_memory`, `cpu_causes`, `lease`, `test_gate` and `jobs`: the README's § Route.
What the numbers mean: probe.py and power.py. What a GET costs, and why it never blocks: sampler.py.
The shape only ever gains keys.

`/vitals` and `/disk` start no sampler, so the rack reads them while the DEVICES section is closed:
why the slow readings have routes of their own is owned by vitals.py — see the note there. `/disk`
is `/vitals`'s disk alone, kept for a page one release behind. `/history` reads the day of points
those checks left (history.py) and starts no check at all: the office's graphs.

The host list is the bridge core's `hosts.json`, read through its owner (`load_hosts`) on every
GET, so a host added to the file shows up on the next poll.

── OFF UNTIL THE OPERATOR TURNS IT ON ────────────────────────────────────────
Sampling forks ssh streams to other machines, so nothing happens until `plugins.devices.enabled`
is `true` (README § Settings). Off, the plugin stays mounted — a `create_plugin` that returned
nothing would be logged as a load failure — but it builds nothing: no sampler, no thread, no
subprocess, no settings past `enabled`. It advertises no routes and answers every request 404
`{"error": "off"}`, which is what a bridge without the plugin answers, so the rack's DEVICES
section simply does not appear.

For a read, the host's guard is the whole policy: any client the bridge admits may ask. A GET cannot amplify cost: it keeps at most one sampler per device
alive, and each winds down on its own. The two POSTs exist only while the operator has both named
the commands and switched CLOUD MACHINES on. They spend the operator's money, so each needs the
operator's own press (`operator_refusal`, `bridge/tldrack/decision_secret.py`): an agent's shell is
refused, and so is everybody on a host that cannot tell. Each runs its command as it is written,
takes nothing else from the request, and one runs at a time.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable, Mapping

from voidcraft_world_bridge.local_llm.hosts import LOCAL, RemoteHost, load_hosts
from voidcraft_world_bridge.local_llm.tunnel import SSH_OPTIONS

from devices_plugin.cause_meter import CauseMeter
from devices_plugin.cloud_view import CLOUD_VERBS, FEATURE as CLOUD_HOSTS, OPEN_SECONDS as CLOUD_OPEN_SECONDS, CloudReader
from devices_plugin.gate_view import FEATURE as TEST_GATE, GateReader
from devices_plugin.history import MAX_BUCKETS, MIN_BUCKETS, SPAN_SECONDS, History, default_path
from devices_plugin.lease_view import load_lease
from devices_plugin.mac import read_local
from devices_plugin.probe import Reading
from devices_plugin.sampler import SAMPLE_SECONDS, DeviceSampler, LocalSampler, RemoteSampler, jobs_argv
from devices_plugin.sessions import read_session_memory
from devices_plugin.settings import ENABLE_HINT, PLUGIN_NAME, DevicesSettings, read_settings
from devices_plugin.vitals import IDLE_SECONDS, LOCAL_SECONDS, OPEN_SECONDS, VitalsChecker

STATE_VERSION = 1
ROUTE = "/state"
DISK_ROUTE = "/disk"
VITALS_ROUTE = "/vitals"
HISTORY_ROUTE = "/history"
#: `/cloud/start` and `/cloud/stop` → the verb each presses.
CLOUD_ROUTES = {f"/cloud/{verb}": verb for verb in CLOUD_VERBS}
#: What `/history` serves when the query names nothing: the whole day, in ten-minute buckets.
DEFAULT_BUCKETS = 144
#: What a press is told while the cloud commands are not named or not switched on.
CLOUD_HINT = f"name the commands in plugins.{PLUGIN_NAME}.cloud and switch Cloud machines on, on the Settings page"
#: Every route's answer while the plugin is off (module header).
OFF_ANSWER = {"error": "off", "enabled": False, "plugin": PLUGIN_NAME, "hint": ENABLE_HINT}


class DevicesPlugin:
    name = PLUGIN_NAME

    def __init__(
        self,
        context,
        *,
        settings: DevicesSettings | None = None,
        load: Callable[[], list[RemoteHost]] = load_hosts,
        read: Callable[[], Reading] = read_local,
        read_sessions: Callable[[], dict] | None = None,
        read_lease: Callable[[], dict] | None = None,
        make_remote: Callable[[RemoteHost], DeviceSampler] | None = None,
        vitals: VitalsChecker | None = None,
        cloud: CloudReader | None = None,
    ) -> None:
        """`settings` defaults to the operator's, read from `context`. The rest are seams for tests;
        left out, `read_sessions` honours `daemons` and feeds the CPU causes, `read_lease` is the configured `lease` file's
        `status`, a remote sampler runs the configured `jobs` command, `vitals` checks over ssh and
        keeps its history in the bridge's state directory, and `cloud` runs the configured commands."""
        self._context = context
        self._lock = threading.Lock()
        self._remote: dict[str, DeviceSampler] = {}
        self._local: LocalSampler | None = None
        self._vitals: VitalsChecker | None = None
        self._gate: GateReader | None = None
        self._cloud: CloudReader | None = None
        #: The host file's reader. Off, it is `list`: no file is read, and there are no hosts.
        self._load: Callable[[], list[RemoteHost]] = list
        self.settings = settings if settings is not None else read_settings(context, self._log)
        if not self.settings.enabled:
            self._log(f"  {PLUGIN_NAME}: off ({ENABLE_HINT})")
            return
        self._load = load
        jobs = self.settings.jobs
        self._make_remote = make_remote or (
            lambda host: RemoteSampler(
                host.name, host.ssh, ssh_options=SSH_OPTIONS, jobs_argv=jobs_argv(jobs, host.name) if jobs else None
            )
        )
        if read_lease is None and self.settings.lease is not None:
            read_lease, problem = load_lease(self.settings.lease)
            if problem:
                self._log(f"  {PLUGIN_NAME}: lease {problem}; no lease readout")
        if self.settings.test_gate is not None:
            self._gate = GateReader(self.settings.test_gate)
        if self.settings.cloud is not None:
            self._cloud = cloud if cloud is not None else CloudReader(self.settings.cloud)
        causes = None
        if read_sessions is None:
            causes = CauseMeter(self.settings.causes)
            read_sessions = functools.partial(read_session_memory, daemons=self.settings.daemons, meter=causes)
        self._local = LocalSampler(LOCAL, read, read_sessions=read_sessions, read_lease=read_lease, causes=causes)
        self._vitals = vitals if vitals is not None else VitalsChecker(ssh_options=SSH_OPTIONS, history=History(default_path()))

    @property
    def enabled(self) -> bool:
        return self.settings.enabled

    def _log(self, line: str) -> None:
        log = getattr(self._context, "log", None)
        if callable(log):
            log(line)

    def routes(self) -> list[str]:
        if not self.enabled:
            return []
        routes = [ROUTE, VITALS_ROUTE, DISK_ROUTE, HISTORY_ROUTE, *(CLOUD_ROUTES if self._cloud_on() else ())]
        return [f"/plugin/{self.name}{route}" for route in routes]

    def busy_reasons(self) -> list[str]:
        """A cloud command outlives a restart, but the new bridge would not know it runs and would let a second one start."""
        verb = self._cloud.running() if self._cloud is not None else None
        return [f"cloud machine {verb}"] if verb else []

    def close(self) -> None:
        with self._lock:
            samplers = [sampler for sampler in (self._local, *self._remote.values()) if sampler is not None]
            self._remote = {}
        for sampler in samplers:
            sampler.close()
        if self._vitals is not None:
            self._vitals.close()
        if self._cloud is not None:
            self._cloud.close()

    def _switched_on(self, feature: str) -> bool:
        """The bridge's Settings page switch; off on a host that has none."""
        feature_on = getattr(self._context, "feature_on", None)
        return bool(feature_on(feature)) if callable(feature_on) else False

    def _cloud_on(self) -> CloudReader | None:
        """The operator's cloud tool, while it is both named and switched on."""
        return self._cloud if self._cloud is not None and self._switched_on(CLOUD_HOSTS) else None

    # -- reading ---------------------------------------------------------------------------------
    def _hosts(self, cloud: CloudReader | None) -> tuple[list[RemoteHost], set[str]]:
        """Every machine to read beside this one: the host file's, then the rented ones that answer, and the names
        of those. A rented machine is never written to the host file: other tools pick hosts from it to run work on.
        One whose name the file already has is that host, and is not read twice."""
        hosts = self._load()
        if cloud is None:
            return hosts, set()
        taken = {LOCAL, *(host.name for host in hosts)}
        rented = [host for host in cloud.hosts() if host.name not in taken]
        return [*hosts, *rented], {host.name for host in rented}

    def _samplers(self, hosts: list[RemoteHost]) -> list[DeviceSampler]:
        """This machine, then one sampler per host. A host that is gone (removed from the file, or a rented
        machine that ended), or re-pointed at another alias, has its stream stopped here."""
        if self._local is None:
            return []  # off: never sampled (every route already answered 404)
        stale: list[DeviceSampler] = []
        with self._lock:
            by_name = {host.name: host for host in hosts}
            for name, sampler in list(self._remote.items()):
                host = by_name.get(name)
                if host is None or getattr(sampler, "alias", host.ssh) != host.ssh:
                    stale.append(self._remote.pop(name))
            for host in hosts:
                if host.name not in self._remote:
                    self._remote[host.name] = self._make_remote(host)
            ordered = [self._local, *(self._remote[host.name] for host in hosts)]
        for sampler in stale:
            sampler.close()
        return ordered

    def _devices(self, hosts: list[RemoteHost]) -> list[tuple[str, str | None]]:
        """`(name, alias)` of this machine, then every host; alias None is this machine."""
        return [(LOCAL, None), *((host.name, host.ssh) for host in hosts)]

    def _ask(self, hosts: list[RemoteHost], max_age: float, local_max_age: float) -> list[tuple[str, str | None]]:
        """Ask every device's vitals to be no older than `max_age` seconds (this machine `local_max_age`).
        When a check runs and what it costs: owned by vitals.py — see the note there. None while off."""
        if self._vitals is None:
            return []  # off: never checked
        devices = self._devices(hosts)
        self._vitals.keep(name for name, _alias in devices)
        for name, alias in devices:
            self._vitals.want(name, alias, max_age if alias is not None else local_max_age)
        return devices

    def state(self) -> dict:
        cloud = self._cloud_on()
        readout = cloud.latest(CLOUD_OPEN_SECONDS) if cloud is not None else None
        hosts, rented = self._hosts(cloud)
        samplers = self._samplers(hosts)
        for sampler in samplers:
            sampler.touch()
        # Somebody is looking at the rows: this machine's disk shows a cleanup land within seconds.
        self._ask(hosts, OPEN_SECONDS, LOCAL_SECONDS)
        devices = []
        for sampler in samplers:
            row = {**sampler.snapshot(), "disk": None, "power": None, "thermal": None}
            if self._vitals is not None:
                vitals = self._vitals.snapshot(sampler.name)
                row.update(disk=self._vitals.disk(sampler.name), power=vitals["power"], thermal=vitals["thermal"])
            if sampler is self._local and self._gate is not None and self._switched_on(TEST_GATE):
                row["test_gate"] = self._gate.latest()
            if sampler.name in rented:
                row["cloud"] = True
            devices.append(row)
        body = {"version": STATE_VERSION, "sample_s": SAMPLE_SECONDS, "devices": devices}
        return body if readout is None else {**body, "cloud": readout}

    def vitals_state(self) -> dict:
        """`/vitals`: asked at the closed section's cadence, and no sampler is touched."""
        vitals = self._vitals
        cloud = self._cloud_on()
        readout = cloud.latest_closed() if cloud is not None else None
        hosts, rented = self._hosts(cloud)
        devices = self._ask(hosts, IDLE_SECONDS, IDLE_SECONDS)
        rows = (
            []
            if vitals is None
            else [
                {
                    "name": name,
                    "local": alias is None,
                    **({"cloud": True} if name in rented else {}),
                    **vitals.snapshot(name),
                    "disk": vitals.disk(name),
                }
                for name, alias in devices
            ]
        )
        body = {"version": STATE_VERSION, "devices": rows}
        return body if readout is None else {**body, "cloud": readout}

    def disk_state(self) -> dict:
        """`/disk`: `/vitals`'s disks alone, for a page one release behind."""
        vitals = self._vitals
        devices = self._ask(self._hosts(self._cloud_on())[0], IDLE_SECONDS, IDLE_SECONDS)
        rows = (
            []
            if vitals is None
            else [{"name": name, "local": alias is None, "disk": vitals.disk(name)} for name, alias in devices]
        )
        return {"version": STATE_VERSION, "devices": rows}

    def history_state(self, query: Mapping[str, list[str]]) -> dict:
        """`/history[?hours=1..24][&points=12..288]`: the day's points, bucketed; starts no check."""
        hours = _bounded(query, "hours", int(SPAN_SECONDS // 3600), 1, int(SPAN_SECONDS // 3600))
        buckets = _bounded(query, "points", DEFAULT_BUCKETS, MIN_BUCKETS, MAX_BUCKETS)
        span = hours * 3600.0
        vitals = self._vitals
        rows: list[dict] = []
        end = None
        if vitals is not None:
            end = vitals.wall()
            for name, alias in self._devices(self._hosts(self._cloud_on())[0]):
                snapshot = vitals.snapshot(name)
                rows.append(
                    {
                        "name": name,
                        "local": alias is None,
                        "series": vitals.history.series(name, span_s=span, buckets=buckets, now=end),
                        "power": snapshot["power"],
                        "thermal": snapshot["thermal"],
                    }
                )
        return {"version": STATE_VERSION, "span_s": span, "step_s": span / buckets, "end": end, "devices": rows}

    # -- routes ----------------------------------------------------------------------------------
    def handle_request(
        self, method: str, subpath: str, query: dict[str, list[str]], body: dict | None, headers: Mapping[str, str] | None
    ) -> tuple:
        if not self.enabled:
            return 404, dict(OFF_ANSWER)
        if method == "POST" and subpath in CLOUD_ROUTES:
            return self._press(CLOUD_ROUTES[subpath], query, body, headers)
        if method != "GET":
            routes = ", ".join((ROUTE, VITALS_ROUTE, DISK_ROUTE, HISTORY_ROUTE))
            return 405, {"ok": False, "plugin": PLUGIN_NAME, "error": f"use GET on {routes}"}
        return self.handle_get(subpath, query)

    def _press(self, verb: str, query: Mapping[str, list[str]], body: dict | None, headers: Mapping[str, str] | None) -> tuple:
        """202 once the command runs, 409 while one does, 403 to anybody but the operator (module header). The answer is in `cloud.action`, on the next read."""
        cloud = self._cloud_on()
        if cloud is None:
            return 404, {"ok": False, "plugin": PLUGIN_NAME, "error": "cloud machines are off", "hint": CLOUD_HINT}
        refusal = getattr(self._context, "operator_refusal", None)
        why = refusal(headers or {}) if callable(refusal) else "this host cannot tell who presses"
        if why is not None:
            return 403, {"ok": False, "plugin": PLUGIN_NAME, "error": f"a cloud machine is the operator's: {why}"}
        if query or body:
            return 400, {"ok": False, "plugin": PLUGIN_NAME, "error": f"/cloud/{verb} takes no argument"}
        refused = cloud.press(verb)
        if refused is not None:
            return 409, {"ok": False, "plugin": PLUGIN_NAME, "error": refused}
        self._log(f"  {PLUGIN_NAME}: cloud {verb} pressed")
        return 202, {"ok": True, "verb": verb}

    def handle_get(self, subpath: str, query: dict[str, list[str]]) -> tuple:
        if not self.enabled:
            return 404, dict(OFF_ANSWER)
        if subpath == DISK_ROUTE:
            return 200, self.disk_state()
        if subpath == VITALS_ROUTE:
            return 200, self.vitals_state()
        if subpath == HISTORY_ROUTE:
            return 200, self.history_state(query)
        if subpath in CLOUD_ROUTES and self._cloud_on() is not None:
            return 405, {"ok": False, "plugin": PLUGIN_NAME, "error": f"use POST on {subpath}"}
        if subpath not in ("", "/", ROUTE):
            return 404, {"ok": False, "plugin": PLUGIN_NAME, "error": f"unknown route {subpath}"}
        return 200, self.state()

    def handle_post(self, subpath: str, query: dict[str, list[str]], body: dict | None) -> tuple:
        return self.handle_request("POST", subpath, query, body, None)


def _bounded(query: Mapping[str, list[str]], key: str, default: int, low: int, high: int) -> int:
    """A whole-number query value clamped to `low`..`high`; `default` when absent or not a number."""
    values = query.get(key) or []
    try:
        value = int(values[0]) if values else default
    except ValueError:
        value = default
    return min(max(value, low), high)
