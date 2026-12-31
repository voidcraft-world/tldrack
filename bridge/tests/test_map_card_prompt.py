"""A worker's typed line and the real /hook replies of both clients, on test_turn_result's isolated rack."""

import pytest
from test_memory_routes import LINEAGES
from test_turn_result import rack, uuid  # noqa: F401 — shared fixture
from tldrack.features import PROJECT_MAP
from tldrack.lead import brief
from tldrack.project_map import card_prompt

COMMAND = "tldrack turn result"


@pytest.fixture(autouse=True)
def real_roles(rack, monkeypatch):
    # The shared rack gives these sessions fixed roles for memory tests.
    monkeypatch.delattr(rack.handler.lead, "role_of")


def context(reply):
    return reply.get("hookSpecificOutput", {}).get("additionalContext", "")


def prompt(rack, **more):
    body = {"prompt": "Try a sail", "cwd": rack.rows[0]["path"], **more}
    return context(rack.hook("UserPromptSubmit", **body))


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_only_the_prompt_asks_conditionally_even_with_retries_and_nested_calls(rack, client):
    for calls in (19, 20, 21):
        if client == "claude":
            rack.write("Try a sail", calls)
            identity = {"prompt_id": uuid(calls, "9b9b9b9b")}
        else:
            identity = {"turn_id": uuid(calls), "transcript_path": None}
        assert COMMAND not in prompt(rack, agent_id="child", **identity)
        assert COMMAND not in prompt(rack, pane=False, **identity)
        first = prompt(rack, **identity)
        assert first.count(COMMAND) == 1
        assert "If this turn reaches 20 tool calls" in first
        assert "only if its answer could change course" in first
        assert COMMAND not in prompt(rack, **identity)
        for number in range(calls):
            call = dict(identity, tool_name="Bash", tool_input={"command": "true"}, tool_use_id=uuid(number))
            assert COMMAND not in context(rack.hook("PreToolUse", **call))
            if number == 18:
                assert COMMAND not in context(rack.hook("PreToolUse", agent_id="child", **call))
                assert COMMAND not in context(rack.hook("PreToolUse", **call))
        stopped = rack.hook("Stop", **identity)
        assert "decision" not in stopped and COMMAND not in context(stopped)
        assert COMMAND not in prompt(rack, **identity)
    assert rack.kept() == 0


def test_turn_ids_are_local_to_the_conversation_and_an_old_claude_can_use_its_opening(rack, monkeypatch):
    monkeypatch.setattr(card_prompt, "RECENT_TURNS", 2)
    rack.write("Try a sail", 1, promptId=None)
    assert COMMAND in prompt(rack)
    assert COMMAND not in prompt(rack)
    assert COMMAND not in prompt(rack, session_id=uuid(3))
    assert COMMAND in prompt(rack, turn_id=uuid(1), session_id=uuid(3))
    assert COMMAND in prompt(rack, turn_id=uuid(2))
    assert COMMAND not in prompt(rack, turn_id=uuid(2))
    assert COMMAND not in prompt(rack, turn_id=[])
    assert COMMAND not in prompt(rack, turn_id="two lines\n")


@pytest.mark.parametrize(("kind", "finish"), [("change", "ready"), ("report", "report")])
def test_a_worker_is_asked_once_in_its_first_line_only(rack, kind, finish):
    lead = rack.handler.lead
    rack.step("S1", kind=kind, session="rs-dev-a", lineage=LINEAGES["rs-dev-a"])
    run, step = rack.runs.run(rack.run_id), rack.runs.step(rack.run_id, "S1")
    line = lead._worker_prompt(run, step)
    assert line.count(COMMAND) == 1 and f"Before `tldrack lead {finish}`" in line
    assert "20 tool calls" not in line and "\n" not in line
    assert COMMAND not in prompt(rack, prompt=line, turn_id=uuid(1))
    lead._refresh_roles(rack.live)
    assert COMMAND not in prompt(rack, turn_id=uuid(2))
    assert COMMAND not in lead._worker_prompt({**run, "repo": None}, step)
    assert COMMAND not in lead._worker_prompt({**run, "repo": rack.rows[1]["key"]}, step)
    rack.operate({"op": "configure", "project": rack.project, "if_rev": 1, "label": None, "enabled": False})
    assert lead._worker_prompt(run, step) == brief.worker_prompt(run, step)


def test_no_request_outside_an_enabled_project_and_no_lookup_with_the_switch_off(rack, monkeypatch):
    run = rack.runs.run(rack.run_id)
    worker = rack.handler.lead.bridge.result_hint
    assert COMMAND not in prompt(rack, turn_id=uuid(1), cwd=rack.rows[1]["path"])
    assert COMMAND not in prompt(rack, turn_id=uuid(1), cwd=[])
    rack.rack.switches.save({"set": {PROJECT_MAP: False}})
    with monkeypatch.context() as patch:
        patch.setattr(rack.map.store, "project_at", lambda path: pytest.fail("looked up the project"))
        patch.setattr(rack.map.store, "project_of_record", lambda *args: pytest.fail("looked up the run"))
        assert COMMAND not in prompt(rack, turn_id=uuid(1))
        assert worker(run, "change") is None
    rack.rack.switches.save({"set": {PROJECT_MAP: True}})
    assert COMMAND in prompt(rack, turn_id=uuid(1))
    rack.operate({"op": "configure", "project": rack.project, "if_rev": 1, "label": None, "enabled": False})
    assert COMMAND not in prompt(rack, turn_id=uuid(2))


def test_a_map_failure_does_not_cost_a_prompt_or_a_worker_its_instructions(rack, monkeypatch):
    def broken(*args):
        raise OSError

    monkeypatch.setattr(rack.map.store, "project_at", broken)
    monkeypatch.setattr(rack.map.store, "project_of_record", broken)
    assert COMMAND not in prompt(rack, turn_id=uuid(1))
    assert rack.handler.lead.bridge.result_hint(rack.runs.run(rack.run_id), "report") is None
