"""Who may use the script runner: a LEAD, while the rack's switch is on (rack_script/access.py).

Done when a lead learns of the runner and uses it however it came to lead, no other session does, and switching the
rack off refuses it at once. Each case reads what the agent would: the `UserPromptSubmit` answer (what it learns), and
`GET /script-runs/access` and `POST /script-runs/start` (what `tldrack run` and `--api` are told). No tmux runs.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer

import pytest

import tldrack.main as main_module
from tldrack.features import SCRIPT_RUNNER, FeatureSwitches
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.rack_db import RackDb
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.rack_script.access import RUNNER_PROMPT
from tldrack.rack_script.cli import RACK_TYPES
from tldrack.rack_script.script_runs import NO_PANE, RUNNER_OFF, SESSION_OFF
from tldrack.session_records import SessionRecordStore
from tldrack.snapshot import PaneSessionCache
from dev_page import DEV_OPERATOR, DEV_SECRET, DEV_SETTINGS
from test_run_trace import event as trace_event
from test_run_trace import post as trace_body

# Invented, every one.
LINEAGE_A = "0a1b2c3d-4e5f-4a60-8b71-9c8d7e6f5a40"
LINEAGE_C = "2c3d4e5f-6071-4c82-9d93-bea09f8b7c62"
PANES = {"%1": "rs-dev-a", "%2": "rs-dev-b", "%3": "rs-dev-c", "%4": "rs-dev-d"}
#: What each session is to a run: a lead with one, its worker, a lead with none yet. rs-dev-d is a plain session.
ROLES = {"rs-dev-a": ("lead", "R1221-0a0a"), "rs-dev-b": ("worker", "R1221-0a0a", "S1"), "rs-dev-c": ("lead", None)}
LEADS, OTHERS = ("%1", "%3"), ("%2", "%4")
START = {"timeout_s": 30, "source": "stdin", "script_bytes": 12}


class Recorder:
    def __init__(self) -> None:
        self.status: int | None = None
        self.body: dict | None = None


@pytest.fixture
def lead_rack(tmp_path, monkeypatch):
    """A handler with the production access and its switch ON, on a signed-in subscription. Nobody has a role yet."""
    h = make_rack(tmp_path, rack_db=RackDb(tmp_path / "rack.sqlite"))
    monkeypatch.setattr(h.registry, "auth_info", lambda _profile, **_k: {"signed_in": True, "billing": "subscription"})
    return h


@pytest.fixture
def rack(lead_rack, monkeypatch):
    """`lead_rack` with the sessions of `ROLES`. `asked` holds every session whose role was read."""
    lead_rack.asked = []
    monkeypatch.setattr(type(lead_rack).lead, "role_of", lambda session: lead_rack.asked.append(session) or ROLES.get(session))
    return lead_rack


def make_rack(tmp_path, **extra):
    (tmp_path / ".claude-a").mkdir()
    registry = ProfileRegistry(
        [
            Profile("claude-a", "A", "claude", str(tmp_path / ".claude-a"), True),
            Profile("custom-cx", "CX", "codex", str(tmp_path / ".codex"), False, ("-m", "example-model")),
            Profile("shell", "SH", "shell", None, False),
        ],
        "claude-a",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    switches = FeatureSwitches(tmp_path / "features.json")
    switches.save({"set": {SCRIPT_RUNNER: True}})
    store = StatusStore()
    records = SessionRecordStore(tmp_path / "records.json")
    panes = dict(PANES)
    pane_sessions = PaneSessionCache(read=lambda: dict(panes))
    cls = build_status_handler(
        store=store,
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1234, "status_port": 7682, "started_at": 0},
        control=ShutdownControl("status-only"),
        start_dir=str(tmp_path),
        profiles=registry,
        records=records,
        pane_sessions=pane_sessions,
        settings=DEV_SETTINGS,
        decision_secret=DEV_SECRET,
        features=switches,
        **extra,
    )
    h = object.__new__(cls)
    rec = Recorder()

    def _send_json(status, body):
        rec.status, rec.body = status, body

    h._send_json = _send_json
    h.recorded = rec
    h.headers = {"Origin": "http://127.0.0.1:5173"}
    h.path = "/"
    h.switches, h.store, h.records, h.registry, h.tmp = switches, store, records, registry, tmp_path
    h.panes, h.pane_sessions = panes, pane_sessions
    h.rack_db = extra.get("rack_db")
    return h


def switch(h, on: bool) -> None:
    h.switches.save({"set": {SCRIPT_RUNNER: on}})


def prompt_context(h, pane: str, conversation: str = "6f1c2a3b-0000-4000-8000-1234567890ab") -> str:
    """What the agent in `pane` is told on its next prompt (the http relay's answer)."""
    raw = json.dumps({"prompt": "go", "session_id": conversation}).encode()
    h.path = "/hook?event=UserPromptSubmit"
    h.headers = {"Origin": "http://127.0.0.1:5173", "Content-Length": str(len(raw)), "X-VC-Pane": pane}
    h.rfile = io.BytesIO(raw)
    h._handle_hook()
    assert h.recorded.status == 200, h.recorded.body
    return ((h.recorded.body or {}).get("hookSpecificOutput") or {}).get("additionalContext") or ""


def access(h, pane: str | None) -> tuple[int, dict]:
    """What `tldrack run` and `tldrack run --api` are told before they print or run anything."""
    h.path = "/script-runs/access"
    h.headers = {"X-VC-Pane": pane} if pane else {}
    h._handle_script_run_access()
    return h.recorded.status, h.recorded.body


def start(h, pane: str) -> tuple[int, dict]:
    raw = json.dumps(START).encode()
    h.path = "/script-runs/start"
    h.headers = {"Origin": "http://127.0.0.1:5173", "Content-Length": str(len(raw)), "X-VC-Pane": pane}
    h.rfile = io.BytesIO(raw)
    h._handle_script_run_verb()
    return h.recorded.status, h.recorded.body


def spawn(h, monkeypatch, body: dict) -> tuple[int, dict, list[list[str]]]:
    calls: list[list[str]] = []
    monkeypatch.setattr(main_module, "list_tmux_sessions", dict)

    def fake_run(argv, **_kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    raw = json.dumps(body).encode()
    h.path = "/spawn"
    h.headers = {"Origin": "http://127.0.0.1:5173", "Content-Length": str(len(raw))}
    h.rfile = io.BytesIO(raw)
    h._handle_spawn()
    return h.recorded.status, h.recorded.body, calls


def option(argv: list[str], name: str) -> str | None:
    """The value a spawn's one tmux invocation sets for option `name`, or None."""
    for i, word in enumerate(argv):
        if word == name and argv[i - 1].startswith("="):
            return argv[i + 1]
    return None


# ── who may ─────────────────────────────────────────────────────────────────


def test_every_lead_learns_of_the_runner_and_may_use_it_and_nobody_else_does(rack):
    for pane in LEADS:
        assert RUNNER_PROMPT in prompt_context(rack, pane)
        assert access(rack, pane) == (200, {"ok": True, "session": PANES[pane]})
        status, body = start(rack, pane)
        assert status == 201 and body["run"]["session"] == PANES[pane]
    for pane in OTHERS:
        assert RUNNER_PROMPT not in prompt_context(rack, pane)
        for status, body in (access(rack, pane), start(rack, pane)):
            assert (status, body["code"]) == (403, SESSION_OFF)
            assert PANES[pane] in body["error"] and "only a coordinator" in body["error"]
    # A pane the bridge does not hold is no session at all.
    assert access(rack, "%99")[1]["code"] == NO_PANE
    assert access(rack, None)[1]["code"] == NO_PANE


def test_a_bridge_with_no_lead_store_has_no_lead_to_say_yes_to(tmp_path):
    h = make_rack(tmp_path)
    assert RUNNER_PROMPT not in prompt_context(h, "%1")
    assert access(h, "%1")[1]["code"] == SESSION_OFF


def test_switching_the_rack_off_refuses_a_lead_at_once_and_asks_nothing_of_it(rack):
    switch(rack, False)
    rack.asked.clear()
    for status, body in (access(rack, "%1"), start(rack, "%1")):
        assert (status, body["code"]) == (403, RUNNER_OFF)
    assert rack.asked == [], "with the switch off no session's role is read for the runner"
    assert RUNNER_PROMPT not in prompt_context(rack, "%1")
    # Back on, a lead that already runs has it again: nothing was chosen at its launch.
    switch(rack, True)
    assert RUNNER_PROMPT in prompt_context(rack, "%1")
    assert access(rack, "%1")[0] == 200


def trace_post(h, pane: str, body: dict) -> tuple[int, dict]:
    raw = json.dumps(body).encode()
    h.path = "/script-runs/trace"
    h.headers = {"Origin": "http://127.0.0.1:5173", "Content-Length": str(len(raw)), "X-VC-Pane": pane}
    h.rfile = io.BytesIO(raw)
    h._handle_script_run_verb()
    return h.recorded.status, h.recorded.body


def run_read(h, route: str, run_id: str) -> tuple[int, dict]:
    h.path = f"{route}?run={run_id}"
    h.headers = {}
    h._handle_script_run_read()
    return h.recorded.status, h.recorded.body


def test_switching_the_rack_off_refuses_the_trace_routes_and_keeps_no_trace(rack):
    """PR 241's three routes ride the same switch: with it off, a trace post is refused and not kept,
    and the trace and source reads refuse; switched back on, only what was posted while on is there."""
    status, body = start(rack, "%1")
    assert status == 201, body
    run_id = body["run"]["id"]
    assert trace_post(rack, "%1", trace_body(run_id, [trace_event(1)]))[0] == 200
    switch(rack, False)
    status, body = trace_post(rack, "%1", trace_body(run_id, [trace_event(1), trace_event(2)]))
    assert (status, body["code"]) == (403, RUNNER_OFF)
    for route in ("/script-runs/trace", "/script-runs/source"):
        status, body = run_read(rack, route, run_id)
        assert (status, body["code"]) == (403, RUNNER_OFF), route
        assert "run" not in body
    switch(rack, True)
    status, body = run_read(rack, "/script-runs/trace", run_id)
    assert status == 200 and body["run"]["trace"]["totals"]["calls"] == 1, "the post made while off was not kept"


# ── the launch ──────────────────────────────────────────────────────────────


def lead_launch(h, monkeypatch, body: dict) -> tuple[int, dict, list[list[str]]]:
    """`POST /lead/launch` as the rack's fork sends it: the tmux invocations it ran, and its answer. No model pair, so
    no `claude --version` is asked for one (lead/models.py)."""
    if body.get("profile") == "claude-a":
        body = {"model": None, "worker_model": None, **body}
    calls: list[list[str]] = []
    monkeypatch.setattr(main_module, "list_tmux_sessions", dict)

    def fake_run(argv, **_kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    raw = json.dumps(body).encode()
    h.path = "/lead/launch"
    h.headers = {**DEV_OPERATOR, "Content-Length": str(len(raw))}
    h.rfile = io.BytesIO(raw)
    h._handle_lead_verb()
    return h.recorded.status, h.recorded.body, [argv for argv in calls if "new-session" in argv]


def live(h, monkeypatch, sessions: dict[str, dict]) -> dict[str, dict]:
    """tmux now lists `sessions` (name → lineage), each in a pane of its own; the snapshot's rows, which is where the
    bridge meets them."""
    panes = {
        name: {"title": None, "attached": False, "cwd": str(h.tmp), "profile": "claude-a", "lineage": lineage}
        for name, lineage in sessions.items()
    }
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: panes)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    h.panes.clear()
    h.panes.update({f"%{n}": name for n, name in enumerate(sessions, start=1)})
    h.pane_sessions.invalidate()
    return {row["session"]: row for row in h.snapshot_payload()["sessions"]}


@pytest.mark.parametrize("old_page", [False, True])
def test_a_launched_lead_has_the_runner_through_a_rename_and_its_worker_never(lead_rack, monkeypatch, old_page):
    """A page from before the one COORDINATOR button still sends `runner_trial`: it starts the same coordinator."""
    h = lead_rack
    status, body, (argv,) = lead_launch(h, monkeypatch, {"profile": "claude-a", **({"runner_trial": True} if old_page else {})})
    assert status == 201 and "runner_trial" not in body, body
    assert not any(word.startswith("@vc_runner") for word in argv), "nothing of the runner is stamped on a session"
    lineage = json.loads(option(argv, "@vc_lineage"))
    worker = {"id": LINEAGE_C, "parent_id": lineage["id"]}
    for name in (body["session"], "rs-dev-renamed"):
        rows = live(h, monkeypatch, {name: lineage, "wt-step-s1": worker})
        assert rows[name]["runner_trial"] is True and "runner_trial" not in rows["wt-step-s1"]
        assert RUNNER_PROMPT in prompt_context(h, "%1") and access(h, "%1") == (200, {"ok": True, "session": name})
        assert RUNNER_PROMPT not in prompt_context(h, "%2") and access(h, "%2")[1]["code"] == SESSION_OFF
    # A new session under the lead's name is not that lead.
    rows = live(h, monkeypatch, {"rs-dev-renamed": {"id": LINEAGE_A}})
    assert "runner_trial" not in rows["rs-dev-renamed"] and access(h, "%1")[1]["code"] == SESSION_OFF
    # And with the switch off nothing of the runner is served.
    switch(h, False)
    assert "runner_trial" not in live(h, monkeypatch, {"rs-dev-renamed": lineage})["rs-dev-renamed"]


def test_an_old_pages_runner_press_starts_a_plain_session(lead_rack, monkeypatch):
    status, body, (argv,) = spawn(lead_rack, monkeypatch, {"name": "rs-dev-d", "profile": "claude-a", "runner_trial": True})
    assert status == 201 and "runner_trial" not in body and not any(word.startswith("@vc_runner") for word in argv)


def test_codex_command_relay_delivers_the_runner_to_a_lead(rack):
    with ThreadingHTTPServer(("127.0.0.1", 0), type(rack)) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            hooks = main_module.build_hooks_settings(server.server_port, ("UserPromptSubmit",), kind="codex")
            command = hooks["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]

            def relay(pane):
                return subprocess.run(
                    ["sh", "-c", command],
                    env={**os.environ, "TMUX": "test", "TMUX_PANE": pane},
                    input=json.dumps({"session_id": LINEAGE_C, "prompt": "hello"}),
                    text=True,
                    capture_output=True,
                    check=True,
                    timeout=5,
                ).stdout

            assert relay("") == ""
            assert RUNNER_PROMPT in json.loads(relay("%3"))["hookSpecificOutput"]["additionalContext"]
            assert RUNNER_PROMPT not in relay("%4")
            switch(rack, False)
            assert RUNNER_PROMPT not in json.loads(relay("%3"))["hookSpecificOutput"]["additionalContext"]
        finally:
            server.shutdown()


# ── the switch itself ───────────────────────────────────────────────────────


def test_a_fresh_install_has_the_runner_off_and_no_code_path_turns_it_on(tmp_path):
    switches = FeatureSwitches(tmp_path / "features.json")
    (row,) = [row for row in switches.view()["features"] if row["key"] == SCRIPT_RUNNER]
    assert (row["on"], row["default"]) == (False, False)
    assert not switches.on(SCRIPT_RUNNER)
    # The LITE preset and "everything to its default" both leave it off.
    assert row["lite"] is True


# ── what the CLI decides, in its own process ────────────────────────────────


def test_the_cli_prints_the_api_to_a_lead_only_and_to_nobody_once_the_rack_is_off(rack, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), type(rack))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:

        def cli(pane: str, *args: str) -> subprocess.CompletedProcess:
            env = {**os.environ, "TLDRACK_STATUS_PORT": str(server.server_address[1]), "TMUX_PANE": pane}
            return subprocess.run(
                [sys.executable, "-c", "from tldrack.main import main; main()", "run", *args],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
                env=env,
                stdin=subprocess.DEVNULL,
            )

        on = cli("%1", "--api")
        assert on.returncode == 0 and on.stdout == RACK_TYPES.read_text(encoding="utf-8")
        other = cli("%2", "--api")
        assert (other.returncode, other.stdout) == (3, "") and "only a coordinator may use it" in other.stderr
        switch(rack, False)
        for pane in ("%1", "%2"):
            off = cli(pane, "--api")
            assert (off.returncode, off.stdout) == (3, "") and "off for this rack" in off.stderr
        refused = cli("%1", "-")  # a run asks the same question before it reads its script
        assert (refused.returncode, refused.stdout) == (3, "") and "off for this rack" in refused.stderr
    finally:
        server.shutdown()


# ── what the ended trial recorded (rack_script/trial_arms.py) ───────────────


def comparison(h) -> tuple[int, dict]:
    h.path = "/ledger/trial-arms?sample=phase2"
    h.headers = {}
    h._handle_trial_arms()
    return h.recorded.status, h.recorded.body


def test_the_kept_comparison_answers_only_while_the_switch_is_on(rack):
    status, body = comparison(rack)
    assert status == 503 and "No conversations indexed" in body["error"]  # on, and no ledger yet
    switch(rack, False)
    status, body = comparison(rack)
    assert (status, body["code"]) == (403, RUNNER_OFF)
