"""scripts/drift.py: the check over recorded turn shapes, the seal's audit, and what a turn keeps.
Nothing is started and no CLI is run here: `python3 scripts/drift.py --cli claude` is what spends a
real turn. Every shape below is invented for this file."""

from __future__ import annotations

import io
import json
import shlex
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import drift  # noqa: E402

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


def test_codex_is_refused_before_anything_starts():
    with pytest.raises(drift.CodexRefused):
        drift.run_turn("codex", None)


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
