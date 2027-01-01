"""A question that waits for the operator (`asks.py`): the hooks that open and end one, a restart in between, and what the rack,
the phone, `/wait` and a LEAD's worker read meanwhile. The hook payloads and the rollout records have the shapes codex-cli
0.180.0 sent; every word in them is invented."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from tldrack import asks
from tldrack import main as main_module
from tldrack.asks import CLOSING, TOOL, Ask, after, codex_ask, seen_title, turn_state
from tldrack.icons import SessionIconStore
from tldrack.inbox import Inbox
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.notify import blocked_sessions
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.rack_db import RackDb
from tldrack.session_records import SessionRecordStore
from test_finding_hooks import by_http
from test_memory_routes import LINEAGES, build_rack

SESSION = "rs-dev-d"
CONVERSATION = "11111111-1111-4111-8111-111111111111"
CALL = "call_garden1"
QUESTIONS = {
    "questions": [{"title": "Fern or moss?", "options": ["Fern", "Moss"]}, {"title": "One cup or two?", "options": ["1", "2"]}]
}
TASK = "<task-notification><task-id>b1</task-id><status>completed</status></task-notification>"
WAKE = '<rack-wake run="R1221-0a0a" events="2"/> Run `tldrack lead status`.'
MESSAGE = '<session-message from="rs-dev-b" id="5f2c"/> Are both beds free?'
PEER = 'Another Claude session sent a message: <teammate-message from="rs-dev-b">Both beds are free.</teammate-message>'
QUESTION = "The bed has room for one more plant. Which one do you want there?"
REPORT = "Watered both beds. All 12 plants are upright."


def picked(*indexes: int, call: str = CALL) -> str:
    answers = [
        {"answer": "x", "question": "y", "questionItemId": json.dumps(["request_user_input_async", call, index])}
        for index in indexes
    ]
    return f"<send_user_message_question_reply>\n{json.dumps(answers)}\n</send_user_message_question_reply>"


ASK = ("PreToolUse", {"tool_name": asks.ASYNC_TOOL, "tool_use_id": CALL, "tool_input": QUESTIONS})
ACCEPTED = ("PostToolUse", {"tool_name": asks.ASYNC_TOOL, "tool_use_id": CALL, "tool_response": '{"accepted":true}'})
SLEEP = ("PreToolUse", {"tool_name": "clocksleep", "tool_use_id": "call_z"})
WORK = ("PreToolUse", {"tool_name": "Bash", "tool_use_id": "call_w", "tool_input": {"command": "ls"}})


def prompt(text: str) -> tuple[str, dict]:
    return "UserPromptSubmit", {"prompt": text}


def stop(text: str) -> tuple[str, dict]:
    return "Stop", {"last_assistant_message": text}


def folded(*hooks, ask=None, **more):
    """The ask after these hooks, one a second from 100."""
    for at, (event, payload) in enumerate(hooks):
        ask = after(ask, event, payload, main_module.CODEX_HOOK_STATES.get(event, "free"), 100.0 + at, **more)
    return ask


# ── an ask with a tool ──


def test_it_stays_open_through_sleeps_and_counts_from_when_it_was_asked():
    ask = folded(ASK, ACCEPTED, SLEEP, SLEEP, SLEEP)
    assert ask == Ask(TOOL, 100.0, frozenset({(CALL, 0), (CALL, 1)}))


@pytest.mark.parametrize(
    "ends",
    [
        prompt(picked(0, 1)),
        prompt("the fern, and one cup"),
        ("Interrupt", {}),
        ("StopFailure", {}),
        ("SessionEnd", {}),
        ("SessionStart", {"source": "clear"}),
    ],
    ids=["picked answers", "a typed answer", "Esc", "an API error", "the end of the session", "a new conversation"],
)
def test_what_ends_it(ends):
    assert folded(ASK, SLEEP, ends) is None


def test_a_picked_answer_leaves_the_other_question_open():
    ask = folded(ASK, SLEEP, prompt(picked(0)), SLEEP)
    assert ask is not None and ask.questions == {(CALL, 1)} and ask.at == 100.0
    assert folded(ASK, prompt(picked(0)), prompt(picked(1))) is None


def test_an_answer_that_cannot_be_read_ends_it_like_any_prompt():
    assert folded(ASK, prompt("<send_user_message_question_reply>\n[{]\n</send_user_message_question_reply>")) is None


def test_the_tool_that_waits_is_answered_by_its_own_result():
    call = {"tool_name": asks.BLOCKING_TOOL, "tool_use_id": CALL, "tool_input": QUESTIONS}
    assert folded(("PreToolUse", call)).by == TOOL
    assert folded(("PreToolUse", call), ("PostToolUse", call)) is None


def test_a_turn_that_went_on_without_the_answer_ends_as_any_other():
    assert folded(ASK, SLEEP, WORK, stop(REPORT)) is None


def test_a_turn_that_ended_on_its_ask_goes_on_waiting_as_the_same_one():
    assert folded(ASK, stop("I sent two questions.")) == Ask(CLOSING, 100.0)
    assert folded(ASK, WORK, stop(QUESTION)) == Ask(CLOSING, 100.0), "it still asks"


def test_a_compaction_ends_no_ask():
    assert folded(ASK, ("SessionStart", {"source": "compact"})).by == TOOL


def test_only_the_title_tells_of_a_skipped_question():
    ask = folded(ASK)
    assert seen_title(ask, "⠸ garden") == ask, "a title that has not shown it yet, or never will"
    shown = seen_title(ask, "[ ! ] Action Required | garden")
    assert shown is not None and shown.titled
    assert seen_title(shown, "[ . ] Action Required | garden") == shown
    assert seen_title(shown, "⠸ garden") is None


# ── a turn that ends by asking ──


def test_a_closing_question_waits_for_the_operator_and_for_nobody_else():
    ask = folded(stop(QUESTION))
    assert ask == Ask(CLOSING, 100.0)
    assert folded(prompt(TASK), WORK, stop(REPORT), ask=ask) == ask, "its own background task came back"
    assert after(ask, *prompt("check the build"), "busy", 101.0, origin="scheduled") == ask, "its own schedule fired"
    assert folded(prompt("the fern"), ask=ask) is None


def test_a_report_and_a_worker_s_question_to_its_lead_leave_none():
    assert folded(stop(REPORT)) is None
    assert folded(stop(QUESTION), reads_closing=False) is None


def test_a_stop_that_was_answered_with_more_work_ends_no_turn():
    assert after(None, "Stop", {"last_assistant_message": QUESTION}, "busy", 1.0) is None


def test_an_inbox_answer_ends_the_closing_question_its_decision_was_behind():
    ask = folded(stop(QUESTION), wall=50.0)
    assert asks.inbox_settled(ask, [(40.0, 60.0)]) is None
    assert asks.inbox_settled(ask, []) == ask, "no decision behind it"
    assert asks.inbox_settled(ask, [(55.0, 60.0)]) == ask, "the decision was asked after the message"
    assert asks.inbox_settled(ask, [(30.0, 45.0)]) == ask, "the answer is older than the message"
    assert asks.inbox_settled(None, [(40.0, 60.0)]) is None


def test_a_decision_asked_in_a_wake_s_turn_is_behind_the_message_that_ended_it():
    ask = folded(prompt(WAKE), stop(REPORT), ask=folded(stop(QUESTION), wall=50.0), wall=80.0)
    assert ask is not None and asks.inbox_settled(ask, [(70.0, 90.0)]) is None


def test_an_inbox_answer_leaves_an_ask_with_a_tool():
    ask = folded(ASK, SLEEP, wall=50.0)
    assert ask.by == TOOL and asks.inbox_settled(ask, [(40.0, 60.0), (0.0, 60.0)]) == ask


# ── after a restart, from the rollout ──

NOW, WALL = 5000.0, 1_800_000_000.0


def record(kind: str, payload: dict, ago: float = 60.0) -> dict:
    stamp = datetime.fromtimestamp(WALL - ago, timezone.utc).isoformat().replace("+00:00", "Z")
    return {"timestamp": stamp, "type": kind, "payload": payload}


def calls(name: str, call: str = CALL, **more) -> dict:
    return record(
        "response_item", {"type": "function_call", "name": name, "call_id": call, "arguments": json.dumps(QUESTIONS)}, **more
    )


def says(text: str) -> dict:
    item = {"type": "UserMessage", "content": [{"type": "text", "text": text}]}
    return record("event_msg", {"type": "item_completed", "item": item})


def over(text: str, **more) -> dict:
    return record("event_msg", {"type": "task_complete", "last_agent_message": text}, **more)


STARTED = record("event_msg", {"type": "task_started"})
SLEPT = calls("sleep", "call_z")


def read(*records, title: str | None = None, **more):
    return codex_ask(records, title, now=NOW, wall=WALL, **more)


def test_a_restart_finds_the_open_ask_and_since_when():
    found = read(STARTED, says("plant one"), calls(asks.ASYNC_TOOL, ago=300.0), SLEPT, SLEPT)
    assert found is not None and found.running
    assert found.ask == Ask(TOOL, NOW - 300.0, frozenset({(CALL, 0), (CALL, 1)}))
    assert read(STARTED, calls(asks.ASYNC_TOOL), says(picked(0))).ask.questions == {(CALL, 1)}


def test_a_restart_invents_none():
    asked = (STARTED, calls(asks.ASYNC_TOOL))
    aborted = record("event_msg", {"type": "turn_aborted", "reason": "interrupted"})
    assert read(STARTED, SLEPT) is None
    assert read(*asked, says(picked(0, 1)), SLEPT) is None
    assert read(*asked, says("the fern")) is None
    assert read(*asked, aborted) is None
    assert read(*asked, calls("exec_command"), over(REPORT)) is None
    assert read(*asked, SLEPT, title="⠸ garden") is None, "it was skipped: Codex shows no question"
    assert read(*asked, SLEPT, title="[ ! ] Action Required | garden") is not None
    assert read(*asked, SLEPT, title="a title of the operator's own") is not None


def test_a_restart_finds_a_turn_that_ended_on_a_question():
    found = read(STARTED, says("plant one"), over(QUESTION, ago=900.0))
    assert found is not None and not found.running and found.ask == Ask(CLOSING, NOW - 900.0)
    assert read(STARTED, over(QUESTION), STARTED, says("the fern")) is None
    woken = (STARTED, over(QUESTION, ago=900.0), STARTED, says(WAKE))
    assert read(*woken, over(REPORT)) == found, "only the operator's prompt ends it"
    assert read(*woken, title="⠸ garden").running, "a title that shows work skips a tool's question, never a closing's"
    assert read({"type": "event_msg"}, record("response_item", {"type": "function_call", "name": []}), over(REPORT)) is None


def test_a_restart_folds_the_inbox_answers_in_where_they_came():
    asked = (STARTED, over(QUESTION, ago=900.0))
    settled = [(WALL - 1000.0, WALL - 600.0)]
    assert read(*asked, settled=settled) is None
    woken = (*asked, STARTED, record("event_msg", says(WAKE)["payload"], ago=500.0))
    assert read(*woken, over(REPORT, ago=400.0), settled=settled) is None, "the turn after the answer brought it back"
    assert read(*woken, over(QUESTION, ago=400.0), settled=settled).ask.at == NOW - 400.0, "that turn asked anew"
    assert read(*asked, settled=[(WALL - 1000.0, WALL - 950.0)]) is not None, "answered before the message"


# ── the row, over HTTP ──


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built, httpd = build_rack(tmp_path, monkeypatch)
    yield built
    httpd.shutdown()
    httpd.server_close()


def hook(rack, *hooks, session: str = SESSION) -> dict:
    for event, payload in hooks:
        by_http(rack, event, {"session_id": CONVERSATION, **payload}, session)
    return row_of(rack, session)


def row_of(rack, session: str = SESSION) -> dict:
    rows = json.loads(rack.call("GET", "/snapshot")[1])["sessions"]
    return next(row for row in rows if row["session"] == session)


def moves(rack) -> list[str]:
    entries = json.loads(rack.call("GET", "/activity?limit=50")[1])["entries"]
    mine = [entry for entry in reversed(entries) if entry["session"] == SESSION]
    return [entry["to_state"] for entry in mine if entry["to_state"] != entry["from_state"]]


def test_the_row_asks_until_the_answer_and_then_is_what_the_hooks_say(rack):
    row = hook(rack, prompt("plant one"), ASK, ACCEPTED, SLEEP, SLEEP, SLEEP)
    assert (row["state"], row["message"]) == ("attention", asks.MESSAGE)
    assert row["asking"] == {"by": TOOL, "turn": "busy"}
    row = hook(rack, prompt(picked(0, 1)))
    assert row["state"] == "busy" and "asking" not in row
    assert hook(rack, stop(REPORT))["state"] == "free"


def test_three_sleeps_are_one_notice(rack):
    with patch.object(main_module, "time", wraps=time) as clock:
        clock.monotonic.return_value = NOW
        hook(rack, prompt("plant one"), ASK)
        clock.monotonic.return_value = NOW + 3
        row = hook(rack, SLEEP, SLEEP, SLEEP)
    assert row["age_seconds"] == 3, "a sleep restarted the wait, so the phone's grace would never pass"
    assert moves(rack).count("attention") == 1


def test_an_ask_that_becomes_the_end_of_the_turn_is_still_one_notice(rack):
    row = hook(rack, prompt("plant one"), ASK, SLEEP, stop(QUESTION))
    assert (row["state"], row["asking"]) == ("attention", {"by": CLOSING, "turn": "free"})
    assert moves(rack).count("attention") == 1 and "free" not in moves(rack)


def test_an_interrupt_ends_it(rack):
    assert hook(rack, prompt("plant one"), ASK, ("Interrupt", {}))["state"] == "free"


def test_a_subagent_neither_asks_nor_answers(rack):
    child = {"agent_id": "a1"}
    assert hook(rack, prompt("plant one"), (ASK[0], {**ASK[1], **child}))["state"] == "busy"
    assert hook(rack, ASK, (WORK[0], {**WORK[1], **child}))["asking"]["by"] == TOOL


def test_a_finished_turn_that_asks_is_never_a_finished_row(rack):
    assert hook(rack, prompt("plant one"), stop(QUESTION))["state"] == "attention"
    rack.call("POST", f"/open-work/read?session={SESSION}", {"session": SESSION})
    assert row_of(rack)["state"] == "attention", "the pane was opened, and the question still waits"
    assert hook(rack, prompt("the fern"))["state"] == "busy"
    assert hook(rack, stop("Planted. Want me to also water it?"))["state"] == "free"


@pytest.mark.parametrize(
    "other", [WAKE, PEER, MESSAGE, TASK], ids=["a wake", "another session", "a message the rack typed", "a background task"]
)
def test_only_the_operator_s_prompt_ends_a_closing_question(rack, other):
    hook(rack, prompt("plant one"), stop(QUESTION))
    hook(rack, prompt(other), WORK)
    row = hook(rack, stop(REPORT))
    assert (row["state"], row["asking"]) == ("attention", {"by": CLOSING, "turn": "free"}), "the operator has not answered"
    assert moves(rack).count("attention") == 1, "and is not told of it again"
    assert hook(rack, prompt("the fern"))["state"] == "busy"
    assert hook(rack, stop(REPORT))["state"] == "free"


OPERATOR = {"Origin": "http://localhost:7791", "Sec-Fetch-Site": "same-origin", "X-VC-Decision-Secret": "s" * 43}
CLOSED = {"by": CLOSING, "turn": "free"}


def decision(rack, title: str = "Fern or moss?", session: str = SESSION) -> str:
    asked = rack.handler.inbox.ask(
        source="lead", title=title, detail="", blocking=True, run_id="R1221-0a0a", session_lineage=LINEAGES[session]
    )
    return asked["key"]


def press(rack, verb: str, key: str, **body) -> dict:
    """The operator's press on the inbox, and the asking session's row right after it."""
    response, text = rack.call("POST", f"/inbox/{verb}", {"key": key, **body}, headers=OPERATOR)
    assert response.status == 200, text
    return row_of(rack)


def answer(rack, key: str) -> dict:
    return press(rack, "answer", key, kind="text", answer="the fern")


def test_the_operator_s_inbox_answer_ends_the_closing_question_at_once(rack):
    key = decision(rack)
    hook(rack, prompt("plant one"), stop(QUESTION))
    hook(rack, prompt(WAKE), WORK, stop(REPORT))
    assert row_of(rack)["asking"] == CLOSED
    row = answer(rack, key)
    assert row["state"] == "free" and "asking" not in row
    assert hook(rack, prompt(WAKE), WORK, stop(REPORT))["state"] == "free", "nor does the wake it causes bring it back"
    assert hook(rack, prompt(WAKE), stop(QUESTION))["asking"] == CLOSED, "a new question asks again"


def test_an_inbox_answer_during_a_wake_s_turn_leaves_the_row_busy(rack):
    key = decision(rack)
    hook(rack, prompt("plant one"), stop(QUESTION), prompt(WAKE))
    assert answer(rack, key)["state"] == "busy"
    assert hook(rack, stop(REPORT))["state"] == "free"


def test_a_dismissal_ends_it_and_a_deferral_does_not(rack):
    key = decision(rack)
    hook(rack, prompt("plant one"), stop(QUESTION))
    assert press(rack, "defer", key, until=time.time() + 3600)["asking"] == CLOSED
    assert press(rack, "dismiss", key, reason="no plant at all")["state"] == "free"


def test_one_answer_ends_it_and_the_other_decisions_stay_open(rack):
    first, second = decision(rack), decision(rack, "One cup or two?")
    hook(rack, prompt("plant one"), stop(QUESTION))
    assert answer(rack, first)["state"] == "free"
    assert [one["key"] for one in rack.handler.inbox.open_rows()] == [second]


def test_an_answer_that_is_not_behind_the_question_leaves_it(rack):
    other, old = decision(rack, "Whose bed?", "rs-dev-b"), decision(rack, "One cup or two?")
    answer(rack, old)
    hook(rack, prompt("plant one"), stop(QUESTION))
    assert answer(rack, other)["asking"] == CLOSED, "another session's decision"
    assert answer(rack, decision(rack, "Sun or shade?"))["asking"] == CLOSED, "asked after the message"


def test_an_inbox_answer_leaves_the_question_asked_with_a_tool(rack):
    key = decision(rack)
    hook(rack, prompt("plant one"), ASK)
    assert answer(rack, key)["asking"] == {"by": TOOL, "turn": "busy"}


def test_a_worker_s_closing_question_is_its_lead_s(rack, monkeypatch):
    monkeypatch.setattr(rack.handler.lead, "role_of", lambda _session: ("worker", "R1221-0a0a", "S2"))
    assert hook(rack, prompt("plant one"), stop(QUESTION))["state"] == "free"


def test_a_wait_for_the_turn_s_end_ends(rack):
    hook(rack, prompt("plant one"), stop(QUESTION))
    reply = json.loads(rack.call("GET", f"/wait?session={SESSION}&for=free&timeout_ms=2000")[1])
    assert reply["matched"] is True
    hook(rack, prompt("again"), ASK)
    assert json.loads(rack.call("GET", f"/wait?session={SESSION}&for=attention&timeout_ms=2000")[1])["matched"] is True


def test_turn_state_is_the_shown_one_but_for_a_closing_question():
    assert turn_state({"state": "attention", "asking": {"by": CLOSING, "turn": "background"}}) == "background"
    assert turn_state({"state": "attention", "asking": {"by": TOOL, "turn": "busy"}}) == "attention"
    assert turn_state({"state": "busy"}) == "busy"


def test_the_phone_counts_a_waiting_row_and_never_reads_the_question():
    store = StatusStore()
    store.set(SESSION, "busy", None, fold_ask=lambda _ask: Ask(TOOL, time.monotonic() - 600))
    rows = store.list()
    assert [name for name, _seconds in blocked_sessions(rows)] == [SESSION]
    assert rows[0]["message"] == asks.MESSAGE and rows[0]["age_seconds"] >= 600


def test_a_turn_only_the_index_saw_begin_ends_a_closing_question():
    store = StatusStore()
    store.set(SESSION, "free", None, fold_ask=lambda _ask: Ask(CLOSING, 1.0))
    store.correct(SESSION, store.versions()[SESSION]["seq"], "background", None)
    assert store.get(SESSION)["state"] == "attention"
    store.correct(SESSION, store.versions()[SESSION]["seq"], "busy", None)
    assert store.get(SESSION)["state"] == "busy"


# ── the row after a restart ──


@pytest.fixture
def restarted(tmp_path, monkeypatch):
    """A bridge that has just started beside a live Codex session. `start(records, title=, **pane)` gives its row, or
    what `look` sees of the bridge before anything read a row."""
    home = tmp_path / ".codex"
    rollout = home / "sessions" / "2026" / "12" / "25" / f"rollout-2026-12-25T10-00-00-{CONVERSATION}.jsonl"
    rollout.parent.mkdir(parents=True)
    lineage = {"id": "a0a0a0a0-0000-4000-8000-000000000001"}

    def start(records, title: str | None = None, look=None, **pane) -> dict:
        rollout.write_text("".join(json.dumps(one) + "\n" for one in records))
        live = {
            "title": title,
            "attached": False,
            "cwd": str(tmp_path),
            "profile": "cx",
            "created_at": time.time() - 900,
            "lineage": lineage,
        }
        kept = SessionRecordStore(tmp_path / "records.json")
        kept.observe_live([{"session": "vc-1", "live": True, **live}], lambda _profile: "codex")
        kept.note_agent_session("vc-1", CONVERSATION)
        monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: {"vc-1": {**live, **pane}})
        registry = ProfileRegistry([Profile("cx", "CX", "codex", str(home), False)], "cx", home=tmp_path, source="file")
        handler = build_status_handler(
            store=StatusStore(),
            icon_store=SessionIconStore(tmp_path / "icons.json"),
            model_store=SessionModelStore(tmp_path / "models.json"),
            default_session="tldrack",
            bridge_info={"pid": 1, "started_at": 0},
            control=ShutdownControl("status-only"),
            records=SessionRecordStore(tmp_path / "records.json"),
            profiles=registry,
            rack_db=RackDb(tmp_path / "rack.sqlite"),
        )
        if look is not None:
            return look(handler)
        rows = object.__new__(handler).snapshot_payload()["sessions"]
        return next(row for row in rows if row["session"] == "vc-1")

    return start


def live_record(one: dict, ago: float = 60.0) -> dict:
    return {**one, "timestamp": datetime.fromtimestamp(time.time() - ago, timezone.utc).isoformat()}


def test_the_row_asks_again_after_a_restart(restarted):
    row = restarted([live_record(one) for one in (STARTED, calls(asks.ASYNC_TOOL), SLEPT)])
    assert (row["state"], row["asking"]) == ("attention", {"by": TOOL, "turn": "busy"})
    assert 55 < row["age_seconds"] < 120


def test_the_playbooks_page_may_be_the_first_to_look_after_a_restart(restarted, monkeypatch):
    built = []
    routes = main_module.PlaybookRoutes
    monkeypatch.setattr(main_module, "PlaybookRoutes", lambda *given: built.append(routes(*given)) or built[-1])
    records = [live_record(one) for one in (STARTED, calls(asks.ASYNC_TOOL), SLEPT)]
    stamp = {"id": "a0a0a0a0-0000-4000-8000-000000000001", "purpose": "describe"}
    (line,) = restarted(records, look=lambda _handler: built[0].writers(), lineage=stamp)
    assert (line["session"], line["state"]) == ("vc-1", "asks")


def test_a_restart_brings_back_a_closing_question_and_no_finished_or_foreign_one(restarted):
    row = restarted([live_record(STARTED), live_record(over(QUESTION))])
    assert row["asking"] == {"by": CLOSING, "turn": "free"}


def test_a_restart_does_not_bring_back_a_question_the_inbox_answered(restarted, tmp_path):
    inbox = Inbox(RackDb(tmp_path / "rack.sqlite"), clock=lambda: time.time() - 120)
    lineage = "a0a0a0a0-0000-4000-8000-000000000001"
    key = inbox.ask(source="lead", title="Fern or moss?", detail="", blocking=True, session_lineage=lineage)["key"]
    records = [live_record(STARTED), live_record(over(QUESTION))]
    assert restarted(records)["asking"] == {"by": CLOSING, "turn": "free"}, "still open in the inbox"
    Inbox(inbox.db).answer(key, "text", "the fern")
    assert "asking" not in restarted(records)


@pytest.mark.parametrize(
    ("records", "pane"),
    [
        ((STARTED, over(REPORT)), {}),
        ((STARTED, calls(asks.ASYNC_TOOL), says("the fern")), {}),
        ((STARTED, calls(asks.ASYNC_TOOL)), {"title": "⠸ garden"}),
        ((STARTED, calls(asks.ASYNC_TOOL)), {"lineage": {"id": "b0b0b0b0-0000-4000-8000-000000000002"}}),
    ],
    ids=["a report", "answered", "skipped", "another session under the name"],
)
def test_a_restart_shows_no_ask_that_is_not_there(restarted, records, pane):
    row = restarted([live_record(one) for one in records], **pane)
    assert row["state"] == "unknown" and "asking" not in row
