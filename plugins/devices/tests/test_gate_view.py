"""The test gate readout: two yeses before anything runs, fields rebuilt, and a GET that never waits."""

import json
import subprocess
import threading
import time
from dataclasses import replace

import pytest

from devices_plugin.gate_view import EVERY_SECONDS, FEATURE, GateReader, parse_gate, read_gate
from devices_plugin.plugin import DevicesPlugin
from devices_plugin.probe import Reading
from devices_plugin.settings import DevicesSettings

ARGV = ("/bin/gate", "--json")
SAID = {
    "days": 3,
    "runs": 12,
    "files": 100,
    "ran": 20,
    "reused": 70,
    "joined": 2,
    "left": 8,
    "saved_s": 900,
    "jobs": 9,
    "waited": 1,
    "waited_s": 4.5,
}
ROW = {**SAID, "reuse_off": None, "error": None}


class Context:
    def __init__(self, on):
        self.on = on
        self.asked = []

    def feature_on(self, key):
        self.asked.append(key)
        return self.on


def plugin(context, argv=ARGV):
    settings = DevicesSettings(enabled=True, test_gate=argv)
    return DevicesPlugin(context, settings=settings, load=list, read=lambda: Reading(cores=1), read_sessions=dict)


def wait_for(ready):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if ready():
            return True
        time.sleep(0.005)
    return False


def done(stdout="", code=0, stderr=""):
    return lambda argv: subprocess.CompletedProcess(argv, code, stdout, stderr)


def test_only_the_documented_fields_are_kept():
    assert parse_gate("a banner\n" + json.dumps({**SAID, "argv": "/secret", "reuse_off": ""})) == ROW
    odd = parse_gate(json.dumps({"files": 3, "ran": "9", "left": -1, "runs": True, "reuse_off": "a pass did not repeat"}))
    assert odd is not None and (odd["files"], odd["ran"], odd["left"], odd["runs"]) == (3, None, None, None)
    assert odd["reuse_off"] == "a pass did not repeat"


@pytest.mark.parametrize("text", ["", "test gate: no run", "[]", "{}", '{"files": "many"}'])
def test_output_that_is_no_readout_is_none(text):
    assert parse_gate(text) is None


def test_a_command_that_fails_says_why_in_the_row():
    def raising(error):
        def run(_argv):
            raise error

        return run

    assert read_gate(ARGV, done(json.dumps(SAID))) == ROW
    assert read_gate(ARGV, done("", 2, "one\nno such flag\n")) == {"error": "no such flag"}
    assert read_gate(ARGV, done("", 3)) == {"error": "gate exited (3)"}
    assert read_gate(ARGV, done("hello")) == {"error": "gate printed no test gate readout"}
    assert "no answer in" in read_gate(ARGV, raising(subprocess.TimeoutExpired("gate", 1)))["error"]
    assert read_gate(ARGV, raising(FileNotFoundError(2, "No such file"))) == {"error": "gate: No such file"}


def test_a_read_never_waits_and_never_runs_two_at_once():
    now, release, runs = [0.0], threading.Event(), []

    def slow(argv):
        runs.append(argv)
        release.wait(5)
        return ROW

    reader = GateReader(ARGV, read=slow, clock=lambda: now[0])
    assert reader.latest() is None
    now[0] += EVERY_SECONDS * 3
    assert reader.latest() is None and len(runs) <= 1
    release.set()
    assert wait_for(lambda: reader._last == ROW and not reader._busy)
    now[0] += EVERY_SECONDS - 1 - EVERY_SECONDS * 3  # still fresh: asked at 0
    assert reader.latest() == ROW and len(runs) == 1
    now[0] = EVERY_SECONDS
    reader.latest()
    assert wait_for(lambda: len(runs) == 2)


def test_nothing_runs_without_both_the_command_and_the_switch(monkeypatch):
    monkeypatch.setattr(GateReader, "latest", lambda _self: pytest.fail("ran a gate nobody asked for"))
    for made in (plugin(None), plugin(object()), plugin(Context(False)), plugin(Context(True), argv=None)):
        assert "test_gate" not in made.state()["devices"][0]
        made.close()


def test_the_switch_is_read_on_every_get(monkeypatch):
    monkeypatch.setattr(GateReader, "latest", lambda _self: ROW)
    context = Context(False)
    made = plugin(context)
    assert "test_gate" not in made.state()["devices"][0]
    context.on = True
    assert made.state()["devices"][0]["test_gate"] == ROW
    assert set(context.asked) == {FEATURE}
    made.close()


def test_an_off_plugin_builds_no_reader():
    made = DevicesPlugin(Context(True), settings=replace(DevicesSettings(), test_gate=ARGV))
    assert made._gate is None and made.handle_get("/state", {})[0] == 404
