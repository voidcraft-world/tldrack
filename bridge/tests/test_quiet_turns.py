"""A quiet turn, from the pure rules to the row: `quiet_turns.py`, the store that follows a turn, and
`POST /turn/quiet` over real HTTP.

No tmux runs: the pane map is a dict and `live` stands in for the tmux listing, as in test_memory_routes.py.
A hook is posted the way the relay posts it, with its pane, so the bridge resolves the session itself.
"""

from __future__ import annotations

import copy
import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from click.testing import CliRunner

from tldrack import main as main_module, quiet_turns
from tldrack.features import QUIET_TURNS, FeatureSwitches
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.quiet_turns import DECLARED, ENDED, HINT, OPEN, OPERATOR, QUIET_ROUTE, after, declare, shown
from tldrack.snapshot import PaneSessionCache

PANES = {"%1": "rs-loop", "%2": "rs-asked"}
PANE_OF = {session: pane for pane, session in PANES.items()}
WAKE = "<task-notification><task-id>fixture</task-id><status>completed</status></task-notification>"
ASKED = "prune the invented orchard"


# ── the rules ────────────────────────────────────────────────────────────────


def test_a_turn_the_operator_did_not_start_may_be_declared_and_ends_quiet():
    value = after(None, "UserPromptSubmit", "busy", "task")
    assert value == OPEN
    value, refusal = declare(value)
    assert (value, refusal) == (DECLARED, None)
    value = after(value, "PreToolUse", "busy")
    assert value == DECLARED, "the tool calls after the declaration keep it"
    value = after(value, "Stop", "free")
    assert value == ENDED and shown(value)


def test_a_turn_the_operator_started_is_theirs_and_is_refused():
    value = after(None, "UserPromptSubmit", "busy", "human")
    assert value == OPERATOR
    assert declare(value) == (OPERATOR, "operator_turn")
    assert after(value, "Stop", "free") is None


def test_a_wake_inside_the_operator_s_turn_does_not_open_it():
    value = after(OPERATOR, "UserPromptSubmit", "busy", "task")
    assert value == OPERATOR
    assert declare(value)[1] == "operator_turn"


def test_the_operator_s_prompt_takes_back_a_declared_turn():
    assert after(DECLARED, "UserPromptSubmit", "busy", "human") == OPERATOR
    assert after(OPERATOR, "Stop", "free") is None


def test_a_second_wake_keeps_a_declaration_and_declaring_twice_is_the_same():
    assert after(DECLARED, "UserPromptSubmit", "busy", "peer") == DECLARED
    assert declare(DECLARED) == (DECLARED, None)


def test_an_undeclared_turn_ends_as_every_turn_does():
    assert after(OPEN, "Stop", "free") is None
    assert not shown(OPEN) and not shown(DECLARED) and not shown(None)


def test_a_turn_the_bridge_did_not_see_start_is_refused_like_the_operator_s():
    assert declare(None) == (None, "operator_turn")


def test_no_turn_is_running_after_a_quiet_end():
    assert declare(ENDED) == (ENDED, "no_turn")


@pytest.mark.parametrize("event", sorted(quiet_turns.RESETS))
@pytest.mark.parametrize("value", [OPERATOR, OPEN, DECLARED, ENDED])
def test_a_failed_cut_short_or_ended_conversation_is_never_quiet(event, value):
    assert after(value, event, "free") is None


def test_quiet_holds_until_the_next_turn_whatever_starts_it():
    assert after(ENDED, "Notification", "free") == ENDED
    assert after(ENDED, "Stop", "free") is None, "a second Stop is another turn's end"
    assert after(ENDED, "PreToolUse", "busy") is None, "a turn that began with no prompt hook"
    assert after(ENDED, None, "busy") is None, "the arbiter saw it working again"
    assert after(ENDED, None, "free") == ENDED
    assert after(ENDED, "UserPromptSubmit", "busy", "task") == OPEN
    assert after(ENDED, "UserPromptSubmit", "busy", "human") == OPERATOR


@pytest.mark.parametrize("value", [OPERATOR, OPEN, DECLARED])
def test_a_turn_that_ended_with_no_stop_is_over_and_undeclared(value):
    assert after(value, None, "free") is None
    assert after(value, None, "busy") == value


def test_every_refusal_has_its_sentence():
    codes = {declare(value)[1] for value in (None, OPERATOR, OPEN, DECLARED, ENDED)} - {None}
    assert codes == set(quiet_turns.REFUSALS)


# ── the store ────────────────────────────────────────────────────────────────


def test_the_store_follows_a_turn_and_the_row_says_quiet_only_once_it_ended():
    store = StatusStore()
    store.set("rs-loop", "busy", None, event="UserPromptSubmit", origin="task")
    assert store.get("rs-loop")["quiet"] is False
    assert store.declare_quiet("rs-loop") is None
    store.set("rs-loop", "busy", None, event="PreToolUse")
    assert store.get("rs-loop")["quiet"] is False, "declared is not ended"
    store.set("rs-loop", "free", None, event="Stop")
    assert store.get("rs-loop")["quiet"] is True
    assert store.declare_quiet("rs-loop") == "no_turn"
    store.set("rs-loop", "busy", None, event="UserPromptSubmit", origin="human")
    assert store.get("rs-loop")["quiet"] is False
    assert store.declare_quiet("rs-loop") == "operator_turn"


def test_a_session_the_store_never_saw_is_refused_and_stays_unknown():
    store = StatusStore()
    assert store.declare_quiet("rs-nobody") == "operator_turn"
    assert store.list() == []


def test_an_arbiter_correction_to_busy_ends_a_quiet_turn():
    store = StatusStore()
    store.set("rs-loop", "busy", None, event="UserPromptSubmit", origin="task")
    store.declare_quiet("rs-loop")
    store.set("rs-loop", "free", None, event="Stop")
    seq = store.versions()["rs-loop"]["seq"]
    assert store.correct("rs-loop", seq, "busy", None) is not None
    assert store.get("rs-loop")["quiet"] is False


def test_a_subagent_s_work_after_the_stop_keeps_the_turn_quiet():
    store = StatusStore()
    store.set("rs-loop", "busy", None, event="UserPromptSubmit", origin="task")
    store.declare_quiet("rs-loop")
    store.set("rs-loop", "free", None, event="Stop")
    store.note_subagent_work("rs-loop", None)
    assert store.get("rs-loop")["quiet"] is True


def test_a_renamed_session_keeps_its_quiet_turn_and_a_forgotten_one_loses_it():
    store = StatusStore()
    store.set("rs-loop", "busy", None, event="UserPromptSubmit", origin="task")
    store.declare_quiet("rs-loop")
    store.set("rs-loop", "free", None, event="Stop")
    assert store.rename("rs-loop", "rs-moved")
    assert store.get("rs-moved")["quiet"] is True
    store.forget("rs-moved")
    assert store.declare_quiet("rs-moved") == "operator_turn"


# ── the route, the hook's answer and the command ─────────────────────────────


class Rack:
    def __init__(self, port: int, store: StatusStore, switches: FeatureSwitches) -> None:
        self.port, self.store, self.switches = port, store, switches

    def call(self, method: str, path: str, body: object = None, *, session: str | None = None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        pane = {"X-VC-Pane": PANE_OF[session]} if session is not None else {}
        conn.request(
            method,
            path,
            body=None if body is None else json.dumps(body),
            headers={"Content-Type": "application/json", **pane, **(headers or {})},
        )
        response = conn.getresponse()
        text = response.read()
        conn.close()
        return response.status, json.loads(text)

    def hook(self, session: str, event: str, **body) -> dict:
        status, answer = self.call("POST", f"/hook?event={event}", {"hook_event_name": event, **body}, session=session)
        assert status == 200, answer
        return answer

    def quiet(self, session: str | None, body: object = None, **kwargs):
        return self.call("POST", QUIET_ROUTE, {} if body is None else body, session=session, **kwargs)

    def row(self, session: str) -> dict:
        _status, snapshot = self.call("GET", "/snapshot")
        return next(row for row in snapshot["sessions"] if row["session"] == session)


def build_rack(tmp_path: Path, monkeypatch, *, on: bool = True) -> tuple[Rack, ThreadingHTTPServer]:
    live = {
        session: {"title": None, "attached": False, "cwd": str(tmp_path), "profile": None, "pane_id": pane}
        for pane, session in PANES.items()
    }
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
    switches = FeatureSwitches(tmp_path / "config" / "features.json")
    if on:
        switches.save({"set": {QUIET_TURNS: True}})
    store = StatusStore()
    handler = build_status_handler(
        store=store,
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0, "port": 7781, "status_port": 7791},
        control=ShutdownControl("status-only"),
        pane_sessions=PaneSessionCache(read=lambda: dict(PANES)),
        features=switches,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return Rack(httpd.server_address[1], store, switches), httpd


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built, httpd = build_rack(tmp_path, monkeypatch)
    yield built
    httpd.shutdown()
    httpd.server_close()


def context_of(answer: dict) -> str:
    return (answer.get("hookSpecificOutput") or {}).get("additionalContext") or ""


def test_a_woken_turn_hears_of_the_command_declares_and_its_row_ends_quiet(rack):
    assert HINT in context_of(rack.hook("rs-loop", "UserPromptSubmit", prompt=WAKE))
    assert "quiet" not in rack.row("rs-loop")
    assert rack.quiet("rs-loop") == (200, {"ok": True, "session": "rs-loop", "quiet": DECLARED})
    assert "quiet" not in rack.row("rs-loop"), "a declared turn is still running"
    rack.hook("rs-loop", "Stop")
    assert rack.row("rs-loop")["quiet"] is True
    assert rack.row("rs-loop")["state"] == "free"


def test_a_turn_that_another_session_opened_may_be_declared_quiet(rack):
    opened = rack.hook("rs-loop", "UserPromptSubmit", prompt='<session-message from="rs-dev-b" id="5f2c"/> The port moved.')
    assert HINT in context_of(opened) and rack.quiet("rs-loop")[0] == 200


def test_the_next_turn_takes_quiet_off_the_row(rack):
    rack.hook("rs-loop", "UserPromptSubmit", prompt=WAKE)
    rack.quiet("rs-loop")
    rack.hook("rs-loop", "Stop")
    rack.hook("rs-loop", "UserPromptSubmit", prompt=WAKE)
    assert "quiet" not in rack.row("rs-loop")
    rack.hook("rs-loop", "Stop")
    assert "quiet" not in rack.row("rs-loop"), "the second turn declared nothing"


def test_the_operator_s_turn_hears_nothing_and_cannot_be_declared(rack):
    assert HINT not in context_of(rack.hook("rs-asked", "UserPromptSubmit", prompt=ASKED))
    status, answer = rack.quiet("rs-asked")
    assert (status, answer["code"]) == (409, "operator_turn")
    assert answer["error"] == quiet_turns.REFUSALS["operator_turn"]
    rack.hook("rs-asked", "Stop")
    assert "quiet" not in rack.row("rs-asked")


def test_the_caller_is_its_pane_and_never_a_name_it_sends(rack):
    rack.hook("rs-loop", "UserPromptSubmit", prompt=WAKE)
    assert rack.quiet(None)[0] == 403
    assert rack.call("POST", QUIET_ROUTE, {}, headers={"X-VC-Pane": "%9"})[0] == 403
    status, answer = rack.quiet("rs-asked", {"session": "rs-loop"})
    assert status == 400 and "no field" in answer["error"]
    rack.hook("rs-loop", "Stop")
    assert "quiet" not in rack.row("rs-loop"), "nobody declared it for rs-loop"


def test_a_page_from_another_origin_is_refused(rack):
    rack.hook("rs-loop", "UserPromptSubmit", prompt=WAKE)
    assert rack.quiet("rs-loop", headers={"Origin": "https://evil.example"})[0] == 403
    rack.hook("rs-loop", "Stop")
    assert "quiet" not in rack.row("rs-loop")


def test_switched_off_no_session_hears_of_it_and_the_route_refuses(tmp_path, monkeypatch):
    rack, httpd = build_rack(tmp_path, monkeypatch, on=False)
    try:
        assert HINT not in context_of(rack.hook("rs-loop", "UserPromptSubmit", prompt=WAKE))
        status, answer = rack.quiet("rs-loop")
        assert (status, answer["feature"]) == (503, QUIET_TURNS)
        # The turn was followed all the same, so switching it on takes effect inside it.
        rack.switches.save({"set": {QUIET_TURNS: True}})
        assert rack.quiet("rs-loop")[0] == 200
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_the_switch_is_experimental_and_starts_off(tmp_path):
    assert not FeatureSwitches(tmp_path / "features.json").on(QUIET_TURNS)


def test_the_command_sends_an_empty_body_from_its_pane_and_prints_one_line(rack, monkeypatch):
    rack.hook("rs-loop", "UserPromptSubmit", prompt=WAKE)
    monkeypatch.setenv("TLDRACK_STATUS_PORT", str(rack.port))
    monkeypatch.setenv("TMUX_PANE", PANE_OF["rs-loop"])
    done = CliRunner().invoke(main_module.main, ["turn", "quiet"])
    assert done.exit_code == 0, done.output
    # The bridge runs in this process, so its log line shares the captured stdout: the command's is the last.
    assert done.output.splitlines()[-1] == "quiet: rs-loop's turn will end unmarked"
    rack.hook("rs-loop", "Stop")
    assert rack.row("rs-loop")["quiet"] is True


def test_the_command_prints_the_bridge_s_refusal_and_exits_1(rack, monkeypatch):
    rack.hook("rs-asked", "UserPromptSubmit", prompt=ASKED)
    monkeypatch.setenv("TLDRACK_STATUS_PORT", str(rack.port))
    monkeypatch.setenv("TMUX_PANE", PANE_OF["rs-asked"])
    done = CliRunner().invoke(main_module.main, ["turn", "quiet"])
    assert done.exit_code == 1
    assert quiet_turns.REFUSALS["operator_turn"] in done.output
