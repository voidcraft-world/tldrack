"""`/fixes` over real HTTP: the wire's exchange replayed through the routes, who may ask, the switch, what wakes the engine, and
one job from the operator's press to a problem that waits with its fix, its agent's half through `tldrack fix`.

The bridge is `test_memory_routes.py`'s. Its engine has no thread here, so a pass is the test's own `advance()`. No agent is
started and no model is called: the worktree plugin is a stand-in whose session is there at once. The store's rules are
`test_fixes_store.py`'s, the engine's `test_fixes_engine.py`'s, and the words of a brief `test_fixes_brief.py`'s.
"""

from __future__ import annotations

import copy
import json
import os
import sqlite3
import subprocess
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from test_finding_routes import OPERATOR, PAGE, decide, repeat, report
from test_fixes_store import BOX, EXCHANGE, HEAD, PULL, Replay, everything
from test_memory_routes import EVIL, PANE_OF, PANES, build_rack

from tldrack import main as main_module
from tldrack.closed_sessions import ClosedSessionStore
from tldrack.decision_secret import SECRET_HEADER
from tldrack.features import LEAD_LESSONS, SHARED_MEMORY
from tldrack.findings import (
    FINDING_REPEATS_MAX,
    FindingObserver,
    FindingProducer,
    FindingStore,
    compact_json,
    submission_request,
)
from tldrack.fixes import cli, wire
from tldrack.fixes import worktrees as fix_worktrees
from tldrack.fixes.engine import FIRST_LINE
from tldrack.fixes.finish import REPAIR_LINES
from tldrack.fixes.finishes import FixFinishes
from tldrack.fixes.requests import fix_action, fix_read, fix_verb
from tldrack.fixes.service import NO_STORE, NO_TMUX
from tldrack.fixes.store import FixRefused
from tldrack.fixes.worktrees import session_name
from tldrack.lead.merge import run_gh
from tldrack.lead.subscription import SubscriptionGate
from tldrack.lessons.service import LessonService
from tldrack.profiles import ProfileRegistry
from tldrack.session_engine import LiveSession
from tldrack.session_records import SessionRecordStore
from tldrack.main import StatusStore
from tldrack.snapshot import PaneSessionCache

TIDE = "tide-table-4567cdef"
#: In every text of a report that a test writes, and in nothing else.
MARK = "quagga"
#: What the double's GitHub says that pull request 12 landed as.
COMMIT = f"https://github.com/sample-org/recipe-box/commit/{12:040x}"
READS = ("/fixes", "/fixes/counts", f"/fixes?checks={BOX}", "/fixes?subjects=f-000000000001", "/fixes?suggest=f-000000000001")
SOURCES = {"rs-dev-a": "recipe-box", "rs-dev-b": "tide-table", "rs-dev-c": "garden-map"}


class Plugin:
    """The worktree plugin: two repositories, and a create that is a session in tmux at once."""

    def __init__(self, root: Path, live: dict[str, dict]) -> None:
        self.root, self.live, self.made = root, live, []
        for name in SOURCES.values():
            (root / name / ".git").mkdir(parents=True)

    def handle_get(self, _subpath: str, _query: dict) -> tuple[int, dict]:
        rows = [
            {"key": key, "path": str(self.root / name), "worktree_root": str(self.root / "trees" / name), "base": "main"}
            for key, name in ((BOX, "recipe-box"), (TIDE, "tide-table"))
        ]
        return 200, {"repos": rows}

    def create_session(self, body: dict, lineage: dict) -> tuple[int, dict]:
        self.made.append((body, lineage))
        self.live[session_name(body["branch"])] = {"title": None, "attached": False, "cwd": "/", "lineage": lineage}
        return 202, {"created": True}

    def create_status(self, _repo: str, _branch: str) -> None:
        return None

    def pull_request_view(self, _path: str) -> None:
        return None


class Fixes:
    """The bridge on its port, its tmux, the operator's page and the agents' panes."""

    def __init__(self, rack, live: dict[str, dict], plugin: Plugin, panes: PaneSessionCache) -> None:
        self.rack, self.live, self.plugin, self.panes, self.engine = rack, live, plugin, panes, rack.handler.fixes
        self.woken: list[str] = []
        self.finisher = rack.handler.finisher
        self.engine.wake = lambda: self.woken.append("engine")
        self.finisher.wake = lambda: self.woken.append("finisher")
        self.engine.rack = replace(self.engine.rack, changed=lambda: self.woken.append("pages"))

    @property
    def store(self):
        return self.engine.store

    def ask(self, method: str, path: str, body: object = None, **more) -> tuple[int, dict]:
        response, text = self.rack.call(method, path, body, **more)
        assert response.getheader("Cache-Control") == "no-store", path
        return response.status, json.loads(text)

    def act(self, **action) -> tuple[int, dict]:
        return self.ask("POST", wire.FIXES_ACTION_ROUTE, action, headers=OPERATOR)

    def verb(self, session: str | None, **verb) -> tuple[int, dict]:
        return self.ask("POST", wire.FIX_SESSION_ROUTE, verb, pane=pane_of(session) if session else None)

    def read(self, query: str = "") -> dict:
        status, reply = self.ask("GET", f"/fixes?{query}" if query else "/fixes")
        assert status == 200, reply
        return reply

    def reported(self, submission: str = "sub-label-01", session: str = "rs-dev-a", **changes) -> str:
        status, reply = self.ask("POST", "/findings", report(submission, **changes), pane=PANE_OF[session])
        assert status == 200, reply
        return reply["id"]

    def decided(self, body: dict) -> None:
        status, reply = self.ask("POST", "/findings/action", body, headers=OPERATOR)
        assert status == 200, reply

    def finding(self, finding: str) -> dict:
        return self.ask("GET", f"/findings?id={finding}")[1]

    def pressed(self, *findings: str, press: str = "press-000001") -> list[str]:
        subjects = [
            {"id": one, "if_rev": self.finding(one)["finding"]["rev"], "repository": self.suggested(one) or BOX}
            for one in findings
        ]
        status, reply = self.act(action="start", press=press, subjects=subjects)
        assert status == 200 and {one["outcome"] for one in reply["subjects"]} == {"queued"}, reply
        return [one["job"]["id"] for one in reply["subjects"]]

    def working(self, finding: str) -> tuple[str, str]:
        """A job on this finding whose session is there: both names."""
        (job,) = self.pressed(finding)
        self.engine.advance()
        return job, session_name(job)

    def suggested(self, finding: str) -> str | None:
        return self.read(f"suggest={finding}")["suggested"][0]["repository"]

    def says(self, session: str | None, *args: str, stdin: str | None = None):
        env = {"TLDRACK_STATUS_PORT": str(self.rack.port), "TMUX_PANE": pane_of(session) if session else None}
        return CliRunner().invoke(cli.fix, list(args), env=env, input=stdin)


def no_github(argv: list[str], _seconds: float = 0) -> tuple[int, str]:
    """`gh` that can read one thing: the commit of a pull request."""
    if argv[1:3] != ["pr", "view"]:
        return 1, "no such answer in this test"
    return 0, json.dumps({"number": int(argv[3]), "state": "OPEN", "headRefOid": HEAD})


def pane_of(session: str) -> str:
    """The pane of a session, one that a test's engine started included."""
    if session not in PANE_OF:
        return next((pane for pane, name in PANES.items() if name == session), "%99")
    return PANE_OF[session]


@pytest.fixture
def build(tmp_path, monkeypatch) -> Iterator:
    servers = []
    monkeypatch.setattr(fix_worktrees, "fetched_tip", lambda *_asked: "a" * 40)
    monkeypatch.setattr(SubscriptionGate, "refusal", lambda _gate, _profile: None)
    monkeypatch.setattr(ProfileRegistry, "permission_refusal", lambda *_asked: None)

    def make(github=no_github, **parts) -> Fixes:
        monkeypatch.setattr(main_module, "run_gh", github)
        panes = PaneSessionCache(read=lambda: dict(PANES))
        rack, httpd = build_rack(tmp_path, monkeypatch, pane_sessions=panes, **parts)
        servers.append(httpd)
        live: dict[str, dict] = {}
        plugin = Plugin(tmp_path, live)
        for name, directory in SOURCES.items():
            cwd, lineage = str(tmp_path / directory), {"id": EXCHANGE["sessions"][name]["lineage"]}
            live[name] = {"title": None, "attached": False, "cwd": cwd, "lineage": lineage}
        monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
        monkeypatch.setattr(main_module, "read_tmux_sessions", lambda: copy.deepcopy(live))
        monkeypatch.setattr(rack.handler.lead, "role_of", lambda _session: None)
        rack.handler.plugins = {"worktree": plugin}
        return Fixes(rack, live, plugin, panes)

    yield make
    for httpd in servers:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
def fixes(build, monkeypatch) -> Fixes:
    made = build()
    create = made.plugin.create_session

    def in_a_pane(body: dict, lineage: dict) -> tuple[int, dict]:
        monkeypatch.setitem(PANES, f"%{20 + len(made.plugin.made)}", session_name(body["branch"]))
        made.panes.invalidate()  # the map is read again at most twice a second
        return create(body, lineage)

    made.plugin.create_session = in_a_pane
    return made


# ── The wire's exchange, replayed over HTTP ──────────────────────────────────────────────────────────────────────


class OverHttp(Replay):
    """The store's replay, with every request of the exchange sent to the bridge. What the bridge does by itself (a claim, a
    session that comes or goes) stays the test's."""

    def __init__(self, path: Path, fixes: Fixes, monkeypatch) -> None:
        self.bridge, self.speaking = fixes, None
        for number, (key, session) in enumerate(EXCHANGE["sessions"].items()):
            if key.startswith("fixer"):
                monkeypatch.setitem(PANES, f"%{50 + number}", session["name"])
        self.panes = {key: f"%{50 + number}" for number, key in enumerate(EXCHANGE["sessions"])}
        monkeypatch.setattr(LessonService, "_start", lambda _service, _job: None)  # no run is read: `settle` ends it
        fixes.rack.switches.save({"set": {LEAD_LESSONS: True}})
        on_github = {"slug": lambda _key: "sample-org/recipe-box", "landed": lambda _link: "landed"}
        fixes.finisher.rack = replace(fixes.finisher.rack, **on_github)  # every commit of the exchange has landed
        super().__init__(path)

    def open(self) -> None:
        super().open()
        engine = self.bridge.engine
        engine.store = replace(self.store, lessons_on=lambda: self.bridge.rack.switches.on(LEAD_LESSONS))
        self.bridge.finisher.finishes = FixFinishes(engine.store)
        self.bridge.rack.handler.lessons.store = self.lessons
        engine.rack = replace(engine.rack, sessions=self.sessions, close=lambda _name, still: (200, {"killed": still()}))

    def sessions(self) -> dict[str, LiveSession] | None:
        if self.speaking is None and None in self.now.values():
            return None
        names = {session["lineage"]: session["name"] for session in EXCHANGE["sessions"].values()}
        there = {lineage: one._replace(name=names[lineage]) for lineage, one in (self.live(None) or {}).items()}
        return there | ({self.speaking["lineage"]: LiveSession(self.speaking["name"], "busy")} if self.speaking else {})

    def step(self, step: dict) -> tuple[int, dict] | None:
        self.clock.now, who = step["at"], step.get("as", "")
        self.bridge.rack.switches.save({"set": {SHARED_MEMORY: not step.get("off")}})
        if "act" in step:
            return self.bridge.ask("POST", "/fixes/action", step["act"], headers=OPERATOR if who == "operator" else None)
        if "verb" in step:
            self.speaking = EXCHANGE["sessions"][who] if who.startswith("fixer") else None
            try:
                return self.bridge.ask("POST", "/fixes/session", step["verb"], pane=PANE_OF.get(who) or self.panes[who])
            finally:
                self.speaking = None
        if "read" in step or "count" in step:
            route, query = ("/fixes", step["read"]) if "read" in step else ("/fixes/counts", step["count"])
            return self.bridge.ask("GET", f"{route}?{query}" if query else route)
        if "lessons" in step:
            self.bridge.rack.switches.save({"set": {LEAD_LESSONS: step["lessons"] == "on"}})
            return None
        answer = super().step(step)
        if "claim" in step and answer[1]["job"] is not None:
            self.now[self.next_lineage] = None  # nobody knows of it until it came
        return answer

    def lesson(self, step: dict, who: str | None) -> tuple[int, dict] | None:
        if "act" in step:
            headers = OPERATOR if who == "operator" else {"Origin": PAGE}
            return self.bridge.ask("POST", "/lessons/action", step["act"], headers=headers)
        if "read" in step:
            return self.bridge.ask("GET", f"/lessons?{step['read']}")
        return super().lesson(step, who)


@pytest.mark.parametrize("scenario", EXCHANGE["scenarios"], ids=lambda one: one["name"])
def test_the_wire_exchange_replays_over_http(fixes, tmp_path, monkeypatch, scenario):
    """Every status and every reply, field for field, but for a refusal's wording."""
    replay = OverHttp(tmp_path / "rack.sqlite", fixes, monkeypatch)
    for step in scenario["steps"]:
        answer = replay.step(step)
        if "reply" not in step:
            assert answer is None, step["note"]
            continue
        (status, reply), expected = answer, {name: value for name, value in step["reply"].items() if name != "error"}
        assert (reply.pop("error", None) is None) == (status == 200), step["note"]
        assert (status, reply) == (step["status"], expected), step["note"]


OWN = [bad for bad in EXCHANGE["invalid"] if "landed" not in bad]


@pytest.mark.parametrize("bad", OWN, ids=lambda bad: f"{bad['why']} {'read' if 'read' in bad else ''}")
def test_a_request_that_the_wire_refuses_stores_nothing(fixes, tmp_path, bad):
    fixes.working(fixes.reported())
    before = everything(tmp_path / "rack.sqlite")
    if "act" in bad:
        status, reply = fixes.act(**bad["act"])
    elif "verb" in bad:
        status, reply = fixes.verb(next(iter(fixes.live)), **bad["verb"])
    else:
        status, reply = fixes.ask("GET", f"/fixes?{bad['read']}")
    assert (status, reply["code"]) == (400, "invalid") and len(reply["error"]) <= 500
    assert everything(tmp_path / "rack.sqlite") == before


@pytest.mark.parametrize(
    ("parse", "said"),
    [
        (fix_action, None),
        (fix_action, []),
        (fix_action, {"action": "start", "press": "press-000001", "subjects": [None]}),
        (fix_action, {"action": "start", "press": "press-000001", "subjects": "f-000000000001"}),
        (fix_action, {"action": "limit", "limit": True}),
        (fix_action, {"action": "close_sessions", "jobs": [["FIX-00000001"]]}),
        (fix_verb, {"verb": "cannot", "reason": "\ud800"}),
        (fix_verb, {"verb": "cannot", "reason": "é" * 1025}),
        (fix_read, "subjects=" + ",".join(f"f-{n:012d}" for n in range(101))),
        (fix_read, "subject=zebra"),
        (fix_read, "limit=5&limit=6"),
        (fix_read, "before=x"),
    ],
)
def test_no_parser_takes_what_is_not_of_the_wire(parse, said):
    with pytest.raises(FixRefused) as refused:
        parse(said)
    assert refused.value.code == "invalid" and "zebra" not in refused.value.message


def test_the_counts_take_no_parameter(fixes):
    status, reply = fixes.ask("GET", "/fixes/counts?subject=f-000000000001")
    assert (status, reply["code"]) == (400, "invalid")


# ── Who may ask ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_only_the_operators_page_presses(fixes, tmp_path):
    finding = fixes.reported()
    start = {
        "action": "start",
        "press": "press-000001",
        "subjects": [{"id": finding, "if_rev": 1, "repository": BOX}],
    }
    before = everything(tmp_path / "rack.sqlite")
    for headers in ({}, {"Origin": PAGE}, {"Origin": PAGE, SECRET_HEADER: "x" * 43}, {SECRET_HEADER: OPERATOR[SECRET_HEADER]}):
        finishes = ({"action": "finish", "job": "FIX-00000001", "on": True}, {"action": "finish_off"}, {**start, "finish": True})
        for body in (start, {"action": "stop_queued"}, {"action": "limit", "limit": 6}, *finishes):
            status, reply = fixes.ask("POST", "/fixes/action", body, headers=headers, pane=PANE_OF["rs-dev-a"])
            assert (status, reply["code"]) == (403, "not_operator")
    assert everything(tmp_path / "rack.sqlite") == before and fixes.woken == []


def test_no_other_site_reaches_a_route(fixes):
    for path in READS:
        for headers in (EVIL, {"Sec-Fetch-Site": "cross-site"}):
            assert fixes.rack.call("GET", path, headers=headers)[0].status == 403, path
    for path in ("/fixes/action", "/fixes/session"):
        assert fixes.rack.call("POST", path, {}, headers={**OPERATOR, **EVIL})[0].status == 403, path
    preflight, _text = fixes.rack.call("OPTIONS", "/fixes/action", headers={"Origin": PAGE})
    assert SECRET_HEADER in preflight.getheader("Access-Control-Allow-Headers")


def test_a_pane_without_a_job_gets_nothing(fixes):
    _job, session = fixes.working(fixes.reported())
    assert fixes.verb(session, verb="brief")[0] == 200
    for other in ("rs-dev-a", None, "nobody"):
        for verb in ({"verb": "brief"}, {"verb": "ready", "pr": PULL}, {"verb": "cannot", "reason": "No"}):
            status, reply = fixes.verb(other, **verb)
            assert (status, reply["code"]) == (403, "no_job") and MARK not in json.dumps(reply)
    # A session of another purpose that wears the job's name is not its session.
    fixes.live[session]["lineage"] = {"id": "0" * 8 + "-0000-4000-8000-000000000000", "purpose": "fix"}
    assert fixes.verb(session, verb="brief")[1]["code"] == "no_job"


def test_a_tmux_that_cannot_be_read_takes_nobodys_job_away(fixes, monkeypatch):
    job, session = fixes.working(fixes.reported())
    monkeypatch.setattr(main_module, "read_tmux_sessions", lambda: None)
    assert fixes.verb(session, verb="ready", pr=PULL) == (503, {"ok": False, "error": NO_TMUX})
    assert fixes.read(f"subject={fixes.store.jobs([job])[job]['subject']}")["jobs"][0]["session"]["now"] is None


def test_off_with_shared_memory_every_route_refuses_and_nothing_is_stored(fixes, tmp_path):
    fixes.reported()
    before = everything(tmp_path / "rack.sqlite")
    fixes.rack.switches.save({"set": {SHARED_MEMORY: False}})
    said = [fixes.ask("GET", path) for path in READS]
    said += [fixes.act(action="limit", limit=2), fixes.verb("rs-dev-a", verb="brief")]
    assert {(status, reply["code"], reply["feature"]) for status, reply in said} == {(503, "off", SHARED_MEMORY)}
    assert everything(tmp_path / "rack.sqlite") == before
    assert "only the operator switches it on" in fixes.says("rs-dev-a", "brief").stderr


def test_a_store_that_cannot_be_used_is_not_told_as_a_no(fixes, monkeypatch):
    _job, session = fixes.working(fixes.reported())

    def broken(*_asked, **_more):
        raise sqlite3.OperationalError(f"disk {MARK}")

    for name in ("counts", "ready", "cannot"):
        monkeypatch.setattr(type(fixes.store), name, broken)
    assert fixes.ask("GET", "/fixes/counts") == (500, {"ok": False, "error": NO_STORE})
    for args in (("ready", "--pr", PULL), ("cannot", "It is slow")):
        lost = fixes.says(session, *args)
        assert lost.exit_code == 1 and cli.AGAIN in lost.stderr and lost.stdout == ""


# ── What a press does ────────────────────────────────────────────────────────────────────────────────────────────


def test_whatever_makes_room_or_work_wakes_the_engine_and_a_read_does_not(fixes):
    one, two = fixes.reported("sub-label-01"), fixes.reported("sub-label-02")

    def woken(call) -> list[str]:
        fixes.woken.clear()
        call()
        return fixes.woken

    both = ["engine", "finisher", "pages"]
    jobs: list[str] = []
    assert woken(lambda: jobs.extend(fixes.pressed(one, two))) == both
    fixes.engine.advance()
    sessions = [session_name(job) for job in jobs]
    assert woken(lambda: fixes.act(action="limit", limit=2)) == both
    assert woken(lambda: fixes.act(action="start_now", job=jobs[0])) == both
    assert woken(lambda: fixes.act(action="stop_queued")) == both
    assert woken(lambda: fixes.verb(sessions[0], verb="ready", pr=PULL)) == both
    assert woken(lambda: fixes.verb(sessions[1], verb="cannot", reason="It is on purpose")) == both
    assert woken(lambda: fixes.verb(sessions[0], verb="ready", pr=PULL)) == ["finisher"]  # said before, of another commit
    assert woken(lambda: fixes.act(action="finish", job=jobs[0], on=True)) == both
    assert woken(lambda: fixes.act(action="finish_off")) == both
    assert woken(lambda: fixes.act(action="stop", job=jobs[0])) == both
    assert woken(lambda: [fixes.ask("GET", path) for path in READS]) == []
    assert woken(lambda: fixes.act(action="stop", job=jobs[1])) == []  # refused


def test_a_press_names_a_repository_that_is_served_now(fixes):
    subject = {"id": fixes.reported(), "if_rev": 1, "repository": "garden-map-89ab0123"}
    for plugins in (fixes.rack.handler.plugins, {}):
        fixes.rack.handler.plugins = plugins
        status, reply = fixes.act(action="start", press="press-000001", subjects=[subject])
        assert (status, reply["subjects"][0]["outcome"]) == (200, "unknown_repository")
    assert fixes.read("suggest=" + subject["id"]) == {
        "suggested": [{"subject": subject["id"], "repository": None}],
        "repositories": [],
        "finish": True,
    }


def test_close_sessions_closes_what_is_over_and_idle(fixes, monkeypatch):
    job, session = fixes.working(fixes.reported())
    fixes.verb(session, verb="cannot", reason="It is on purpose")
    assert fixes.act(action="close_sessions", jobs=[job]) == (200, {"ok": True, "closed": [], "left": [job]})  # not known idle
    monkeypatch.setattr(fixes.engine, "close_sessions", lambda ids: {"closed": list(ids), "left": []})
    assert fixes.act(action="close_sessions", jobs=[job])[1]["closed"] == [job]


# ── From a press to a problem that waits with its fix ────────────────────────────────────────────────────────────


def test_a_press_ends_in_a_problem_that_waits_with_its_fix(fixes):
    finding = fixes.reported()
    _job, session = fixes.working(finding)
    assert "`tldrack fix brief`" in FIRST_LINE and main_module.main.commands["fix"] is cli.fix
    read = fixes.says(session, "brief")
    assert read.exit_code == 0 and "> Renaming a board drops its label" in read.stdout
    done = fixes.says(session, "ready", "--pr", f"{PULL}/files")
    assert done.exit_code == 0 and done.stdout.startswith(f"ready: {PULL}\n")
    detail = fixes.finding(finding)
    assert detail["finding"]["state"] == "open" and detail["finding"]["fix"]["ref"] == PULL
    assert fixes.ask("GET", "/findings/counts")[1]["problems"]["fix_waits"] == 1
    again = fixes.says(session, "ready", "--pr", PULL)
    assert again.exit_code == 0 and again.stdout.startswith("ready already")
    assert fixes.finding(finding) == detail
    assert [entry["kind"] for entry in detail["history"]] == ["claimed", "captured"]


@pytest.fixture
def doubled(build, tmp_path, monkeypatch) -> Iterator[Fixes]:
    """The bridge on the GitHub of `scripts/review_double.py`, with the one merge it takes and the ✅ it draws."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    import review_double

    for name, value in review_double.double_workers(tmp_path, {"PATH": os.environ["PATH"]}).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(StatusStore, "begin_open_work", StatusStore.begin_open_work)  # so that it is put back
    review_double.draw_checkmarks(StatusStore, tmp_path / "checkmark")
    made = build(run_gh)
    shop = tmp_path / "recipe-box"
    (shop / ".git").rmdir()
    for argv in (
        ["init", "-q", "-b", "main"],
        ["-c", "user.name=a", "-c", "user.email=a@example.org", "commit", "-q", "--allow-empty", "-m", "Start"],
        ["clone", "-q", "--bare", str(shop), str(tmp_path / "origin.git")],
        ["remote", "add", "origin", "git@github.com:sample-org/recipe-box.git"],
        ["config", "core.sshCommand", str(tmp_path / "review-double" / "bin" / "ssh")],
    ):
        subprocess.run(["git", "-C", str(shop), *argv], check=True, capture_output=True)
    yield made


def described(root: Path, job: str, **changes) -> None:
    """Have the double's GitHub hold this job's pull request, green and open unless it is said otherwise."""
    said = {"state": "open", "branch": job, "head": HEAD, **changes}
    (root / "review-double" / "pulls.json").write_text(json.dumps({PULL: said}), encoding="utf-8")


@pytest.mark.parametrize("already_fixed", [None, "by a pull request", "by a commit"])
def test_one_press_ends_in_a_resolved_problem(doubled, tmp_path, monkeypatch, already_fixed):
    """START, ready, ✅, green checks, merged, resolved, session closed: no press in between."""
    by_commit = ("--commit", COMMIT, "--proof", "-") if already_fixed == "by a commit" else None
    fixes, finding = doubled, doubled.reported()
    (tmp_path / "checkmark").touch()
    asked = {"action": "start", "press": "press-000001", "subjects": [{"id": finding, "if_rev": 1, "repository": BOX}]}
    if not already_fixed:
        asked["finish"] = True
    status, reply = fixes.act(**asked)
    assert status == 200, reply
    assert (reply["subjects"][0]["job"]["finish"] is None) == bool(already_fixed)
    job = reply["subjects"][0]["job"]["id"]
    fixes.engine.advance()
    session = session_name(job)
    monkeypatch.setitem(PANES, "%77", session)
    fixes.panes.invalidate()
    if already_fixed:
        described(tmp_path, "earlier-change", state="landed")
    else:
        described(tmp_path, job)

    def hook(event: str) -> None:
        response, _ = fixes.rack.call("POST", f"/hook?event={event}", {"session_id": "x"}, pane="%77")
        assert response.status == 200

    def now() -> dict:
        return fixes.read(f"subjects={finding}")["jobs"][0]["job"]

    hook("UserPromptSubmit")
    said = fixes.says(session, "ready", *(by_commit or ("--pr", PULL)), stdin="Its label stays, `twice`\n")
    assert said.exit_code == 0 and "merge" not in said.output.lower(), said.output
    assert now().get("proof") == ("Its label stays, `twice`" if by_commit else None)
    fixes.finisher.advance()
    assert now()["finish"]["waits"] == "turn"
    closed: list[str] = []
    fixes.engine.rack = replace(fixes.engine.rack, close=lambda name, _still: (200, {"killed": closed.append(name) is None}))
    hook("Stop")
    assert fixes.read(f"checks={BOX}") == {"checks": [{"repository": BOX, "checks": True}]}
    fixes.finisher.advance()
    done = now()["finish"]
    assert done["waits"] is None and done["merged_at"] is not None and done["resolved_at"] is not None, done
    kept = fixes.finding(finding)
    assert kept["finding"]["state"] == "resolved"
    assert kept["history"][0]["by_itself"] == {"job": job, "asked_at": done["asked_at"]}
    assert closed == [session]


def test_a_commit_that_has_not_landed_is_told_to_its_agent_and_stored_nowhere(doubled, monkeypatch):
    fixes, finding = doubled, doubled.reported()
    _job, session = fixes.working(finding)
    monkeypatch.setitem(PANES, "%77", session)
    fixes.panes.invalidate()
    before = fixes.finding(finding)
    refused = fixes.says(
        session, "ready", "--commit", COMMIT, "--proof", "It is gone"
    )  # the double's GitHub knows no such commit
    assert refused.exit_code == 1 and "run the same command again" in refused.stderr
    elsewhere = fixes.says(session, "ready", "--commit", COMMIT.replace("recipe-box", "tide-table"), "--proof", "It is gone")
    assert elsewhere.exit_code == 1 and "not in the repository of this job" in elsewhere.stderr
    assert fixes.read()["jobs"][0]["state"] == "working" and fixes.finding(finding) == before


@pytest.mark.parametrize(
    "args", [(), ("--pr", PULL, "--commit", "x", "--proof", "y"), ("--commit", "x"), ("--pr", PULL, "--proof", "y")]
)
def test_a_ready_names_one_fix_and_a_commit_has_a_proof(fixes, args):
    _job, session = fixes.working(fixes.reported())
    assert fixes.says(session, "ready", *args).exit_code == 2
    assert fixes.says(session, "ready", "--commit", "x", "--proof", " ").exit_code == 2
    assert fixes.read()["jobs"][0]["pr"] is None


def test_without_a_checkmark_the_same_job_waits_for_the_operator(doubled, tmp_path, monkeypatch):
    fixes = doubled
    job, session = fixes.working(fixes.reported())
    fixes.act(action="finish", job=job, on=True)
    monkeypatch.setitem(PANES, "%77", session)
    fixes.panes.invalidate()
    described(tmp_path, job)
    fixes.rack.call("POST", "/hook?event=UserPromptSubmit", {"session_id": "x"}, pane="%77")
    fixes.says(session, "ready", "--pr", PULL)
    fixes.rack.call("POST", "/hook?event=Stop", {"session_id": "x"}, pane="%77")
    fixes.finisher.advance()
    (one,) = fixes.read()["jobs"]
    assert (one["state"], one["finish"]["waits"]) == ("ready", "no_checkmark")
    assert "MERGED" not in (tmp_path / "review-double" / "pulls.json").read_text(encoding="utf-8")


def test_a_repair_is_typed_by_the_one_that_types(doubled, tmp_path, monkeypatch):
    """The line waits in the queue of `pane_typist.py`, for the session that this job started."""
    fixes = doubled
    (tmp_path / "checkmark").touch()
    job, session = fixes.working(fixes.reported())
    fixes.act(action="finish", job=job, on=True)
    monkeypatch.setitem(PANES, "%77", session)
    fixes.panes.invalidate()
    described(tmp_path, job, checks="red")
    fixes.says(session, "ready", "--pr", PULL)
    fixes.rack.call("POST", "/hook?event=Stop", {"session_id": "x"}, pane="%77")
    fixes.finisher.advance()
    (one,) = fixes.read()["jobs"]
    assert (one["finish"]["waits"], one["finish"]["repairs"]) == ("repairing", 1)
    with fixes.store.db.read() as conn:
        lines = [row["text"] for row in conn.execute("SELECT text FROM typed_queue WHERE session = ?", (session,))]
    assert lines[-1] == REPAIR_LINES["failing"] and len(lines) == 2


def test_an_agent_has_no_word_that_asks_for_a_merge(fixes):
    job, session = fixes.working(fixes.reported())
    assert "never merge" in fixes.says(session, "brief").output.lower()
    for verb in ({"verb": "finish"}, {"verb": "ready", "pr": PULL, "finish": True}):
        assert fixes.verb(session, **verb)[0] == 400
    assert fixes.read()["jobs"][0]["finish"] is None and not {"finish", "merge"} & set(cli.fix.commands), job


def test_a_cannot_leaves_the_finding_as_it_was(fixes):
    finding = fixes.reported()
    before = fixes.finding(finding)
    job, session = fixes.working(finding)
    why = "- It is on purpose:\n`tests/order.py` says so."
    said = fixes.says(session, "cannot", "-", stdin=f"{why}\n")
    assert said.exit_code == 0 and said.stdout.startswith("said:")
    assert fixes.says(session, "cannot", why).stdout == "said already\n"
    assert fixes.finding(finding) == before
    (stored,) = fixes.read(f"subject={finding}")["jobs"]
    assert (stored["id"], stored["state"], stored["reason"]) == (job, "cannot", why)
    late = fixes.says(session, "ready", "--pr", PULL)
    assert late.exit_code == 1 and "do nothing more" in late.stderr


def test_the_words_of_a_report_are_in_the_brief_and_nowhere_else(fixes, capfd):
    evidence = [{"text": f"{MARK} seen", "link": f"https://example.org/{MARK}"}]
    finding = fixes.reported(
        description=f"{MARK} is wrong", impact=f"{MARK} costs", evidence=evidence, next_check=f"{MARK} check"
    )
    said: list[Any] = []
    job, session = fixes.working(finding)
    status, brief = fixes.verb(session, verb="brief")
    assert status == 200 and json.dumps(brief).count(MARK) == 5
    said.append(fixes.verb("rs-dev-a", verb="brief"))
    said.append(fixes.verb(session, verb="ready", pr=f"https://example.org/{finding}"))
    said.append(fixes.verb(session, verb="ready", pr=PULL))
    said.append(fixes.verb(session, verb="cannot", reason="No"))
    said += [fixes.ask("GET", path) for path in (*READS, f"/fixes?subjects={finding}", f"/fixes?suggest={finding}")]
    said += [fixes.act(action="stop", job=job), fixes.verb(session, verb="brief"), fixes.plugin.made, fixes.live]
    said.append(json.loads(fixes.rack.call("GET", "/snapshot")[1]))
    with fixes.store.db.read() as conn:
        said += [
            tuple(row) for table in ("typed_queue", "fix_jobs", "fix_job_moves") for row in conn.execute(f"SELECT * FROM {table}")
        ]
    out, err = capfd.readouterr()
    assert MARK not in json.dumps(said, default=str) + out + err


def test_ready_after_a_claim_under_its_own_id_is_a_refusal_with_no_code_of_this_wire(fixes):
    finding = fixes.reported()
    job, session = fixes.working(finding)
    lineage = fixes.store.jobs([job])[job]["lineage"]
    claim = {"submission_id": job, "id": finding, "ref": f"{PULL}3"}
    assert fixes.ask("POST", "/findings/fix", claim, pane=pane_of(session))[0] == 200
    status, reply = fixes.verb(session, verb="ready", pr=PULL)
    assert status == 409 and set(reply) == {"ok", "error"}
    assert fixes.store.jobs([job])[job]["state"] == "working" and lineage


# ── What the brief holds ─────────────────────────────────────────────────────────────────────────────────────────


def test_a_brief_has_the_heads_own_report_first_and_then_the_newest_of_its_group(fixes):
    clock = iter(range(1000, 2000))
    fixes.rack.handler.findings.store.clock = lambda: next(clock)
    older = fixes.reported("sub-label-01", description="Older")
    head = fixes.reported("sub-label-02", description="Head")
    fixes.reported("sub-label-03", description="Head again", repeats=head)
    fixes.reported("sub-label-04", "rs-dev-b", description="Older again", repeats=older)
    fixes.reported("sub-label-05", description="Another problem")
    fixes.decided(repeat(older, 2, head))
    fixes.decided(decide("defer", older, 3))
    _job, session = fixes.working(head)
    brief = fixes.verb(session, verb="brief")[1]["problem"]
    assert [(one["finding"], one["description"]) for one in brief["reports"]] == [
        (head, "Head"),
        (older, "Older again"),
        (head, "Head again"),
        (older, "Older"),
    ]
    assert brief["left_out"] == 0 and brief["fix"] is None
    assert set(brief["reports"][0]) == {"finding", "at", "description", "impact", "evidence", "next_check"}


ITS_PULL = "https://github.com/sample-org/recipe-box/pull/690"


def audited(fixes: Fixes, number: int = 690, session: str = "rs-dev-a", **changes) -> str:
    """A finding of a reviewer that read this pull request: no request can make one."""
    lineage = EXCHANGE["sessions"][session]["lineage"]
    observer = FindingObserver("reviewer", f"audit-{number:012d}", "Reviewer (opus)")
    pull = ITS_PULL.replace("690", str(number))
    producer = FindingProducer(observer, lineage, session, turn=f"pr-{number}", revision=HEAD, pull=pull)
    return fixes.rack.handler.findings.store.capture(
        submission_request(report(f"audit-{number:012d}.concern-1", **changes)), producer
    ).id


def test_a_finding_of_an_open_pull_request_waits_for_it_and_its_brief_names_it(build, monkeypatch):
    """From the operator's press to the brief, with the bridge's own read of GitHub."""
    pull = {"number": 690, "state": "OPEN", "headRefOid": HEAD, "mergeCommit": None}
    asked: list[list[str]] = []

    def github(argv: list[str], _seconds: float = 0) -> tuple[int, str]:
        asked.append(argv)
        if argv[1] == "api":
            return 0, json.dumps({"status": "behind", "base": "c" * 40})
        return 0, json.dumps(pull)

    fixes = build(github)
    clock = [1000.0]
    fixes.engine.monotonic = fixes.engine.pulls.monotonic = lambda: clock[0]
    monkeypatch.setattr(fixes.rack.handler.findings.landed, "_clock", lambda: clock[0])
    finding = audited(fixes)
    (job,) = fixes.pressed(finding)
    fixes.engine.advance()
    assert asked == [] and fixes.plugin.made == []
    fixes.engine.pulls.advance()
    assert fixes.woken[-1] == "engine" and [argv[3] for argv in asked] == ["690"]
    fixes.engine.advance()
    assert fixes.read(f"subjects={finding}")["jobs"][0]["job"]["held"] == "pull_open" and fixes.plugin.made == []
    pull.update(state="MERGED", mergeCommit={"oid": "c" * 40})
    clock[0] += 900
    fixes.engine.pulls.advance()
    fixes.engine.advance()
    session = session_name(job)
    monkeypatch.setitem(PANES, "%78", session)
    fixes.panes.invalidate()
    brief = fixes.verb(session, verb="brief")[1]["problem"]
    assert [one["pull"] for one in brief["reports"]] == [{"url": ITS_PULL, "revision": HEAD}]
    assert f"> {ITS_PULL} at {HEAD}\n" in fixes.says(session, "brief").stdout


@pytest.mark.parametrize("decision", ["defer", "dismiss"])
@pytest.mark.parametrize("whole", [False, True], ids=["the finding", "the problem"])
def test_a_decision_on_the_page_ends_the_queued_job_once_it_is_stored(fixes, decision, whole):
    finding = audited(fixes)
    (job,) = fixes.pressed(finding)
    said = decide(decision, finding, 7) | ({"group": True, "members": []} if whole else {})
    fixes.woken.clear()
    status, reply = fixes.ask("POST", "/findings/action", said, headers=OPERATOR)
    assert status == 409, reply
    assert fixes.store.jobs([job])[job]["state"] == "queued" and fixes.woken == []  # it was refused, and nothing is lost
    fixes.decided({**said, "if_rev": 1})
    assert fixes.store.jobs([job])[job]["state"] == "stopped" and fixes.woken == ["engine", "finisher", "pages"]
    fixes.engine.advance()
    fixes.engine.pulls.advance()
    fixes.engine.advance()
    assert fixes.plugin.made == []


def test_fix_on_a_problem_that_was_put_off_still_starts(fixes):
    finding = fixes.reported()
    fixes.woken.clear()
    fixes.decided(decide("defer", finding, 1))
    assert fixes.woken == ["engine"]
    (job,) = fixes.pressed(finding)
    fixes.engine.advance()
    assert fixes.store.jobs([job])[job]["state"] == "starting" and len(fixes.plugin.made) == 1


@pytest.mark.parametrize("decision", ["dismiss", "defer"])
def test_a_decision_stands_when_the_jobs_cannot_be_read(fixes, monkeypatch, decision):
    finding = fixes.reported()
    (job,) = fixes.pressed(finding)

    def breaks(*_asked) -> int:
        raise sqlite3.OperationalError("quagga")

    monkeypatch.setattr(type(fixes.store), "decided", breaks)
    logged: list[str] = []
    fixes.engine.rack = replace(fixes.engine.rack, log=logged.append)
    fixes.woken.clear()
    fixes.decided(decide(decision, finding, 1))
    assert logged == ["fixes: the queued jobs of a decided problem could not be stopped (OperationalError)"]
    assert fixes.woken == ["engine"]  # which stops it
    fixes.engine.advance()
    assert fixes.store.jobs([job])[job]["state"] == "stopped" and fixes.plugin.made == []


def test_only_the_reports_of_a_pull_request_name_one_in_the_brief(fixes):
    finding = audited(fixes)
    fixes.reported("sub-label-02", repeats=finding)
    _job, session = fixes.working(finding)  # an agent saw it too, so it waits for nothing
    assert [one.get("pull") for one in fixes.verb(session, verb="brief")[1]["problem"]["reports"]] == [
        {"url": ITS_PULL, "revision": HEAD},
        None,
    ]


def test_a_brief_leaves_out_the_oldest_and_counts_them(fixes):
    clock = iter(range(1000, 2000))
    store: FindingStore = fixes.rack.handler.findings.store
    store.clock = lambda: next(clock)
    head = fixes.reported("sub-label-01", description="Head")
    for n in range(FINDING_REPEATS_MAX):
        fixes.reported(f"sub-again-{n:03d}", description=f"Again {n}", repeats=head)
    _job, session = fixes.working(head)
    brief = fixes.verb(session, verb="brief")[1]["problem"]
    assert len(brief["reports"]) == wire.FIX_REPORTS_MAX and brief["left_out"] == 1
    assert [one["description"] for one in brief["reports"][:2]] == ["Head", "Again 99"]
    assert brief["reports"][-1]["description"] == "Again 1"
    assert "Older reports that did not fit here: 1" in fixes.says(session, "brief").stdout


def test_a_brief_is_bounded_in_bytes_too(fixes):
    long = [{"text": "x" * 4000}] * 3
    head = fixes.reported("sub-label-01", description="Head")
    for n in range(30):
        fixes.reported(f"sub-again-{n:03d}", evidence=long, repeats=head)
    _job, session = fixes.working(head)
    brief = fixes.verb(session, verb="brief")[1]["problem"]
    assert len(brief["reports"]) + brief["left_out"] == 31 and brief["left_out"] > 0
    assert len(compact_json(brief["reports"])) <= wire.FIX_REPORTS_MAX_BYTES < len(compact_json(brief["reports"])) + 13_000


# ── Which repository ─────────────────────────────────────────────────────────────────────────────────────────────
# What the reports say of it: test_fixes_repository.py. Here is what the bridge knows of a session and a run.


def test_a_problem_is_about_the_repository_that_all_its_reports_came_from(fixes):
    ours, theirs = fixes.reported("sub-label-01"), fixes.reported("sub-label-02", "rs-dev-b")
    unserved = fixes.reported("sub-label-03", "rs-dev-c")
    assert [fixes.suggested(one) for one in (ours, theirs, unserved, "f-0123456789ab", "L-00000001")] == [BOX, TIDE] + [None] * 3
    fixes.reported("sub-label-04", "rs-dev-b", repeats=ours)
    assert fixes.suggested(ours) is None


def test_a_pull_request_says_which_repository_a_problem_is_about(fixes):
    origins, asked = {BOX: "Sample-Org/recipe-box", TIDE: "sample-org/tide-table"}, []
    fixes.finisher.rack = replace(fixes.finisher.rack, slug=lambda key: asked.append(key) or origins[key])
    theirs, ours = audited(fixes, session="rs-dev-b"), fixes.reported("sub-label-02", "rs-dev-b")
    assert fixes.suggested(ours) == TIDE and asked == []  # no pull request, no question
    assert fixes.suggested(theirs) == BOX and asked == [BOX, TIDE]
    origins[TIDE] = origins[BOX]  # two clones of one: its session says which
    assert fixes.suggested(theirs) == TIDE
    origins.update({BOX: None, TIDE: None})
    assert fixes.suggested(theirs) == TIDE


def test_a_session_that_is_gone_is_remembered_by_what_it_left(build, tmp_path):
    records, closed = SessionRecordStore(tmp_path / "records.json"), ClosedSessionStore(tmp_path / "closed.json")
    fixes = build(records=records, closed=closed)
    finding = fixes.reported()
    assert fixes.suggested(finding) == BOX
    records.note_agent_session("rs-dev-a", "0a0a0a0a-0000-4000-8000-000000000001")
    del fixes.live["rs-dev-a"]
    assert fixes.suggested(finding) == BOX  # the very read that files it as closed
    assert records.get("rs-dev-a") is None and [entry["session"] for _id, entry in closed.entries()] == ["rs-dev-a"]
    assert fixes.suggested(finding) == BOX
    closed.take(closed.entries()[0][0])
    assert fixes.suggested(finding) is None


def test_the_run_of_a_report_says_where_it_came_from(fixes, monkeypatch):
    monkeypatch.setattr(fixes.rack.handler.lead, "role_of", lambda _session: ("worker", "R0101-0a0a", "S1"))
    finding = fixes.reported()
    assert fixes.suggested(finding) == BOX  # no such run is stored, so its session says it
    with fixes.store.db.write() as conn:
        conn.execute(
            "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at, repo)"
            " VALUES ('R0101-0a0a', 'x', 'x', 1, 1, 'open', 1, ?)",
            (TIDE,),
        )
    assert fixes.suggested(finding) == TIDE


# ── The command ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_command_has_three_verbs_and_says_who_starts_a_job():
    assert set(cli.fix.commands) == set(wire.FIX_VERBS)
    said = CliRunner().invoke(main_module.main, ["fix", "--help"], catch_exceptions=False).stdout
    assert "No command here starts one" in " ".join(said.split())


@pytest.mark.parametrize("why", ["", " \n", "é" * 1025])
def test_a_reason_that_cannot_be_stored_is_not_sent(why):
    said = CliRunner().invoke(cli.fix, ["cannot", "-"], input=why, env={"TLDRACK_STATUS_PORT": "1"})
    assert said.exit_code == 2 and "2048 bytes" in said.stderr


def test_a_lost_answer_says_what_is_safe():
    for args in (("ready", "--pr", PULL), ("cannot", "It is slow")):
        lost = CliRunner().invoke(cli.fix, args, env={"TLDRACK_STATUS_PORT": "1"})
        assert lost.exit_code == 1 and cli.AGAIN in lost.stderr


def test_a_bridge_without_the_route_is_named_as_older(fixes, monkeypatch):
    monkeypatch.setattr(cli, "FIX_SESSION_ROUTE", "/fixes/none")
    said = fixes.says("rs-dev-a", "brief")
    assert said.exit_code == 1 and cli.MISSING in said.stderr


def test_the_routes_are_the_wires(fixes):
    gets, posts = fixes.rack.handler.GET_ROUTES, fixes.rack.handler.POST_ROUTES
    assert wire.FIXES_ROUTE in gets and wire.FIXES_COUNTS_ROUTE in gets
    assert wire.FIXES_ACTION_ROUTE in posts and wire.FIX_SESSION_ROUTE in posts
