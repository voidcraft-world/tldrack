"""The script runner trial: the rack's switch and one session's opt-in (rack_script/trial.py).

Done when only the opted-in, eligible session learns of the runner and uses it, and switching the rack
off refuses both. Each case reads what the agent would: the `UserPromptSubmit` answer (what it learns),
`GET /script-runs/access` and `POST /script-runs/start` (what `tldrack run` and `--api` are told), and
what a spawn, a snapshot, a record and a restore carry. No tmux runs: the stamps a live session wears are
a table the test owns, read through `trial.read_stamps`, the one tmux read production makes.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

import tldrack.main as main_module
from tldrack.features import SCRIPT_RUNNER, FeatureSwitches
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.rack_db import RackDb
from tldrack.profiles import RUNNER_TRIAL_OPTION, Profile, ProfileRegistry, runner_trial_args
from tldrack.rack_script import trial
from tldrack.rack_script.cli import RACK_TYPES
from tldrack.rack_script.script_runs import NO_PANE, RUNNER_OFF, SESSION_OFF
from tldrack.rack_script.trial import RUNNER_PROMPT, SPAWN_RUNNER_OFF
from tldrack.rack_script.trial_arms import TrialArmLog
from tldrack.restore import plan_restore, restore_argv
from tldrack.session_records import SessionRecordStore
from tldrack.snapshot import TMUX_FIELD_SEP, PaneSessionCache, parse_tmux_panes
from dev_page import DEV_OPERATOR, DEV_SECRET, DEV_SETTINGS
from test_run_trace import event as trace_event
from test_run_trace import post as trace_body

# Invented, every one.
LINEAGE_A = "0a1b2c3d-4e5f-4a60-8b71-9c8d7e6f5a40"
LINEAGE_B = "1b2c3d4e-5f60-4b71-8c82-ad9e8f7a6b51"
LINEAGE_C = "2c3d4e5f-6071-4c82-9d93-bea09f8b7c62"
PANES = {"%1": "rs-dev-a", "%2": "rs-dev-b", "%3": "rs-dev-c"}
START = {"timeout_s": 30, "source": "stdin", "script_bytes": 12}


class Recorder:
    def __init__(self) -> None:
        self.status: int | None = None
        self.body: dict | None = None


@pytest.fixture
def stamps(monkeypatch):
    """session → (lineage, opt-in stamp, profile): what `read_stamps` would find on a live tmux session.
    `reads` counts the asks, so a test can say none was made."""
    table: dict[str, tuple[dict | None, str, str]] = {
        # The arm in the trial: stamped at launch with its own lineage.
        "rs-dev-a": ({"id": LINEAGE_A}, LINEAGE_A, "claude-a"),
        # The other arm: a Claude session launched without the opt-in. No stamp at all.
        "rs-dev-b": ({"id": LINEAGE_B}, "", "claude-a"),
    }
    reads: list[str] = []

    def read(session: str):
        reads.append(session)
        return table.get(session)

    monkeypatch.setattr(trial, "read_stamps", read)
    return table, reads


@pytest.fixture
def rack(tmp_path, stamps):
    """A handler with the production access (the switch, then the stamps), its switch ON."""
    return make_rack(tmp_path, stamps)


@pytest.fixture
def lead_rack(tmp_path, stamps, monkeypatch):
    """`rack` with a rack database, so it has the LEAD launch (lead/service.py), on a signed-in subscription."""
    h = make_rack(tmp_path, stamps, rack_db=RackDb(tmp_path / "rack.sqlite"))
    monkeypatch.setattr(h.registry, "auth_info", lambda _profile, **_k: {"signed_in": True, "billing": "subscription"})
    return h


def make_rack(tmp_path, stamps, **extra):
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
        trial_arms=TrialArmLog(tmp_path / "trial-arms.jsonl"),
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
    h.stamps, h.reads = stamps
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


# ── two opposite arms ───────────────────────────────────────────────────────


def test_only_the_opted_in_session_learns_of_the_runner_and_may_use_it(rack):
    assert RUNNER_PROMPT in prompt_context(rack, "%1")
    assert RUNNER_PROMPT not in prompt_context(rack, "%2")
    assert access(rack, "%1") == (200, {"ok": True, "session": "rs-dev-a"})
    status, body = access(rack, "%2")
    assert (status, body["code"]) == (403, SESSION_OFF) and "rs-dev-b" in body["error"]
    status, body = start(rack, "%1")
    assert status == 201 and body["run"]["session"] == "rs-dev-a"
    status, body = start(rack, "%2")
    assert (status, body["code"]) == (403, SESSION_OFF)


def test_a_missing_stamp_and_a_stamp_for_another_lineage_are_both_off(rack):
    # rs-dev-b has no stamp. rs-dev-c wears one copied from rs-dev-a: it names a lineage that is not its own.
    rack.stamps["rs-dev-c"] = ({"id": LINEAGE_C}, LINEAGE_A, "claude-a")
    for pane in ("%2", "%3"):
        assert RUNNER_PROMPT not in prompt_context(rack, pane)
        assert access(rack, pane)[1]["code"] == SESSION_OFF
    # A pane the bridge does not hold is no session at all.
    assert access(rack, "%99")[1]["code"] == NO_PANE
    assert access(rack, None)[1]["code"] == NO_PANE


def test_a_session_that_tmux_cannot_read_is_off(rack):
    rack.stamps.pop("rs-dev-a")  # gone between the pane lookup and the stamp read
    assert RUNNER_PROMPT not in prompt_context(rack, "%1")
    assert access(rack, "%1")[1]["code"] == SESSION_OFF


# ── switching the rack off ──────────────────────────────────────────────────


def test_switching_the_rack_off_refuses_the_opted_in_session_both_ways_and_reads_nothing(rack, monkeypatch):
    switch(rack, False)
    rack.reads.clear()
    assert RUNNER_PROMPT not in prompt_context(rack, "%1")
    for answer in (access(rack, "%1"), start(rack, "%1")):
        assert (answer[0], answer[1]["code"]) == (403, RUNNER_OFF)
    assert rack.reads == [], "with the switch off no session's stamps are read"
    # No new opt-in while off.
    for profile in ("claude-a", "auto"):  # AUTO too: refused before anything is picked
        status, body, calls = spawn(rack, monkeypatch, {"name": "rs-dev-d", "profile": profile, "runner_trial": True})
        assert status == 400 and "off for this rack" in body["error"] and calls == []
    # And back on, the same session is in the trial again: its opt-in was kept, not spent.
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


def test_the_snapshot_serves_the_opt_in_only_while_the_switch_is_on_and_the_record_keeps_it(rack, monkeypatch):
    panes = {
        "rs-dev-a": {"title": None, "attached": False, "cwd": str(rack.tmp), "profile": "claude-a"}
        | {"lineage": {"id": LINEAGE_A}, "runner_trial": True},
        "rs-dev-b": {"title": None, "attached": False, "cwd": str(rack.tmp), "profile": "claude-a"}
        | {"lineage": {"id": LINEAGE_B}},
    }
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: panes)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    rows = {row["session"]: row for row in rack.snapshot_payload()["sessions"]}
    assert rows["rs-dev-a"].get("runner_trial") is True and "runner_trial" not in rows["rs-dev-b"]
    switch(rack, False)
    rows = {row["session"]: row for row in rack.snapshot_payload()["sessions"]}
    assert all("runner_trial" not in row for row in rows.values()), "nothing of the runner is served while off"
    # The opt-in is the operator's, kept for when the switch is back on, and bound to the lineage.
    assert rack.records.get("rs-dev-a")["runner_trial"] == LINEAGE_A
    assert rack.records.get("rs-dev-b")["runner_trial"] is None


# ── the launch ──────────────────────────────────────────────────────────────


def test_a_spawn_opts_in_only_when_asked_and_binds_the_stamp_to_its_own_lineage(rack, monkeypatch):
    status, body, (argv,) = spawn(rack, monkeypatch, {"name": "rs-dev-a", "profile": "claude-a", "runner_trial": True})
    assert status == 201 and body["runner_trial"] is True
    lineage = json.loads(option(argv, "@vc_lineage"))
    assert option(argv, RUNNER_TRIAL_OPTION) == lineage["id"], "the opt-in names the lineage this same spawn stamps"
    status, body, (argv,) = spawn(rack, monkeypatch, {"name": "rs-dev-b", "profile": "claude-a"})
    assert status == 201 and "runner_trial" not in body
    assert option(argv, RUNNER_TRIAL_OPTION) is None, "no opt-in is ever a default"
    status, body, (argv,) = spawn(rack, monkeypatch, {"name": "rs-dev-c", "profile": "claude-a", "runner_trial": False})
    assert status == 201 and option(argv, RUNNER_TRIAL_OPTION) is None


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


def lead_records(h) -> tuple[int, int]:
    """How many lead keys and lead launches the store holds."""
    with h.rack_db.read() as conn:
        return (
            conn.execute("SELECT COUNT(*) FROM lead_keys").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM lead_sessions").fetchone()[0],
        )


def test_a_lead_launched_into_the_trial_is_in_the_on_arm_hears_the_runner_and_its_worker_does_not(lead_rack, monkeypatch):
    status, body, (argv,) = lead_launch(lead_rack, monkeypatch, {"profile": "claude-a", "runner_trial": True})
    assert status == 201 and body["runner_trial"] is True, body
    lineage = json.loads(option(argv, "@vc_lineage"))
    assert option(argv, RUNNER_TRIAL_OPTION) == lineage["id"], "stamped in the one invocation, bound to its lineage"
    # The lead is live: tmux shows its stamps and its pane, and a worker it spawned beside it, stamped by no one.
    lead = body["session"]
    lead_rack.stamps[lead] = (lineage, lineage["id"], "claude-a")
    lead_rack.stamps["wt-step-s1"] = ({"id": LINEAGE_C, "parent_id": lineage["id"]}, "", "claude-a")
    lead_rack.panes.update({"%4": lead, "%5": "wt-step-s1"})
    lead_rack.pane_sessions.invalidate()
    assert RUNNER_PROMPT in prompt_context(lead_rack, "%4", CONV_A)
    assert access(lead_rack, "%4") == (200, {"ok": True, "session": lead})
    assert RUNNER_PROMPT not in prompt_context(lead_rack, "%5", CONV_B)
    assert access(lead_rack, "%5")[1]["code"] == SESSION_OFF
    assert logged_arms(lead_rack) == [(CONV_A, "on", lead), (CONV_B, "off", "wt-step-s1")]


def test_with_the_switch_off_a_lead_launch_into_the_trial_starts_nothing_and_leaves_no_key(lead_rack, monkeypatch):
    switch(lead_rack, False)
    status, body, calls = lead_launch(lead_rack, monkeypatch, {"profile": "claude-a", "runner_trial": True})
    assert (status, body["error"], calls) == (400, SPAWN_RUNNER_OFF, [])
    assert lead_records(lead_rack) == (0, 0)


@pytest.mark.parametrize("value", ["yes", 1, None, {}])
def test_a_lead_launch_takes_the_opt_in_as_a_boolean_only(lead_rack, monkeypatch, value):
    status, body, calls = lead_launch(lead_rack, monkeypatch, {"profile": "claude-a", "runner_trial": value})
    assert (status, calls) == (400, []) and "runner_trial" in body["error"]
    assert lead_records(lead_rack) == (0, 0)


def test_a_plain_lead_launch_is_in_the_off_arm(lead_rack, monkeypatch):
    status, body, (argv,) = lead_launch(lead_rack, monkeypatch, {"profile": "claude-a"})
    assert status == 201 and "runner_trial" not in body and option(argv, RUNNER_TRIAL_OPTION) is None


@pytest.mark.parametrize("value", ["yes", 1, None, {}])
def test_a_spawn_takes_the_opt_in_as_a_boolean_only(rack, monkeypatch, value):
    status, body, calls = spawn(rack, monkeypatch, {"name": "rs-dev-a", "profile": "claude-a", "runner_trial": value})
    assert status == 400 and "runner_trial" in body["error"] and calls == []


def test_codex_launch_requires_reply_hooks_and_preserves_profile_args(lead_rack, monkeypatch):
    h = lead_rack
    body = {"profile": "custom-cx", "runner_trial": True}
    status, refused, calls = lead_launch(h, monkeypatch, body)
    assert status == 400 and "--profile custom-cx" in refused["error"] and not calls
    assert lead_records(h) == (0, 0)
    status, refused, calls = spawn(h, monkeypatch, {"name": "rs-dev-c", **body})
    assert status == 400 and "/hooks" in refused["error"] and not calls

    main_module.install_profile_hooks(h.registry.get("custom-cx"), 7682)
    monkeypatch.setattr(main_module.SubscriptionGate, "_codex_refusal", lambda _self, _profile: "no subscription")
    status, refused, calls = lead_launch(h, monkeypatch, body)
    assert status == 403 and not calls and lead_records(h) == (0, 0)
    monkeypatch.setattr(main_module.SubscriptionGate, "_codex_refusal", lambda _self, _profile: None)
    status, result, calls = lead_launch(h, monkeypatch, body)
    assert status == 201 and result["runner_trial"] and result["model"] is result["worker_model"] is None, result
    (argv,) = calls
    assert "codex -m example-model" in " ".join(argv)
    assert "--session-id" not in " ".join(argv) and "CLAUDE_CODE_SUBAGENT_MODEL" not in " ".join(argv)
    assert option(argv, RUNNER_TRIAL_OPTION) == json.loads(option(argv, "@vc_lineage"))["id"]
    status, result, calls = spawn(h, monkeypatch, {"name": "rs-dev-c", **body})
    assert status == 201 and result["runner_trial"]
    argv = next(call for call in calls if "new-session" in call)
    assert option(argv, RUNNER_TRIAL_OPTION) == json.loads(option(argv, "@vc_lineage"))["id"]


def test_codex_command_relay_delivers_the_runner_only_to_an_opted_in_pane(rack):
    rack.stamps["rs-dev-c"] = ({"id": LINEAGE_C}, LINEAGE_C, "custom-cx")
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
            assert access(rack, "%3")[0] == 200 and start(rack, "%3")[0] < 300
            switch(rack, False)
            assert relay("%3") == "" and access(rack, "%3")[0] == 403
        finally:
            server.shutdown()


def test_an_unsupported_provider_cannot_opt_in(rack, monkeypatch):
    profile = "shell"
    status, body, calls = spawn(rack, monkeypatch, {"name": "rs-dev-a", "profile": profile, "runner_trial": True})
    assert status == 400 and "Claude and Codex sessions only" in body["error"] and calls == []
    with pytest.raises(ValueError, match="Claude and Codex sessions only"):
        rack.registry.spawn_argv(profile, "rs-dev-a", str(rack.tmp), runner_trial=True)


def test_auto_with_the_opt_in_picks_among_supported_accounts(rack, monkeypatch):
    asked: list[object] = []

    def pick(*args, kinds=None, hook_refusal=None):
        asked.append(kinds)
        return "claude-a"

    monkeypatch.setattr(rack.registry, "pick_launch", pick)
    status, body, _calls = spawn(rack, monkeypatch, {"name": "rs-dev-a", "profile": "auto", "runner_trial": True})
    assert status == 201 and body["profile"] == "claude-a" and asked == [("claude", "codex")]


def test_auto_skips_codex_until_its_reply_hooks_are_installed(rack, monkeypatch):
    rack.registry.set_launch_picker(lambda: {"id": "custom-cx", "ranking": [{"id": "custom-cx"}, {"id": "claude-a"}]})
    body = {"name": "rs-dev-c", "profile": "auto", "runner_trial": True}
    assert spawn(rack, monkeypatch, body)[1]["profile"] == "claude-a"
    main_module.install_profile_hooks(rack.registry.get("custom-cx"), 7682)
    assert spawn(rack, monkeypatch, body)[1]["profile"] == "custom-cx"


def test_an_unsupported_provider_with_a_bound_stamp_is_still_off(rack):
    # A stamp written by hand onto a shell session, bound to its own lineage: the kind still refuses.
    rack.stamps["rs-dev-c"] = ({"id": LINEAGE_C}, LINEAGE_C, "shell")
    assert RUNNER_PROMPT not in prompt_context(rack, "%3")
    assert access(rack, "%3")[1]["code"] == SESSION_OFF
    # A Claude stamp whose pane now runs an unsupported transcript: the transcript's account beats the stamp.
    rack.store.set("rs-dev-a", "free", None, profile="shell")
    assert access(rack, "%1")[1]["code"] == SESSION_OFF


# ── rename, name reuse ──────────────────────────────────────────────────────


def test_the_opt_in_follows_the_session_through_a_rename_and_never_to_a_reused_name(tmp_path):
    records = SessionRecordStore(tmp_path / "records.json")
    row = {"session": "rs-dev-a", "live": True, "cwd": str(tmp_path), "profile": "claude-a"}
    records.observe_live([{**row, "lineage": {"id": LINEAGE_A}, "runner_trial": True}], lambda _p: "claude")
    assert records.rename("rs-dev-a", "rs-dev-renamed")
    assert records.get("rs-dev-renamed")["runner_trial"] == LINEAGE_A
    # Read back from disk: the field is persisted, and an older file (no field) reads as none.
    assert SessionRecordStore(tmp_path / "records.json").get("rs-dev-renamed")["runner_trial"] == LINEAGE_A
    # A new session under the old name: its own lineage, no stamp. Nothing carries over.
    records.forget("rs-dev-a")
    records.observe_live(
        [{**row, "session": "rs-dev-a", "lineage": {"id": LINEAGE_B}}, {**row, "session": "rs-dev-renamed"}],
        lambda _p: "claude",
    )
    assert records.get("rs-dev-a")["runner_trial"] is None


def test_the_pane_parse_marks_the_opt_in_only_when_it_names_the_panes_own_lineage():
    def line(stamp: str, lineage: str) -> str:
        lineage_json = json.dumps({"id": lineage}, separators=(",", ":"))
        fields = (stamp, " ", "", "", "1700000000", lineage_json, "rs-dev-a", "0", "1", "1", "/tmp", "claude-a", "t")
        return TMUX_FIELD_SEP.join(fields)

    assert parse_tmux_panes(line(LINEAGE_A, LINEAGE_A))["rs-dev-a"].get("runner_trial") is True
    assert "runner_trial" not in parse_tmux_panes(line(LINEAGE_B, LINEAGE_A))["rs-dev-a"]
    assert "runner_trial" not in parse_tmux_panes(line("", LINEAGE_A))["rs-dev-a"]
    assert "runner_trial" not in parse_tmux_panes(line("not-a-uuid", LINEAGE_A))["rs-dev-a"]


# ── restore ─────────────────────────────────────────────────────────────────


def _record(tmp_path, **fields) -> dict:
    return {"cwd": str(tmp_path), "profile": "claude-a", "kind": "claude", "last_seen": time.time(), **fields}


@pytest.mark.parametrize(
    ("fields", "replayed"),
    [
        ({"lineage": {"id": LINEAGE_A}, "runner_trial": LINEAGE_A}, LINEAGE_A),
        # A record from before the field: out of the trial.
        ({"lineage": {"id": LINEAGE_A}}, None),
        # An opt-in bound to another lineage (the session's lineage moved since): out.
        ({"lineage": {"id": LINEAGE_A}, "runner_trial": LINEAGE_B}, None),
        # No lineage to bind to: out.
        ({"runner_trial": LINEAGE_A}, None),
    ],
)
def test_a_restore_replays_the_opt_in_only_under_the_lineage_it_names(rack, fields, replayed):
    record = _record(rack.tmp, **fields)
    plan = plan_restore("rs-dev-a", record, rack.registry, open_ids={}, now=time.time())
    assert plan.ok and plan.runner_trial == replayed
    argv = restore_argv(plan, rack.registry, record.get("lineage"))
    assert option(argv, RUNNER_TRIAL_OPTION) == replayed
    if record.get("lineage"):
        assert json.loads(option(argv, "@vc_lineage")) == record["lineage"], "it comes back as itself"


def test_a_restore_requires_the_same_lineage_and_supports_codex(rack):
    record = _record(rack.tmp, lineage={"id": LINEAGE_A}, runner_trial=LINEAGE_A)
    plan = plan_restore("rs-dev-a", record, rack.registry, open_ids={}, now=time.time())
    assert option(restore_argv(plan, rack.registry, None), RUNNER_TRIAL_OPTION) is None
    assert option(restore_argv(plan, rack.registry, {"id": LINEAGE_B}), RUNNER_TRIAL_OPTION) is None
    codex = _record(rack.tmp, profile="custom-cx", kind="codex", lineage={"id": LINEAGE_A}, runner_trial=LINEAGE_A)
    assert plan_restore("rs-dev-a", codex, rack.registry, open_ids={}, now=time.time()).runner_trial == LINEAGE_A


def test_the_restore_route_brings_an_opted_in_session_back_in_the_trial(rack, monkeypatch):
    rack.records.observe_live(
        [
            {"session": "rs-dev-a", "live": True, "cwd": str(rack.tmp), "profile": "claude-a"}
            | {"lineage": {"id": LINEAGE_A}, "runner_trial": True}
        ],
        lambda _p: "claude",
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(main_module, "list_tmux_sessions", dict)  # the reboot
    monkeypatch.setattr(subprocess, "run", lambda argv, **_k: calls.append(argv) or subprocess.CompletedProcess(argv, 0, "", ""))
    raw = b"{}"
    rack.path = "/restore"
    rack.headers = {"Origin": "http://127.0.0.1:5173", "Content-Length": str(len(raw))}
    rack.rfile = io.BytesIO(raw)
    rack._handle_restore()
    assert rack.recorded.body["results"] == [{"session": "rs-dev-a", "restored": True, "resumed": False}]
    (argv,) = calls
    assert option(argv, RUNNER_TRIAL_OPTION) == LINEAGE_A
    assert json.loads(option(argv, "@vc_lineage")) == {"id": LINEAGE_A}
    assert argv[-6:] == runner_trial_args("rs-dev-a", LINEAGE_A)


# ── the switch itself ───────────────────────────────────────────────────────


def test_a_fresh_install_has_the_runner_off_and_no_code_path_turns_it_on(tmp_path):
    switches = FeatureSwitches(tmp_path / "features.json")
    (row,) = [row for row in switches.view()["features"] if row["key"] == SCRIPT_RUNNER]
    assert (row["on"], row["default"]) == (False, False)
    assert not switches.on(SCRIPT_RUNNER)
    # The LITE preset and "everything to its default" both leave it off.
    assert row["lite"] is True


# ── what the CLI decides, in its own process ────────────────────────────────


def test_the_cli_prints_the_api_to_the_opted_in_arm_only_and_to_nobody_once_the_rack_is_off(rack, monkeypatch):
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
        assert (other.returncode, other.stdout) == (3, "") and "not launched into the trial" in other.stderr
        switch(rack, False)
        for pane in ("%1", "%2"):
            off = cli(pane, "--api")
            assert (off.returncode, off.stdout) == (3, "") and "off for this rack" in off.stderr
        refused = cli("%1", "-")  # a run asks the same question before it reads its script
        assert (refused.returncode, refused.stdout) == (3, "") and "off for this rack" in refused.stderr
    finally:
        server.shutdown()


# ── the arm each conversation was in (rack_script/trial_arms.py) ────────────


def logged_arms(h) -> list[tuple[str, str, str | None]]:
    path = h.tmp / "trial-arms.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return [(row["session_id"], row["arm"], row["tmux"]) for row in rows]


CONV_A, CONV_B, CONV_C = "conv-arm-on-1", "conv-arm-off-1", "conv-arm-c-1"


def test_each_conversation_is_logged_in_the_arm_its_prompt_was_answered_in(rack):
    assert RUNNER_PROMPT in prompt_context(rack, "%1", CONV_A)
    assert RUNNER_PROMPT not in prompt_context(rack, "%2", CONV_B)
    prompt_context(rack, "%1", CONV_A)  # every prompt asks; a conversation is logged once
    assert logged_arms(rack) == [(CONV_A, "on", "rs-dev-a"), (CONV_B, "off", "rs-dev-b")]


def test_a_session_outside_the_comparison_logs_no_arm(rack):
    # Another kind of CLI is in neither arm.
    rack.stamps["rs-dev-c"] = ({"id": LINEAGE_C}, "", "shell")
    prompt_context(rack, "%3", CONV_C)
    # A pane tmux cannot read, and a conversation id that is not one.
    rack.stamps.pop("rs-dev-a")
    prompt_context(rack, "%1", CONV_A)
    prompt_context(rack, "%2", "../not-an-id")
    assert logged_arms(rack) == []


def test_with_the_switch_off_no_arm_is_logged_and_none_is_read(rack):
    switch(rack, False)
    rack.reads.clear()
    prompt_context(rack, "%1", CONV_A)
    prompt_context(rack, "%2", CONV_B)
    assert logged_arms(rack) == [] and rack.reads == []


def test_a_rename_keeps_the_conversation_in_its_arm(rack):
    prompt_context(rack, "%1", CONV_A)
    # tmux renamed the session: its stamps move with it, the pane keeps its id, and /rename-session
    # invalidates the pane map (snapshot.PaneSessionCache).
    rack.stamps["rs-dev-a2"] = rack.stamps.pop("rs-dev-a")
    rack.panes["%1"] = "rs-dev-a2"
    rack.pane_sessions.invalidate()
    rack.reads.clear()
    assert RUNNER_PROMPT in prompt_context(rack, "%1", CONV_A)  # still in the trial, under the new name
    assert rack.reads == ["rs-dev-a2"]
    # The conversation id is the key: the same conversation is not logged again under its new name.
    assert logged_arms(rack) == [(CONV_A, "on", "rs-dev-a")]


def comparison(h) -> tuple[int, dict]:
    h.path = "/ledger/trial-arms?sample=phase2"
    h.headers = {}
    h._handle_trial_arms()
    return h.recorded.status, h.recorded.body


def test_the_comparison_route_answers_only_while_the_switch_is_on(rack):
    status, body = comparison(rack)
    assert status == 503 and "No conversations indexed" in body["error"]  # on, and no ledger yet
    switch(rack, False)
    status, body = comparison(rack)
    assert (status, body["code"]) == (403, RUNNER_OFF)
