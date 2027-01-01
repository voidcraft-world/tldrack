"""`/tells` over real HTTP (session_tell.py behind main.py): who a request speaks for, what a page and a pane may not do, the
exchange both languages replay, and that the words of a message reach nothing else the bridge serves or prints. tmux is a dict, and
the typist's keys go into a fake pane."""

from __future__ import annotations

import contextlib
import copy
import json
import sqlite3
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_fixes_store import BOX, problems
from test_memory_routes import EVIL, build_rack
from test_typist_messages import Panes

from tldrack import main as main_module
from tldrack.closed_sessions import ClosedSessionStore
from tldrack.decision_secret import SECRET_HEADER
from tldrack.features import SESSION_TELL
from tldrack.fixes.store import Asked
from tldrack.pauses import SessionPauseStore
from tldrack.playbooks.store import PlaybookStore
from tldrack.playbooks.wire import PLAYBOOK_FORMAT, check_body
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
        self.records, self.closed = SessionRecordStore(tmp_path / "records.json"), ClosedSessionStore(tmp_path / "closed.json")
        self.rack, self.httpd = build_rack(
            tmp_path,
            monkeypatch,
            on=False,
            pane_sessions=PaneSessionCache(read=lambda: {row["pane_id"]: name for name, row in self.live.items()}),
            pauses=self.pauses,
            records=self.records,
            closed=self.closed,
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
    # The server answers without reading the body and closes, so the client may see that before it sees the answer.
    with contextlib.suppress(ConnectionError):
        assert tells.rack.call("POST", "/tells", raw="x" * (TELL_BODY_MAX_BYTES + 1), pane="%1")[0].status == 400
    assert tells.log()["tells"] == []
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


# ── Who a session is, by the bridge's own stores ─────────────────────────────────────────────────────────────────


LEAD, CLOSED = "rs-dev-lead", "rs-dev-x"


def lead_run(tells: TellsRack) -> str:
    """A run that LEAD leads, with one step that is ready for a worker."""
    runs = tells.rack.handler.lead.runs
    tells.session(LEAD)
    run = runs.start(
        lead_identity=tells.live[LEAD]["lineage"]["id"],
        lead_session=LEAD,
        profile="a",
        title="Recipes",
        plan_path=None,
        plan_text="# Recipes",
        run_dir=lambda run: Path(tells.cwd) / run,
    )["id"]
    runs.add_step(run, step_id="S1", title="Index", brief="Write the index.")
    return run


def spawned(tells: TellsRack, run: str) -> None:
    states = {"expect": ("pending",), "branch": CLOSED, "session": CLOSED, "profile": "a"}
    tells.rack.handler.lead.runs.note_spawn(run, "S1", follow_up=False, **states)


def worker_just_spawned(tells: TellsRack) -> dict:
    """Between its spawn and the tick that proves it, when its stamp names its lead alone."""
    spawned(tells, lead_run(tells))
    return {"parent_id": tells.live[LEAD]["lineage"]["id"]}


def worker_of_a_step(tells: TellsRack) -> dict:
    run, lineage = lead_run(tells), str(uuid.uuid4())
    spawned(tells, run)
    tells.rack.handler.lead.runs.update_step(run, "S1", worker_lineage=lineage)
    return {"id": lineage}


def session_of_a_fix_job(tells: TellsRack) -> dict:
    store = tells.rack.handler.fixes.store
    store.start("press-000001", [Asked(one, 1, BOX) for one in problems(store.db.path)], [BOX])
    store.claim()
    (lineage,) = store.lineages()
    return {"id": lineage}


def session_of_a_playbook_step(tells: TellsRack) -> dict:
    store: PlaybookStore = tells.rack.handler.playbooks.store
    step = {"id": "compare", "kind": "agent", "title": "Compare", "directory": tells.cwd, "instruction": "Compare."}
    body = check_body({"format": PLAYBOOK_FORMAT, "title": "Morning round", "steps": [step]})
    playbook = store.save({"action": "save", "if_rev": 0, "body": body})["id"]
    run = store.start_run({"action": "run", "id": playbook, "if_rev": 1}, [tells.cwd]).run["id"]
    assert store.claim_ready(run) is not None
    (lineage,) = store.lineages()
    return {"id": lineage}


def gone_fixer(tells: TellsRack) -> dict:
    """What the bridge recorded of a fix job's session that is no longer in tmux."""
    return {"cwd": tells.cwd, "profile": "a", "live": True, "lineage": {"id": str(uuid.uuid4()), "purpose": "fix"}}


def child_of_one_that_is_gone(tells: TellsRack) -> dict:
    row = {"session": "rs-dev-gone", **gone_fixer(tells)}
    tells.records.observe_live([row], lambda _profile: "claude")
    tells.records.note_agent_session("rs-dev-gone", str(uuid.uuid4()))  # without one, no close is kept of it
    return {"parent_id": row["lineage"]["id"]}


def child_of_one_that_was_closed(tells: TellsRack) -> dict:
    row = {**gone_fixer(tells), "kind": "claude", "last_seen": 1.0}
    tells.closed.add("rs-dev-gone", row, "operator")
    return {"parent_id": row["lineage"]["id"]}


@pytest.mark.parametrize(
    "known",
    [
        worker_just_spawned,
        worker_of_a_step,
        session_of_a_fix_job,
        session_of_a_playbook_step,
        child_of_one_that_is_gone,
        child_of_one_that_was_closed,
    ],
)
def test_a_session_that_only_a_store_knows_is_closed(tells, known):
    """Its stamp does not say what it is. So this holds each store to the service that asks it."""
    tells.session(CLOSED, stamp=known(tells))
    status, reply = tells.send(A, CLOSED, "hello")
    assert (status, reply["code"]) == (409, "closed")
    status, reply = tells.send(CLOSED, B, "hello")
    assert (status, reply["code"]) == (403, "sender_closed")
    assert tells.panes.keys == []


def test_a_lead_is_open_until_its_run_is_held(tells):
    run = lead_run(tells)
    assert tells.send(A, LEAD, "hello")[1]["tell"]["state"] == "delivered"
    tells.rack.handler.lead.runs.hold(run, by="operator", reason="wait for the release")
    assert tells.send(A, LEAD, "hello again")[1]["code"] == "held"


def test_the_leads_service_hands_an_adopted_lineage_on(tells):
    """What an adoption does with it: `test_session_tell.py`. This is the wire between the two in main.py."""
    tells.does(B, "busy")
    tells.send(A, B, "hello")
    before, now = tells.live[B]["lineage"]["id"], str(uuid.uuid4())
    tells.live[B]["lineage"] = {"id": now}
    tells.rack.handler.lead.bridge.relineaged(before, now)
    tells.does(B, "free")
    tells.flush()
    assert [name for name, _text in tells.panes.keys] == [B]


# ── The start of a bridge ────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def boot(tells, monkeypatch):
    """`start_status_server` with this rack's `tells` in it, up to the LEAD's start: what has happened by then."""

    class Reached(Exception):
        pass

    def reached() -> None:
        raise Reached

    still = SimpleNamespace(start=lambda: None)
    parts = {"reviews": None, "lessons": None, "arbiter": still, "public_status": still, "tells": tells.rack.handler.tells}
    handler = SimpleNamespace(**parts, lead=SimpleNamespace(start=reached))
    monkeypatch.setattr(main_module, "build_status_handler", lambda *_asked, **_parts: handler)
    monkeypatch.setattr(main_module, "StatusServer", lambda *_asked: None)

    def start() -> None:
        with pytest.raises(Reached):
            main_module.start_status_server(0, "test", {}, None)

    return start


def test_a_starting_bridge_takes_back_what_waits_when_the_switch_went_off_meanwhile(tells, boot):
    tells.does(B, "busy")
    assert tells.send(A, B, "hello")[1]["tell"]["state"] == "queued"
    tells.rack.switches.save({"set": {SESSION_TELL: False}})  # the file, with no bridge to hear of it
    boot()
    assert tells.rack.handler.lead.typist.pending(B) == []
    tells.does(B, "free")
    tells.flush()
    assert tells.panes.keys == []


@pytest.mark.parametrize("on", [True, False])
def test_a_bridge_starts_though_the_messages_cannot_be_read(tells, boot, monkeypatch, capsys, on):
    tells.send(A, B, "one\ntwo")

    def full(*_asked, **_more):
        raise sqlite3.OperationalError("database or disk is full")

    tells.rack.switches.save({"set": {SESSION_TELL: on}})
    for name in ("pending", "transaction"):
        monkeypatch.setattr(tells.rack.handler.lead.typist, name, full)
    boot()
    assert "tell: what an earlier bridge left" in capsys.readouterr().out
