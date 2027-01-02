"""scripts/drift.py: the check over recorded turn shapes, the seal's audit, and what a turn keeps.
No agent CLI is run here: the Codex driver talks to a stand-in server this file writes, and
`python3 scripts/drift.py --cli claude|codex` is what spends a real turn. Every shape below is
invented for this file."""

from __future__ import annotations

import ast
import dataclasses
import io
import json
import shlex
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import drift

KNOWN = drift.Known(
    events=frozenset({"SessionStart", "UserPromptSubmit", "Stop", "SessionEnd", "PreToolUse"}),
    expected=("SessionStart", "Stop"),
    parsed={"session_id": "str", "transcript_path": "str", "cwd": "str", "hook_event_name": "str", "tool_response": None},
    extras=frozenset({"stop_hook_active"}),
)
BASE = {"session_id": "str", "transcript_path": "str", "cwd": "str", "hook_event_name": "str"}


def hook(event: str, name: str | None = None, **extra: str) -> dict:
    return {"event": event, "name": event if name is None else name, "keys": {**BASE, **extra}}


def seen(**change) -> drift.Seen:
    body = {
        "cli": "claude",
        "version": "9.8.7",
        "states": ["busy", "busy", "free"],
        "model": "model-fixture-1",
        "usage": {"input_tokens": 3, "output_tokens": 1},
        "transcript_model": "model-fixture-1",
        "hooks": [hook("SessionStart"), hook("Stop", stop_hook_active="bool")],
    }
    body.update(change)
    return drift.Seen(**body)


def test_a_clean_turn_passes():
    assert drift.check(seen(), KNOWN) == []


def test_stop_with_context_window_passes():
    hooks = [hook("SessionStart"), hook("Stop", context_window="dict")]
    assert drift.check(seen(hooks=hooks), dataclasses.replace(KNOWN, extras=drift.KNOWN_EXTRAS)) == []


def test_a_renamed_event_is_drift_and_names_it():
    problems = drift.check(seen(hooks=[hook("SessionStart"), hook("Stop", name="TurnStop")]), KNOWN)
    assert "DRIFT (claude 9.8.7): the hook registered as Stop arrived named 'TurnStop'" in problems
    assert "DRIFT (claude 9.8.7): event 'TurnStop' arrived and HOOK_STATES does not know it" in problems
    assert "DRIFT (claude 9.8.7): no Stop hook arrived (renamed or removed upstream?)" in problems


def test_an_event_the_bridge_no_longer_knows_is_drift():
    # The planted break of `done_when`: one known name taken out of the known set.
    without_stop = drift.Known(events=KNOWN.events - {"Stop"}, expected=KNOWN.expected, parsed=KNOWN.parsed, extras=KNOWN.extras)
    assert drift.check(seen(), without_stop) == ["DRIFT (claude 9.8.7): event 'Stop' arrived and HOOK_STATES does not know it"]


def test_an_unknown_key_is_drift():
    problems = drift.check(seen(hooks=[hook("SessionStart", fresh_field="list"), hook("Stop")]), KNOWN)
    assert problems == ["DRIFT (claude 9.8.7): SessionStart key 'fresh_field' (list) is neither parsed nor a known extra"]


def test_a_known_extra_passes_and_a_parsed_key_of_any_type_passes():
    hooks = [hook("SessionStart", tool_response="dict"), hook("Stop", stop_hook_active="int")]
    assert drift.check(seen(hooks=hooks), KNOWN) == []


def test_a_retyped_parsed_key_is_drift():
    problems = drift.check(seen(hooks=[hook("SessionStart", cwd="list"), hook("Stop")]), KNOWN)
    assert problems == ["DRIFT (claude 9.8.7): SessionStart key 'cwd' is list; the bridge reads it as str"]


def test_a_payload_that_is_not_an_object_is_drift():
    hooks = [hook("SessionStart"), hook("Stop"), {"event": "PreToolUse", "name": None, "keys": None}]
    assert drift.check(seen(hooks=hooks), KNOWN) == ["DRIFT (claude 9.8.7): the PreToolUse hook's payload is not a JSON object"]


@pytest.mark.parametrize(
    ("change", "wanted"),
    [
        ({"states": ["free"]}, "did not go busy and then free"),
        ({"states": ["free", "busy"]}, "did not go busy and then free"),
        ({"model": None, "transcript_model": None}, "model is not set"),
        ({"usage": {"input_tokens": 0}}, "usage holds no tokens"),
        ({"usage": None}, "usage holds no tokens"),
        ({"transcript_model": "model-fixture-2"}, "the transcript parses to model 'model-fixture-2'"),
    ],
)
def test_a_turn_that_does_not_read_as_one_fails(change, wanted):
    problems = drift.check(seen(**change), KNOWN)
    assert problems and all(line.startswith("FAIL (claude 9.8.7): ") for line in problems)
    assert any(wanted in line for line in problems)


def test_leaks_and_skips_are_reported():
    problems = drift.check(seen(leaks=["a leak line"], skips=["a skip line"]), KNOWN)
    assert problems == ["LEAK (claude 9.8.7): a leak line", "DRIFT (claude 9.8.7): a skip line"]


# -- the seal's audit ------------------------------------------------------------------------------

OURS = ["/sealed/hooks.jsonl", "http://127.0.0.1:7791/hook?"]
CLEAN_LOG = """\
[DEBUG] Registered 0 hooks from 3 plugins
[DEBUG] Skipping HTTP hook http://127.0.0.1:7791/hook?event=SessionStart&session=drift-claude — HTTP hooks are not supported for SessionStart
[DEBUG] Hooks: SessionStart:startup [python3 -I /x/drift.py record /sealed/hooks.jsonl SessionStart] finished with status 0 (9ms)
[DEBUG] Hooks: HTTP hook POST to http://127.0.0.1:7791/hook?event=Stop&session=drift-claude
[DEBUG] Hooks: HTTP hook response status 200, body length 12
[DEBUG] Hooks: Stop [python3 -I /x/drift.py record /sealed/hooks.jsonl Stop] finished with status 0 (9ms)
"""


def test_a_clean_log_passes_the_audit():
    assert drift.audit_debug_log(CLEAN_LOG, OURS) == []
    # The bridge's command relay (SessionStart's form) aimed at the sealed port is ours too.
    relay = "[DEBUG] Hooks: SessionStart:startup [curl -s -m 2 -X POST 'http://127.0.0.1:7791/hook?session=drift-claude&event=SessionStart' --data-binary @-] finished with status 0 (40ms)\n"
    assert drift.audit_debug_log(CLEAN_LOG + relay, OURS) == []


@pytest.mark.parametrize(
    ("line", "wanted"),
    [
        ("[DEBUG] Hooks: Stop [curl -s http://elsewhere/x] finished with status 0", "a Stop hook that is not ours"),
        ("[DEBUG] Hooks: HTTP hook POST to http://127.0.0.1:7681/hook?event=Stop", "an http hook that is not ours"),
        ("[DEBUG] Registered 2 hooks from 3 plugins", "registered 2 plugin hooks"),
        ("[DEBUG] something about localhost:7682 here", "names the live status port 7682"),
    ],
)
def test_a_hook_past_the_seal_is_a_leak(line, wanted):
    leaks = drift.audit_debug_log(CLEAN_LOG + line + "\n", OURS)
    assert len(leaks) == 1 and wanted in leaks[0]


def test_an_audit_that_read_no_hook_run_is_a_leak():
    assert drift.audit_debug_log("[DEBUG] Registered 0 hooks from 3 plugins\n", OURS) == [
        "the debug log shows no hook run, so the seal cannot be audited"
    ]


def test_a_skipped_relay_is_named_once_by_event():
    assert drift.skipped_relays(CLEAN_LOG * 2) == [
        "the CLI skips the bridge's http relay for SessionStart: HTTP hooks are not supported for SessionStart"
    ]


# -- known drift -----------------------------------------------------------------------------------

FIXTURE_KNOWN = (drift.KnownDrift(id="fixture-skip", line="a skip line", fixed_by="a later step"),)


def test_a_known_drift_is_printed_and_does_not_fail():
    left, printed = drift.settle_known(["DRIFT (claude 9.8.7): a skip line", "FAIL (claude 9.8.7): other"], FIXTURE_KNOWN)
    assert left == ["FAIL (claude 9.8.7): other"]
    assert printed == ["KNOWN DRIFT [fixture-skip] (claude 9.8.7): a skip line — fixed by a later step"]


def test_a_known_drift_matches_exactly():
    left, printed = drift.settle_known(["DRIFT (claude 9.8.7): a skip line, and more"], FIXTURE_KNOWN)
    assert printed == [] and left[0] == "DRIFT (claude 9.8.7): a skip line, and more"


def test_a_known_drift_that_did_not_occur_fails():
    left, printed = drift.settle_known([], FIXTURE_KNOWN)
    assert printed == []
    assert left == ["FAIL: known drift [fixture-skip] did not occur: remove it from KNOWN_DRIFT"]


def test_each_known_drift_is_a_line_skipped_relays_can_write():
    for known in drift.KNOWN_DRIFT:
        assert known.line.startswith("the CLI skips the bridge's http relay for ")


# -- what a turn writes and keeps -------------------------------------------------------------------


def test_the_recorder_keeps_key_names_types_and_the_transcript_path_only(tmp_path):
    out = tmp_path / "hooks.jsonl"
    payload = {"hook_event_name": "Stop", "prompt": "a fixture prompt", "transcript_path": "/t/x.jsonl", "n": 3, "flag": True}
    drift.record(out, "Stop", io.StringIO(json.dumps(payload)))
    drift.record(out, "SessionEnd", io.StringIO("not json"))
    first, second = drift.read_records(out)
    assert first == {
        "event": "Stop",
        "name": "Stop",
        "keys": {"hook_event_name": "str", "prompt": "str", "transcript_path": "str", "n": "int", "flag": "bool"},
        "transcript_path": "/t/x.jsonl",
    }
    assert "a fixture prompt" not in out.read_text()
    assert second == {"event": "SessionEnd", "keys": None}


def test_the_recorder_never_raises(tmp_path):
    drift.record(tmp_path / "missing" / "hooks.jsonl", "Stop", io.StringIO("{}"))


def fake_relay(status_port: int, event: str, *, session: str | None = None) -> dict:
    """Shaped like `main.claude_relay_entry`: the session rides in whichever form the event takes."""
    url = f"http://127.0.0.1:{status_port}/hook?event={event}&session={session}"
    if event == "SessionStart":
        return {"type": "command", "command": f"curl -s -X POST {shlex.quote(url)} --data-binary @- || true", "timeout": 5}
    return {"type": "http", "url": url, "timeout": 2}


def test_the_turn_settings_aim_every_relay_at_the_sealed_port(tmp_path):
    body = drift.turn_settings(fake_relay, 7791, "drift-claude", ["Stop", "SessionStart", "Stop"], tmp_path / "it's.jsonl")
    assert list(body["hooks"]) == ["Stop", "SessionStart"]
    for event, groups in body["hooks"].items():
        relay, recorder = groups[0]["hooks"]
        assert relay == fake_relay(7791, event, session="drift-claude")  # the bridge's entry, unchanged
        assert recorder["type"] == "command" and recorder["command"].endswith(f" {event}")
        # Every part quoted: the shell hands `record` the path whole.
        assert shlex.split(recorder["command"])[-3:] == ["record", str(tmp_path / "it's.jsonl"), event]
    with pytest.raises(drift.Refused):
        drift.turn_settings(fake_relay, 7682, "drift-claude", ["Stop"], tmp_path / "h.jsonl")


def test_the_turn_env_has_no_tmux_identity_config_dir_or_rack_variable():
    clean = {
        "HOME": "/h",
        "PATH": "/bin",
        "TMUX": "/s,1,0",
        "TMUX_PANE": "%0",
        "TMUX_TMPDIR": "/caller",
        "CLAUDE_CONFIG_DIR": "/elsewhere/config",
        "TLDRACK_PORT": "7681",
        "VOIDCRAFT_BRIDGE_ALLOWED_HOSTS": "x",
        "SHED_ME": "1",
    }
    assert drift.turn_env(clean, "/sealed/tmux", ["SHED_ME"]) == {"HOME": "/h", "PATH": "/bin", "TMUX_TMPDIR": "/sealed/tmux"}


def test_the_turn_reads_no_settings_file_but_its_own():
    argv = drift.turn_argv(Path("/sealed/settings.json"), "sid", Path("/sealed/debug.log"))
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--settings") + 1] == "/sealed/settings.json"
    assert "--strict-mcp-config" in argv


def test_forget_turn_removes_only_what_the_session_id_names(tmp_path):
    sid = str(uuid.uuid4())
    other = str(uuid.uuid4())
    project = tmp_path / "projects" / "-sealed-work"
    (project / "memory").mkdir(parents=True)
    (project / sid / "subagents").mkdir(parents=True)
    (project / f"{sid}.jsonl").write_text("{}\n")
    neighbour = tmp_path / "projects" / "-another"
    neighbour.mkdir()
    (neighbour / f"{other}.jsonl").write_text("{}\n")
    (tmp_path / "session-env" / sid).mkdir(parents=True)
    (tmp_path / "session-env" / other).mkdir()
    turn = drift.Turn("claude", "9.8.7", "drift-claude", sid, tmp_path / "sealed", 0)
    drift.forget_turn(turn, tmp_path)
    assert not project.exists() and not (tmp_path / "session-env" / sid).exists()
    assert (neighbour / f"{other}.jsonl").exists() and (tmp_path / "session-env" / other).exists()


def test_forget_turn_keeps_a_project_directory_that_holds_more(tmp_path):
    sid = str(uuid.uuid4())
    project = tmp_path / "projects" / "-shared"
    project.mkdir(parents=True)
    (project / f"{sid}.jsonl").write_text("{}\n")
    (project / "kept.jsonl").write_text("{}\n")
    drift.forget_turn(drift.Turn("claude", "9.8.7", "drift-claude", sid, tmp_path, 0), tmp_path)
    assert sorted(p.name for p in project.iterdir()) == ["kept.jsonl"]


def test_forget_turn_refuses_a_session_id_that_is_not_a_uuid(tmp_path):
    with pytest.raises(ValueError):
        drift.forget_turn(drift.Turn("claude", "9.8.7", "drift-claude", "../x", tmp_path, 0), tmp_path)


def ledger_settle_seconds() -> float:
    """`SETTLE_SECONDS` as bridge/tldrack/ledger/ingest.py writes it: this suite runs with no bridge installed."""
    source = (Path(__file__).resolve().parents[1] / "bridge" / "tldrack" / "ledger" / "ingest.py").read_text()
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and [getattr(t, "id", None) for t in node.targets] == ["SETTLE_SECONDS"]:
            return float(eval(compile(ast.Expression(node.value), "ingest.py", "eval"), {"__builtins__": {}}))
    raise AssertionError("ingest.py no longer sets SETTLE_SECONDS")


def test_the_turn_budget_covers_every_deadline_the_run_waits_on():
    import dev_rack

    codex_turn = drift.TURN_TIMEOUT_SECONDS + 4 * drift.CODEX_RPC_SECONDS + drift.CODEX_EXIT_SECONDS  # run_turn's deadline
    before = 30 + 15  # the version probe, the session's start
    read_back = 2 * 10  # observe's two requests
    stop = 60 + dev_rack.PORT_FREE_SECONDS  # `tldrack kill`, then the ports
    delete = drift.CODEX_RPC_SECONDS + drift.CODEX_EXIT_SECONDS
    assert before + codex_turn + read_back + stop + delete <= drift.TURN_BUDGET_SECONDS


def test_the_turn_budget_fits_inside_the_ledgers_settle_time():
    settle = ledger_settle_seconds()
    assert settle > drift.TURN_BUDGET_SECONDS
    assert drift.settle_refusal(settle, births=True) is None


def test_a_settle_time_the_budget_does_not_fit_refuses_the_turn():
    refusal = drift.settle_refusal(drift.TURN_BUDGET_SECONDS, births=True)
    assert refusal is not None and "no turn was spent" in refusal
    assert drift.settle_refusal(0, births=True) is not None  # an ingest with the settle time off keeps everything


def test_a_machine_where_the_ingest_reads_no_birth_time_refuses_the_turn():
    refusal = drift.settle_refusal(ledger_settle_seconds(), births=False)
    assert refusal is not None and "birth time" in refusal and "no turn was spent" in refusal


def test_a_turn_that_outlived_the_settle_time_is_a_leak():
    assert drift.outlived_settle(899.0, 900.0) is None
    assert "a ledger pass may hold them" in (drift.outlived_settle(900.0, 900.0) or "")


def test_the_working_directory_is_one_fixed_folder_emptied_before_the_turn(tmp_path):
    path = drift.work_dir("claude", tmp_path)
    assert path == drift.work_dir("claude", tmp_path) == tmp_path.resolve() / "tldrack-drift-claude"
    drift.fresh_work_dir(path)
    (path / "left-over").write_text("x")
    assert drift.fresh_work_dir(path) == path
    assert list(path.iterdir()) == [] and path.stat().st_mode & 0o777 == 0o700
    assert drift.remove_work_dir(path) and not path.exists()
    assert not drift.remove_work_dir(path)


def test_a_working_directory_that_is_a_link_or_a_file_is_refused_and_kept(tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "kept").write_text("x")
    link = drift.work_dir("claude", tmp_path)
    link.symlink_to(target)
    with pytest.raises(drift.Refused):
        drift.fresh_work_dir(link)
    assert not drift.remove_work_dir(link) and (target / "kept").exists()
    link.unlink()
    link.write_text("a file")
    with pytest.raises(drift.Refused):
        drift.fresh_work_dir(link)
    assert link.read_text() == "a file"


def test_only_this_turns_transcript_is_opened(tmp_path):
    sid = str(uuid.uuid4())
    mine = tmp_path / "projects" / "-w" / f"{sid}.jsonl"
    assert drift.transcript_in(str(mine), tmp_path, sid) == mine.resolve()
    assert drift.transcript_in(str(tmp_path / "projects" / "-w" / "other.jsonl"), tmp_path, sid) is None
    assert drift.transcript_in(f"/elsewhere/projects/-w/{sid}.jsonl", tmp_path, sid) is None
    assert drift.transcript_in(None, tmp_path, sid) is None


def test_an_unknown_kind_is_refused_before_anything_starts():
    with pytest.raises(drift.Refused):
        drift.run_turn("other", None)


def test_a_held_dev_port_is_looked_at_again_and_never_stopped():
    answers = [["a port is held"], ["a port is held"], []]
    slept: list[float] = []
    left = drift.wait_for_ports(lambda: answers.pop(0), looks=5, pause=7.0, sleep=slept.append, say=lambda _: None)
    assert left == [] and slept == [7.0, 7.0]


def test_a_port_held_past_every_look_is_returned():
    slept: list[float] = []
    left = drift.wait_for_ports(lambda: ["a port is held"], looks=3, pause=1.0, sleep=slept.append, say=lambda _: None)
    assert left == ["a port is held"] and len(slept) == 3


def test_free_ports_are_not_waited_on():
    slept: list[float] = []
    assert drift.wait_for_ports(list, sleep=slept.append, say=lambda _: None) == [] and slept == []


def test_version_numbers():
    assert drift.version_number("2.0.1 (Claude Code)") == "2.0.1"
    assert drift.version_number("codex-cli 0.1.0") == "0.1.0"
    assert drift.version_number(None) == "unknown"


# -- the codex leg ----------------------------------------------------------------------------------

CODEX_KNOWN = drift.Known(
    events=frozenset({"SessionStart", "UserPromptSubmit", "Stop"}),
    expected=("SessionStart", "Stop"),
    parsed=KNOWN.parsed,
    extras=frozenset({"turn_id"}),
    rollout_read=frozenset({"session_meta", "turn_context", "event_msg/token_count", "event_msg/task_complete"}),
    rollout_extras=frozenset({"event_msg/fixture_extra"}),
)
LINE = {"timestamp": "str", "type": "str", "payload": "dict"}
FOLDED = {"thread": True, "model": "model-fixture-2", "tokens": 9, "prompts": 1, "closing": True, "request": True}


def line(record: str, **keys: str) -> dict:
    return {"record": record, "keys": {**LINE, **keys}}


def codex_seen(**change) -> drift.Seen:
    body = {
        "cli": "codex",
        "version": "0.9.1",
        "states": ["busy", "free"],
        "model": "model-fixture-2",
        "usage": None,
        "transcript_model": "model-fixture-2",
        "hooks": [hook("SessionStart"), hook("Stop", turn_id="str")],
        "rollout": [line("session_meta"), line("turn_context"), line("event_msg/token_count"), line("event_msg/task_complete")],
        "folded": dict(FOLDED),
    }
    body.update(change)
    return drift.Seen(**body)


def test_a_clean_codex_turn_passes_with_no_row_usage():
    assert drift.check(codex_seen(), CODEX_KNOWN) == []


def test_a_renamed_rollout_record_is_drift():
    rollout = [*codex_seen().rollout[:3], line("event_msg/task_finished")]
    problems = drift.check(codex_seen(rollout=rollout), CODEX_KNOWN)
    assert problems == ["DRIFT (codex 0.9.1): rollout record 'event_msg/task_finished' is neither read nor a known extra"]


def test_a_known_rollout_extra_passes():
    rollout = [*codex_seen().rollout, line("event_msg/fixture_extra"), line("event_msg/fixture_extra", ordinal="int")]
    assert drift.check(codex_seen(rollout=rollout), CODEX_KNOWN) == []


def test_a_record_taken_out_of_the_read_set_is_drift_and_named():
    # The planted break of `done_when`: one record type taken out of the known set.
    without = dataclasses.replace(CODEX_KNOWN, rollout_read=CODEX_KNOWN.rollout_read - {"turn_context"})
    problems = drift.check(codex_seen(), without)
    assert problems == ["DRIFT (codex 0.9.1): rollout record 'turn_context' is neither read nor a known extra"]


def test_a_new_or_retyped_rollout_key_is_drift_once():
    rollout = [
        line("session_meta", payload="list"),
        line("turn_context", fresh="int"),
        line("event_msg/token_count", fresh="int"),
    ]
    problems = drift.check(codex_seen(rollout=rollout), CODEX_KNOWN)
    assert problems == [
        "DRIFT (codex 0.9.1): rollout key 'payload' is list; the readers take it as dict",
        "DRIFT (codex 0.9.1): rollout key 'fresh' (int) is one no reader reads",
    ]


def test_an_unknown_codex_event_names_codex_table():
    hooks = [hook("SessionStart"), hook("Stop"), hook("TurnStop")]
    problems = drift.check(codex_seen(hooks=hooks), CODEX_KNOWN)
    assert "DRIFT (codex 0.9.1): event 'TurnStop' arrived and CODEX_HOOK_STATES does not know it" in problems


@pytest.mark.parametrize(
    ("change", "wanted"),
    [
        ({"thread": False}, "DRIFT (codex 0.9.1): fold_codex reads no session id matching the thread (session_meta)"),
        ({"model": None}, "DRIFT (codex 0.9.1): fold_codex reads no model (turn_context)"),
        ({"tokens": 0}, "DRIFT (codex 0.9.1): fold_codex reads no tokens (event_msg/token_count)"),
        ({"prompts": 2}, "DRIFT (codex 0.9.1): fold_codex reads 2 human prompts in a one-prompt turn"),
        ({"closing": False}, "DRIFT (codex 0.9.1): fold_codex_turn reads no closing reply"),
        ({"request": False}, "DRIFT (codex 0.9.1): fold_codex_turn reads no request for the turn"),
    ],
)
def test_what_the_folds_no_longer_find_is_drift(change, wanted):
    problems = drift.check(codex_seen(folded={**FOLDED, **change}, transcript_model=FOLDED["model"]), CODEX_KNOWN)
    assert wanted in problems


def test_no_rollout_is_a_fail():
    assert drift.check(codex_seen(rollout=None), CODEX_KNOWN) == ["FAIL (codex 0.9.1): no rollout of this turn was read"]


def test_a_rollout_line_is_kept_as_its_record_and_shape_only():
    entry = {"timestamp": "t", "type": "event_msg", "payload": {"type": "agent_message", "message": "private words"}}
    assert drift.rollout_shape(entry) == {"record": "event_msg/agent_message", "keys": LINE}
    assert drift.rollout_shape({"type": "turn_context", "payload": {"type": "x"}})["record"] == "turn_context"
    assert "private" not in json.dumps(drift.rollout_shape(entry))


CODEX_OURS = ["/sealed/drift/hooks.jsonl", "http://127.0.0.1:7791/hook?"]
OUR_HOOK = {
    "key": "/<session-flags>/config.toml:stop:0:0",
    "source": "sessionFlags",
    "eventName": "stop",
    "enabled": True,
    "trustStatus": "trusted",
    "currentHash": "sha256:00",
    "command": "python3 -I drift.py record /sealed/drift/hooks.jsonl Stop",
}
LIVE_HOOK = {
    "key": "/fixture/codex/hooks.json:stop:0:0",
    "source": "user",
    "eventName": "stop",
    "enabled": True,
    "trustStatus": "trusted",
    "currentHash": "sha256:11",
    "command": "curl live",
}


def test_the_hook_audit_passes_ours_and_names_any_other_enabled_hook():
    assert drift.audit_codex_hooks([OUR_HOOK, {**LIVE_HOOK, "enabled": False}], CODEX_OURS) == []
    assert drift.audit_codex_hooks([OUR_HOOK, LIVE_HOOK], CODEX_OURS) == [
        "codex would run a user stop hook that is not ours: /fixture/codex/hooks.json:stop:0:0"
    ]


def test_a_session_flag_hook_that_is_not_ours_is_a_leak_and_an_untrusted_one_of_ours_too():
    stranger = {**OUR_HOOK, "command": "echo hi"}
    assert drift.audit_codex_hooks([OUR_HOOK, stranger], CODEX_OURS) == [
        f"codex would run a sessionFlags stop hook that is not ours: {OUR_HOOK['key']}"
    ]
    assert drift.audit_codex_hooks([{**OUR_HOOK, "trustStatus": "untrusted"}], CODEX_OURS) == [
        "codex lists our stop hook as untrusted: it would not run"
    ]


def test_a_hook_list_with_none_of_ours_audits_nothing():
    assert drift.audit_codex_hooks([], CODEX_OURS) == ["codex lists none of our hooks, so the seal cannot be audited"]


def test_the_config_audit_names_every_program_left_on():
    sealed = {"notify": [], "mcp_servers": {"repl": {"enabled": False}}, "features": {"plugins": False, "apps": False}}
    assert drift.audit_codex_config(sealed) == []
    loud = {"notify": ["/bin/notifier"], "mcp_servers": {"repl": {"command": "x"}}, "features": {"plugins": True}}
    assert drift.audit_codex_config(loud) == [
        "codex would run a notify program",
        "codex would start the MCP server 'repl'",
        "codex has the plugins feature on",
        "codex has the apps feature on",
    ]


def test_the_run_audit_passes_session_flag_runs_only():
    run = {"source": "sessionFlags", "sourcePath": "/<session-flags>/config.toml", "eventName": "stop"}
    assert drift.audit_codex_runs([run], "") == []
    live = {"source": "user", "sourcePath": "/fixture/codex/hooks.json", "eventName": "stop"}
    assert drift.audit_codex_runs([run, live], "") == ["codex ran a user stop hook: /fixture/codex/hooks.json"]
    assert drift.audit_codex_runs([], "") == ["codex reported no hook run, so the seal cannot be audited"]
    assert drift.audit_codex_runs([run], "", ["Stop", "UserPromptSubmit", "UserPromptSubmit"]) == [
        "our recorder saw UserPromptSubmit, and codex reported no run of it to audit"
    ]
    assert drift.audit_codex_runs([run], "", ["Stop", "SessionEnd"]) == []  # run after the last report
    assert drift.audit_codex_runs([run], "posting to 127.0.0.1:7682/hook") == [
        "the codex app-server's stderr names the live status port 7682"
    ]


def test_toml_values_are_inline_and_quoted():
    assert (
        drift.toml_value({"a-b": True, "odd key/:0": [1, 'x"y\\\\z\\n']})
        == '{a-b = true, "odd key/:0" = [1, "x\\"y\\\\\\\\z\\\\n"]}'
    )
    assert drift.toml_value("ü") == '"ü"'
    with pytest.raises(TypeError):
        drift.toml_value(1.5)


def test_hook_flags_are_one_c_flag_per_event_and_refuse_an_odd_name():
    hooks = {"Stop": [{"hooks": [{"type": "command", "command": "echo 'a'"}]}]}
    assert drift.codex_hook_flags(hooks) == ["-c", 'hooks.Stop=[{hooks = [{type = "command", command = "echo \'a\'"}]}]']
    with pytest.raises(ValueError):
        drift.codex_hook_flags({"Stop.x": []})


def test_the_seal_trusts_ours_and_switches_off_everything_else():
    flags = drift.codex_seal_flags([OUR_HOOK, LIVE_HOOK], {"mcp_servers": {"repl": {}}}, CODEX_OURS)
    assert flags == [
        "-c",
        'hooks.state={"/<session-flags>/config.toml:stop:0:0" = {trusted_hash = "sha256:00"}, '
        '"/fixture/codex/hooks.json:stop:0:0" = {enabled = false}}',
        "-c",
        "notify=[]",
        "-c",
        "mcp_servers={repl = {enabled = false}}",
        "--disable",
        "plugins",
        "--disable",
        "apps",
    ]


def test_the_codex_relay_is_the_installed_curl_command_with_the_session_named():
    seen_args = []

    def hook_command(port, event, *, session=None):
        seen_args.append((port, event, session))
        return f"curl {port} {event} {session}"

    entry = drift.codex_relay_entry(hook_command)(7791, "Stop", session="drift-codex")
    assert entry == {"type": "command", "command": "curl 7791 Stop drift-codex"}
    assert seen_args == [(7791, "Stop", "drift-codex")]


def test_the_turn_env_drops_codex_home():
    env = drift.turn_env({"CODEX_HOME": "/elsewhere", "PATH": "/bin"}, "/sealed/tmux")
    assert env == {"PATH": "/bin", "TMUX_TMPDIR": "/sealed/tmux"}


def test_the_folds_facts_keep_no_text():
    class Fold:
        session = {"session_id": "t-1", "model": "m", "input_tokens": 4, "output_tokens": 1}
        turns = [type("T", (), {"origin": "human"})(), type("T", (), {"origin": "machine"})()]

    # The bridge's `CodexTurn` by shape: this project's tests run without the bridge on the path.
    turn = SimpleNamespace(closing=SimpleNamespace(tail=" ok "), request="what is the plan?")
    facts = drift.fold_facts(Fold(), turn, "t-1")
    assert facts == {"thread": True, "model": "m", "tokens": 5, "prompts": 1, "closing": True, "request": True}
    for nothing in (SimpleNamespace(closing=None, request=None), SimpleNamespace(closing=SimpleNamespace(tail="  "), request="")):
        assert drift.fold_facts(Fold(), nothing, "") == {**facts, "thread": False, "closing": False, "request": False}


# A stand-in `codex app-server`: JSON-RPC on stdio, a live hook listed until the seal's flags switch
# it off, one server request mid-turn, and a hook run reported on the way down.
FAKE_SERVER = r"""
import json, sys
flags = sys.argv[2:]
sealed = any(flag.startswith("hooks.state=") for flag in flags)
leaky = "leaky" in sys.argv
noisy = "noisy" in sys.argv
ours = {"key": "/<session-flags>/config.toml:stop:0:0", "source": "sessionFlags", "eventName": "stop",
        "enabled": True, "trustStatus": "trusted" if sealed else "untrusted", "currentHash": "sha256:00",
        "command": next((f for f in flags if f.startswith("hooks.Stop=")), "")}
live = {"key": "/fixture/codex/hooks.json:stop:0:0", "source": "user", "eventName": "stop",
        "enabled": not sealed or leaky, "trustStatus": "trusted", "currentHash": "sha256:11", "command": "curl live"}
off = {"plugins": False, "apps": False} if sealed else {"plugins": True, "apps": True}
def say(body):
    sys.stdout.write(json.dumps(body) + "\n"); sys.stdout.flush()
run = {"source": "sessionFlags", "sourcePath": "/<session-flags>/config.toml", "eventName": "stop", "status": "completed"}
turned = False
for raw in sys.stdin:
    msg = json.loads(raw)
    method, ident = msg.get("method"), msg.get("id")
    if ident is None:
        continue
    if method == "initialize":
        say({"id": ident, "result": {}})
        if noisy:
            say({"method": "hook/started", "params": {"threadId": "t", "run": {**run, "source": "user", "eventName": "sessionStart"}}})
            say({"id": 77, "method": "account/chatgptAuthTokens/refresh", "params": {}})
    elif method == "thread/delete":
        say({"id": ident, "result": {}})
    elif method == "hooks/list":
        say({"id": ident, "result": {"data": [{"cwd": "/w", "hooks": [ours, live], "warnings": [], "errors": []}]}})
    elif method == "config/read":
        say({"id": ident, "result": {"config": {"notify": [] if sealed else ["n"], "mcp_servers": {}, "features": off}}})
    elif method == "thread/start":
        say({"id": ident, "result": {"thread": {"id": "0190a000-0000-7000-8000-000000000001", "path": "/r.jsonl"}}})
    elif method == "turn/start":
        turned = True
        say({"id": ident, "result": {}})
        say({"id": 99, "method": "item/commandExecution/requestApproval", "params": {}})
        say({"method": "hook/completed", "params": {"threadId": "t", "run": {**run, "secret": "kept out"}}})
        say({"method": "turn/completed", "params": {"turn": {"status": "completed"}}})
    elif "result" in msg or "error" in msg:
        pass
if turned:
    say({"method": "hook/completed", "params": {"threadId": "t", "run": {**run, "eventName": "sessionEnd"}}})
"""


def codex_plan(tmp_path: Path, *extra: str) -> Path:
    fake = tmp_path / "fake_server.py"
    fake.write_text(FAKE_SERVER)
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": f"record {CODEX_OURS[0]}"}]}]}}))
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "settings": str(settings),
                "work": str(tmp_path),
                "ours": CODEX_OURS,
                "result": str(tmp_path / "codex.json"),
                "stderr": str(tmp_path / "stderr.log"),
                "timeout": 10,
                "program": [sys.executable, "-I", str(fake), *extra],
            }
        )
    )
    return plan


def test_the_codex_driver_seals_audits_and_runs_one_turn(tmp_path):
    assert drift.codex_turn(codex_plan(tmp_path)) == 0
    result = json.loads((tmp_path / "codex.json").read_text())
    assert result["status"] == "completed" and result["leaks"] == [] and result["error"] is None
    assert result["thread"]["id"] == "0190a000-0000-7000-8000-000000000001"
    assert [run["eventName"] for run in result["runs"]] == ["stop", "sessionEnd"]
    assert "secret" not in json.dumps(result["runs"])
    assert '"/fixture/codex/hooks.json:stop:0:0" = {enabled = false}' in " ".join(result["flags"])


def test_the_codex_driver_spends_no_turn_while_a_live_hook_is_on(tmp_path):
    # "leaky": the fake keeps the live hook on even under the seal's flags.
    assert drift.codex_turn(codex_plan(tmp_path, "leaky")) == 1
    result = json.loads((tmp_path / "codex.json").read_text())
    assert result["thread"] is None and result["status"] is None
    assert result["leaks"] == ["codex would run a user stop hook that is not ours: /fixture/codex/hooks.json:stop:0:0"]


def test_the_codex_driver_reports_a_server_that_is_not_there(tmp_path):
    plan = codex_plan(tmp_path)
    body = json.loads(plan.read_text())
    body["program"] = [str(tmp_path / "no-such-codex")]
    plan.write_text(json.dumps(body))
    assert drift.codex_turn(plan) == 1
    assert json.loads((tmp_path / "codex.json").read_text())["error"].startswith("FileNotFoundError")


NOISE = [
    "the {role} codex server, which starts no thread, reported hook/started for a user sessionStart hook",
    "the {role} codex server, which starts no thread, sent a 'account/chatgptAuthTokens/refresh' request",
]


def test_a_listing_server_that_runs_a_hook_or_asks_refuses_the_run_before_the_sealed_one(tmp_path):
    assert drift.codex_turn(codex_plan(tmp_path, "noisy")) == 2
    result = json.loads((tmp_path / "codex.json").read_text())
    assert result["refused"] == [line.format(role="listing") for line in NOISE]
    assert result["flags"] == [] and result["thread"] is None and result["status"] is None


def codex_turn_record(tmp_path: Path) -> drift.Turn:
    sid = "0190a000-0000-7000-8000-000000000002"
    return drift.Turn("codex", "0.9.1", "drift-codex", sid, tmp_path, 0, tmp_path, {"PATH": "/usr/bin:/bin"})


def fake_program(tmp_path: Path, *extra: str) -> list[str]:
    fake = tmp_path / "fake_server.py"
    fake.write_text(FAKE_SERVER)
    return [sys.executable, "-I", str(fake), *extra]


def test_forget_deletes_the_thread_and_only_its_rollout(tmp_path):
    turn = codex_turn_record(tmp_path)
    day = tmp_path / "home" / "sessions" / "2030" / "01" / "02"
    day.mkdir(parents=True)
    (mine := day / f"rollout-2030-01-02T00-00-00-{turn.session_id}.jsonl").write_text("{}\n")
    (other := day / "rollout-2030-01-02T00-00-00-0190a000-0000-7000-8000-000000000003.jsonl").write_text("{}\n")
    removed, leaks = drift.forget_codex_turn(turn, tmp_path / "home", ["-c", "notify=[]"], fake_program(tmp_path))
    assert removed == [f"codex thread {turn.session_id}", str(mine.resolve())]
    assert leaks == [] and other.exists() and not mine.exists()


def test_a_delete_server_that_runs_a_hook_or_asks_is_reported(tmp_path):
    removed, leaks = drift.forget_codex_turn(codex_turn_record(tmp_path), tmp_path, [], fake_program(tmp_path, "noisy"))
    assert removed == ["codex thread 0190a000-0000-7000-8000-000000000002"]
    assert leaks == [line.format(role="delete") for line in NOISE]


def test_forget_refuses_a_thread_id_that_is_not_a_uuid(tmp_path):
    turn = codex_turn_record(tmp_path)
    turn.session_id = "../x"
    with pytest.raises(ValueError):
        drift.forget_codex_turn(turn, tmp_path, [], fake_program(tmp_path))


def test_the_home_listing_reports_each_change_and_counts_rollouts():
    before = {"state.sqlite-wal": (10, 1), "auth.json": (5, 1), "old.log": (1, 1), "sessions/2030/r-a.jsonl": (3, 1)}
    after = {"state.sqlite-wal": (40, 2), "auth.json": (5, 1), "history.jsonl": (7, 2), "sessions/2030/r-a.jsonl": (9, 2)}
    assert drift.home_changes(before, after) == [
        "+ history.jsonl (7 bytes)",
        "- old.log",
        "~ state.sqlite-wal (+30 bytes)",
        "~ 1 rollout file(s) under sessions or archived_sessions",
    ]
    assert drift.home_changes(after, after) == []


def test_the_home_listing_reads_names_and_sizes_only(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "f.txt").write_text("four")
    (tmp_path / "file-link").symlink_to(tmp_path / "a" / "f.txt")
    (tmp_path / "dir-link").symlink_to(tmp_path / "a")
    listing = drift.home_files(tmp_path)
    assert set(listing) == {"a/f.txt", "file-link"} and listing["a/f.txt"][0] == 4  # a linked folder is not walked


def test_instruction_metadata_is_specific_to_the_observer():
    known = drift.Known(events=KNOWN.events | {"InstructionsLoaded"}, expected=KNOWN.expected)
    events = [
        hook("SessionStart"),
        hook("InstructionsLoaded", file_path="str", memory_type="str", load_reason="str"),
        hook("Stop"),
    ]
    assert drift.check(seen(hooks=events), known) == []
    events[1]["keys"]["load_reason"] = "list"
    events[2]["keys"]["file_path"] = "str"
    assert len(drift.check(seen(hooks=events), known)) == 2
