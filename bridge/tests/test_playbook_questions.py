"""What a playbook step's agent asks, on its step (`tldrack/playbooks/questions.py`): over real `POST /hook`, `POST /playbook/step`
and `GET /playbooks`, a question shows and goes once it is answered, a subagent changes nothing, a LEAD worker still asks its
lead, a session with no step costs one lookup, and the text is on its own route alone.

The rack is `test_playbook_cli.Steps`: no tmux runs, and a session is known by its pane."""

from __future__ import annotations

import json
import subprocess
import threading

import pytest

from tldrack import main as main_module
from tldrack.events import EventBroker
from tldrack.playbooks import questions as questions_module
from tldrack.playbooks.questions import StepQuestions
from tldrack.playbooks.wire import PLAYBOOK_LINE_MAX

from test_memory_routes import PANE_OF, PANES
from test_playbook_cli import NO_STEP, Steps, in_directory, steps  # noqa: F401 — `steps` is a fixture

SECRET = "Which shelf do the zebra jars go on?"
A, B = "rs-dev-a", "rs-dev-b"


def dialog(*questions: object) -> dict:
    asked = [{"question": one, "options": [{"label": "Top"}]} if isinstance(one, str) else one for one in questions]
    return {"tool_name": "AskUserQuestion", "tool_input": {"questions": asked}}


class Asking:
    def __init__(self, steps: Steps) -> None:
        self.steps, self.run = steps, steps.run(in_directory(steps, "soups"), in_directory(steps, "lids"))

    def hook(self, event: str, payload: dict | None = None, session: str = A) -> dict:
        response, text = self.steps.rack.call("POST", f"/hook?event={event}", payload or {}, pane=PANE_OF[session])
        assert response.status == 200, text
        return json.loads(text)

    def shown(self, step: str = "soups") -> tuple[str | None, str | None]:
        response, text = self.steps.rack.call("GET", f"/playbooks?run={self.run}")
        assert response.status == 200, text
        (found,) = [one for one in json.loads(text)["run"]["steps"] if one["step"] == step]
        return found["needs"], found["line"]


@pytest.fixture
def asking(steps, monkeypatch) -> Asking:  # noqa: F811
    monkeypatch.setattr(steps.rack.handler.lead, "role_of", lambda _session: None)
    made = Asking(steps)
    for session in (A, B):
        made.hook("UserPromptSubmit", {"prompt": "go"}, session)
    assert made.shown() == made.shown("lids") == (None, None)
    return made


# ── A dialog ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_dialog_shows_its_first_question_at_once_and_goes_with_the_answer(asking):
    answer = asking.hook("PreToolUse", dialog(SECRET, "And the lids?"))
    assert "permissionDecision" not in json.dumps(answer), "the dialog runs unchanged"
    assert asking.shown() == ("asks", SECRET) and asking.shown("lids") == (None, None)
    asking.hook("PermissionRequest", dialog(SECRET))
    assert asking.shown() == ("asks", SECRET)
    asking.hook("PostToolUse", dialog(SECRET))
    assert asking.shown() == (None, None)


def test_a_permission_prompt_asks_with_no_line(asking):
    asking.hook("PermissionRequest", {"tool_name": "Bash"})
    assert asking.shown() == ("asks", None)


def test_a_dialog_closed_with_esc_is_no_question_any_more(asking):
    asking.hook("PreToolUse", dialog(SECRET))
    asking.hook("PermissionRequest", dialog(SECRET))
    asking.steps.engine.questions.heard(A, "index", "free", {})  # what the arbiter's correction says: no hook fires
    asking.hook("Stop")
    assert asking.shown() == ("stopped", None)


def test_the_arbiters_correction_reaches_the_question(asking, monkeypatch):
    """`on_arbiter_correction` is handed to the arbiter by `build_status_handler`; here a built one is asked."""
    heard = []
    monkeypatch.setattr(asking.steps.engine.questions, "heard", lambda *said: heard.append(said))
    asking.steps.rack.handler.arbiter._on_correction(A, {"state": "attention"}, "free", None)
    assert heard == [(A, "index", "free", {})]


@pytest.mark.parametrize("tool_input", [None, [], {}, {"questions": "x"}, {"questions": []}, {"questions": [{"question": 3}]}])
def test_a_dialog_that_cannot_be_read_still_asks(asking, tool_input):
    asking.hook("PreToolUse", {"tool_name": "AskUserQuestion", "tool_input": tool_input})
    assert asking.shown() == ("asks", None)


def test_a_dialogs_text_becomes_one_bounded_line(asking):
    asking.hook("PreToolUse", dialog("Shall I\n\tmove\x1b[31m it?\u2028" + "x" * 900))
    needs, line = asking.shown()
    assert needs == "asks" and line.startswith("Shall I move[31m it? xxx") and len(line) == PLAYBOOK_LINE_MAX


# ── A question in prose ───────────────────────────────────────────────────────────────────────────────────────────


def test_a_question_in_prose_outlives_its_turn_and_goes_with_the_next_prompt(asking):
    said = asking.steps.says(A, "ask", f" {SECRET} ")
    assert (said.exit_code, said.stderr) == (0, "") and SECRET not in said.stdout
    assert asking.steps.woken[-1] == "pages" and asking.shown() == ("asks", SECRET)
    asking.hook("PostToolUse", {"tool_name": "Bash"})  # Codex relays the end of the call that asked
    asking.hook("Stop")
    asking.hook("Notification", {"message": "Claude is waiting for your input"})
    assert asking.shown() == ("asks", SECRET)
    asking.hook("UserPromptSubmit", {"prompt": "On the top one."})
    assert asking.shown() == (None, None)
    asking.hook("Stop")
    assert asking.shown() == ("stopped", None)


def test_an_agent_that_goes_on_working_asks_nothing(asking):
    asking.steps.says(A, "ask", SECRET)
    asking.hook("PreToolUse", {"tool_name": "Read"})
    assert asking.shown() == (None, None)


def test_a_step_that_is_done_asks_nothing(asking):
    asking.steps.says(A, "ask", SECRET)
    asking.steps.says(A, "done", "Sorted.")
    assert asking.shown() == (None, None)
    late = asking.steps.says(A, "ask", SECRET)
    assert (late.exit_code, late.stderr) == (1, "Error: the step is settled\n") and asking.shown() == (None, None)


def test_only_a_steps_own_session_can_ask(asking):
    said = asking.steps.says("rs-dev-d", "ask", SECRET)
    assert (said.exit_code, said.stderr) == (1, f"Error: {NO_STEP}\n")
    asking.steps.says(B, "ask", SECRET)
    assert asking.shown() == (None, None) and asking.shown("lids") == ("asks", SECRET)


@pytest.mark.parametrize("text", ["", "one\ntwo", "x" * (PLAYBOOK_LINE_MAX + 1)])
def test_a_question_that_is_not_one_line_is_refused_by_both_ends(asking, text):
    assert asking.steps.says(A, "ask", text).exit_code == 2
    status, reply = asking.steps.post({"verb": "ask", "text": text})
    assert (status, reply["code"]) == (400, "invalid") and asking.shown() == (None, None)


# ── Whose hook it is ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_subagents_hook_changes_nothing(asking):
    asking.hook("PreToolUse", {**dialog("From a subagent"), "agent_id": "a1"})
    assert asking.shown() == (None, None)
    for ask in (lambda: asking.hook("PreToolUse", dialog(SECRET)), lambda: asking.steps.says(A, "ask", SECRET)):
        ask()
        asking.hook("PreToolUse", {"tool_name": "Read", "agent_id": "a1"})
        assert asking.shown() == ("asks", SECRET)


def test_a_lead_workers_question_still_goes_to_its_lead(asking, monkeypatch):
    lead, asked = asking.steps.rack.handler.lead, []
    monkeypatch.setattr(lead, "role_of", lambda _session: ("worker", "R1211-0a0a", "S1"))
    monkeypatch.setattr(lead.runs, "ask", lambda *said, **_more: asked.append(said) or {"id": "Q-1"})
    answer = asking.hook("PreToolUse", dialog(SECRET))
    assert answer["hookSpecificOutput"]["permissionDecision"] == "deny" and SECRET in asked[0][3]
    assert asking.shown() == (None, None)


def test_a_session_with_no_step_costs_one_lookup(asking, monkeypatch):
    class Untouched:
        def __enter__(self):
            pytest.fail("a session with no step takes no lock")

        def __exit__(self, *_error):
            return None

    monkeypatch.setattr(asking.steps.engine.questions, "_lock", Untouched())
    monkeypatch.setattr(questions_module, "_first_question", lambda _payload: pytest.fail("nothing of it is read"))
    monkeypatch.setattr(main_module, "read_tmux_sessions", lambda: pytest.fail("tmux is not asked"))
    monkeypatch.setattr(type(asking.steps.store), "session_row", lambda *_a: pytest.fail("nor is the store"))
    for event in ("PreToolUse", "PostToolUse", "Stop"):
        asking.hook(event, dialog(SECRET), "rs-dev-d")


# ── Names, restarts and where the text goes ───────────────────────────────────────────────────────────────────────


def test_a_renamed_session_keeps_its_question_and_can_still_end_it():
    held = StepQuestions()
    held.held_by({"vc-1": "L1", "vc-2": "L2"})
    held.said("vc-1", "L1", SECRET)
    held.renamed("vc-1", "soups")
    held.heard("vc-1", "UserPromptSubmit", "busy", {})  # the old name is nobody's
    assert held.of("L1").text == SECRET
    held.heard("soups", "UserPromptSubmit", "busy", {})
    assert held.of("L1") is None
    held.renamed("vc-9", "vc-2")  # a session with no step takes over a name that is free again
    held.heard("vc-2", "PreToolUse", "busy", dialog(SECRET))
    assert held.of("L2") is None


def test_the_rename_route_moves_the_question(asking, monkeypatch):
    asking.steps.says(A, "ask", SECRET)
    live, done = asking.steps.live, subprocess.CompletedProcess([], 0, "", "")
    monkeypatch.setattr(main_module.subprocess, "run", lambda *_a, **_k: done)
    monkeypatch.setitem(PANES, PANE_OF[A], "soup-shelf")
    response, text = asking.steps.rack.call("POST", "/rename-session", {"session": A, "name": "soup-shelf"})
    assert response.status == 200, text
    live["soup-shelf"] = live.pop(A)
    assert asking.shown() == ("asks", SECRET)
    asking.hook("UserPromptSubmit", {"prompt": "On the top one."})
    assert asking.shown() == (None, None)


def test_a_question_goes_with_its_session():
    held = StepQuestions()
    held.said("vc-1", "L1", SECRET)
    held.said("vc-2", "L2", SECRET)
    held.held_by({"vc-2": "L2"})
    assert held.of("L1") is None and held.of("L2").text == SECRET
    held.heard("vc-2", "SessionEnd", "free", {})
    assert held.of("L2") is None


def test_after_a_restart_an_open_dialog_asks_without_its_text(asking):
    asking.hook("PreToolUse", dialog(SECRET))
    asking.hook("PermissionRequest", dialog(SECRET))
    asking.steps.engine.questions = StepQuestions()
    assert asking.shown() == ("asks", None)
    asking.steps.engine.advance()  # its first look finds who holds a step
    asking.hook("PreToolUse", dialog(SECRET))
    assert asking.shown() == ("asks", SECRET)


def test_the_text_is_on_its_route_alone(asking, capfd, monkeypatch):
    sent = []
    monkeypatch.setattr(EventBroker, "broadcast", lambda _broker, *said: sent.append(json.dumps(said, default=str)))
    monkeypatch.setattr(EventBroker, "client_count", lambda _broker: 1)
    asking.hook("PreToolUse", dialog(SECRET))
    asking.hook("PermissionRequest", dialog(SECRET))
    asking.steps.says(B, "ask", SECRET)
    assert asking.shown() == asking.shown("lids") == ("asks", SECRET)
    snapshot = asking.steps.rack.call("GET", "/snapshot")[1].decode()
    listed = asking.steps.rack.call("GET", "/playbooks")[1].decode()
    activity = asking.steps.rack.call("GET", "/activity")[1].decode()
    out, err = capfd.readouterr()
    assert sent, "the pages are told to read again"
    assert not [where for where in (snapshot, listed, activity, out, err, *sent) if "zebra" in where]
    assert '"needs": "asks"' in listed and "zebra" not in repr(asking.steps.engine)


def test_hooks_of_many_sessions_at_once_leave_no_question_behind():
    held = StepQuestions()
    names = {f"vc-{n}": f"L{n}" for n in range(8)}
    held.held_by(names)

    def work(name: str) -> None:
        for _ in range(200):
            held.heard(name, "PreToolUse", "busy", dialog(SECRET))
            held.held_by(names)
            held.heard(name, "PostToolUse", "busy", dialog(SECRET))

    threads = [threading.Thread(target=work, args=(name,)) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not [lineage for lineage in names.values() if held.of(lineage)]
