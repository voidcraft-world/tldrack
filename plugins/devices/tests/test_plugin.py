"""Off until the operator turns it on; then the routes and the device list: this machine first, hosts.json
order after, a removed host stopped; and the opt-in lease and jobs readouts."""

import platform
import threading
import time

import pytest
from voidcraft_world_bridge.local_llm.hosts import RemoteHost

import bridge_plugin
from devices_plugin import mac
from devices_plugin import plugin as plugin_module
from devices_plugin.disk import DiskReading
from devices_plugin.history import History
from devices_plugin.plugin import DevicesPlugin
from devices_plugin.probe import Reading
from devices_plugin.power import Power, Thermal
from devices_plugin.sessions import Process
from devices_plugin.settings import DevicesSettings
from devices_plugin.vitals import IDLE_SECONDS, LOCAL_SECONDS, OPEN_SECONDS, Vitals, VitalsChecker

ON = DevicesSettings(enabled=True)
ROUTES = ["/plugin/devices/state", "/plugin/devices/vitals", "/plugin/devices/disk", "/plugin/devices/history"]
OFF_LINE = "  devices: off (set plugins.devices.enabled in settings.json, or press ENABLE on the Settings page's PLUGINS tab)"


def wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class Host:
    """The bridge's context: `log`, and the settings seam when `settings` is given."""

    def __init__(self, settings=None):
        self.lines = []
        if settings is not None:
            self.plugin_settings = lambda name: settings if name == "devices" else {}

    def log(self, line):
        self.lines.append(line)


class FakeSampler:
    def __init__(self, name, alias):
        self.name, self.alias = name, alias
        self.touched = 0
        self.closed = False

    def touch(self):
        self.touched += 1

    def close(self):
        self.closed = True

    def snapshot(self):
        return {"name": self.name, "local": False}


HOST_OUT = "os=Linux x86_64\ncores=4\nps.BAT0.type=Battery\nps.BAT0.capacity=18\nps.BAT0.status=Discharging\ntz.x86_pkg_temp=93000\ndf=/dev/sda2 2000 1500 500 75% /\n"


class Disks:
    """The vitals checker's machine: a clock the test moves, and every `ssh …` one-shot it would have run.
    A host's check runs in the call, so a reading is there on the same GET."""

    def __init__(self):
        self.now = 0.0
        self.ran: list[list[str]] = []
        self.local_reads = 0
        wall = lambda: 1_800_000_000 + self.now  # noqa: E731 — one clock, two readers
        self.checker = VitalsChecker(
            history=History(clock=wall),
            read_local=self.read_local,
            run=self.run,
            clock=lambda: self.now,
            wall=wall,
            spawn=lambda _name, work: work(),
        )

    def read_local(self):
        self.local_reads += 1
        return Vitals(
            disk=DiskReading(total=1000, free=400),
            power=Power(pct=100.0, status="full", ac=True, watts=0.0),
            thermal=Thermal(cpu_c=55.0, battery_c=30.0),
        )

    def run(self, argv):
        self.ran.append(argv)
        return HOST_OUT


@pytest.fixture
def disks():
    return Disks()


@pytest.fixture
def world(disks):
    hosts = [RemoteHost(name="compute-0", ssh="box2")]
    made: list[FakeSampler] = []

    def make(host):
        made.append(FakeSampler(host.name, host.ssh))
        return made[-1]

    plugin = DevicesPlugin(
        None,
        settings=ON,
        load=lambda: list(hosts),
        read=lambda: Reading(cores=1),
        read_sessions=dict,
        make_remote=make,
        vitals=disks.checker,
    )
    yield plugin, hosts, made
    plugin.close()


def test_state_lists_this_machine_then_each_host(world):
    plugin, _, made = world
    status, body = plugin.handle_request("GET", "/state", {}, None, {})
    assert status == 200
    assert body["version"] == 1 and body["sample_s"] == 2.0
    assert [d["name"] for d in body["devices"]] == ["local", "compute-0"]
    assert body["devices"][0]["local"] is True
    assert made[0].touched == 1


def test_samplers_are_reused_across_reads(world):
    plugin, _, made = world
    plugin.state()
    plugin.state()
    assert len(made) == 1 and made[0].touched == 2


def test_a_removed_or_repointed_host_is_stopped(world):
    plugin, hosts, made = world
    plugin.state()
    hosts[0] = RemoteHost(name="compute-0", ssh="box3")
    plugin.state()
    assert made[0].closed and not made[1].closed and made[1].alias == "box3"
    hosts.clear()
    body = plugin.state()
    assert made[1].closed
    assert [d["name"] for d in body["devices"]] == ["local"]


def test_routes_and_refusals(world):
    plugin, _, _ = world
    assert plugin.routes() == ROUTES
    assert plugin.handle_request("POST", "/state", {}, {}, {})[0] == 405
    assert plugin.handle_post("/state", {}, {})[0] == 405
    assert plugin.handle_post("/disk", {}, {})[0] == 405
    assert plugin.handle_get("/nope", {})[0] == 404
    assert plugin.handle_get("", {})[0] == 200


def test_close_stops_every_sampler(world):
    plugin, _, made = world
    plugin.state()
    plugin.close()
    assert made[0].closed


# ── the slow readouts: on every row, and on routes that start no sampler ────────────────────────

LOCAL_DISK = {"total": 1000, "free": 400, "age_s": 0.0, "error": None}
HOST_DISK = {"total": 2000 * 1024, "free": 500 * 1024, "age_s": 0.0, "error": None}
LOCAL_POWER = {"pct": 100.0, "status": "full", "ac": True, "watts": 0.0, "pct_per_h": None, "age_s": 0.0}
HOST_POWER = {"pct": 18.0, "status": "discharging", "ac": None, "watts": None, "pct_per_h": None, "age_s": 0.0}
HOST_THERMAL = {"cpu_c": 93.0, "battery_c": None, "age_s": 0.0}


def test_every_row_of_state_carries_its_disk_battery_and_temperature(world):
    plugin, _, _ = world
    devices = plugin.state()["devices"]
    assert [d["disk"] for d in devices] == [LOCAL_DISK, HOST_DISK]
    assert [d["power"] for d in devices] == [LOCAL_POWER, HOST_POWER]
    assert devices[1]["thermal"] == HOST_THERMAL


def test_the_vitals_route_reads_every_device_and_starts_no_sampler(world):
    plugin, _, made = world
    status, body = plugin.handle_request("GET", "/vitals", {}, None, {})
    assert status == 200 and [d["name"] for d in body["devices"]] == ["local", "compute-0"]
    host = body["devices"][1]
    assert (host["local"], host["disk"], host["power"], host["thermal"], host["error"]) == (
        False,
        HOST_DISK,
        HOST_POWER,
        HOST_THERMAL,
        None,
    )
    assert host["load"]["cores"] == 4
    assert made == [] and plugin._local.running is False


def test_the_history_route_reads_the_day_and_checks_nothing(world, disks):
    plugin, _, made = world
    plugin.vitals_state()
    ran = len(disks.ran)
    status, body = plugin.handle_request("GET", "/history", {"points": ["12"], "hours": ["1"]}, None, {})
    assert status == 200 and len(disks.ran) == ran and made == []
    assert (body["span_s"], body["step_s"], body["end"]) == (3600.0, 300.0, 1_800_000_000.0)
    host = body["devices"][1]
    assert host["series"]["battery"][-1] == 18.0 and host["series"]["temp"][-1] == 93.0 and host["series"]["disk"][-1] == 75.0
    assert host["power"] == HOST_POWER


@pytest.mark.parametrize(
    "query, span, buckets",
    [({}, 86400.0, 144), ({"hours": ["0"], "points": ["9999"]}, 3600.0, 288), ({"hours": ["x"], "points": ["-"]}, 86400.0, 144)],
    ids=["the default", "clamped", "not numbers"],
)
def test_the_history_query_is_held_to_its_bounds(world, query, span, buckets):
    plugin, _, _ = world
    body = plugin.history_state(query)
    assert body["span_s"] == span and len(body["devices"][0]["series"]["cpu"]) == buckets


def test_the_disk_route_reads_every_disk_and_starts_no_sampler(world):
    plugin, _, made = world
    status, body = plugin.handle_request("GET", "/disk", {}, None, {})
    assert (status, body) == (
        200,
        {
            "version": 1,
            "devices": [
                {"name": "local", "local": True, "disk": LOCAL_DISK},
                {"name": "compute-0", "local": False, "disk": HOST_DISK},
            ],
        },
    )
    assert made == [] and plugin._local.running is False


def test_a_closed_section_asks_a_host_every_five_minutes_and_an_open_one_each_minute(world, disks):
    plugin, _, _ = world
    plugin.vitals_state()
    disks.now += IDLE_SECONDS - 1
    plugin.disk_state()
    plugin.vitals_state()
    assert len(disks.ran) == 1
    plugin.state()  # the section opened: a reading this old is not one to watch a cleanup by
    assert len(disks.ran) == 2
    disks.now += OPEN_SECONDS - 1
    plugin.state()
    assert len(disks.ran) == 2
    disks.now += 1
    plugin.state()
    assert len(disks.ran) == 3


def test_this_machine_is_read_every_few_seconds_while_the_section_is_open(world, disks):
    plugin, _, _ = world
    plugin.vitals_state()
    disks.now += LOCAL_SECONDS
    assert plugin.vitals_state()["devices"][0]["disk"]["age_s"] == LOCAL_SECONDS and disks.local_reads == 1
    assert plugin.state()["devices"][0]["disk"]["age_s"] == 0.0 and disks.local_reads == 2


def test_a_removed_hosts_disk_goes_with_it(world, disks):
    plugin, hosts, _ = world
    plugin.disk_state()
    hosts.clear()
    assert [d["name"] for d in plugin.disk_state()["devices"]] == ["local"]
    assert disks.checker.disk("compute-0") is None


def test_no_disk_is_checked_after_close(world, disks):
    plugin, _, _ = world
    plugin.close()
    plugin.disk_state()
    assert disks.ran == []


@pytest.mark.skipif(platform.system() not in ("Darwin", "Linux"), reason="no local source")
def test_this_machine_reads_sane_numbers():
    first = mac.read_local()
    second = mac.read_local()
    assert first.cores and first.cores >= 1
    assert 0 < second.mem_used < second.mem_total
    assert second.ticks.total >= first.ticks.total and second.ticks.busy <= second.ticks.total


# ── off until the operator turns it on ─────────────────────────────────────────────────────────


@pytest.fixture()
def nothing_may_run(monkeypatch):
    """Every way the plugin could touch the machine, wired to fail the test."""

    def forbidden(*_args, **_kwargs):
        raise AssertionError("an off plugin touched the machine")

    for name in ("LocalSampler", "RemoteSampler", "VitalsChecker", "History", "load_hosts", "load_lease", "read_local"):
        monkeypatch.setattr(plugin_module, name, forbidden)
    monkeypatch.setattr(threading, "Thread", forbidden)


@pytest.mark.parametrize(
    "settings",
    [None, {}, {"enabled": False}, {"enabled": False, "lease": "/nope.py"}],
    ids=["no seam", "no settings", "false", "false with other keys"],
)
def test_off_by_default_builds_nothing_and_answers_like_an_absent_plugin(settings, nothing_may_run):
    host = Host(settings)
    plugin = bridge_plugin.create_plugin(host)
    assert plugin.enabled is False
    # One line, and nothing about the other keys: an off plugin does not read them.
    assert host.lines == [OFF_LINE]
    assert plugin.routes() == []
    for method in ("GET", "POST"):
        for route in ("/state", "/vitals", "/disk", "/history"):
            status, body = plugin.handle_request(method, route, {}, None, {})
            assert (status, body["error"], body["enabled"]) == (404, "off", False)
    assert plugin.handle_get("/state", {})[0] == 404
    assert plugin.handle_get("/disk", {})[0] == 404
    assert plugin.handle_post("/state", {}, {})[0] == 404
    assert plugin.state() == {"version": 1, "sample_s": 2.0, "devices": []}
    assert plugin.disk_state() == {"version": 1, "devices": []}
    assert plugin.vitals_state() == {"version": 1, "devices": []}
    assert plugin.history_state({})["devices"] == []
    plugin.close()


def test_a_non_boolean_enabled_is_reported_and_stays_off(nothing_may_run):
    host = Host({"enabled": "yes"})
    assert bridge_plugin.create_plugin(host).enabled is False
    assert host.lines == ["  devices: plugins.devices.enabled must be true or false; staying off", OFF_LINE]


def test_enabled_mounts_the_route_and_logs_nothing(monkeypatch):
    monkeypatch.setattr(plugin_module, "load_hosts", list)
    host = Host({"enabled": True})
    plugin = bridge_plugin.create_plugin(host)
    assert plugin.enabled is True and plugin.routes() == ROUTES
    assert host.lines == []
    plugin.close()


# ── the lease readout: only with a configured lease ────────────────────────────────────────────

LEASE = {"v": 1, "slots": [], "window": {"start": "03:00", "end": "07:00", "open": False}, "live": [], "unreadable": 0}


def lease_file(tmp_path, body):
    path = tmp_path / "my_lease.py"
    path.write_text(body)
    return path


def test_no_lease_setting_means_no_lease_key_and_no_import(monkeypatch):
    monkeypatch.setattr(plugin_module, "load_lease", lambda _path: pytest.fail("loaded a lease nobody configured"))
    plugin = DevicesPlugin(None, settings=ON, load=list, read=lambda: Reading(cores=1), read_sessions=dict)
    assert "lease" not in plugin.state()["devices"][0]
    plugin.close()


def test_a_configured_lease_is_read_on_the_samplers_thread(tmp_path):
    from dataclasses import replace

    path = lease_file(
        tmp_path,
        f"from dataclasses import dataclass\n\n@dataclass\nclass Slot:\n    name: str\n\ndef status():\n    return {LEASE!r}\n",
    )
    plugin = DevicesPlugin(None, settings=replace(ON, lease=path), load=list, read=lambda: Reading(cores=1), read_sessions=dict)
    assert "lease" in plugin.state()["devices"][0]
    assert wait_for(lambda: plugin.state()["devices"][0]["lease"] == LEASE)
    plugin.close()


@pytest.mark.parametrize(
    "body, why",
    [
        ("raise RuntimeError('broken on purpose')\n", "failed to load: RuntimeError: broken on purpose"),
        ("status = 3\n", "defines no callable status()"),
    ],
)
def test_a_lease_file_that_cannot_answer_costs_the_readout_not_the_plugin(tmp_path, body, why):
    from dataclasses import replace

    host = Host()
    plugin = DevicesPlugin(
        host, settings=replace(ON, lease=lease_file(tmp_path, body)), load=list, read=lambda: Reading(cores=1), read_sessions=dict
    )
    assert plugin.enabled and len(host.lines) == 1 and why in host.lines[0]
    assert "lease" not in plugin.state()["devices"][0]
    plugin.close()


# ── the jobs stream: only with a configured command ────────────────────────────────────────────


def test_a_configured_jobs_command_runs_per_host_by_name():
    from dataclasses import replace

    plugin = DevicesPlugin(
        None,
        settings=replace(ON, jobs=("/bin/jobs-tool", "--host", "{host}", "--every", "{seconds}")),
        load=list,
        read=lambda: Reading(cores=1),
    )
    sampler = plugin._make_remote(RemoteHost(name="compute-0", ssh="box2"))
    assert sampler._jobs_argv == ["/bin/jobs-tool", "--host", "compute-0", "--every", "10"]
    plugin.close()


def test_no_jobs_setting_means_no_jobs_stream():
    plugin = DevicesPlugin(None, settings=ON, load=list, read=lambda: Reading(cores=1))
    sampler = plugin._make_remote(RemoteHost(name="compute-0", ssh="box2"))
    assert sampler._jobs_argv is None and "jobs" not in sampler.snapshot()
    plugin.close()


def test_this_machines_row_carries_its_cpu_causes_and_a_hosts_does_not(monkeypatch):
    from dataclasses import replace
    from functools import partial

    now = [1000.0]

    def listing(*, daemons, meter):
        now[0] += 10
        meter.begin()
        meter.add({7: Process(7, 1, 1, "python -m demo --token=sekret", 0.0, now[0] / 2, 500.0)}, {7: "demo"})
        return {"sessions": [], "more": 0, "orphans": {"rss": 0, "procs": 0}}

    monkeypatch.setattr(plugin_module, "read_session_memory", listing)
    # Its own clock and no machine meter: a busy machine would put its own cores in `other`.
    meter = partial(plugin_module.CauseMeter, clock=lambda: now[0], times=dict, ticks=lambda: (None, None))
    monkeypatch.setattr(plugin_module, "CauseMeter", meter)
    plugin = DevicesPlugin(
        None,
        settings=replace(ON, causes={"tests": ("demo",)}),
        load=lambda: [RemoteHost(name="compute-0", ssh="box2")],
        read=lambda: Reading(cores=1),
        make_remote=lambda host: FakeSampler(host.name, host.ssh),
    )
    # Sampled by hand before the first GET, which starts the sampler's own thread.
    assert plugin._local.snapshot()["cpu_causes"] is None
    plugin._local._sample_sessions()
    plugin._local._sample_sessions()
    body = plugin.state()
    local, host = body["devices"]
    assert "cpu_causes" not in host
    top = local["cpu_causes"]["causes"][0]
    assert top == {"cause": "tests", "cores": 0.5, "sessions": [{"session": "demo", "cores": 0.5}], "more": 0}
    assert "sekret" not in str(body) and "python" not in str(body)
    plugin.close()
