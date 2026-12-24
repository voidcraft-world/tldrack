"""`/playbooks` over real HTTP: the wire's exchange replayed through the routes, who may ask, the switch, one RUN of two
presses, and what an open page is told.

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
from tldrack.playbooks import routes, wire
from tldrack.playbooks.engine import HELD_DIRECTORY, LiveSession
from tldrack.playbooks.skills import Skills
from tldrack.playbooks.store import PlaybookStore
from tldrack.session_names import SessionNameStore

from test_memory_routes import EVIL, PANE_OF, build_rack, live_rows
from test_playbook_engine import Tmux
from test_playbook_store import NOT_HERE, Replay, agent, body_of, you
from test_playbook_store import Rack as Rows
from test_playbook_wire import EXCHANGE, SCENARIOS

PAGE = "http://127.0.0.1:7791"
OPERATOR = {"Origin": PAGE, SECRET_HEADER: "s" * 43}
ACTION = wire.PLAYBOOKS_ACTION_ROUTE
#: What the page can do so far. The rest of the wire's actions wait for what carries them out.
SERVED = ("save", "archive", "run", "stop")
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

    def rows(self) -> list[tuple]:
        return Rows(self.root).rows()


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    tmux = Tmux()
    monkeypatch.setattr(subprocess, "run", tmux.run)
    monkeypatch.setattr(main_module, "read_tmux_sessions", tmux.sessions)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    names = SessionNameStore(tmp_path / "names.json")
    rack, httpd = build_rack(tmp_path, monkeypatch, start_dir=str(tmp_path), auto_names=names)
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: {**live_rows(tmp_path), **tmux.sessions()})
    yield Bridge(tmp_path, rack, tmux)
    httpd.shutdown()
    httpd.server_close()


# ── The wire's exchange, replayed through the routes ──────────────────────────────────────────────────────────────


class Routed(Replay):
    """The store's replay, where every read, and each action the page has, goes over HTTP. What a step waits for comes from
    the engine, of the sessions the exchange says are there."""

    DOING = {"working": "busy", "idle": "free", "asks": "attention"}

    def __init__(self, bridge: Bridge) -> None:
        super().__init__(Rows(bridge.root), reopened=False)
        self.bridge = bridge
        bridge.engine.store = self.store
        bridge.engine.rack = replace(bridge.engine.rack, sessions=self.sessions)
        paths.config_file("launch-directories.json").parent.mkdir(parents=True, exist_ok=True)
        saved = EXCHANGE["world"]["directories"]
        paths.config_file("launch-directories.json").write_text(
            json.dumps({"directories": saved, "default_path": saved[0]["path"]})
        )

    def sessions(self) -> dict[str, LiveSession]:
        def state(lineage: str, doing: str) -> str:
            return "attention" if lineage in self.questions else self.DOING[doing]

        return {at: LiveSession(one["name"], state(at, one["doing"]), prompted=True) for at, one in self.live.items()}

    def answer(self, step: dict) -> tuple[int, dict | None]:
        self.bridge.engine._holds = dict(self.holds)
        self.bridge.switch(not step.get("off", False))
        if "read" in step:
            return self.bridge.read(step["read"])
        if "skills" in step:
            return self.bridge.ask("GET", f"{wire.PLAYBOOKS_SKILLS_ROUTE}?{step['skills']}")
        if step.get("act", {}).get("action") in SERVED:
            pane = {"X-VC-Pane": next(iter(PANE_OF.values()))}  # a session is no operator, whatever its pane says
            return self.bridge.act(OPERATOR if step["as"] == "operator" else {"Origin": PAGE, **pane}, **step["act"])
        return super().answer(step)


def as_far_as_here(reply: dict) -> dict:
    """An expected reply without what no route can say yet: the words of a question, and what a run learned."""
    reply = copy.deepcopy(reply)
    if isinstance(reply.get("run"), dict):
        reply["run"]["learned"] = []
        for step in reply["run"]["steps"]:
            step["line"] = None if step["needs"] == "asks" else step["line"]
    return reply


def invented_skills(directory: str, *_where) -> Skills:
    rows = EXCHANGE["world"]["skills"].get(directory, [])
    return Skills(rows, frozenset(row["name"] for row in rows))


@pytest.mark.parametrize("name", [name for name in SCENARIOS if name not in NOT_HERE - {"The skills of a directory"}])
def test_the_wire_exchange_replays_through_the_routes(bridge, name, monkeypatch):
    """Status for status and field for field, but for a refusal's wording."""
    monkeypatch.setattr(routes, "skills_of", invented_skills)
    replay = Routed(bridge)
    for step in SCENARIOS[name]:
        replay.rack.clock.now = step["at"]
        status, reply = replay.answer(step)
        if not {"read", "skills"} & step.keys() and step.get("act", {}).get("action") not in SERVED:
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
            {"action": "save", "if_rev": 0, "body": body_of(you("a"))},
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
    assert not set(SERVED) & set(getattr(group, "commands", {}))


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
    for action in ({"action": "run"}, {"action": "archive"}, {"action": "save", "body": body_of(you("c"))}):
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


# ── What is refused, and what fails ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", [name for name, one in EXCHANGE["requests"].items() if one.get("action", "save") not in SERVED])
def test_an_action_nobody_carries_out_yet_is_refused_and_stores_nothing(bridge, name):
    before = bridge.rows()
    status, reply = bridge.act(**EXCHANGE["requests"][name])
    assert (status, reply["ok"], reply["code"]) == (400, False, "invalid") and bridge.rows() == before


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
