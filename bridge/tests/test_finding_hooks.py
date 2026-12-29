"""What a session hears about findings on its prompts: once per conversation, only while Shared memory is on, in every
role and from both clients, whatever the script runner's opt-in.

The rack is `test_memory_routes.py`'s. Claude's relay is its `http` hook, posted here as Claude posts it; Codex's is the
installed shell command itself (`profiles.codex_reply_command`), whose stdout is what Codex reads. Whether an agent then
follows the sentence is not measured here or anywhere: no client runs.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess

import pytest
from click.testing import CliRunner

from tldrack import main as main_module
from tldrack.features import SCRIPT_RUNNER, SHARED_MEMORY
from tldrack.memory_cli import FINDING_CUE, memory
from tldrack.once_per_conversation import OncePerConversation
from tldrack.profiles import codex_reply_command
from tldrack.rack_script import trial
from tldrack.rack_script.trial import RUNNER_PROMPT
from test_memory_routes import LINEAGES, PANE_OF, PANES, build_rack, live_rows, setv

CONVERSATION = "11111111-1111-4111-8111-111111111111"
ROLES = {"rs-dev-a": ("worker", "R1221-0a0a", "S2"), "rs-dev-b": ("lead", "R1221-0a0a"), "rs-dev-c": ("lead", None)}
#: Each role, by the session that has it. A lead with no run yet is a lead; rs-dev-d is a plain session.
SESSIONS = ("rs-dev-a", "rs-dev-b", "rs-dev-c", "rs-dev-d")


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built, httpd = build_rack(tmp_path, monkeypatch)
    monkeypatch.setattr(built.handler.lead, "role_of", ROLES.get)
    monkeypatch.setattr(trial, "read_stamps", lambda session: ({"id": LINEAGES[session]}, LINEAGES[session], "a"))
    yield built
    httpd.shutdown()
    httpd.server_close()


def by_http(rack, event: str, payload: dict, session: str) -> dict:
    response, text = rack.call("POST", f"/hook?event={event}", payload, pane=PANE_OF[session])
    assert response.status == 200
    return json.loads(text)


def by_codex(rack, event: str, payload: dict, session: str) -> dict:
    env = {**os.environ, "TMUX": "fixture", "TMUX_PANE": PANE_OF[session]}
    command = ["sh", "-c", codex_reply_command(rack.port, event)]
    done = subprocess.run(command, input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=10, check=True)
    return json.loads(done.stdout or "{}")


CLIENTS = {"claude": by_http, "codex": by_codex}


def hears(rack, session: str = "rs-dev-d", *, client: str = "claude", conversation: str = CONVERSATION, **more) -> str:
    """What the agent is told beside its next prompt."""
    answer = CLIENTS[client](rack, "UserPromptSubmit", {"prompt": "go", "session_id": conversation, **more}, session)
    return (answer.get("hookSpecificOutput") or {}).get("additionalContext") or ""


def switch(rack, key: str, on: bool) -> None:
    rack.switches.save({"set": {key: on}})


def rows(rack) -> int:
    with rack.store.db.read() as conn:
        return sum(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in ("memory_records", "finding_entries"))


@pytest.mark.parametrize("runner", [False, True])
@pytest.mark.parametrize("session", SESSIONS)
@pytest.mark.parametrize("client", CLIENTS)
def test_every_role_on_both_clients_hears_it_with_memory_on_whatever_the_runner_is(rack, client, session, runner):
    switch(rack, SCRIPT_RUNNER, runner)
    switch(rack, SHARED_MEMORY, False)
    off = hears(rack, session, client=client)
    # The command, not the word alone: a LEAD hears its skill's path, and a checkout's directory can hold the word.
    assert "memory finding" not in off and (RUNNER_PROMPT in off) is runner
    # Off, it did not count as said: switched on in the middle of a conversation, the next prompt says it.
    switch(rack, SHARED_MEMORY, True)
    on = hears(rack, session, client=client)
    assert on.count(FINDING_CUE) == 1 and (RUNNER_PROMPT in on) is runner


def test_it_is_said_once_per_conversation(rack):
    assert FINDING_CUE in hears(rack)
    assert FINDING_CUE not in hears(rack)
    assert FINDING_CUE in hears(rack, "rs-dev-a"), "another session has its own conversation"
    assert FINDING_CUE in hears(rack, conversation="22222222-2222-4222-8222-222222222222")


@pytest.mark.parametrize("client", CLIENTS)
def test_it_is_said_again_after_a_compaction(rack, client):
    assert FINDING_CUE in hears(rack, client=client)
    by_http(rack, "SessionStart", {"source": "compact", "session_id": CONVERSATION}, "rs-dev-d")
    assert FINDING_CUE in hears(rack, client=client)
    assert FINDING_CUE not in hears(rack, client=client)


def test_a_rename_carries_what_the_conversation_heard(rack, tmp_path, monkeypatch):
    assert FINDING_CUE in hears(rack)
    renamed = subprocess.CompletedProcess([], 0, "", "")
    with monkeypatch.context() as patch:
        patch.setattr(main_module.subprocess, "run", lambda *_args, **_kwargs: renamed)
        response, text = rack.call("POST", "/rename-session", {"session": "rs-dev-d", "name": "rs-dev-z"})
    assert response.status == 200, text
    monkeypatch.setitem(PANES, "%4", "rs-dev-z")
    monkeypatch.setitem(PANE_OF, "rs-dev-z", "%4")
    monkeypatch.setitem(LINEAGES, "rs-dev-z", LINEAGES["rs-dev-d"])
    live = live_rows(tmp_path)
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
    assert FINDING_CUE not in hears(rack, "rs-dev-z")


def test_nobody_is_told_where_the_answer_reaches_no_agent_or_no_conversation_is_named(rack):
    prompt = {"prompt": "go", "session_id": CONVERSATION}
    # A relay that names its session throws the answer away, and a pane outside the rack has no session.
    for path, pane in (("/hook?event=UserPromptSubmit&session=rs-dev-d", None), ("/hook?event=UserPromptSubmit", "%99")):
        assert FINDING_CUE not in rack.call("POST", path, prompt, pane=pane)[1].decode()
    assert FINDING_CUE not in hears(rack, conversation="")
    assert FINDING_CUE not in hears(rack, agent_id="child")
    assert FINDING_CUE in hears(rack), "none of those counted as said"


def test_a_quiet_turn_writes_nothing_and_the_sentence_carries_nothing_of_the_rack(rack):
    rack.post(setv("rack", "observations/a", "an invented private orchard"), "rs-dev-a")
    before = rows(rack)
    said = hears(rack)
    by_http(rack, "PreToolUse", {"tool_name": "Bash", "tool_input": {}, "session_id": CONVERSATION}, "rs-dev-d")
    by_http(rack, "Stop", {"session_id": CONVERSATION}, "rs-dev-d")
    assert rows(rack) == before
    assert FINDING_CUE in said and "orchard" not in said and "observations/" not in said
    assert not any(name in FINDING_CUE for name in (*LINEAGES, *LINEAGES.values(), CONVERSATION, "/Users", "/home"))


def test_the_command_it_names_is_there_and_shows_the_form():
    named = FINDING_CUE.split("`")[1].split()
    assert named[:2] == ["tldrack", "memory"] and len(FINDING_CUE) < 420
    shown = CliRunner().invoke(memory, named[2:])
    assert shown.exit_code == 0
    for field in ("description", "impact", "evidence", "next_check", "repeats", "--retry-id", "--new"):
        assert field in shown.stdout


def test_the_cue_and_the_help_say_who_reads_it_what_to_leave_out_and_what_a_denial_means():
    help_text = " ".join(CliRunner().invoke(memory, ["finding", "--help"]).stdout.split())
    for text in (FINDING_CUE, help_text):
        assert "every session of this rack" in text and "on this machine" in text, "the audience and the destination"
        assert "leave out" in text and "general" in text and "private" in text
        assert "do not retry" in text and "in your reply" in text and "saved" in text
    assert "is no approval" in help_text and "No command edits or deletes it" in help_text


def test_a_name_s_next_holder_is_told_and_a_forgotten_one_again():
    told = OncePerConversation()
    assert told.due("a", "1") and not told.due("a", "1") and told.due("b", "2")
    told.rename("a", "b")
    assert not told.due("b", "1") and told.due("a", "1")
    told.rename("nobody", "b")
    assert told.due("b", "1"), "the earlier holder's entry went with its name"
    told.forget("b")
    told.forget("nobody")
    assert told.due("b", "1")
