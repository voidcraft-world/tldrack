"""`/tells` over real HTTP (session_tell.py behind main.py): who a request speaks for, what a page and a pane may not do, the
exchange both languages replay, and that the words of a message reach nothing else the bridge serves or prints. tmux is a dict, and
the typist's keys go into a fake pane."""

from __future__ import annotations

import copy
import json
import subprocess
import uuid
from pathlib import Path

import pytest
from test_memory_routes import EVIL, build_rack
from test_typist_messages import Panes

from tldrack import main as main_module
from tldrack.decision_secret import SECRET_HEADER
from tldrack.features import SESSION_TELL
from tldrack.pauses import SessionPauseStore
from tldrack.session_records import SessionRecordStore
from tldrack.session_tell import TELL_BODY_MAX_BYTES, TELL_TEXT_MAX
from tldrack.snapshot import PaneSessionCache

EXCHANGE_FILE = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/session-tells-exchange.json"
EXCHANGE = json.loads(EXCHANGE_FILE.read_text(encoding="utf-8"))
A, B, C = "rs-dev-a", "rs-dev-b", "rs-dev-c"
STOOD_AT = 1900000000
#: The operator's page of this test's own bridge, which `build_rack` gives this secret.
OPERATOR = {"Origin": "http://127.0.0.1:7791", SECRET_HEADER: "s" * 43}
HOOKS = {"free": "SessionStart", "busy": "UserPromptSubmit"}


class TellsRack:
    """A bridge on a real port, its tmux a dict that a test may change, and the fake panes its typist types into."""

    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.live: dict[str, dict] = {}
        self.panes = Panes()
        self.pauses = SessionPauseStore(tmp_path / "pauses.json")
        self.rack, self.httpd = build_rack(
            tmp_path,
            monkeypatch,
            on=False,
            pane_sessions=PaneSessionCache(read=lambda: {row["pane_id"]: name for name, row in self.live.items()}),
            pauses=self.pauses,
            records=SessionRecordStore(tmp_path / "records.json"),
        )
        for name in ("list_tmux_sessions", "read_tmux_sessions"):
            monkeypatch.setattr(main_module, name, lambda: copy.deepcopy(self.live))
        typist = self.rack.handler.lead.typist
        typist._capture, typist._run, typist._sleep = self.panes.capture, self.panes.run, lambda _seconds: None
        self.cwd = str(tmp_path)
        self.switch(True)
        for name, more in EXCHANGE["sessions"].items():
            self.session(name, title=more["title"], stamp={key: more[key] for key in ("purpose",) if key in more})
        self.does(A, "busy")

    def session(self, name: str, *, title: str | None = None, stamp: dict | None = None) -> None:
        self.live[name] = {
            "title": title,
            "attached": False,
            "cwd": self.cwd,
            "profile": "a",
            "pane_id": f"%{len(self.live) + 1}",
            "lineage": {"id": str(uuid.uuid4()), **(stamp or {})},
        }
        self.does(name, "free")

    def does(self, name: str, state: str) -> None:
        said = {"session_id": self.live[name]["lineage"]["id"], "prompt": "go on", "source": "startup"}
        self.rack.call("POST", f"/hook?event={HOOKS[state]}&session={name}", said, pane=self.live[name]["pane_id"])

    def switch(self, on: bool) -> None:
        response, text = self.rack.call("POST", "/features", {"set": {SESSION_TELL: on}}, headers=OPERATOR)
        assert response.status == 200, text

    def post(self, name: str | None, body: object, **more) -> tuple[int, dict]:
        pane = self.live[name]["pane_id"] if name is not None else None
        response, text = self.rack.call("POST", "/tells", body, pane=pane, **more)
        return response.status, json.loads(text)

    def send(self, name: str, to: str, text: str, press: str | None = None) -> tuple[int, dict]:
        return self.post(name, {"op": "send", "to": to, "text": text, "press": press or uuid.uuid4().hex})

    def log(self, **more) -> dict:
        response, text = self.rack.call("GET", "/tells", **more)
        assert response.status == 200 and response.getheader("Cache-Control") == "no-store"
        return json.loads(text)

    def flush(self) -> None:
        assert self.rack.handler.lead.flush_now(2)


@pytest.fixture
def tells(tmp_path, monkeypatch):
    made = TellsRack(tmp_path, monkeypatch)
    yield made
    made.httpd.shutdown()
    made.httpd.server_close()


def timeless(value: object, key: str | None = None) -> object:
    """A reply with each time and an error's words set aside, as the fixture has them."""
    if isinstance(value, dict):
        return {name: timeless(each, name) for name, each in value.items()}
    if isinstance(value, list):
        return [timeless(each) for each in value]
    if key in ("at", "delivered_at", "frees_at") and value is not None:
        return STOOD_AT
    return "…" if key == "error" else value


def replay(tells: TellsRack, step: dict) -> tuple[int, object]:
    for name, state in step.get("state", {}).items():
        tells.does(name, state)
    if "on" in step:
        tells.switch(step["on"])
    if "post" in step:
        status, reply = tells.post(step["pane"], step["post"])
    else:
        pane = tells.live[step["pane"]]["pane_id"] if step["pane"] is not None else None
        response, text = tells.rack.call("GET", "/tells", pane=pane)
        status, reply = response.status, json.loads(text)
    return status, timeless(reply)


def test_the_exchange_replays_status_for_status_and_reply_for_reply(tells):
    assert len(EXCHANGE["steps"]) > 15
    for step in EXCHANGE["steps"]:
        assert replay(tells, step) == (step["status"], timeless(step["reply"])), step["note"]


@pytest.mark.parametrize("body", EXCHANGE["invalid"], ids=json.dumps)
def test_what_the_wire_refuses_the_route_refuses(tells, body):
    status, reply = tells.post(A, body)
    assert (status, reply["code"]) == (400, "invalid") and tells.log()["tells"] == []


# ── Who asks ──────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("origin", ["http://127.0.0.1:7791", "http://127.0.0.1:7781"])
def test_a_page_sends_nothing_even_one_of_the_racks_own_that_names_a_pane(tells, origin):
    for body in ({"op": "send", "to": B, "text": "hello", "press": "press-001"}, {"op": "list"}):
        status, reply = tells.post(A, body, headers={"Origin": origin})
        assert (status, reply["code"]) == (403, "no_writer")
    assert tells.log()["tells"] == [] and tells.panes.keys == []


def test_a_foreign_page_reaches_neither_verb(tells):
    assert tells.rack.call("POST", "/tells", {"op": "list"}, headers=EVIL)[0].status == 403
    assert tells.rack.call("GET", "/tells", headers=EVIL)[0].status == 403
    assert tells.rack.call("GET", "/tells", headers={"Sec-Fetch-Site": "cross-site"})[0].status == 403


@pytest.mark.parametrize("pane", [None, "%99", "not-a-pane"])
def test_a_request_of_no_live_pane_is_no_sender(tells, pane):
    for body in ({"op": "send", "to": B, "text": "hello", "press": "press-001"}, {"op": "list"}, {"op": "receipt", "id": "M-1"}):
        response, text = tells.rack.call("POST", "/tells", body, pane=pane, headers={"X-VC-Session": A})
        assert (response.status, json.loads(text)["code"]) == (403, "no_writer")


def test_a_pane_does_not_read_the_log_not_even_one_that_is_gone(tells):
    tells.send(A, B, "hello")
    for pane in ("%1", "%2", "%99"):
        response, text = tells.rack.call("GET", "/tells", pane=pane)
        assert (response.status, json.loads(text)["code"]) == (403, "not_operator") and b"hello" not in text


def test_a_body_past_the_bound_is_not_read_and_the_longest_message_in_any_script_fits(tells):
    assert tells.rack.call("POST", "/tells", raw="x" * (TELL_BODY_MAX_BYTES + 1), pane="%1")[0].status == 400
    assert tells.send(A, B, "\U0001f9ed" * TELL_TEXT_MAX)[0] == 200


# ── What the rest of the bridge learns ────────────────────────────────────────────────────────────────────────────


def test_the_words_of_a_message_are_in_the_log_page_and_nowhere_else(tells, capsys):
    canary = "canary-9d41-stays-in-the-message"
    command = f"tldrack tell {B} '{canary}'"
    tells.rack.call(
        "POST", f"/hook?event=PreToolUse&session={A}", {"tool_name": "Bash", "tool_input": {"command": command}}, pane="%1"
    )
    assert tells.send(A, B, canary)[1]["tell"]["state"] == "delivered"
    assert tells.send(A, B, f"{canary}\nand more")[0] == 200
    tells.send(A, "rs-dev-f", canary)
    typed = tells.panes.sent[0][1]
    assert canary in typed
    tells.rack.call("POST", f"/hook?event=UserPromptSubmit&session={B}", {"prompt": typed}, pane="%2")
    for path in ("/snapshot", "/activity", "/features", "/lead/state", "/inbox", "/debug/state"):
        response, text = tells.rack.call("GET", path)
        assert canary.encode() not in text and b"session-message" not in text, path
    printed = capsys.readouterr()
    assert canary not in printed.out + printed.err and f"tell: {A} → {B}: M-1 delivered" in printed.out
    assert canary in json.dumps(tells.log())


# ── Its place in the bridge ───────────────────────────────────────────────────────────────────────────────────────


def test_saving_the_switch_off_takes_back_what_waits(tells):
    tells.does(B, "busy")
    waits = tells.send(A, B, "hello")[1]["tell"]
    assert waits["state"] == "queued"
    tells.switch(False)
    tells.does(B, "free")
    tells.flush()
    tells.switch(True)
    assert tells.log()["tells"][0]["state"] == "dropped" and tells.panes.keys == []


def test_a_bridge_that_starts_with_the_switch_off_takes_back_what_waits(tells):
    tells.does(B, "busy")
    tells.send(A, B, "hello")
    tells.rack.switches.save({"set": {SESSION_TELL: False}})  # the file alone, as an edit while no bridge ran
    tells.rack.handler.tells.start()
    tells.switch(True)
    assert tells.log()["tells"][0]["state"] == "dropped"


def test_a_rename_on_the_rack_carries_what_waits(tells, monkeypatch):
    tells.does(B, "busy")
    sent = tells.send(A, B, "hello")[1]["tell"]["id"]

    def tmux(argv, **_more):
        assert argv[:2] == ["tmux", "rename-session"]
        tells.live["atlas"] = tells.live.pop(B)
        return subprocess.CompletedProcess(argv, 0, "", "")

    with monkeypatch.context() as patched:
        patched.setattr(main_module.subprocess, "run", tmux)
        response, text = tells.rack.call("POST", "/rename-session", {"session": B, "name": "atlas"})
    assert response.status == 200, text
    assert tells.post(A, {"op": "receipt", "id": sent})[1]["tell"]["to"] == "atlas"
    with tells.rack.handler.lead.typist.db.read() as conn:
        assert conn.execute("SELECT session FROM typed_queue").fetchone()[0] == "atlas", "moved by the rename, not by a flush"
    tells.does("atlas", "free")
    tells.flush()
    assert [session for session, _text in tells.panes.sent] == ["atlas"]


def test_a_paused_target_says_so(tells):
    assert tells.rack.call("POST", "/session-pause", {"session": C, "paused": True})[0].status == 200
    status, reply = tells.send(A, C, "hello")
    assert (status, reply["code"]) == (409, "paused")
