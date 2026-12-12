"""The run trace end to end: `tldrack run` in its own process, real Node, a real handler on a real port.

What the step promised, each as a test: a five-call script's trace in order with the totals matching;
a `wait_any` seen from outside while it waits; 500 calls kept as 200 events and counted as 500; a
canary planted as a memory value, a tell body, a note, an argument and the result found in no trace,
list, snapshot, hook reply or log line; a timed-out run and a thrown error each ending with the call
they died inside; the script's own source read back; and the runner off keeping no trace.

The bridge's access is switched on by handing the handler an access that says yes, as
test_script_runner.py does; shared memory is switched on the same way. No tmux runs: the pane `%7` is
`rs-dev-a`, the rack's listing and the wait's tmux pins are the test's own. Node is required (CI
installs it; a workstation without one skips).
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from tldrack import main as main_module
from tldrack.decision_secret import DecisionSecret
from tldrack.features import SHARED_MEMORY, FeatureSwitches
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.rack_db import RackDb
from tldrack.rack_script import node_supported, node_version
from tldrack.rack_script.run_trace import TRACE_EVENTS_MAX
from tldrack.rack_script.script_runs import RUNNER_OFF, ScriptRuns
from tldrack.snapshot import PaneSessionCache

NODE = shutil.which("node")
CANARY = "canary-5e1d0b-never-leaves-the-script"
PANES = {"%7": "rs-dev-a", "%8": "rs-dev-b"}
LINEAGES = {"rs-dev-a": "a58abf1a-8173-472b-9986-ee22e46f41c8", "rs-dev-b": "b8f9c735-ce07-44ec-a83a-e660aa4bc3bb"}
FIXTURE = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/script-run-trace.json"


@pytest.fixture(autouse=True)
def needs_node():
    if NODE is None or not node_supported(node_version(NODE)):
        if os.environ.get("CI"):
            pytest.fail("CI must install node for the script runner's tests")
        pytest.skip("no supported node on PATH")


class On:
    def __init__(self) -> None:
        self.on = True

    def rack_on(self) -> bool:
        return self.on

    def session_on(self, session: str) -> bool:
        return self.on

    def arm(self, session: str) -> str | None:
        return None if not self.rack_on() else "on" if self.session_on(session) else "off"


class Rack:
    def __init__(self, port: int, runs: ScriptRuns, access: On, store: StatusStore, slow: threading.Event) -> None:
        self.port, self.runs, self.access, self.store, self.slow = port, runs, access, store, slow

    def call(self, method: str, path: str, body: object = None, pane: str | None = None) -> tuple[int, str]:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json", **({"X-VC-Pane": pane} if pane else {})}
        conn.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
        response = conn.getresponse()
        text = response.read().decode()
        conn.close()
        return response.status, text

    def get(self, path: str) -> dict:
        status, text = self.call("GET", path)
        return {"status": status, **json.loads(text)}

    def latest(self) -> dict:
        return self.get("/script-runs")["runs"][0]


@pytest.fixture
def rack(tmp_path, monkeypatch):
    live = {
        session: {
            "title": None,
            "attached": False,
            "cwd": str(tmp_path),
            "profile": None,
            "pane_id": pane,
            "lineage": {"id": LINEAGES[session]},
        }
        for pane, session in PANES.items()
    }
    # /snapshot hangs while `slow` is set (a run that times out inside a call); teardown releases it.
    slow, release = threading.Event(), threading.Event()

    def listing() -> dict:
        if slow.is_set():
            release.wait(30)
        return copy.deepcopy(live)

    monkeypatch.setattr(main_module, "list_tmux_sessions", listing)
    monkeypatch.setattr(main_module, "list_session_ids", lambda: {"rs-dev-a": "$1", "rs-dev-b": "$2"})
    switches = FeatureSwitches(tmp_path / "config" / "features.json")
    switches.save({"set": {SHARED_MEMORY: True}})
    access = On()
    runs = ScriptRuns(access)
    store = StatusStore()
    handler = build_status_handler(
        store=store,
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0, "port": 7781, "status_port": 7791},
        control=ShutdownControl("status-only"),
        rack_db=RackDb(tmp_path / "rack.sqlite"),
        decision_secret=DecisionSecret("s" * 43),
        pane_sessions=PaneSessionCache(read=lambda: dict(PANES)),
        features=switches,
        script_runs=runs,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    monkeypatch.setenv("TLDRACK_STATUS_PORT", str(port))
    monkeypatch.setenv("TMUX_PANE", "%7")
    built = Rack(port, runs, access, store, slow)
    store.set("rs-dev-a", "free", None)
    store.set("rs-dev-b", "free", None)
    yield built
    release.set()
    httpd.shutdown()
    httpd.server_close()


def cli(*args: str, stdin: str | None = None, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", "from tldrack.main import main; main()", "run", *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def envelope(done: subprocess.CompletedProcess) -> dict:
    return json.loads(done.stdout.strip().splitlines()[-1])


FIVE_CALLS = """
const a = await rack.status("rs-dev-a");
const b = await rack.status("rs-dev-b");
const before = await rack.memory.get("notes/one");
const made = await rack.memory.set("notes/one", { note: args[0] }, { if_rev: 0 });
const waited = await rack.wait_any(["rs-dev-a", "rs-dev-b"], ["busy"], { timeout_ms: 300 });
return { said: args[0], states: [a.state, b.state], before, rev: made.rev, timed_out: waited.timed_out };
"""


def test_five_calls_are_five_events_in_order_and_the_totals_match_them(rack, tmp_path):
    script = tmp_path / "five.mjs"
    script.write_text(FIVE_CALLS)
    done = cli(str(script), CANARY)
    got = envelope(done)
    assert done.returncode == 0, done.stderr
    assert got["result"]["timed_out"] is True and got["result"]["before"] is None

    read = rack.get(f"/script-runs/trace?run={got['run']}")
    events, run = read["events"], read["run"]
    assert [(e["seq"], e["group"], e["verb"]) for e in events] == [
        (1, "session", "status"),
        (2, "session", "status"),
        (3, "memory", "get"),
        (4, "memory", "set"),
        (5, "session", "wait_any"),
    ]
    assert [e["target"] for e in events] == [
        {"session": "rs-dev-a"},
        {"session": "rs-dev-b"},
        {"scope": "rack", "key": "notes/one"},
        {"scope": "rack", "key": "notes/one"},
        {"sessions": ["rs-dev-a", "rs-dev-b"]},
    ]
    assert all(e["outcome"] == "ok" and e["bytes"] > 0 and e["ms"] >= 0 for e in events)
    assert events[3]["rev"] == got["result"]["rev"] and events[4]["ms"] >= 250, "the wait waited, and the write names its rev"
    assert [e["start_ms"] for e in events] == sorted(e["start_ms"] for e in events)

    trace = run["trace"]
    assert trace["final"] is True and trace["current"] is None and trace["died_in"] is None and trace["dropped"] == 0
    assert trace["totals"] == {
        "calls": 5,
        "errors": 0,
        "intermediate_bytes": sum(e["bytes"] for e in events),
        "sessions": 2,
        "keys_read": 1,
        "keys_written": 1,
        "by_group": {"session": 3, "memory": 2},
    }
    assert run["context_bytes"] == len(done.stdout.encode()), "context bytes are the envelope as printed"
    assert run["script_path"] == str(script) and run["script_sha256"] == hashlib.sha256(FIVE_CALLS.encode()).hexdigest()

    source = rack.get(f"/script-runs/source?run={got['run']}")
    assert source["status"] == 200 and source["text"] == FIVE_CALLS and source["truncated"] is False
    assert_shapes_match_the_fixture(rack.get("/script-runs"), read, source)


def test_a_wait_is_seen_from_outside_while_it_waits(rack):
    script = (
        'await rack.status("rs-dev-a"); return (await rack.wait_any(["rs-dev-b"], ["busy"], { timeout_ms: 4000 })).timed_out;'
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", "from tldrack.main import main; main()", "run", "--timeout", "15", "-"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None
    proc.stdin.write(script)
    proc.stdin.close()
    seen = None
    ends = time.monotonic() + 10
    while time.monotonic() < ends:
        runs = rack.get("/script-runs").get("runs") or []
        current = (runs[0].get("trace") or {}).get("current") if runs else None
        if current and current["verb"] == "wait_any":
            seen = runs[0]
            break
        time.sleep(0.05)
    assert seen is not None, "the wait never showed as the call the run is inside"
    assert seen["outcome"] is None and seen["deadline_at"] == seen["started_at"] + 15
    assert seen["trace"]["current"]["target"] == {"sessions": ["rs-dev-b"]} and seen["trace"]["totals"]["calls"] == 2
    time.sleep(0.6)
    later = rack.latest()
    assert (
        later["elapsed_s"] > seen["elapsed_s"] and later["trace"]["current"]["since_at"] == seen["trace"]["current"]["since_at"]
    )
    out, _ = proc.communicate(timeout=30)
    assert json.loads(out)["result"] is True
    done = rack.latest()
    assert done["outcome"] == "ok" and done["trace"]["current"] is None and done["trace"]["events"] == 2


def test_500_calls_keep_200_events_and_count_all_500(rack):
    got = envelope(cli(stdin='for (let i = 0; i < 500; i++) await rack.status("rs-dev-a"); return "done";'))
    assert got["outcome"] == "ok"
    read = rack.get(f"/script-runs/trace?run={got['run']}")
    assert len(read["events"]) == TRACE_EVENTS_MAX and [e["seq"] for e in read["events"]] == list(range(1, 201))
    trace = read["run"]["trace"]
    assert trace["dropped"] == 300 and trace["events"] == 200
    assert (
        trace["totals"]["calls"] == 500 and trace["totals"]["by_group"] == {"session": 500} and trace["totals"]["sessions"] == 1
    )
    kept = [event["bytes"] for event in read["events"]]
    # A status reply's size moves a few bytes with its age's digits: the dropped 300 are counted all the same.
    assert trace["totals"]["intermediate_bytes"] > sum(kept)
    assert abs(trace["totals"]["intermediate_bytes"] / 500 - sum(kept) / 200) < 0.1 * sum(kept) / 200


PLANTED = """
await rack.memory.set("notes/planted", { secret: args[0] }, { if_rev: 0 });
const back = await rack.memory.get("notes/planted");
try { await rack.lead.call("tell", { step: "S1", text: args[0] }) } catch {}
try { await rack.mission.note(args[0]) } catch {}
try { await rack.memory.get(args[0] + " as a key") } catch {}
return { echoed: back.value.secret, again: args[0] };
"""


def test_a_canary_value_tell_note_argument_and_result_appear_in_no_trace_list_snapshot_hook_or_log(rack, capfd):
    done = cli("-", CANARY, stdin=PLANTED)
    got = envelope(done)
    assert got["outcome"] == "ok" and got["result"]["echoed"] == CANARY, done.stderr
    read = rack.get(f"/script-runs/trace?run={got['run']}")
    verbs = [(e["group"], e["verb"], e["outcome"]) for e in read["events"]]
    assert verbs[:3] == [("memory", "set", "ok"), ("memory", "get", "ok"), ("lead", "tell", "refused")]
    assert read["events"][2]["target"] == {"step": "S1"} and read["events"][3]["target"] is None
    assert read["events"][4]["target"] == {"scope": "rack"}, "a key that is not name-shaped is recorded as no key"
    status, hook = rack.call("POST", "/hook?event=UserPromptSubmit", {"prompt": "hello"}, pane="%7")
    assert status == 200
    surfaces = {
        "trace": json.dumps(read),
        "list": rack.call("GET", "/script-runs")[1],
        "snapshot": rack.call("GET", "/snapshot")[1],
        "hook reply": hook,
    }
    out, err = capfd.readouterr()
    surfaces["bridge log"] = out + err
    for name, text in surfaces.items():
        assert CANARY not in text, f"the canary reached the {name}"


def test_a_thrown_error_ends_the_trace_inside_the_call_it_came_out_of(rack):
    got = envelope(cli(stdin='await rack.status("rs-dev-a"); await rack.lead.state(); return 1;'))
    assert got["outcome"] == "error"
    read = rack.get(f"/script-runs/trace?run={got['run']}")
    last = read["events"][-1]
    assert (last["group"], last["verb"], last["outcome"], last["code"]) == ("lead", "state", "refused", "not_lead")
    died = read["run"]["trace"]["died_in"]
    assert (died["seq"], died["group"], died["verb"]) == (2, "lead", "state") and read["run"]["outcome"] == "error"
    assert read["run"]["trace"]["totals"]["errors"] == 1


def test_a_timed_out_run_ends_the_trace_inside_the_call_it_was_waiting_on(rack):
    rack.slow.set()
    got = envelope(cli("--timeout", "2", stdin='await rack.status("rs-dev-a"); return await rack.sessions();'))
    assert got["outcome"] == "timeout" and got["signal"] == "SIGTERM"
    read = rack.get(f"/script-runs/trace?run={got['run']}")
    assert [(e["verb"], e["outcome"]) for e in read["events"]] == [("status", "ok"), ("sessions", "cut")]
    died = read["run"]["trace"]["died_in"]
    assert (died["seq"], died["verb"]) == (2, "sessions") and read["run"]["trace"]["final"] is True


def test_a_script_that_makes_no_call_still_has_a_closed_empty_trace(rack):
    got = envelope(cli(stdin="return 42;"))
    trace = rack.latest()["trace"]
    assert got["result"] == 42 and trace["final"] is True and trace["events"] == 0 and trace["totals"]["calls"] == 0


def test_with_the_runner_off_after_the_start_no_trace_is_kept_and_the_reads_refuse(rack):
    class OnlyTheStart(On):
        """On until the start is recorded (the CLI's access ask and the start both pass), off after."""

        def rack_on(self) -> bool:
            return not rack.runs._runs

    rack.runs.access = OnlyTheStart()
    got = envelope(cli(stdin='await rack.status("rs-dev-a"); return 1;'))
    assert got["outcome"] == "ok"
    (run,) = rack.runs._runs
    assert run["_trace"] is None and run["outcome"] == "ok", "the end is still recorded; the trace never was"
    for path in ("/script-runs", f"/script-runs/trace?run={got['run']}", f"/script-runs/source?run={got['run']}"):
        answer = rack.get(path)
        assert answer["status"] == 403 and answer["code"] == RUNNER_OFF


def test_another_sites_request_for_a_source_is_refused(rack):
    got = envelope(cli(stdin="return 1;"))
    conn = HTTPConnection("127.0.0.1", rack.port, timeout=5)
    conn.request("GET", f"/script-runs/source?run={got['run']}", headers={"Sec-Fetch-Site": "cross-site"})
    response = conn.getresponse()
    assert response.status == 403 and b"return 1" not in response.read()
    conn.close()


# ── one wire, read by both sides ────────────────────────────────────────────


def shape(value: object) -> object:
    """The keys of every object, the type of every leaf: what a schema reads, never the values."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [shape(value[0])] if value else []
    return type(value).__name__ if value is not None else None


def assert_shapes_match_the_fixture(listing: dict, read: dict, source: dict) -> None:
    """schemas/tests/fixtures/script-run-trace.json is what the zod schemas parse; these replies must have its keys."""
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = fixture["trace"]["run"]
    live = read["run"]
    assert set(live) == set(run), "a run's keys"
    assert set(live["trace"]) == set(run["trace"]), "a trace summary's keys"
    assert set(live["trace"]["totals"]) == set(run["trace"]["totals"])
    assert set(listing) - {"status"} == set(fixture["list"])
    assert set(source) - {"status"} == set(fixture["source"])
    event_keys = {key for event in fixture["trace"]["events"] for key in event}
    for event in read["events"]:
        assert set(event) <= event_keys, f"an event key the fixture never shows: {set(event) - event_keys}"
