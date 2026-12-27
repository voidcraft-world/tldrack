"""The inspector follows a session, never its command text. A replay has no live dependencies."""

import json
import time

import pytest
from click.testing import CliRunner
from dev_page import DEV_OPERATOR
from test_session_routes import _record_tmux, _with_body, spawner  # noqa: F401
from test_state_arbiter import entry, ticking

from tldrack import agent_index, diagnostics, main
from tldrack.diagnostics import MAX_INCIDENTS, Diagnostics, describe, process_paths
from tldrack.features import INCIDENT_CAPTURE, SESSION_INSPECTOR, FeatureSwitches
from tldrack.stuck import NO_PROGRESS_SECONDS

TABLE = """1 0 claude
2 1 zsh -c /shell-snapshots/snapshot-redacted
3 2 /bin/node redacted
4 3 /tmp/redacted -v
5 1 unrelated
6 5 python
"""


def get(h, query, status=200):
    h.path = "/diagnostics?" + query
    h._handle_diagnostics()
    assert h.recorded.status == status, h.recorded.body
    return h.recorded.body


def switches(h, **changes):
    """As the operator's page presses them; every other request of the test keeps its own headers."""
    own, h.headers = h.headers, DEV_OPERATOR
    _with_body(h, {"set": changes})._handle_save_features()
    h.headers = own
    assert h.recorded.status == 200, h.recorded.body


def test_real_hook_and_capture_through_the_guarded_route(spawner, monkeypatch):  # noqa: F811
    h = spawner
    _record_tmux(monkeypatch)
    monkeypatch.setattr(main, "list_tmux_sessions", lambda: {"worker": {"title": "redacted", "attached": False}})
    assert h.GET_ROUTES["/diagnostics"] == "_handle_diagnostics"
    h.path = "/hook?session=worker&event=PreToolUse"
    _with_body(h, {"tool_name": "Bash", "tool_input": {"command": "pytest redacted"}})._handle_hook()
    assert h.recorded.status == 200
    now = [1.0]
    h.stuck_detector._clock = lambda: now[0]
    h.stuck_detector.note_hook("worker")
    now[0] += NO_PROGRESS_SECONDS
    snapshot = h.snapshot_payload()
    assert snapshot[SESSION_INSPECTOR] and not snapshot[INCIDENT_CAPTURE]
    live = get(h, "session=worker")
    assert "tool call" in live["reason"] and live["incidents"] == []
    assert "redacted" not in json.dumps(live)
    assert "Bash" in json.dumps(live["frames"])
    switches(h, incident_capture=True)
    first = get(h, "session=worker")
    assert len(first["incidents"]) == 1
    assert first["incidents"] == get(h, "session=worker")["incidents"]
    incident = "incident=" + first["incidents"][0]["id"]
    switches(h, session_inspector=False)
    hidden = get(h, "session=worker")
    assert not hidden["frames"] and hidden["incidents"]
    h.snapshot_payload = lambda: pytest.fail("a replay read the rack")
    replay = get(h, incident)
    assert replay["replay"] == {"recorded": "No progress", "computed": "No progress", "match": True}
    assert replay["frames"] == first["frames"] and "redacted" not in json.dumps(replay)
    switches(h, incident_capture=False)
    get(h, "session=worker", 403)
    switches(h, session_inspector=True)
    get(h, incident, 403)
    switches(h, incident_capture=True)
    get(h, incident, 404)


def test_refuse_bad_queries_before_reading(spawner, monkeypatch):  # noqa: F811
    _record_tmux(monkeypatch)
    get(spawner, "session=none", 404)
    switches(spawner, incident_capture=True)
    spawner.snapshot_payload = lambda: pytest.fail("bad request reached the rack")
    for query in ("", "session=a&session=b", "session=a&x=y", "incident=z", "session=../", "session=&incident=b"):
        get(spawner, query, 400)


def test_provenance_survives_the_correction_and_a_lost_race(monkeypatch):
    store = main.StatusStore()
    store.set("worker", "free", None, event="Stop")
    reading = entry("free", 50, session="worker")
    table = [TABLE]
    arbiter, _ = ticking(store, {"worker": reading}, lambda: table[0])
    arbiter.tick()
    report = store.state_report("worker")
    assert report["state"] == "background" and "processes" in report["reason"]
    assert store.correct("worker", 1, "busy", None, reason="redacted") is None
    assert store.state_report("worker") == report
    monkeypatch.setattr(agent_index, "read_process_table", lambda: TABLE)
    monkeypatch.setattr(agent_index, "process_started", lambda _: "x")
    parent = {
        "session": "lead",
        "lineage": {"id": "p"},
        "live": True,
        "state": "busy",
        "lead": {"hold": True, "open_decisions": 2},
    }
    worker = {
        "session": "worker",
        "lineage": {"id": "w", "parent_id": "p"},
        "live": True,
        "state": "background",
        "worker": {"step": "3"},
    }
    rows = [parent, worker]
    view = describe(rows, worker, report, arbiter, 1, live_read=True)
    assert [f["label"] for f in view["frames"]] == ["LEAD", "Step 3", "Process", "Delegated work"]
    assert view["frames"][2]["detail"] == "shell job → node → process"
    assert "redacted" not in json.dumps(view) and "Stop" in json.dumps(view)
    assert "worker" in json.dumps(describe(rows, parent, {}, arbiter, 0, live_read=True))
    assert len(describe([parent] + [worker] * 36, parent, {}, arbiter, 0, live_read=True)["frames"]) == 32
    table[0] = None
    arbiter.tick()
    assert "deferred" in json.dumps(describe(rows, worker, report, arbiter, 0, live_read=True))
    worker["state"] = "attention"
    assert "Operator input" in json.dumps(describe([worker], worker, report, arbiter, 0, live_read=True))
    worker["live"] = False
    assert describe(rows, worker, report, arbiter, 0, live_read=True)["state"] == "ended"
    assert diagnostics.age(time.time(), time.time() - 62) == "1m ago"


def test_process_probe_is_bounded_and_fails_closed(monkeypatch):
    reading = entry("busy", 10)
    monkeypatch.setattr(agent_index, "read_process_table", lambda: TABLE)
    monkeypatch.setattr(agent_index, "process_started", lambda _: "different")
    assert process_paths(reading) == []
    monkeypatch.setattr(agent_index, "process_started", lambda _: "x")
    monkeypatch.setattr(
        agent_index, "read_process_table", lambda: TABLE + "".join(f"{i} 2 node argument\n" for i in range(10, 40))
    )
    assert len(process_paths(reading)) == 8

    def failed():
        raise OSError

    monkeypatch.setattr(agent_index, "read_process_table", failed)
    assert process_paths(reading) == []


def test_one_per_episode_bounded_by_rack_and_scoped_by_lineage(tmp_path, monkeypatch):
    flags = FeatureSwitches(tmp_path / "features.json")
    arbiter, _ = ticking(main.StatusStore(), {}, lambda: pytest.fail("no process reads"))

    def render(rows, row, live):
        return describe(rows, row, {}, arbiter, 0, live_read=live)

    store = Diagnostics(flags, render, arbiter, lambda _: {})
    row = {
        "session": "one",
        "live": True,
        "state": "busy",
        "lineage": {"id": "x"},
        "stuck": {"kind": "repeat_failure", "count": 4},
    }
    rows = [row]

    def view(name="one"):
        return store.query({"session": [name]}, lambda: rows)[1]

    def capture():
        store.observe(rows, {row["session"]: (4, 3.0)}, 30)

    capture()
    flags.save({"set": {INCIDENT_CAPTURE: True}})
    assert not view()["incidents"]
    capture()
    first = view()["incidents"][0]["id"]
    row["session"] = "two"
    capture()
    assert view("two")["incidents"][0]["id"] == first
    row["lineage"] = {"id": "y"}
    assert not view("two")["incidents"]
    assert view()["incidents"][0]["id"] == first
    row["live"] = False
    capture()
    row["live"] = True
    for _ in range(MAX_INCIDENTS):
        capture()
        store.observe([], {}, 30)
    assert len(view("two")["incidents"]) == MAX_INCIDENTS
    assert store.query({"incident": [first]}, list)[0] == 404
    row.clear()
    row.update(
        session="lead", live=True, state="free", lead={"stalled": {"opened_at": 55, "since": 25, "events": 2, "paged": "sent"}}
    )
    capture()

    def replay():
        return store.query({"incident": [view("lead")["incidents"][0]["id"]]}, list)[1]["replay"]

    assert replay()["match"] is True
    monkeypatch.setattr(diagnostics.stall, "advance", lambda *a, **kw: (None, None))
    assert replay()["match"] is False


def test_commands_use_only_the_diagnostics_reader(monkeypatch):
    calls = []

    def call(path, **kwargs):
        calls.append(path)
        return {
            "session": "one",
            "state": "busy",
            "reason": "why",
            "frames": [{"label": "Agent", "detail": "observed"}],
            "evidence": [],
            "incidents": [{"kind": "No progress", "id": "abc"}],
            **({"replay": {"recorded": "before", "computed": "after", "match": False}} if "incident=" in path else {}),
        }

    monkeypatch.setattr(diagnostics.mission_cli, "call", call)
    runner = CliRunner()
    result = runner.invoke(main.main, ["inspect", "one", "--json"])
    assert result.exit_code == 0 and json.loads(result.output)["session"] == "one"
    text = runner.invoke(main.main, ["replay", "abc"])
    assert text.exit_code == 1 and "computed after" in text.output and "observed" in text.output
    assert runner.invoke(main.main, ["replay", "abc", "--json"]).exit_code == 1
    assert calls[:2] == ["/diagnostics?session=one", "/diagnostics?incident=abc"]


def test_cross_site_probe_never_reaches_tmux(spawner):  # noqa: F811
    spawner.headers = {"Sec-Fetch-Site": "cross-site"}
    spawner.snapshot_payload = lambda: pytest.fail("refused request reached the rack")
    get(spawner, "session=worker", 403)


def test_disagreement_replays_the_arbiter_with_original_clocks(tmp_path):
    flags = FeatureSwitches(tmp_path / "features.json")
    flags.save({"set": {INCIDENT_CAPTURE: True}})
    arbiter, clock = ticking(main.StatusStore(), {"worker": entry("free", 900, "worker")}, lambda: "")
    row = {"session": "worker", "live": True, "state": "busy", "state_source": "hook"}
    report = {"hook": ("PreToolUse", "busy", 990), "wall_at": 990, "updated": 990, "source": "hook", "state": "busy"}
    store = Diagnostics(
        flags, lambda rows, r, live: describe(rows, r, report, arbiter, 0, live_read=live), arbiter, lambda _: report
    )
    arbiter.tick()
    assert store.conflict(row) is None
    clock[0] += 21
    arbiter.tick()
    store.observe([row], {}, 300)
    _, view = store.query({"session": ["worker"]}, lambda: [row])
    key = view["incidents"][0]["id"]
    report.clear()
    assert store.conflict(row) is None
    assert store.query({"incident": [key]}, list)[1]["replay"]["match"]
    assert not diagnostics.Conflict("free", 900, 990, 1100, 1, False).persists("background")
    assert not diagnostics.Conflict("busy", 900, 990, 1100, 0, False).persists("background")
    assert not diagnostics.Conflict("busy", 990, 900, 1100, 0, False).persists("free")


def test_hook_explanations_and_wake_reason():
    assert "still open" in diagnostics.hook_reason("Stop", "free", "background")
    assert "automatic" in diagnostics.hook_reason("PermissionRequest", "busy", "busy")
    assert "permission" in diagnostics.hook_reason("PermissionRequest", "attention", "attention")
    arbiter, _ = ticking(main.StatusStore(), {}, lambda: None)
    wake = {"events": 1, "since": 10, "paged": "due", "reason": diagnostics.stall.NOT_TRIED}
    row = {"session": "lead", "live": True, "lead": {"stalled": wake}}
    assert wake["reason"] in json.dumps(describe([row], row, {}, arbiter, 0, live_read=False))
