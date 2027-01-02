"""`/playbooks` over real HTTP: the wire's exchange replayed through the routes, who may ask, the switch, one RUN of two
presses, every press on a step in every state it can be in, a run brought to its end from the page, sessions closed the way
the rack closes one, and what an open page is told.

The bridge is `test_memory_routes.py`'s with the stand-in tmux of `test_playbook_engine.py`: no session is started and no
model is called. Its engine has no thread here, so a pass is the test's own `advance()`. The store's rules are
`test_playbook_store.py`'s, and what a step waits for is `test_playbook_engine.py`'s.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import subprocess
import threading
from dataclasses import replace
from http.client import HTTPConnection
from pathlib import Path

import pytest

from tldrack import main as main_module
from tldrack import paths
from tldrack.decision_secret import SECRET_HEADER
from tldrack.features import PLAYBOOKS
from tldrack.launch_directories import LaunchDirectories
from tldrack.playbooks import routes, wire
from tldrack.playbooks.engine import HELD_DIRECTORY, LiveSession
from tldrack.playbooks.skills import Skills
from tldrack.playbooks.store import PlaybookStore
from tldrack.profiles import ProfileRegistry
from tldrack.session_names import SessionNameStore

from test_memory_routes import EVIL, LINEAGES, PANE_OF, build_rack, live_rows
from test_playbook_engine import Tmux
from test_profiles import CLAUDE_HELP
from test_playbook_store import Replay, agent, body_of, you
from test_playbook_store import Rack as Rows
from test_playbook_wire import EXCHANGE, SCENARIOS

PAGE = "http://127.0.0.1:7791"
OPERATOR = {"Origin": PAGE, SECRET_HEADER: "s" * 43}
ACTION = wire.PLAYBOOKS_ACTION_ROUTE
ACTIONS = (*wire.PLAYBOOK_ACTIONS, *wire.PLAYBOOK_DRAFT_ACTIONS)
#: In every text a test writes, and in nothing else.
MARK = "quagga"
READS = (
    "",
    "show=archived",
    "id=P-0000dead",
    "id=P-0000dead&rev=1",
    "run=RUN-0000dead",
    "runs=P-0000dead",
    "draft=DRAFT-0000dead",
)


class Bridge:
    """The bridge on a port, its saved directories, and the operator's page."""

    def __init__(self, root: Path, rack, tmux: Tmux) -> None:
        self.root, self.rack, self.tmux = root, rack, tmux
        self.engine = rack.handler.playbooks
        self.told: list[bool] = []
        tell = self.engine.rack.changed
        self.engine.rack = replace(self.engine.rack, changed=lambda: (self.told.append(True), tell())[1])
        #: What the store held at each `playbooks` hint.
        self.hinted: list[list[tuple]] = []
        hint = self.engine.rack.board
        self.engine.rack = replace(self.engine.rack, board=lambda: (self.hinted.append(self.rows()), hint())[1])
        self.switch(True)

    @property
    def store(self) -> PlaybookStore:
        return self.engine.store

    def switch(self, on: bool) -> None:
        self.rack.switches.save({"set": {PLAYBOOKS: on}})

    def directory(self, name: str) -> str:
        made = self.root / name
        made.mkdir(exist_ok=True)
        return str(made.resolve())

    def saves(self, *directories: str) -> None:
        """The saved launch directories, as Settings writes them."""
        rows = [{"label": Path(path).name, "path": path} for path in directories]
        response, text = self.rack.call("POST", "/launch-directories", {"directories": rows, "default_path": directories[0]})
        assert response.status == 200, text

    def ask(self, method: str, path: str, body: object = None, **more) -> tuple[int, dict]:
        response, text = self.rack.call(method, path, body, **more)
        assert response.getheader("Cache-Control") == "no-store", path
        return response.status, json.loads(text)

    def read(self, query: str = "", **more) -> tuple[int, dict]:
        return self.ask("GET", f"/playbooks?{query}" if query else "/playbooks", **more)

    def act(self, headers: dict | None = None, **action) -> tuple[int, dict]:
        return self.ask("POST", ACTION, action, headers=OPERATOR if headers is None else headers)

    def saved(self, *steps: dict, title: str = f"{MARK} tidy") -> str:
        status, reply = self.act(action="save", if_rev=0, body=body_of(*steps, title=title))
        assert status == 200, reply
        return reply["playbook"]["id"]

    def run(self, playbook: str, **more) -> dict:
        status, reply = self.act(action="run", id=playbook, if_rev=1, **more)
        assert status == 200, reply
        return reply["run"]

    def step(self, run: str, name: str) -> dict:
        return next(step for step in self.read(f"run={run}")[1]["run"]["steps"] if step["step"] == name)

    def press(self, action: str, run: str, name: str, **more) -> tuple[int, dict]:
        """A press on a step as the page has it now."""
        return self.act(action=action, run=run, step=name, if_rev=self.step(run, name)["rev"], **more)

    def reports(self, session: str, state: str) -> None:
        response, text = self.rack.call("POST", "/status", {"session": session, "state": state})
        assert response.status == 200, text

    def says(self, run: str, name: str, **verb) -> dict:
        """What the agent of a step says, as its pane's lineage has it."""
        return self.store.verb(self.step(run, name)["session"]["lineage"], wire.check_verb(verb))

    def rows(self) -> list[tuple]:
        return Rows(self.root).rows()


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    tmux = Tmux()
    monkeypatch.setattr(ProfileRegistry, "_help_of", lambda _self, _cli: CLAUDE_HELP)
    monkeypatch.setattr(subprocess, "run", tmux.run)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    names = SessionNameStore(tmp_path / "names.json")
    rack, httpd = build_rack(tmp_path, monkeypatch, start_dir=str(tmp_path), auto_names=names)
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: {**live_rows(tmp_path), **tmux.sessions()})
    monkeypatch.setattr(main_module, "read_tmux_sessions", tmux.sessions)
    yield Bridge(tmp_path, rack, tmux)
    httpd.shutdown()
    httpd.server_close()


# ── The wire's exchange, replayed through the routes ──────────────────────────────────────────────────────────────


class Routed(Replay):
    """The store's replay, where every read, and each action the page has, goes over HTTP. What a step waits for comes from
    the engine, of the sessions the exchange says are there."""

    DOING = {"working": "busy", "idle": "free", "asks": "attention"}

    def __init__(self, bridge: Bridge, monkeypatch) -> None:
        super().__init__(Rows(bridge.root), reopened=False)
        self.bridge = bridge
        bridge.engine.store = self.store
        bridge.engine.rack = replace(bridge.engine.rack, sessions=self.sessions, close=self.close)
        paths.config_file("launch-directories.json").parent.mkdir(parents=True, exist_ok=True)
        saved = EXCHANGE["world"]["directories"]
        paths.config_file("launch-directories.json").write_text(
            json.dumps({"directories": saved, "default_path": saved[0]["path"]})
        )
        # The invented directories are not on this disk, and the exchange says which session starts, if any can.
        pick = ProfileRegistry.pick_launch
        monkeypatch.setattr(LaunchDirectories, "resolve", lambda _saved, path=None: path)
        monkeypatch.setattr(main_module, "next_generated_name", lambda _taken: self.starts)
        monkeypatch.setattr(
            ProfileRegistry, "pick_launch", lambda one, *asked, **more: pick(one, *asked, **more) if self.starts else None
        )

    def sessions(self) -> dict[str, LiveSession]:
        def state(lineage: str, doing: str) -> str:
            return "attention" if lineage in self.questions else self.DOING[doing]

        return {at: LiveSession(one["name"], state(at, one["doing"]), prompted=True) for at, one in self.live.items()}

    def close(self, name: str, still) -> tuple[int, dict]:
        assert still()
        self.live = {lineage: one for lineage, one in self.live.items() if one["name"] != name}
        return 200, {"ok": True, "killed": True}

    def answer(self, step: dict) -> tuple[int, dict | None]:
        self.bridge.engine._holds = dict(self.holds)
        self.bridge.switch(not step.get("off", False))
        if "read" in step:
            return self.bridge.read(step["read"])
        if "skills" in step:
            return self.bridge.ask("GET", f"{wire.PLAYBOOKS_SKILLS_ROUTE}?{step['skills']}")
        if "act" in step:
            self.starts = step.get("starts")
            pane = {"X-VC-Pane": next(iter(PANE_OF.values()))}  # a session is no operator, whatever its pane says
            return self.bridge.act(OPERATOR if step["as"] == "operator" else {"Origin": PAGE, **pane}, **step["act"])
        return super().answer(step)


def as_far_as_here(reply: dict) -> dict:
    """An expected reply without what this replay cannot say: the words of a question."""
    reply = copy.deepcopy(reply)
    if isinstance(reply.get("run"), dict):
        for step in reply["run"]["steps"]:
            step["line"] = None if step["needs"] == "asks" else step["line"]
    return reply


def invented_skills(directory: str, *_where) -> Skills:
    rows = EXCHANGE["world"]["skills"].get(directory, [])
    return Skills(rows, frozenset(row["name"] for row in rows))


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_wire_exchange_replays_through_the_routes(bridge, name, monkeypatch):
    """Status for status and field for field, but for a refusal's wording."""
    monkeypatch.setattr(routes, "skills_of", invented_skills)
    replay = Routed(bridge, monkeypatch)
    for step in SCENARIOS[name]:
        replay.rack.clock.now = step["at"]
        status, reply = replay.answer(step)
        if not {"read", "skills", "act"} & step.keys():
            continue  # the store's part, which its own replay holds to the reply
        expected = as_far_as_here(step["reply"])
        if status != 200:
            assert reply.pop("error") and expected.pop("error")
        assert (status, reply) == (step["status"], expected), step["note"]


# ── Who may ask ───────────────────────────────────────────────────────────────────────────────────────────────────


def test_only_the_operators_page_acts(bridge):
    bridge.saves(bridge.directory("tide"))
    playbook = bridge.saved(agent("t", bridge.directory("tide")))
    before = bridge.rows()
    refused = (
        {},
        {"Origin": PAGE},
        {SECRET_HEADER: "s" * 43},  # as a shell that read the secret somewhere would
        {**OPERATOR, SECRET_HEADER: "wrong"},
        {"X-VC-Pane": PANE_OF["rs-dev-a"]},
        {**EVIL, SECRET_HEADER: "s" * 43},
        {"Origin": "http://127.0.0.1:9999", SECRET_HEADER: "s" * 43},  # another page on this machine
    )
    for headers in refused:
        for action in (
            {"action": "run", "id": playbook, "if_rev": 1},
            {"action": "archive", "id": playbook, "if_rev": 1},
            {"action": "delete", "id": playbook, "if_rev": 1},
            {"action": "undo", "id": playbook, "if_rev": 1, "to": 1},
            {"action": "save", "if_rev": 0, "body": body_of(you("a"))},
            {"action": "done", "run": "RUN-0000dead", "step": "t", "if_rev": 1},
            {"action": "close_sessions", "run": "RUN-0000dead", "if_rev": 2},
            {"action": "describe", "about": "Tidy it.", "directory": bridge.directory("tide"), "if_rev": 0},
        ):
            response, text = bridge.rack.call("POST", ACTION, action, headers=headers)
            assert response.status == 403, headers
            allowed = headers.get("Origin") in (None, PAGE)
            assert not allowed or json.loads(text)["code"] == "not_operator", headers
    assert bridge.rows() == before and bridge.told == [] and bridge.tmux.spawned == []


def test_the_secret_is_asked_before_the_body_is_read(bridge):
    response, text = bridge.rack.call("POST", ACTION, raw="{not json", headers={"Origin": PAGE})
    assert response.status == 403 and json.loads(text)["code"] == "not_operator"


def test_another_site_reads_nothing(bridge):
    for headers in (EVIL, {"Sec-Fetch-Site": "cross-site"}, {"Host": "evil.example"}):
        response, text = bridge.rack.call("GET", "/playbooks", headers=headers)
        assert response.status == 403 and b"playbooks" not in text, headers


def test_a_browser_may_send_the_secret(bridge):
    asks = {"Origin": PAGE, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": SECRET_HEADER}
    response, _text = bridge.rack.call("OPTIONS", ACTION, headers=asks)
    assert response.status < 300 and SECRET_HEADER in response.getheader("Access-Control-Allow-Headers")


def test_no_command_runs_a_playbook():
    group = main_module.main.commands.get("playbook")
    assert set(ACTIONS) & set(getattr(group, "commands", {})) == {"done"}  # an agent's word on its own step, by its pane


# ── The switch ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_off_every_route_says_so_and_an_open_run_waits(bridge):
    tide = bridge.directory("tide")
    bridge.saves(tide)
    playbook = bridge.saved(agent("t", tide))
    run = bridge.run(playbook)
    bridge.switch(False)
    before, told = bridge.rows(), len(bridge.told)
    answers = [bridge.read(query) for query in READS]
    answers += [bridge.act(action="run", id=playbook, if_rev=1), bridge.act(action="stop", run=run["id"], if_rev=1)]
    answers += [bridge.act({}, action="stop", run=run["id"], if_rev=1)]  # the switch is asked first
    for status, reply in answers:
        assert status == 503 and (reply["ok"], reply["code"], reply["feature"]) == (False, "off", "playbooks")
        assert "off" in reply["error"] and MARK not in json.dumps(reply)
    bridge.engine.advance()
    assert bridge.tmux.spawned == [] and bridge.rows() == before and len(bridge.told) == told
    bridge.switch(True)
    bridge.engine.advance()
    assert len(bridge.tmux.spawned) == 1
    assert bridge.read(f"run={run['id']}")[1]["run"]["steps"][0]["state"] == "running"


def test_what_is_not_there_is_null_and_never_a_404(bridge):
    answers = [bridge.read(query) for query in READS if not query.startswith(("show", "runs")) and query]
    assert [status for status, _ in answers] == [200] * 4
    assert [next(iter(reply.values())) for _, reply in answers] == [None] * 4


# ── RUN and STOP ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_playbook_is_saved_run_and_watched_from_the_page(bridge):
    tide, garden = bridge.directory("tide"), bridge.directory("garden")
    bridge.saves(tide, garden)
    playbook = bridge.saved(agent("t", tide), agent("g", garden), you("look", "t", "g"))
    run = bridge.run(playbook, note=f"{MARK}: all of it", notes=[{"step": "g", "text": f"{MARK}: only the beds"}])
    assert [step["state"] for step in run["steps"]] == ["ready", "ready", "waiting"]
    bridge.engine.advance()
    status, reply = bridge.read(f"run={run['id']}")
    steps = {step["step"]: step for step in reply["run"]["steps"]}
    assert status == 200 and len(bridge.tmux.spawned) == 2
    assert [steps[name]["state"] for name in ("t", "g")] == ["running", "running"]
    assert {steps[name]["session"]["name"] for name in ("t", "g")} == set(bridge.tmux.panes)
    assert steps["g"]["note"] == f"{MARK}: only the beds" and "lineage" not in steps["g"]
    listed = bridge.read()[1]
    assert [row["open_run"] for row in listed["playbooks"]] == [run["id"]] and listed["runs"][0]["title"] == f"{MARK} tidy"
    assert [row["path"] for row in listed["directories"]] == [tide, garden]


def test_run_pressed_twice_starts_one_run(bridge):
    tide = bridge.directory("tide")
    bridge.saves(tide)
    playbook = bridge.saved(agent("t", tide))
    first = bridge.act(action="run", id=playbook, if_rev=1, note="low")
    again = bridge.act(action="run", id=playbook, if_rev=1, note="low")
    assert first[0] == again[0] == 200 and (first[1]["replayed"], again[1]["replayed"]) == (False, True)
    assert first[1]["run"]["id"] == again[1]["run"]["id"]
    status, reply = bridge.act(action="run", id=playbook, if_rev=1, note="high")
    assert (status, reply["code"], reply["run"]["id"]) == (409, "run_open", first[1]["run"]["id"])
    bridge.engine.advance()
    bridge.engine.advance()
    assert len(bridge.tmux.spawned) == 1 and len(bridge.store.open_runs()) == 1


def test_run_pressed_on_two_pages_at_once_starts_one_run(bridge):
    tide = bridge.directory("tide")
    bridge.saves(tide)
    playbook, line, answers = bridge.saved(agent("t", tide)), threading.Barrier(6), []

    def press() -> None:
        line.wait()
        answers.append(bridge.act(action="run", id=playbook, if_rev=1))

    pages = [threading.Thread(target=press) for _ in range(6)]
    [page.start() for page in pages]
    [page.join() for page in pages]
    assert [status for status, _ in answers] == [200] * 6
    assert sorted(reply["replayed"] for _, reply in answers) == [False] + [True] * 5
    assert len({reply["run"]["id"] for _, reply in answers}) == 1


def test_a_stale_rev_carries_the_playbook_as_it_stands(bridge):
    playbook = bridge.saved(you("a"))
    status, reply = bridge.act(action="save", id=playbook, if_rev=1, body=body_of(you("a"), you("b")))
    assert status == 200 and reply["playbook"]["rev"] == 2
    before = bridge.rows()
    for action in ({"action": "run"}, {"action": "archive"}, {"action": "delete"}, {"action": "save", "body": body_of(you("c"))}):
        status, reply = bridge.act(**action, id=playbook, if_rev=1)
        assert (status, reply["code"], reply["playbook"]["rev"]) == (409, "stale_rev", 2)
    assert bridge.rows() == before


def test_a_directory_that_is_no_longer_saved_is_refused_and_names_its_steps(bridge):
    tide, garden = bridge.directory("tide"), bridge.directory("garden")
    bridge.saves(tide, garden)
    playbook = bridge.saved(agent("t", tide), agent("g", garden))
    bridge.saves(tide)
    status, reply = bridge.act(action="run", id=playbook, if_rev=1)
    assert (status, reply["code"], reply["steps"]) == (422, "unknown_directory", ["g"]) and garden not in reply["error"]
    assert bridge.store.open_runs() == [] and bridge.told == []
    paths.config_file("launch-directories.json").write_text("{broken")
    assert bridge.act(action="run", id=playbook, if_rev=1)[1]["steps"] == ["t", "g"]
    status, listed = bridge.read()
    assert status == 200 and listed["directories"] == [] and len(listed["playbooks"]) == 1


def test_stop_starts_nothing_more_and_leaves_the_sessions_alone(bridge):
    tide, garden = bridge.directory("tide"), bridge.directory("garden")
    bridge.saves(tide, garden)
    run = bridge.run(bridge.saved(agent("t", tide), agent("g", garden, "t")))
    bridge.engine.advance()
    status, reply = bridge.act(action="stop", run=run["id"], if_rev=1)
    stopped = reply["run"]
    assert status == 200 and (stopped["state"], stopped["rev"]) == ("stopped", 2)
    assert [step["state"] for step in stopped["steps"]] == ["running", "waiting"]
    assert stopped["steps"][0]["session"]["name"] in bridge.tmux.panes and stopped["steps"][0]["needs"] is None
    bridge.engine.advance()
    assert len(bridge.tmux.spawned) == len(bridge.tmux.panes) == 1
    status, reply = bridge.act(action="stop", run=run["id"], if_rev=1)
    assert (status, reply["code"], reply["run"]["steps"][0]["session"]) == (409, "stale_rev", stopped["steps"][0]["session"])


# ── DONE, SKIP and RETRY ──────────────────────────────────────────────────────────────────────────────────────────


def in_state(bridge: Bridge, state: str) -> str:
    """A run whose step `t` is in this state and has no session that is there. `last` keeps the run open."""
    tide = bridge.directory("tide")
    bridge.saves(tide)
    before = [you("first")] if state == "waiting" else []
    playbook = bridge.saved(*before, agent("t", tide, *(["first"] if before else [])), you("last", "t"))
    run = bridge.run(playbook)["id"]
    if state in ("starting", "running"):
        claimed = bridge.store.claim_ready(run)
        if state == "running":
            bridge.store.up(claimed.lineage)
    elif state in ("done", "skipped"):
        assert bridge.press({"done": "done", "skipped": "skip"}[state], run, "t")[0] == 200
    assert bridge.step(run, "t")["state"] == state
    return run


@pytest.mark.parametrize("state", wire.PLAYBOOK_STEP_STATES)
@pytest.mark.parametrize("action", ["done", "skip", "retry"])
def test_each_press_in_each_state_does_what_the_table_says(bridge, action, state):
    run = in_state(bridge, state)
    before, told, rev = bridge.rows(), len(bridge.told), bridge.step(run, "t")["rev"]
    status, reply = bridge.press(action, run, "t")
    to = wire.PLAYBOOK_STEP_CHANGES[action].get(state)
    if to is None:
        assert (status, reply["code"]) == (422, "bad_state") and bridge.rows() == before and len(bridge.told) == told
        return
    step = next(one for one in reply["run"]["steps"] if one["step"] == "t")
    assert (status, step["state"], step["rev"]) == (200, to, rev + 1) and len(bridge.told) == told + 1
    assert step["by"] == (None if action == "retry" else "operator")
    status, reply = bridge.act(action=action, run=run, step="t", if_rev=rev)  # the same press again
    assert (status, reply["code"], reply["run"]["steps"]) == (409, "stale_rev", bridge.read(f"run={run}")[1]["run"]["steps"])


@pytest.mark.parametrize("action", ["done", "skip", "retry"])
def test_no_press_moves_a_step_of_a_run_that_is_over(bridge, action):
    run = in_state(bridge, "running")
    assert bridge.act(action="stop", run=run, if_rev=1)[0] == 200
    before = bridge.rows()
    status, reply = bridge.press(action, run, "t")
    assert (status, reply["code"]) == (422, "run_over") and bridge.rows() == before


def test_a_run_with_a_you_step_a_failed_one_and_a_skipped_one_is_brought_to_its_end_from_the_page(bridge):
    tide, garden, shed = (bridge.directory(name) for name in ("tide", "garden", "shed"))
    bridge.saves(tide, garden, shed)
    steps = (you("look"), agent("t", tide, "look"), agent("g", garden, "t"), agent("s", shed, "g"))
    run = bridge.run(bridge.saved(*steps))["id"]
    bridge.engine.advance()
    assert bridge.tmux.spawned == [] and bridge.step(run, "look")["needs"] == "you"
    assert bridge.press("done", run, "look", text=f"{MARK}: the gate is open")[0] == 200
    bridge.engine.advance()
    first = bridge.step(run, "t")["session"]
    before = bridge.says(run, "t", verb="brief")["before"]
    assert before == [{"title": "Step look", "state": "done", "result": f"{MARK}: the gate is open"}]
    bridge.says(run, "t", verb="sub", text=f"{MARK}: count the boats")
    bridge.says(run, "t", verb="caveat", text=f"{MARK}: the jetty is wet")

    # Its turn ended with nothing said. RETRY waits for the operator to close that session.
    bridge.reports(first["name"], "free")
    bridge.reports(first["name"], "busy")
    bridge.reports(first["name"], "free")
    assert bridge.step(run, "t")["needs"] == "stopped"
    stored = bridge.rows()
    status, reply = bridge.press("retry", run, "t")
    assert (status, reply["code"]) == (422, "session_alive") and "finish it there, or close it first" in reply["error"]
    assert bridge.rows() == stored
    assert bridge.rack.call("POST", f"/kill-session?session={first['name']}")[0].status == 200
    assert bridge.step(run, "t")["needs"] == "gone"
    assert bridge.press("retry", run, "t")[0] == 200
    bridge.engine.advance()
    again = bridge.step(run, "t")
    assert (again["state"], again["attempt"], len(bridge.tmux.spawned)) == ("running", 2, 2)
    assert again["session"]["lineage"] != first["lineage"]
    assert all("--permission-mode auto" in " ".join(argv) for argv in bridge.tmux.spawned)
    brief = bridge.says(run, "t", verb="brief")
    assert brief["attempt"] == 2 and brief["sub_steps"] == [{"n": 1, "text": f"{MARK}: count the boats", "state": "todo"}]
    assert brief["met"] == [{"text": f"{MARK}: the jetty is wet", "again": False}]

    # The operator finished it by hand, and the one after it is not wanted this time.
    assert bridge.press("done", run, "t")[0] == bridge.press("skip", run, "g")[0] == 200
    bridge.engine.advance()
    assert bridge.says(run, "s", verb="brief")["before"] == [{"title": "Step g", "state": "skipped", "result": None}]
    bridge.says(run, "s", verb="done", text="The shed is tidy")
    over = bridge.read(f"run={run}")[1]["run"]
    assert over["state"] == "done" and [step["by"] for step in over["steps"]] == ["operator"] * 3 + ["agent"]
    assert len(bridge.tmux.spawned) == 3


def test_a_retry_is_refused_while_nobody_can_tell_whether_the_session_is_there(bridge):
    run = in_state(bridge, "running")
    before, told = bridge.rows(), len(bridge.told)
    bridge.engine.rack = replace(bridge.engine.rack, sessions=lambda: None)
    status, reply = bridge.press("retry", run, "t")
    assert status == 503 and "code" not in reply and "tmux did not answer" in reply["error"]
    assert bridge.rows() == before and len(bridge.told) == told
    assert bridge.press("skip", run, "t")[0] == 200  # what needs no session is still taken


def test_a_settled_step_wakes_the_engine(bridge, monkeypatch):
    run, woken = in_state(bridge, "running"), []
    monkeypatch.setattr(type(bridge.engine), "wake", lambda _engine: woken.append(True))
    assert bridge.press("retry", run, "t")[0] == bridge.press("done", run, "t")[0] == bridge.press("skip", run, "last")[0] == 200
    assert len(woken) == 3


# ── CLOSE SESSIONS ────────────────────────────────────────────────────────────────────────────────────────────────


def test_close_sessions_closes_as_the_rack_does_and_leaves_what_is_at_work(bridge):
    names = ("tide", "garden", "shed")
    bridge.saves(*map(bridge.directory, names))
    run = bridge.run(bridge.saved(*(agent(name, bridge.directory(name)) for name in names)))["id"]
    bridge.engine.advance()
    sessions = {name: bridge.step(run, name)["session"]["name"] for name in names}
    for name in ("tide", "garden"):
        bridge.reports(sessions[name], "busy")
    bridge.reports(sessions["tide"], "free")  # and of the third, nothing was heard
    status, reply = bridge.act(action="close_sessions", run=run, if_rev=1)
    assert (status, reply["code"]) == (422, "bad_state") and len(bridge.tmux.panes) == 3
    assert bridge.act(action="stop", run=run, if_rev=1)[0] == 200
    stored = bridge.rows()
    status, reply = bridge.act(action="close_sessions", run=run, if_rev=2)
    assert (status, reply) == (200, {"ok": True, "closed": ["tide"], "left": ["garden", "shed"]})
    assert set(bridge.tmux.panes) == {sessions["garden"], sessions["shed"]} and bridge.rows() == stored
    _response, text = bridge.rack.call("GET", "/snapshot")
    rows = {row["session"]: row for row in json.loads(text)["sessions"]}
    assert rows[sessions["tide"]]["live"] is False and "auto_name" not in rows[sessions["tide"]]  # its stores forgot it
    assert rows[sessions["garden"]]["live"] is True and "auto_name" in rows[sessions["garden"]]
    assert bridge.act(action="close_sessions", run=run, if_rev=2)[1]["closed"] == []


def test_close_sessions_never_closes_who_took_over_the_name(bridge):
    tide = bridge.directory("tide")
    bridge.saves(tide)
    run = bridge.run(bridge.saved(agent("t", tide)))["id"]
    bridge.engine.advance()
    name = bridge.step(run, "t")["session"]["name"]
    assert bridge.act(action="stop", run=run, if_rev=1)[0] == 200
    bridge.reports(name, "busy")
    bridge.reports(name, "free")
    ours, looks, sessions = bridge.tmux.panes[name], [], bridge.engine.rack.sessions

    def taken_over_after_the_first_look():
        seen = sessions()
        if not looks:
            bridge.tmux.panes = {"renamed": ours, name: {"id": "another", "purpose": "plan"}}
        looks.append(True)
        return seen

    bridge.engine.rack = replace(bridge.engine.rack, sessions=taken_over_after_the_first_look)
    assert bridge.act(action="close_sessions", run=run, if_rev=2) == (200, {"ok": True, "closed": [], "left": ["t"]})
    assert set(bridge.tmux.panes) == {"renamed", name} and len(looks) == 2


def test_close_sessions_with_no_tmux_to_read_says_so(bridge):
    run = in_state(bridge, "running")
    assert bridge.act(action="stop", run=run, if_rev=1)[0] == 200
    bridge.engine.rack = replace(bridge.engine.rack, sessions=lambda: None)
    status, reply = bridge.act(action="close_sessions", run=run, if_rev=2)
    assert status == 503 and "code" not in reply and "tmux did not answer" in reply["error"]


# ── What a playbook was, and what its runs came to ────────────────────────────────────────────────────────────────


def test_a_delete_waits_for_a_session_at_work_and_tells_the_open_pages(bridge):
    tide = bridge.directory("tide")
    bridge.saves(tide)
    playbook = bridge.saved(agent("t", tide))
    run = bridge.run(playbook)
    bridge.engine.advance()
    session = bridge.step(run["id"], "t")["session"]["name"]
    bridge.reports(session, "busy")
    assert bridge.act(action="stop", run=run["id"], if_rev=1)[0] == 200
    before = bridge.rows()
    status, reply = bridge.act(action="delete", id=playbook, if_rev=1)
    assert (status, reply["code"]) == (422, "session_alive") and "still at work" in reply["error"]
    assert bridge.rows() == before
    bridge.reports(session, "free")
    bridge.told.clear()
    assert bridge.act(action="delete", id=playbook, if_rev=1) == (200, {"ok": True})
    assert bridge.rows() == [] and bridge.told
    assert session in bridge.tmux.panes  # it is left alone


def test_a_delete_with_no_tmux_to_read_deletes_nothing(bridge):
    playbook = bridge.saved(you("a"))
    bridge.engine.rack = replace(bridge.engine.rack, sessions=lambda: None)
    status, reply = bridge.act(action="delete", id=playbook, if_rev=1)
    assert status == 503 and "code" not in reply
    assert bridge.read(f"id={playbook}")[1]["playbook"]["rev"] == 1


def test_an_earlier_version_comes_back_from_the_page_while_a_run_goes_on(bridge):
    playbook = bridge.saved(you("look"), you("list"))
    run = bridge.run(playbook)
    first = run["body"]
    fewer = body_of(you("look"), title=f"{MARK} less")
    assert bridge.act(action="save", id=playbook, if_rev=1, body=fewer)[0] == 200
    told = len(bridge.told)
    status, stale = bridge.act(action="undo", id=playbook, if_rev=1, to=1)
    assert (status, stale["code"], stale["playbook"]["rev"]) == (409, "stale_rev", 2)
    status, reply = bridge.act(action="undo", id=playbook, if_rev=2, to=1)
    assert (status, reply["playbook"]["rev"], reply["playbook"]["body"]) == (200, 3, first)
    assert reply["playbook"]["open_run"] == run["id"] and len(bridge.told) == told  # no run moved
    versions = bridge.read(f"id={playbook}")[1]["versions"]
    assert [(one["rev"], one["by"], one["back_to"]) for one in versions] == [
        (3, "operator", 1),
        (2, "operator", None),
        (1, "operator", None),
    ]
    assert [(one["step"], one["change"]) for one in versions[1]["changes"]["steps"]] == [("list", "removed")]
    assert bridge.read(f"id={playbook}&rev=2")[1]["version"]["body"] == fewer
    assert bridge.read(f"run={run['id']}")[1]["run"]["body"] == first


def test_a_past_run_is_listed_and_read_whole_on_the_body_it_ran(bridge):
    tide = bridge.directory("tide")
    bridge.saves(tide)
    playbook = bridge.saved(agent("t", tide), you("look", "t"))
    run = bridge.run(playbook, note=f"{MARK}: at low tide")
    assert bridge.read(f"runs={playbook}")[1] == {"runs": [], "next_before": None}  # an open run is not a past one
    bridge.engine.advance()
    bridge.says(run["id"], "t", verb="caveat", text=f"{MARK}: the gauge sticks", again=True)
    bridge.says(run["id"], "t", verb="done", text=f"{MARK}: four boats")
    assert bridge.press("skip", run["id"], "look")[0] == 200
    assert bridge.act(action="save", id=playbook, if_rev=1, body=body_of(you("other")))[0] == 200
    (row,) = bridge.read(f"runs={playbook}")[1]["runs"]
    assert (row["id"], row["state"], row["note"]) == (run["id"], "done", f"{MARK}: at low tide")
    assert row["started_at"] <= row["ended_at"]
    assert [(step["step"], step["state"]) for step in row["steps"]] == [("t", "done"), ("look", "skipped")]
    assert row["caveats"] == [{"step": "t", "text": f"{MARK}: the gauge sticks", "again": True}]
    whole = bridge.read(f"run={run['id']}")[1]["run"]
    assert whole["body"] == run["body"] and whole["steps"][0]["result"] == f"{MARK}: four boats"


# ── What a step waits for, and what a page is told ────────────────────────────────────────────────────────────────


def test_tmux_is_asked_once_for_a_reply_and_only_when_a_step_has_a_session(bridge):
    tide, garden = bridge.directory("tide"), bridge.directory("garden")
    bridge.saves(tide, garden)
    run = bridge.run(bridge.saved(agent("t", tide), agent("g", garden), agent("w", tide)))
    asked, sessions = [], bridge.engine.rack.sessions
    bridge.engine.rack = replace(bridge.engine.rack, sessions=lambda: (asked.append(True), sessions())[1])
    assert bridge.read()[0] == bridge.read(f"run={run['id']}")[0] == 200 and asked == []
    bridge.engine.advance()
    asked.clear()
    steps = bridge.read(f"run={run['id']}")[1]["run"]["steps"]
    assert len(asked) == 1 and (steps[2]["needs"], steps[2]["line"]) == ("held", HELD_DIRECTORY)
    row = bridge.read()[1]["runs"][0]
    assert len(asked) == 2 and [step["needs"] for step in row["steps"]] == [None, None, "held"]


def test_a_session_that_is_gone_is_said_and_one_nobody_can_see_is_not(bridge):
    tide = bridge.directory("tide")
    bridge.saves(tide)
    run = bridge.run(bridge.saved(agent("t", tide), you("look")))
    bridge.engine.advance()

    def seen() -> list[tuple]:
        steps = bridge.read(f"run={run['id']}")[1]["run"]["steps"]
        return [(step["needs"], step["session"] and step["session"]["name"]) for step in steps]

    assert seen() == [(None, "vc-1"), ("you", None)]
    bridge.engine.rack = replace(bridge.engine.rack, sessions=lambda: None)
    assert seen() == [(None, None), ("you", None)]
    bridge.engine.rack = replace(bridge.engine.rack, sessions=dict)
    assert seen() == [("gone", None), ("you", None)]


def test_run_and_stop_wake_the_engine_and_tell_an_open_page_without_the_runs_text(bridge, monkeypatch):
    woken = []
    monkeypatch.setattr(type(bridge.engine), "wake", lambda _engine: woken.append(True))
    tide = bridge.directory("tide")
    bridge.saves(tide)
    playbook = bridge.saved(agent("t", tide, instruction=f"{MARK}: count the boats"))
    assert (woken, bridge.told) == ([], [])  # a save is no change of a run
    conn = HTTPConnection("127.0.0.1", bridge.rack.port, timeout=5)
    conn.request("GET", "/events", headers={"Origin": PAGE})
    events = conn.getresponse()

    def next_snapshot() -> str:
        while events.readline().strip() != b"event: snapshot":
            pass
        return events.readline().decode()

    next_snapshot()  # the one every page gets at once
    run = bridge.run(playbook, note=f"{MARK}: at low tide")
    assert MARK not in next_snapshot() and (len(woken), len(bridge.told)) == (1, 1)
    assert bridge.act(action="stop", run=run["id"], if_rev=1)[0] == 200
    assert MARK not in next_snapshot() and (len(woken), len(bridge.told)) == (2, 2)
    conn.close()


def test_every_change_of_what_the_board_reads_is_hinted_once_it_is_stored(bridge, monkeypatch):
    monkeypatch.setattr(type(bridge.engine), "_tell_of_sessions", lambda _engine, _rows: None)  # the next test's
    tide = bridge.directory("tide")
    bridge.saves(tide)

    def hints(does):
        """What `does` answers. Whatever it stored is in the store at the last hint, and nothing is hinted before a write."""
        before = bridge.rows()
        bridge.hinted.clear()
        said = does()
        assert bridge.rows() != before and bridge.hinted and bridge.hinted[-1] == bridge.rows()
        assert before not in bridge.hinted
        return said

    def acts(**action):
        status, reply = hints(lambda: bridge.act(**action))
        assert status == 200, reply
        return reply

    def drafts(*steps: dict) -> str:
        said = {"if_rev": bridge.read(f"id={playbook}")[1]["playbook"]["rev"], "id": playbook, "body": body_of(*steps)}
        pane = {"X-VC-Pane": PANE_OF["rs-dev-a"]}
        status, reply = hints(lambda: bridge.ask("POST", wire.PLAYBOOK_DRAFT_ROUTE, said, headers=pane))
        assert status == 200, reply
        return reply["draft"]

    first = body_of(agent("t", tide), you("a"), you("b"))
    playbook = acts(action="save", if_rev=0, body=first)["playbook"]["id"]
    run = acts(action="run", id=playbook, if_rev=1)["run"]["id"]
    hints(bridge.engine.advance)  # the engine starts what can start
    acts(action="save", id=playbook, if_rev=1, body={**first, "title": "Other"})
    acts(action="undo", id=playbook, if_rev=2, to=1)
    acts(action="discard", draft=drafts(you("a")))
    acts(action="accept", draft=drafts(agent("t", tide), you("a"), you("b"), you("c")), if_rev=3)
    for action, step in (("done", "a"), ("skip", "b")):
        acts(action=action, run=run, step=step, if_rev=bridge.step(run, step)["rev"])
    acts(action="stop", run=run, if_rev=bridge.read(f"run={run}")[1]["run"]["rev"])
    acts(action="archive", id=playbook, if_rev=4)
    bridge.tmux.panes.clear()  # its session is gone, so it may be deleted
    acts(action="delete", id=playbook, if_rev=4)

    bridge.hinted.clear()
    assert bridge.act(action="stop", run=run, if_rev=1)[0] >= 400 and bridge.read()[0] == 200
    assert bridge.hinted == []  # a refusal and a read change nothing


def test_only_the_sessions_that_the_board_shows_are_hinted(bridge):
    tide = bridge.directory("tide")
    bridge.saves(tide)
    run = bridge.run(bridge.saved(agent("t", tide)))["id"]
    bridge.engine.advance()
    name = bridge.step(run, "t")["session"]["name"]

    def hinted(change) -> bool:
        """Was the board told of `change` by the time that a frame of the rack holds it?"""
        bridge.hinted.clear()
        change()
        assert bridge.rack.call("GET", "/snapshot")[0].status == 200
        return bool(bridge.hinted)

    assert hinted(lambda: bridge.reports(name, "busy"))
    for state in ("busy", "attention", "free") * 3:
        assert not hinted(lambda state=state: bridge.reports("rs-dev-a", state)), "another session's hook is no news to the board"
    assert hinted(lambda: bridge.reports(name, "attention")) and bridge.step(run, "t")["needs"] == "asks"
    # A new name, a chat about a playbook that came, and a session that is gone.
    panes = bridge.tmux.panes
    assert hinted(lambda: panes.update(renamed=panes.pop(name)))
    assert hinted(lambda: panes.update(chat={"id": LINEAGES["rs-dev-a"], "purpose": "describe"}))
    assert hinted(lambda: panes.pop("renamed")) and not hinted(lambda: None)


# ── What is refused, and what fails ───────────────────────────────────────────────────────────────────────────────


def test_what_does_not_parse_is_refused_by_its_place_and_never_quoted(bridge):
    for action in (
        {"action": MARK},
        {"action": "save", "if_rev": 0, "body": {**body_of(), "title": f"{MARK}\n"}},
        {"action": "run", "id": "P-0000dead", "if_rev": 1, "session": MARK},
        {},
    ):
        status, reply = bridge.act(**action)
        assert (status, reply["code"]) == (400, "invalid") and reply["error"].startswith("action") and MARK not in reply["error"]
    for query in (f"id={MARK}", "show=all", "id=P-0000dead&id=P-0000dead", "limit=2"):
        status, reply = bridge.read(query)
        assert (status, reply["code"]) == (400, "invalid") and MARK not in reply["error"]
    too_long = {**OPERATOR, "Content-Length": str(wire.PLAYBOOK_POST_MAX_BYTES + 1)}
    assert bridge.ask("POST", ACTION, raw="{}", headers=too_long)[0] == 400


def test_a_store_that_fails_says_that_nobody_knows(bridge, monkeypatch):
    def fails(*_asked):
        raise sqlite3.OperationalError(f"{MARK} is locked")

    monkeypatch.setattr(PlaybookStore, "listing", fails)
    monkeypatch.setattr(PlaybookStore, "start_run", fails)
    for status, reply in (bridge.read(), bridge.act(action="run", id="P-0000dead", if_rev=1)):
        assert status == 500 and "code" not in reply and MARK not in reply["error"]


def test_observed_task_progress_stays_live_and_never_delivers_a_step(bridge):
    tide = bridge.directory("tide")
    bridge.saves(tide)
    run = bridge.run(bridge.saved(agent("t", tide), you("look", "t")))["id"]
    bridge.engine.advance()
    step = bridge.step(run, "t")
    name = step["session"]["name"]
    assert "observed_tasks" not in step
    for event, count in (("TaskCreated", 0), ("TaskCompleted", 1)):
        response, _ = bridge.rack.call(
            "POST", f"/hook?session={name}&event={event}", {"task_id": "1", "task_subject": "private task"}
        )
        assert response.status == 200
        seen = bridge.step(run, "t")
        assert seen.pop("observed_tasks") == {"done": count, "total": 1}
        assert (seen["rev"], seen["state"], seen["sub_steps"]) == (step["rev"], "running", [])
        assert "private task" not in json.dumps(seen)
    assert bridge.step(run, "look")["state"] == "waiting"
    assert bridge.press("done", run, "t")[0] == 200
    assert "observed_tasks" not in bridge.step(run, "t")
