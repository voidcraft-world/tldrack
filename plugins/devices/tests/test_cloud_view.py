"""Rented machines: two yeses before anything runs, every field rebuilt, a machine sampled only while it is up, and
one command at a time. The operator's tool is a fake; no test reaches a cloud."""

import json
import os
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection

import pytest
from voidcraft_world_bridge.local_llm.hosts import RemoteHost
from voidcraft_world_bridge.server import build_handler, make_server

from devices_plugin.cloud_view import (
    CLOSED_SECONDS,
    CLOUD_STATES,
    FEATURE,
    OPEN_SECONDS,
    CloudReader,
    parse_cloud,
    read_cloud,
    run_action,
)
from devices_plugin.history import History
from devices_plugin.plugin import DevicesPlugin
from devices_plugin.probe import Reading
from devices_plugin.settings import CloudCommands, DevicesSettings, parse_settings
from devices_plugin.vitals import VitalsChecker

COMMANDS = CloudCommands(("/bin/cloud", "list"), ("/bin/cloud", "start"), ("/bin/cloud", "stop"))
MACHINE = {
    "name": "rented-0",
    "provider": "example",
    "state": "live",
    "type": "large",
    "region": "north",
    "ssh": "rented-alias",
    "started_at": "2026-01-02T03:04:05Z",
    "ends_at": "2026-01-02T05:04:05Z",
    "reclaim_at": None,
    "usd_per_h": 0.5,
    "usd_spent": 0.25,
}
OFF = {**MACHINE, "state": "off", "ssh": None, "started_at": None, "ends_at": None, "usd_per_h": None, "usd_spent": None}
LIST = {"machines": [MACHINE], "usd_limit": 10, "usd_total": 1.5, "can_start": True, "why_not": None}


#: What the fake bridge takes for the operator's press.
PROOF = {"x-proof": "operator"}


def listing(*machines, **changes):
    return {**LIST, "machines": list(machines), **changes}


def wait_for(ready, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ready():
            return True
        time.sleep(0.005)
    return False


class Context:
    def __init__(self, on=True):
        self.on = on
        self.lines = []

    def feature_on(self, key):
        return self.on and key == FEATURE

    def operator_refusal(self, headers):
        return None if headers.get("x-proof") == "operator" else "no secret"

    def log(self, line):
        self.lines.append(line)


class Sampler:
    def __init__(self, host):
        self.name, self.alias, self.closed = host.name, host.ssh, False

    def touch(self):
        pass

    def close(self):
        self.closed = True

    def snapshot(self):
        return {"name": self.name, "local": False, "cpu_busy": 1.5, "jobs": {"rows": []}}


class World:
    """A plugin over a fake tool, on a clock the test moves. Work runs in the call unless `held` keeps it."""

    def __init__(self, *, on=True, configured=True, hosts=()):
        self.now, self.answer, self.error = 0.0, LIST, None
        self.ran: list[str] = []
        self.held: list | None = None
        self.samplers: list[Sampler] = []
        self.context = Context(on)
        self.reader = CloudReader(COMMANDS, read=self.read, act=self.act, clock=lambda: self.now, spawn=self.spawn)
        self.plugin = DevicesPlugin(
            self.context,
            settings=DevicesSettings(enabled=True, cloud=COMMANDS if configured else None),
            load=lambda: list(hosts),
            read=lambda: Reading(cores=1),
            read_sessions=dict,
            make_remote=self.sampler,
            vitals=VitalsChecker(history=History(), run=lambda _argv: "", spawn=lambda _name, _work: None),
            cloud=self.reader,
        )

    def spawn(self, _name, work):
        if self.held is None:
            work()
        else:
            self.held.append(work)

    def read(self, argv):
        self.ran.append(argv[-1])
        return self.answer

    def act(self, argv):
        self.ran.append(argv[-1])
        return self.error

    def sampler(self, host):
        self.samplers.append(Sampler(host))
        return self.samplers[-1]

    def post(self, verb, query=None, body=None):
        return self.plugin.handle_request("POST", f"/cloud/{verb}", query or {}, body, PROOF)


@pytest.fixture
def world():
    made = World()
    yield made
    made.plugin.close()


# ── what `list` prints ──────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("state", CLOUD_STATES)
def test_every_state_parses(state):
    assert parse_cloud(json.dumps(listing({**MACHINE, "state": state})))["machines"][0]["state"] == state


@pytest.mark.parametrize("state", ["hibernating", "LIVE", None, 3, ["live"]])
def test_a_state_it_does_not_know_reads_as_failed(state):
    assert parse_cloud(json.dumps(listing({**MACHINE, "state": state})))["machines"][0]["state"] == "failed"


def test_only_the_documented_fields_are_kept_whole_or_after_a_banner():
    odd = {**LIST, "machines": [{**MACHINE, "address": "secret"}], "account": "secret"}
    assert parse_cloud("signed in\n" + json.dumps(odd)) == parse_cloud(json.dumps(odd, indent=2)) == LIST


def test_a_field_that_does_not_validate_is_none():
    raw = {
        **MACHINE,
        "ssh": "-oProxyCommand=x",
        "started_at": "2026-01-02T03:04:05",
        "ends_at": "2026-01-02T07:04:05.5+02:00",
        "reclaim_at": 7,
        "usd_per_h": -1,
        "usd_spent": True,
        "type": "x" * 500,
    }
    parsed = parse_cloud(json.dumps({"machines": [raw], "usd_limit": 10**400, "can_start": "yes", "why_not": "no sign-in"}))
    machine = parsed["machines"][0]
    assert [machine[key] for key in ("ssh", "started_at", "reclaim_at", "usd_per_h", "usd_spent")] == [None] * 5
    assert machine["ends_at"] == "2026-01-02T05:04:05Z" and len(machine["type"]) == 120
    assert (parsed["usd_limit"], parsed["can_start"], parsed["why_not"]) == (None, False, "no sign-in")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not signed in",
        "[]",
        "{}",
        '{"machines": {}}',
        '{"machines": [{"name": "a b"}]}',
        '{"machines": [{"name": "local"}]}',
        json.dumps(listing(*[MACHINE] * 17)),
    ],
)
def test_output_that_would_hide_a_machine_is_no_readout(text):
    assert parse_cloud(text) is None


def test_a_list_that_fails_says_why():
    def done(code, out="", err=""):
        return lambda argv: subprocess.CompletedProcess(argv, code, out, err)

    assert read_cloud(COMMANDS.list_argv, done(0, json.dumps(LIST))) == LIST
    assert read_cloud(COMMANDS.list_argv, done(1, "", "one\nsign in first\n")) == {"error": "sign in first"}
    assert read_cloud(COMMANDS.list_argv, done(0, "hello")) == {"error": "cloud printed no cloud readout"}


# ── two yeses ───────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("how", [{"on": False}, {"configured": False}])
def test_off_or_unconfigured_runs_nothing_and_adds_no_key(how):
    world = World(**how)
    assert set(world.plugin.state()) == {"version", "sample_s", "devices"}
    assert set(world.plugin.vitals_state()) == {"version", "devices"}
    assert not [route for route in world.plugin.routes() if "cloud" in route]
    for verb in ("start", "stop"):
        status, body = world.post(verb)
        assert status == 404 and "plugins.devices.cloud" in body["hint"]
        assert world.plugin.handle_get(f"/cloud/{verb}", {})[0] == 404
    assert world.ran == [] and world.samplers == []
    world.plugin.close()


def test_the_switch_works_at_once_and_drops_the_machine(world):
    world.plugin.state()
    world.context.on = False
    assert "cloud" not in world.plugin.state() and world.samplers[0].closed


# ── the row and its samples ─────────────────────────────────────────────────────────────────────


def test_state_carries_the_readout_and_a_live_machines_samples(world):
    body = world.plugin.state()
    assert body["cloud"] == {**LIST, "age_s": 0.0, "error": None, "action": None}
    assert [device["name"] for device in body["devices"]] == ["local", "rented-0"]
    row = body["devices"][1]
    assert row["cloud"] is True and row["cpu_busy"] == 1.5 and "jobs" in row
    assert "cloud" not in body["devices"][0] and world.samplers[0].alias == "rented-alias"
    vitals = world.plugin.vitals_state()
    assert vitals["cloud"]["machines"] == [MACHINE] and vitals["devices"][1]["cloud"] is True


@pytest.mark.parametrize("state", CLOUD_STATES)
def test_only_a_machine_that_answers_ssh_is_sampled(world, state):
    world.answer = listing({**MACHINE, "state": state}, {**MACHINE, "name": "no-alias", "ssh": None})
    names = [device["name"] for device in world.plugin.state()["devices"]]
    assert names == (["local", "rented-0"] if state in ("live", "reclaiming") else ["local"])


def test_a_machine_that_ends_drops_its_sampler(world):
    world.plugin.state()
    world.answer = listing(OFF)
    world.now += OPEN_SECONDS
    body = world.plugin.state()
    assert world.samplers[0].closed and [device["name"] for device in body["devices"]] == ["local"]
    assert body["cloud"]["machines"] == [OFF]


def test_a_host_of_the_file_keeps_its_name():
    world = World(hosts=[RemoteHost(name="rented-0", ssh="mine")])
    devices = world.plugin.state()["devices"]
    assert [sampler.alias for sampler in world.samplers] == ["mine"] and "cloud" not in devices[1]
    world.plugin.close()


# ── when `list` runs ────────────────────────────────────────────────────────────────────────────


def test_an_open_section_reads_every_15_seconds(world):
    world.plugin.state()
    world.now += OPEN_SECONDS - 1
    world.plugin.state()
    assert world.ran == ["list"]
    world.now += 1
    world.plugin.state()
    assert world.ran == ["list", "list"]


def test_a_closed_section_reads_once_a_minute_and_only_while_a_machine_is_not_off(world):
    assert world.plugin.vitals_state()["cloud"]["age_s"] is None and world.ran == []
    world.plugin.state()
    world.now += CLOSED_SECONDS - 1
    world.plugin.vitals_state()
    assert len(world.ran) == 1
    world.answer = listing(OFF)
    world.now += 1
    world.plugin.vitals_state()
    assert len(world.ran) == 2
    world.now += 10 * CLOSED_SECONDS
    world.plugin.vitals_state()
    assert len(world.ran) == 2


def test_a_read_never_waits_and_never_runs_two_at_once(world):
    world.held = []
    assert world.plugin.state()["cloud"]["age_s"] is None
    world.now += 10 * OPEN_SECONDS
    world.plugin.state()
    assert len(world.held) == 1


def test_a_failed_read_keeps_the_machines_and_allows_no_start(world):
    world.plugin.state()
    world.answer = {"error": "no answer"}
    world.now += OPEN_SECONDS
    cloud = world.plugin.state()["cloud"]
    assert cloud["machines"] == [MACHINE] and cloud["age_s"] == OPEN_SECONDS
    assert (cloud["can_start"], cloud["why_not"], cloud["error"]) == (False, "no answer", "no answer")
    world.answer = LIST
    world.now += OPEN_SECONDS
    assert world.plugin.state()["cloud"]["error"] is None and not world.samplers[0].closed


# ── start and stop ──────────────────────────────────────────────────────────────────────────────


def test_a_press_runs_its_command_once_and_reads_what_it_did(world):
    assert world.post("start") == (202, {"ok": True, "verb": "start"})
    assert world.ran == ["start", "list"]
    world.now += 3
    assert world.plugin.vitals_state()["cloud"]["action"] == {"verb": "start", "state": "done", "age_s": 3.0, "error": None}
    world.error = "over the limit"
    assert world.post("stop", body={})[0] == 202
    assert world.plugin.state()["cloud"]["action"] == {"verb": "stop", "state": "failed", "age_s": 0.0, "error": "over the limit"}


def test_a_press_while_one_runs_is_refused_and_holds_a_restart(world):
    world.held = []
    assert world.post("start")[0] == 202
    for verb in ("start", "stop"):
        status, body = world.post(verb)
        assert status == 409 and body["error"] == "start is still running"
    assert len(world.held) == 1 and world.plugin.busy_reasons() == ["cloud machine start"]
    assert world.plugin.vitals_state()["cloud"]["action"]["state"] == "running"
    world.held.pop(0)()
    assert world.ran == ["start"] and world.plugin.busy_reasons() == []


def test_two_presses_at_the_same_moment_run_one_command():
    release, ran, gate = threading.Event(), [], threading.Barrier(8)

    def act(argv):
        ran.append(argv)
        release.wait(5)

    reader = CloudReader(COMMANDS, read=lambda _argv: LIST, act=act)
    answers = []

    def press():
        gate.wait(5)
        answers.append(reader.press("start"))

    threads = [threading.Thread(target=press) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert answers.count(None) == 1 and len(answers) == 8
    release.set()
    assert wait_for(lambda: reader.running() is None) and len(ran) == 1


def test_a_read_that_was_out_when_a_command_ended_is_followed_by_another(world):
    world.held = []
    world.plugin.state()  # a read is out
    world.post("stop")
    read, stop = world.held
    stop()
    assert len(world.held) == 2  # no second read beside the first
    read()
    assert world.ran == ["stop", "list", "list"]


def test_a_press_takes_nothing_from_the_page(world):
    assert world.post("start", body={"minutes": 600})[0] == 400
    assert world.post("start", query={"minutes": ["600"]})[0] == 400
    assert world.plugin.handle_get("/cloud/start", {})[0] == 405
    assert world.ran == []


def test_a_press_needs_the_bridges_own_write_admission(world):
    server = make_server(0, build_handler({"devices": world.plugin}))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(headers):
        connection = HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        connection.request("POST", "/plugin/devices/cloud/start", headers=headers)
        status = connection.getresponse().status
        connection.close()
        return status

    try:
        assert post({"Origin": "https://example.com"}) == 403 and post({"Host": "example.com"}) == 403
        assert world.ran == []
        assert post({}) == 403 and world.ran == [], "a plain client is no operator"
        assert post({"X-Proof": "operator"}) == 202 and world.ran == ["start", "list"]
    finally:
        server.shutdown()
        server.server_close()


def test_nobody_presses_on_a_host_that_cannot_tell_who_does(world):
    assert world.plugin.handle_post("/cloud/start", {}, None)[0] == 403, "no headers, no proof"
    world.context.operator_refusal = None
    status, body = world.post("start")
    assert status == 403 and "cannot tell" in body["error"] and world.ran == []


def test_a_command_answers_with_its_last_error_line():
    def script(code):
        return (sys.executable, "-c", code)

    assert run_action(script("print('fine')")) is None
    assert run_action(script("import sys; print('one\\nover the limit', file=sys.stderr); sys.exit(1)")) == "over the limit"
    assert run_action(script("import sys; sys.exit(3)")).endswith("exited (3)")
    assert "did not end in" in run_action(script("import time; time.sleep(60)"), timeout=0.2)
    assert run_action(("/no/such/tool",)) == "tool: No such file or directory"


FAKE_SSH = """#!/bin/sh
# Runs what ssh would send to the other machine, here.
while [ "$1" != "--" ]; do shift; done
[ "$2" = rented-alias ] || exit 9
shift 2
exec sh -c "$*"
"""


def test_a_fake_tool_and_a_fake_ssh_make_a_cloud_row_with_its_samples(tmp_path, monkeypatch):
    """The whole path but the network: settings.json's words, a real `list` process, a real sample stream."""
    (tmp_path / "ssh").write_text(FAKE_SSH)
    tool = tmp_path / "cloud"
    tool.write_text(f"#!/bin/sh\ncat <<'END'\n{json.dumps(LIST)}\nEND\n")
    for script in (tmp_path / "ssh", tool):
        script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    settings = parse_settings({"enabled": True, "cloud": dict.fromkeys(("list", "start", "stop"), [str(tool)])}, pytest.fail)
    plugin = DevicesPlugin(Context(), settings=settings, load=list, read=lambda: Reading(cores=1), read_sessions=dict)

    def rented():
        return [device for device in plugin.state()["devices"] if device.get("cloud")]

    try:
        # The stream's first block is the core count alone; the next is a sample.
        assert wait_for(lambda: any(row["mem_total"] for row in rented()), seconds=20)
        row = rented()[0]
        assert row["name"] == "rented-0" and row["state"] == "up" and row["cores"] > 0
        assert plugin.state()["cloud"]["machines"] == [MACHINE]
    finally:
        plugin.close()
