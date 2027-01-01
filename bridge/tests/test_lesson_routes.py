"""`/lessons` over real HTTP: a press ends in a draft, in `none` or in a reason, and the end of a run never touches any of it.

The rack is `test_memory_routes.py`'s, the runs in it are invented rows as `test_lesson_store.py` writes them, and the session
that reads one is a thread made here, which asks and answers over the same HTTP from a pane: no tmux, no model and no login.

The parts have their own tests: the packet, the session (`test_lesson_session.py`), the store. Here is what joins them.
"""

from __future__ import annotations

import copy
import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from http.client import HTTPConnection
from itertools import count
from pathlib import Path

import pytest
from test_lesson_compare import CORRECTED, Trial, by_chance
from test_lesson_reflector import ANSWERS
from test_lesson_store import EXCHANGE, FIXTURES, HERE, T0, THERE, before_applied, exchange_rack, settle
from test_lesson_store import Rack as Rows
from test_memory_routes import EVIL, LINEAGES, PANE_OF, Rack, bare, build_rack  # noqa: F401 — `bare` is a fixture
from test_reviewer import TOKEN

from tldrack import main as main_module
from tldrack.decision_secret import SECRET_HEADER
from tldrack.features import ADVERSARIAL_REVIEW, LEAD_LESSONS, SHARED_MEMORY
from tldrack.lead.keys import KEY_HEADER
from tldrack.lessons import evidence, service, wire
from tldrack.lessons.service import LessonService
from tldrack.lessons.session import SessionReader
from tldrack.lessons.store import LessonStore

PAGE = "http://127.0.0.1:7791"
OPERATOR = {"Origin": PAGE, SECRET_HEADER: "s" * 43}
RUN, NEXT, LAST, EARLY = "R0102-ab12", "R0103-ab12", "R0104-ab12", "R0101-ab12"
MISSING = "L-0badcafe"
ACTION = wire.LESSONS_ACTION_ROUTE
COMPARISON = wire.LESSONS_COMPARISON_ROUTE
READS = (
    "/lessons",
    "/lessons?runs=waiting",
    f"/lessons?id={MISSING}",
    f"/lessons?preview={MISSING}",
    "/lessons/counts",
    COMPARISON,
)
COMPARISONS = json.loads((FIXTURES / "lesson-comparisons.json").read_text(encoding="utf-8"))
TABLES = ("lessons", "lesson_entries", "lesson_reflections")
WAIT = 20.0
#: The counts of a page on which nothing is under way.
OVER = {"stopped": 0, "queued": 0, "reading": 0}
#: In every text a run or a model wrote here, and in nothing else.
MARK = "quagga"

#: The session that reads: the pane it is in is one of the rack's, and wears the lineage it was started with.
READER = "rs-dev-e"


def answer(outcome: str = "lesson") -> dict:
    """The wire's own answer, resting on the first piece of evidence, which every packet has."""
    said = copy.deepcopy(ANSWERS[outcome])
    for row in said["tried"]:
        row.update(evidence=["e1"], what=f"{MARK}: {row['what']}")
    if outcome == "lesson":
        said["lesson"].update(evidence=["e1"], why=f"{MARK}: seen once.", lesson=f"Read the {MARK} first.")
    if outcome == "none":
        said["none"]["reason"] = f"{MARK}: nothing new."
    return said


class Sessions:
    """Stands where the bridge starts a session: each one reads its brief, may wait to be let go, and says what the test left."""

    def __init__(self) -> None:
        self.call: Callable[..., tuple[int, dict]]
        #: The lineages that were started, in order, and what each one's brief led it to.
        self.launches: list[str] = []
        self.packets: list[dict] = []
        self.asked: list[tuple[str, str]] = []
        #: What was answered to each answer it sent.
        self.heard: list[tuple[int, dict]] = []
        self.open: set[str] = set()
        #: The sessions the rack was told have answered, so that it can close them.
        self.done: list[str] = []
        self.go = threading.Event()
        self.go.set()
        self.says: list[object] = []
        self.on_start: Callable[[], None] = lambda: None
        self.refuses = False

    def start(self, text: str, lineage: Mapping[str, str], repository: str) -> tuple[int, dict]:
        self.on_start()
        if self.refuses:
            return 503, {"ok": False, "error": MARK}
        self.launches.append(lineage["id"])
        self.asked.append((text, repository))
        self.open.add(lineage["id"])
        threading.Thread(target=self._agent, args=(lineage["id"],), daemon=True).start()
        return 201, {"ok": True, "session": READER}

    def live(self) -> dict[str, str]:
        return dict.fromkeys(self.open, READER)

    def answered(self, lineage: str) -> None:
        self.done.append(lineage)

    def _agent(self, lineage: str) -> None:
        status, brief = self.call({"verb": "brief"})
        if status != 200:
            return
        path = re.search(r"JSON file '([^']+)'", brief["text"])
        assert path is not None
        try:
            self.packets.append(json.loads(Path(path[1]).read_text(encoding="utf-8")))
        except FileNotFoundError:  # its attempt ended meanwhile
            return
        self.go.wait(WAIT)
        for said in self.says:
            self.heard.append(self.call({"verb": "answer", "answer": said}))
        if not self.says:
            self.open.discard(lineage)


class Lessons:
    """The rack, the runs that ended on it, the sessions that read them, and the operator's page."""

    def __init__(self, root: Path, build: Callable, sessions: Sessions) -> None:
        self.root, self.build, self.sessions = root, build, sessions
        self.rows = Rows(root)
        self.rack: Rack = build()
        sessions.call = lambda body: self.ask("POST", wire.LESSON_SESSION_ROUTE, body, pane=PANE_OF[READER])
        self.says(answer())

    def open(self) -> None:
        """The next bridge on this rack's files."""
        self.rack = self.build()

    @property
    def service(self) -> LessonService:
        return self.rack.handler.lessons

    # ── The runs ──

    def ended(self, run: str = RUN, *, ago: float = 0.0, friction: bool = True, step: bool = True) -> str:
        at = time.time() + 1 - ago  # not before the second the switch went on
        if step:
            self.rows.step(run, "S1", f"{MARK} step", f"Files:\n  src/a.py\n\nChange: {MARK} words.", at - 90)
        self.rows.ended(run, at, HERE, f"{MARK} run", friction)
        return run

    # ── The session ──

    def says(self, *said: object) -> None:
        """What each session answers from now on, one after another. Nothing: it closes."""
        self.sessions.says = list(said)

    @property
    def launches(self) -> list[str]:
        return self.sessions.launches

    def hold(self, held: bool = True) -> None:
        self.sessions.go.clear() if held else self.sessions.go.set()

    # ── The page ──

    def ask(self, method: str, path: str, body: object = None, **kwargs) -> tuple[int, dict]:
        response, text = self.rack.call(method, path, body, **kwargs)
        assert response.getheader("Cache-Control") == "no-store", path
        return response.status, json.loads(text)

    def act(self, headers: dict | None = None, **body) -> tuple[int, dict]:
        return self.ask("POST", ACTION, body, headers=OPERATOR if headers is None else headers)

    def press(self, run: str = RUN, if_rev: int = 0) -> dict:
        status, reply = self.act(action="reflect", run=run, if_rev=if_rev)
        assert status == 200 and reply["ok"], reply
        return reply

    def run(self, run: str = RUN) -> dict:
        status, page = self.ask("GET", "/lessons?runs=all")
        assert status == 200, page
        return next(row for row in page["runs"] if row["run"] == run)

    def reflection(self, run: str = RUN) -> dict:
        """The run's newest attempt, once nothing is left to work on."""
        assert self.service.wait(WAIT)
        return self.run(run)["reflection"]

    def reflected(self, run: str = RUN, if_rev: int = 0) -> dict:
        self.press(run, if_rev)
        return self.reflection(run)

    def running(self, run: str = RUN) -> None:
        """A held session: it is up, and it has its packet."""
        self.hold()
        before = len(self.sessions.packets)
        self.press(run)
        until(lambda: len(self.sessions.packets) > before and self.run(run)["reflection"]["sent_at"])

    def lessons(self) -> list[dict]:
        return self.ask("GET", "/lessons")[1]["lessons"]

    def switch(self, on: bool, feature: str = LEAD_LESSONS) -> None:
        response, _ = self.rack.call("POST", "/features", {"set": {feature: on}}, headers=OPERATOR)
        assert response.status == 200

    def stored(self) -> list[tuple]:
        with self.service.store.db.read() as conn:
            return [tuple(row) for table in TABLES for row in conn.execute(f"SELECT * FROM {table}")]


def until(holds: Callable[[], object]) -> None:
    deadline = time.monotonic() + WAIT
    while not holds():
        assert time.monotonic() < deadline
        time.sleep(0.01)


@pytest.fixture
def fresh(tmp_path: Path, monkeypatch) -> Iterator[Lessons]:
    """A new rack: everything as it is before the operator touched a switch."""
    root = tmp_path.resolve()
    opened: list[tuple[Rack, object]] = []
    sessions = Sessions()

    def build() -> Rack:
        reader = SessionReader(sessions, root / "reflections", look_seconds=0.01)
        rack, httpd = build_rack(root, monkeypatch, on=False, lesson_reader=lambda _rack: reader)
        rows = main_module.list_tmux_sessions

        def listed() -> dict[str, dict]:
            panes = rows()
            if sessions.launches:
                panes[READER]["lineage"] = {"id": sessions.launches[-1]}
            return panes

        monkeypatch.setattr(main_module, "list_tmux_sessions", listed)
        opened.append((rack, httpd))
        return rack

    yield Lessons(root, build, sessions)
    sessions.go.set()
    for rack, httpd in opened:
        if rack.handler.lessons is not None:
            rack.handler.lessons.stop()
        httpd.shutdown()  # type: ignore[attr-defined]
        httpd.server_close()  # type: ignore[attr-defined]


@pytest.fixture
def lessons(fresh: Lessons) -> Lessons:
    """Lessons are on, and one run with friction ended after that."""
    fresh.switch(True)
    fresh.ended()
    return fresh


# ── One press ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_press_gives_a_draft_that_the_operator_keeps(lessons: Lessons) -> None:
    assert lessons.ask("GET", "/lessons/counts")[1]["waiting"] == 1
    lessons.hold()
    reply = lessons.press()
    assert (reply["replayed"], reply["run"]["rev"], reply["run"]["reflection"]["state"]) == (False, 1, "running")
    lessons.hold(False)
    reflection = lessons.reflection()
    assert (reflection["state"], reflection["reason"], reflection["usage"]) == ("lesson", None, None)
    assert lessons.sessions.done == lessons.launches, "its session can go"
    (packet,) = lessons.sessions.packets
    ((prompt, repository),) = lessons.sessions.asked
    assert repository == HERE and MARK not in prompt and RUN not in prompt, "a command line is no place for its text"
    assert packet["run"] == RUN and reflection["packet_digest"] == wire.digest_of(wire.compact_json(packet))

    (draft,) = lessons.lessons()
    assert (draft["id"], draft["state"], draft["run"]) == (reflection["lesson"], "draft", RUN)
    assert lessons.ask("GET", f"/lessons?id={draft['id']}")[1]["source"]["tried"] == answer()["tried"]
    assert lessons.ask("GET", f"/lessons?preview={draft['id']}")[1]["steps"] == 1
    status, reply = lessons.act(action="keep", id=draft["id"], if_rev=1, cue="a view reads a column")
    assert (status, reply["lesson"]["state"], reply["lesson"]["cue"]) == (200, "kept", "a view reads a column")
    status, reply = lessons.act(action="drop", id=draft["id"], if_rev=1)
    assert (status, reply["code"], reply["lesson"]["state"]) == (409, "stale_rev", "kept")
    counts = lessons.ask("GET", "/lessons/counts")[1]
    assert counts == {"waiting": 0, "oldest_waiting_at": None, "drafts": 0, "paused": 0, "expired": 0, **OVER}


def test_a_run_that_teaches_nothing_ends_as_none_in_the_models_words(lessons: Lessons) -> None:
    lessons.says(answer("none"))
    reflection = lessons.reflected()
    assert (reflection["state"], reflection["reason"], reflection["said"]) == ("none", "nothing_new", f"{MARK}: nothing new.")
    assert lessons.lessons() == [] and lessons.sessions.done == lessons.launches, "its session can go too"


def test_a_run_with_no_friction_ends_as_none_and_starts_no_session(lessons: Lessons) -> None:
    lessons.ended(NEXT, friction=False)
    reflection = lessons.reflected(NEXT)
    assert (reflection["state"], reflection["reason"], reflection["sent_at"]) == ("none", "no_friction", None)
    assert lessons.launches == []


def test_many_presses_at_once_start_one_session_and_all_get_its_attempt(lessons: Lessons) -> None:
    lessons.hold()
    replies: list[dict] = []
    gate = threading.Barrier(6)

    def press() -> None:
        gate.wait()
        replies.append(lessons.press())

    threads = [threading.Thread(target=press) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(reply["replayed"] for reply in replies) == [False] + [True] * 5
    assert {reply["run"]["reflection"]["attempt"] for reply in replies} == {1}
    lessons.hold(False)
    assert lessons.reflection()["state"] == "lesson" and len(lessons.launches) == 1
    status, reply = lessons.act(action="reflect", run=RUN, if_rev=1)
    assert (status, reply["code"]) == (422, "bad_transition"), "a run that was read is not read again"


def test_runs_are_read_one_at_a_time_and_a_later_one_hears_what_an_earlier_one_taught(lessons: Lessons) -> None:
    lessons.ended(NEXT)
    lessons.running(RUN)
    reply = lessons.press(NEXT)
    assert not reply["replayed"] and reply["run"]["reflection"]["state"] == "running"
    time.sleep(0.1)
    assert len(lessons.launches) == 1 and lessons.run(NEXT)["reflection"]["sent_at"] is None
    counts = lessons.ask("GET", "/lessons/counts")[1]
    assert (counts["waiting"], counts["queued"], counts["reading"]) == (0, 1, 1)
    page = lessons.ask("GET", "/lessons?runs=waiting")[1]["runs"]
    assert {run["run"]: run.get("session") for run in page} == {RUN: READER, NEXT: None}, "what was pressed stays in sight"
    lessons.hold(False)
    assert (lessons.reflection(RUN)["state"], lessons.reflection(NEXT)["state"]) == ("lesson", "lesson")
    first, second = lessons.sessions.packets
    drafted = lessons.run(RUN)["reflection"]["lesson"]
    assert (first["run"], first["known"], second["run"]) == (RUN, [], NEXT)
    assert [known["id"] for known in second["known"]] == [drafted]


def test_an_answer_that_is_refused_ends_nothing_and_the_next_one_that_holds_counts(lessons: Lessons) -> None:
    lessons.says({**answer(), "same_as": MISSING}, {"lesson": MARK}, answer(), answer("none"))
    assert lessons.reflected()["state"] == "lesson"
    until(lambda: len(lessons.sessions.heard) == 4)
    first, second, third, fourth = lessons.sessions.heard
    assert (first[0], first[1]["code"], second[0], second[1]["code"]) == (400, "invalid", 400, "invalid")
    assert MARK not in second[1]["error"] and (third[0], fourth[0], fourth[1]["code"]) == (200, 403, "no_reflection")


def test_only_the_session_that_was_started_may_ask_or_answer(lessons: Lessons) -> None:
    lessons.running()
    before = lessons.stored()
    for pane in (None, "%99", *(PANE_OF[session] for session in ("rs-dev-a", "rs-dev-b", "rs-dev-d"))):
        for body in ({"verb": "brief"}, {"verb": "answer", "answer": answer()}):
            status, reply = lessons.ask("POST", wire.LESSON_SESSION_ROUTE, body, pane=pane)
            assert (status, reply["code"]) == (403, "no_reflection"), (pane, body["verb"])
    mine = PANE_OF[READER]
    assert lessons.ask("POST", wire.LESSON_SESSION_ROUTE, {"verb": "brief"}, pane=mine, headers=EVIL)[0] == 403
    for body in ({}, {"verb": "keep"}, {"verb": "brief", "run": RUN}, {"verb": "answer"}):
        status, reply = lessons.ask("POST", wire.LESSON_SESSION_ROUTE, body, pane=mine)
        assert (status, reply["code"]) == (400, "invalid"), body
    assert lessons.stored() == before
    lessons.hold(False)
    assert lessons.reflection()["state"] == "lesson"


# ── Each way it can fail ──────────────────────────────────────────────────────────────────────────────────────────


def with_packet(error: Exception) -> Callable[[Lessons], None]:
    def refuse(*_args: object) -> None:
        raise error

    return lambda lessons: lessons.patch.setattr(service, "collect_run", refuse)  # type: ignore[attr-defined]


def broken(lessons: Lessons) -> None:
    lessons.sessions.on_start = lambda: 1 / 0  # type: ignore[assignment, return-value]


#: Every reason an attempt can fail for, and what brings it about here.
FAILURES: dict[str, Callable[[Lessons], None]] = {
    "no_steps": with_packet(evidence.NoPacket("no_steps")),
    "too_large": with_packet(evidence.NoPacket("too_large")),
    "invalid_packet": with_packet(wire.LessonInvalid("packet", "is not one")),
    "no_session": lambda lessons: setattr(lessons.sessions, "refuses", True),
    "session_closed": lambda lessons: lessons.says(),
    "bridge_error": broken,
}
#: What only the call that read a run before sessions did could end with. Attempts of then still say so.
OF_THE_CALL = {
    *("platform", "client_version", "no_login", "login_refused", "not_subscription", "canary_failed", "plan_unknown"),
    *("plan_window", "timeout", "limit_reached", "output_too_large", "client_error", "no_answer", "invalid_answer"),
}
#: Those somebody asked for. Each has a test of its own below.
STOPPED = {"off", "cancelled", "interrupted"}


def test_every_reason_of_the_wire_is_brought_about_here() -> None:
    assert FAILURES.keys() | STOPPED | OF_THE_CALL == wire.LESSON_FAILED_REASONS.keys()


@pytest.mark.parametrize("reason", FAILURES)
def test_a_failure_is_stored_with_its_reason_and_can_be_pressed_again(lessons: Lessons, monkeypatch, reason: str) -> None:
    with monkeypatch.context() as patched:
        lessons.patch = patched  # type: ignore[attr-defined]
        FAILURES[reason](lessons)
        failed = lessons.reflected()
    assert (failed["state"], failed["reason"], failed["attempt"]) == ("failed", reason, 1)
    sent = failed["sent_at"] is not None
    assert (sent, len(lessons.launches)) == ((True, 1) if wire.LESSON_FAILED_REASONS[reason] == "after" else (False, 0))
    waiting = lessons.ask("GET", "/lessons/counts")[1]["waiting"]
    assert waiting == (0 if reason in wire.LESSON_NO_PACKET_REASONS else 1)
    assert not list((lessons.root / "reflections").glob("*")), "its packet is gone with it"
    assert lessons.sessions.done == [], "its session may have more to show"

    lessons.sessions.refuses, lessons.sessions.on_start = False, lambda: None
    lessons.says(answer())
    again = lessons.reflected(if_rev=1)
    assert (again["state"], again["attempt"]) == ("lesson", 2)


def test_a_run_with_no_steps_is_no_packet(lessons: Lessons) -> None:
    lessons.ended(NEXT, step=False)
    assert lessons.reflected(NEXT)["reason"] == "no_steps"


def test_an_end_the_store_refuses_ends_as_a_fault_of_the_bridge(lessons: Lessons, monkeypatch) -> None:
    """The store holds an answer to the run once more. What it cannot take must not leave the attempt running."""
    monkeypatch.setattr(service, "Answered", lambda said, held, usage: service.Unanswered("no_login", usage))
    assert lessons.reflected()["reason"] == "bridge_error"


@pytest.mark.parametrize(("tries", "state"), [(1, "lesson"), (9, "running")], ids=["for a moment", "for good"])
def test_a_store_that_is_locked_when_the_answer_comes_is_tried_again(lessons: Lessons, monkeypatch, tries: int, state) -> None:
    monkeypatch.setattr(service, "END_AGAIN_SECONDS", (0.0, 0.0, 0.0))
    real, asked = LessonStore.settle, count()

    def locked(store: LessonStore, *args) -> object:
        if next(asked) < tries:
            raise sqlite3.OperationalError("database is locked")
        return real(store, *args)

    monkeypatch.setattr(LessonStore, "settle", locked)
    assert lessons.reflected()["state"] == state
    monkeypatch.setattr(LessonStore, "settle", real)
    lessons.ended(NEXT)
    lessons.says(answer("none"))
    assert lessons.reflected(NEXT)["state"] == "none", "the next one still gets its turn"
    if state == "running":
        assert lessons.service.recover() == 1 and lessons.run()["reflection"]["reason"] == "interrupted"


class NoThread(threading.Thread):
    """The machine has no thread left for a reflection."""

    def start(self) -> None:
        if self.name == "lessons-reflect":
            raise RuntimeError("can't start new thread")
        super().start()


def test_a_thread_that_cannot_start_ends_the_attempt_at_once(lessons: Lessons, monkeypatch) -> None:
    with monkeypatch.context() as patched:
        patched.setattr(service.threading, "Thread", NoThread)
        assert lessons.press()["run"]["reflection"]["reason"] == "bridge_error"
    assert lessons.reflected(if_rev=1)["state"] == "lesson"


# ── Who may ask, and what for ─────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("wrong", [EVIL, {"Host": "rebound.example"}, {"Origin": "http://127.0.0.1:9999"}])
def test_another_site_reaches_no_route(lessons: Lessons, wrong: dict) -> None:
    for path in READS:
        assert lessons.ask("GET", path, headers=wrong)[0] == 403, path
    assert lessons.act({**OPERATOR, **wrong}, action="reflect", run=RUN, if_rev=0)[0] == 403
    assert lessons.stored() == [] and lessons.launches == []


def test_a_browser_that_names_no_origin_reads_nothing(lessons: Lessons) -> None:
    for path in READS:
        assert lessons.ask("GET", path, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403, path


@pytest.mark.parametrize(
    "headers",
    [{}, {"Origin": PAGE}, {SECRET_HEADER: "s" * 43}, {"Origin": PAGE, SECRET_HEADER: "t" * 43}],
    ids=["nothing", "no secret", "no browser origin", "another launch's secret"],
)
def test_an_action_without_the_operators_proof_changes_nothing(lessons: Lessons, headers: dict) -> None:
    lesson = lessons.reflected()["lesson"]
    lessons.ended(NEXT)
    before = lessons.stored()
    for body in (
        {"action": "reflect", "run": NEXT, "if_rev": 0},
        *({"action": action, "id": lesson, "if_rev": 1} for action in wire.LESSON_DECISIONS),
    ):
        for pane in (None, PANE_OF["rs-dev-a"]):  # being a worker or a lead is no proof either
            status, reply = lessons.ask("POST", ACTION, body, headers=headers, pane=pane)
            assert (status, reply["code"]) == (403, "not_operator"), body
    assert lessons.stored() == before and len(lessons.launches) == 1


def test_only_the_action_routes_preflight_allows_the_secret(lessons: Lessons) -> None:
    def allowed(path: str) -> str | None:
        response, _ = lessons.rack.call("OPTIONS", path, headers={"Origin": PAGE, "Access-Control-Request-Method": "POST"})
        return response.getheader("Access-Control-Allow-Headers")

    assert allowed(ACTION) == f"Content-Type, {SECRET_HEADER}"
    assert {allowed("/lessons"), allowed("/lessons/counts"), allowed(COMPARISON)} == {"Content-Type"}


def test_what_the_wire_refuses_is_a_400_that_stores_nothing(lessons: Lessons) -> None:
    refused = [
        {},
        {"action": "forget", "run": RUN, "if_rev": 0},
        {"action": "reflect", "run": RUN},
        {"action": "reflect", "run": RUN, "if_rev": 0, "session": "rs-dev-a"},
        {"action": "reflect", "run": f"{MARK} run", "if_rev": 0},
    ]
    for body in refused:
        status, reply = lessons.act(**body)
        assert (status, reply["code"]) == (400, "invalid") and MARK not in reply["error"], body
    for raw in ("{nope", "[]", json.dumps({"action": "reflect"}) + " " * wire.LESSON_BODY_MAX_BYTES):
        assert lessons.ask("POST", ACTION, raw=raw, headers=OPERATOR)[0] == 400
    for path in (f"/lessons?state={MARK}", "/lessons?limit=0", "/lessons?id=x", "/lessons?runs=some", "/lessons/counts?a=1"):
        status, reply = lessons.ask("GET", path)
        assert (status, reply["code"]) == (400, "invalid") and MARK not in reply["error"], path
    status, reply = lessons.act(action="reflect", run=LAST, if_rev=0)
    assert (status, reply["code"]) == (422, "unknown_run")
    assert lessons.stored() == []


def test_a_bridge_with_no_rack_database_answers_503(bare: Rack) -> None:  # noqa: F811 — the fixture imported above
    assert bare.handler.lessons is None
    for path in READS:
        assert bare.call("GET", path)[0].status == 503
    assert bare.call("POST", ACTION, {})[0].status == 503


def test_the_wires_exchange_replays_over_http(fresh: Lessons, monkeypatch) -> None:
    """Every read, action, stale rev and refusal that has a route now, as `schemas/tests/fixtures/lessons-exchange.json` says
    it. What the bridge does itself, a step's lessons, is done on the store beside it. Nothing is sent. Each worker is live in a
    pane, on a step of an open run in the bridge's own store."""
    monkeypatch.setattr(LessonService, "_start", lambda _service, _job: None)
    fresh.switch(True)
    (fresh.root / "exchange").mkdir()
    rows = exchange_rack(fresh.root / "exchange")
    store = fresh.service.store = rows.store()
    panes = dict(zip(EXCHANGE["workers"], LINEAGES, strict=True))
    for run in {worker["run"] for worker in EXCHANGE["workers"].values()}:
        led = {"title": "A run", "lead_identity": run, "parallel_max": 3, "spawn_cap": 9, "created_at": 1}
        fresh.rows.add("lead_runs", id=run, state="open", **led)
    for name, worker in EXCHANGE["workers"].items():
        works = {"title": "A step", "brief": "b", "kind": "change", "lane": "claude", "after": "[]", "state": "working"}
        pane = {"worker_session": panes[name], "worker_lineage": LINEAGES[panes[name]]}
        fresh.rows.add("lead_steps", run_id=worker["run"], step_id=worker["step"], ord=1, **works, **pane)
    asked = 0
    for step in EXCHANGE["steps"]:
        rows.clock.now = step["at"]
        if "end" in step:
            ended = step["end"]
            rows.ended(ended["run"], step["at"], ended["repository"], ended["title"], ended["friction"])
        elif "settle" in step:
            settle(rows, store, step["settle"])
        elif "import" in step:
            store.import_kept(step["import"])
        elif "assign" in step:
            with store.db.write() as conn:
                store.assign(conn, step["assign"])
        elif "brief" in step:
            worker = EXCHANGE["workers"][step["as"]]
            store.brief(worker["run"], worker["step"])
        elif {"act", "wrong", "read", "count"} & step.keys():
            fresh.rack.switches.save({"set": {LEAD_LESSONS: not step.get("off", False)}})
            if "act" in step:
                status, reply = fresh.act(OPERATOR if step["as"] == "operator" else {"Origin": PAGE}, **step["act"])
            elif "wrong" in step:
                pane = PANE_OF[panes.get(step["as"], "rs-dev-e")]
                status, reply = fresh.ask("POST", wire.LESSON_WRONG_ROUTE, step["wrong"], pane=pane)
            else:
                query = step.get("read") or step.get("count")
                path = "/lessons" if "read" in step else "/lessons/counts"
                status, reply = fresh.ask("GET", f"{path}?{query}" if query else path)
            expected = dict(step["reply"])
            if status != 200:
                assert reply.pop("error") and expected.pop("error")
            assert (status, before_applied(reply)) == (step["status"], expected), step["note"]
            asked += 1
    assert asked == sum(bool({"act", "wrong", "read", "count"} & step.keys()) for step in EXCHANGE["steps"]) > 50


# ── The comparison ────────────────────────────────────────────────────────────────────────────────────────────────


def few(root: Path) -> None:
    """One arm has two steps, of which one went on to a merge, and the other arm has none."""
    trial = Trial(root)
    trial.place("R0002-ab12", "S1", "given", CORRECTED, at=T0 + 60)
    trial.place("R0002-ab12", "S2", "given", "open", at=T0 + 60)


def on_the_way(root: Path) -> None:
    trial = Trial(root)
    trial.place("R0002-ab12", "S1", "given", at=T0 + 60, repository=THERE)
    trial.fill(100, by_chance(7, 0.5, 0.5))


RACKS: dict[str, Callable[[Path], object]] = {
    "none": lambda root: None,
    "not_started": lambda root: Trial(root, read=False),
    "first_steps": few,
    "too_few": on_the_way,
    "out_of_reach": lambda root: Trial(root).fill(110, by_chance(6, 0.5, 0.9), a_day=3 / 7),
    "reached": lambda root: Trial(root).fill(300, by_chance(8, 0.45, 0.75)),
}


def compared(lessons: Lessons) -> list[tuple]:
    with lessons.service.store.db.read() as conn:
        return [tuple(row) for row in conn.execute("SELECT * FROM lesson_comparisons")]


@pytest.mark.parametrize("name", RACKS)
def test_the_comparison_answers_what_the_page_is_tested_on(fresh: Lessons, name: str) -> None:
    """`schemas/tests/fixtures/lesson-comparisons.json`, from an invented rack each. The page's tests draw the same replies."""
    RACKS[name](fresh.root)
    fresh.switch(True)
    said = fresh.ask("GET", COMPARISON)
    assert said == (200, COMPARISONS["replies"][name])
    stored = compared(fresh)
    assert len(stored) == (name in ("too_few", "out_of_reach", "reached"))
    assert fresh.ask("GET", f"{COMPARISON}?repo={HERE}") == (
        (200, {"repositories": [], "report": None}) if name == "none" else said
    )
    assert compared(fresh) == stored, "once each"


def test_every_reply_of_the_fixture_comes_from_a_rack() -> None:
    assert COMPARISONS["replies"].keys() == RACKS.keys()


@pytest.fixture
def due(fresh: Lessons) -> Lessons:
    """The number was reached and nobody looked: the next look stores it and the result."""
    RACKS["reached"](fresh.root)
    fresh.switch(True)
    return fresh


@pytest.mark.parametrize(
    "wrong", [EVIL, {"Host": "rebound.example"}, {"Origin": "http://127.0.0.1:9999"}, {"Sec-Fetch-Site": "cross-site"}]
)
def test_another_site_cannot_make_it_store(due: Lessons, wrong: dict) -> None:
    for path in (COMPARISON, f"{COMPARISON}?repo={HERE}"):
        assert due.ask("GET", path, headers=wrong)[0] == 403
    assert compared(due) == []
    assert due.ask("GET", COMPARISON, headers={"Origin": PAGE})[0] == 200 and len(compared(due)) == 1


def test_a_look_that_is_refused_or_finds_nothing_stores_nothing(due: Lessons) -> None:
    for case in COMPARISONS["invalid"]:
        status, reply = due.ask("GET", f"{COMPARISON}?{case['query']}")
        assert (status, reply["code"]) == (400, "invalid") and MARK not in reply["error"], case["why"]
    assert due.ask("GET", f"{COMPARISON}?repo={THERE}") == (200, {"repositories": [HERE], "report": None})
    due.switch(False)
    assert due.ask("GET", COMPARISON)[1]["code"] == "off"
    assert compared(due) == []


def test_a_result_that_cannot_be_stored_is_not_answered(due: Lessons) -> None:
    with due.service.store.db.write() as conn:
        conn.execute("CREATE TRIGGER no_room BEFORE INSERT ON lesson_comparisons BEGIN SELECT RAISE(ABORT, 'full'); END")
    assert due.ask("GET", COMPARISON) == (500, {"ok": False, "error": "the lesson store cannot be used right now"})


def test_no_other_route_looks_and_no_agents_door_knows_of_it(due: Lessons) -> None:
    """A lead that heard how its arms compare could act on it. The LEAD verbs, the CLI and the script runner never name it."""
    for path in (*READS[:-1], "/snapshot", "/lead/state", "/features"):
        due.ask("GET", path) if path in READS else due.rack.call("GET", path)
    assert compared(due) == []
    package = Path(service.__file__).parent.parent
    for file in [*(package / "lead").rglob("*.py"), *(package / "rack_script").rglob("*.*"), *package.glob("*_cli.py")]:
        if file.suffix in (".py", ".mjs", ".ts"):
            text = file.read_text(encoding="utf-8")
            assert "lessons/comparison" not in text and "lessons.compare" not in text, file.name


# ── Off ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_new_rack_starts_with_lessons_off_and_every_route_says_so(fresh: Lessons) -> None:
    fresh.ended()
    answers = [fresh.ask("GET", path) for path in READS]
    answers += [fresh.act(action="reflect", run=RUN, if_rev=0), fresh.act({"Origin": PAGE}, action="reflect")]
    answers += [fresh.ask("POST", wire.LESSON_SESSION_ROUTE, {"verb": "brief"}, pane=PANE_OF[READER])]
    for status, reply in answers:
        assert (status, reply) == (503, {"ok": False, "code": "off", "feature": LEAD_LESSONS, "error": service.OFF})
    with fresh.service.store.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lesson_switch").fetchone()[0] == 0, "nothing says it was ever on"
    assert LEAD_LESSONS == wire.LESSONS_FEATURE


def test_the_first_time_on_is_what_counts_and_reviews_may_stay_off(fresh: Lessons) -> None:
    fresh.ended(EARLY, ago=60)
    fresh.switch(True)
    fresh.ended()
    assert not fresh.rack.switches.on(ADVERSARIAL_REVIEW)
    assert [run["run"] for run in fresh.ask("GET", "/lessons?runs=all")[1]["runs"]] == [RUN]
    assert fresh.reflected()["state"] == "lesson"
    lesson = fresh.lessons()
    fresh.switch(False)
    fresh.switch(True)
    assert fresh.lessons() == lesson and fresh.run()["reflection"]["state"] == "lesson"


def test_the_switch_of_reviews_is_no_consent_to_this(fresh: Lessons) -> None:
    fresh.switch(True, ADVERSARIAL_REVIEW)
    assert fresh.act(action="reflect", run=RUN, if_rev=0)[0] == 503


def test_switching_off_cancels_what_runs_and_what_waits(lessons: Lessons) -> None:
    lessons.ended(NEXT)
    lessons.running(RUN)
    lessons.press(NEXT)
    lessons.switch(False)
    assert lessons.service.wait(WAIT), "nobody waits for the session any more, though it was not let go"
    lessons.switch(True)
    first, second = lessons.run(RUN)["reflection"], lessons.run(NEXT)["reflection"]
    assert (first["reason"], second["reason"], second["sent_at"]) == ("cancelled", "cancelled", None)
    assert first["sent_at"] is not None and first["usage"] is None, "what its session used is on its own row"
    assert len(lessons.launches) == 1 and lessons.lessons() == []
    lessons.hold(False)
    until(lambda: lessons.sessions.heard)
    assert lessons.sessions.heard[0][1]["code"] == "no_reflection" and lessons.lessons() == [], "it answers too late"
    assert lessons.reflected(if_rev=1)["state"] == "lesson"


def test_another_switch_leaves_a_reflection_alone(lessons: Lessons) -> None:
    lessons.running()
    lessons.switch(True, SHARED_MEMORY)
    lessons.hold(False)
    assert lessons.reflection()["state"] == "lesson"


def test_a_switch_that_goes_off_before_the_launch_starts_nothing(lessons: Lessons, monkeypatch) -> None:
    """The file alone is written here, so what is tested is the last reading before the session starts, and not the cancel that
    comes with the page's switch."""
    real = service.collect_run

    def off(*args: object) -> object:
        lessons.rack.switches.save({"set": {LEAD_LESSONS: False}})
        return real(*args)

    monkeypatch.setattr(service, "collect_run", off)
    lessons.press()
    assert lessons.service.wait(WAIT)
    lessons.switch(True)
    reflection = lessons.run()["reflection"]
    assert (reflection["reason"], reflection["sent_at"], lessons.launches) == ("off", None, [])


def test_an_attempt_that_ended_while_its_session_started_is_not_read(lessons: Lessons) -> None:
    lessons.sessions.on_start = lambda: lessons.service.store.settle(RUN, 1, service.Unanswered("cancelled")) and None
    lessons.hold()
    reflection = lessons.reflected()
    assert (reflection["reason"], reflection["sent_at"], lessons.lessons()) == ("cancelled", None, [])


# ── A restart ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("ending", ["stopped", "killed"])
def test_a_restart_ends_what_was_read_and_what_waited_and_starts_nothing(
    lessons: Lessons, monkeypatch, capsys, ending: str
) -> None:
    at_exit: list[Callable] = []
    monkeypatch.setattr(main_module.atexit, "register", at_exit.append)
    main_module.open_lessons(lessons.service)
    lessons.ended(NEXT)
    lessons.running(RUN)
    lessons.press(NEXT)
    last = lessons.service
    if ending == "stopped":
        (stop,) = at_exit
        stop()
        assert last.wait(0), "and nothing waits for its session"
        assert lessons.press(LAST if lessons.ended(LAST) else LAST)["run"]["reflection"]["reason"] == "interrupted"
    capsys.readouterr()
    lessons.open()
    main_module.open_lessons(lessons.service)
    said = capsys.readouterr()
    assert ("2 interrupted" in said.out) == (ending == "killed") and MARK not in said.out + said.err
    first, second = lessons.run(RUN)["reflection"], lessons.run(NEXT)["reflection"]
    assert (first["reason"], second["reason"], second["sent_at"]) == ("interrupted", "interrupted", None)
    lessons.hold(False)
    until(lambda: lessons.sessions.heard)
    assert lessons.sessions.heard[0][1]["code"] == "no_reflection", "a late answer matches nothing"
    assert lessons.lessons() == [] and len(lessons.launches) == 1, "and nothing was started again"
    if ending == "killed":
        last.stop()
    assert lessons.reflected(if_rev=1)["state"] == "lesson"


def test_a_bridge_that_starts_with_the_switch_on_notes_it_before_a_page_asks(fresh: Lessons, monkeypatch) -> None:
    monkeypatch.setattr(main_module.atexit, "register", lambda _stop: None)
    fresh.rack.switches.save({"set": {LEAD_LESSONS: True}})  # the file alone, as if it was written by hand
    fresh.open()
    main_module.open_lessons(fresh.service)
    fresh.ended()
    assert fresh.ask("GET", "/lessons/counts")[1]["waiting"] == 1


def test_a_store_that_cannot_be_read_never_keeps_a_bridge_from_starting(lessons: Lessons, monkeypatch, capsys) -> None:
    def locked(*_args: object) -> None:
        raise sqlite3.OperationalError(MARK)

    monkeypatch.setattr(main_module.atexit, "register", lambda _stop: None)
    for name in ("recover", "note_on", "counts"):
        monkeypatch.setattr(LessonStore, name, locked)
    main_module.open_lessons(lessons.service)
    said = capsys.readouterr().err
    assert "could not be recovered (OperationalError)" in said and MARK not in said
    lessons.switch(True)
    assert lessons.ask("GET", "/lessons/counts") == (500, {"ok": False, "error": "the lesson store cannot be used right now"})


# ── A run ends the same ───────────────────────────────────────────────────────────────────────────────────────────


def end_of_a_run(lessons: Lessons) -> tuple[int, bytes, list[tuple]]:
    """`lead end` over HTTP, as the lead's CLI sends it: the status, the bytes, and the row it leaves."""
    lead = lessons.rack.handler.lead
    identity = LINEAGES["rs-dev-a"]
    started = lead.runs.start(
        lead_identity=identity,
        lead_session="rs-dev-a",
        profile="a",
        title=f"{MARK} run",
        plan_path=None,
        plan_text="# plan",
        run_dir=lambda run: lessons.root / "runs" / run,
        repo=HERE,
    )
    _generation, key = lead.keys.issue(identity, "c0c0c0c0-0000-4000-8000-0000000000aa", "a launch")
    began = time.monotonic()
    response, body = lessons.rack.call(
        "POST", "/lead/end", {"report": "done"}, pane=PANE_OF["rs-dev-a"], headers={KEY_HEADER: key}
    )
    assert time.monotonic() - began < 4
    with lead.runs.db.read() as conn:
        row = dict(conn.execute("SELECT * FROM lead_runs WHERE id = ?", (started["id"],)).fetchone())
        events = [
            tuple(event) for event in conn.execute("SELECT kind, detail FROM lead_events WHERE run_id = ?", (started["id"],))
        ]
    left = [(name, value) for name, value in row.items() if name not in ("id", "created_at", "ended_at")]
    return response.status, body.replace(started["id"].encode(), b"RUN"), [*left, *events]


@pytest.mark.parametrize("reflector", ["off", "on", "broken", "hanging", "a locked store", "missing"])
def test_ending_a_run_never_touches_a_reflector(fresh: Lessons, monkeypatch, reflector: str) -> None:
    monkeypatch.setattr("tldrack.lead.runs.time.time", time.time)
    if reflector == "missing":
        monkeypatch.setattr(main_module, "LessonService", lambda *_args, **_kwargs: None)
        fresh.open()
        assert fresh.service is None
    elif reflector != "off":
        fresh.switch(True)
    if reflector == "broken":
        broken(fresh)
        for name in ("read", "act", "switched"):
            monkeypatch.setattr(LessonService, name, lambda *_args: 1 / 0)
    if reflector == "hanging":
        fresh.ended()
        fresh.running()
    if reflector == "a locked store":
        for name in ("note_on", "reflect", "counts", "runs"):
            monkeypatch.setattr(LessonStore, name, lambda *_args: 1 / 0)
    before = list(fresh.launches)
    status, body, left = end_of_a_run(fresh)
    assert (status, body) == (200, b'{"ok": true, "run": "RUN", "state": "ended"}')
    assert ("state", "ended") in left and ("report", "done") in left and not [row for row in left if "lesson" in str(row)]
    assert fresh.launches == before, "nothing is started because a run ended"
    if reflector == "on":
        assert fresh.ask("GET", "/lessons/counts")[1]["waiting"] == 1, "it is there to be pressed, read from its own row"
        assert fresh.stored() == []


# ── Where its text goes, and where it does not ────────────────────────────────────────────────────────────────────


def test_its_text_is_on_its_own_routes_and_nowhere_else(lessons: Lessons, capfd) -> None:
    heard: list[bytes] = []
    conn = HTTPConnection("127.0.0.1", lessons.rack.port, timeout=2)
    conn.request("GET", "/events")
    stream_of = conn.getresponse()
    listening = threading.Event()

    def listen() -> None:
        try:
            while line := stream_of.readline():
                heard.append(line)
                listening.set()
        except (OSError, ValueError, AttributeError):
            return

    listener = threading.Thread(target=listen, daemon=True)
    listener.start()
    assert listening.wait(WAIT)

    lesson = lessons.reflected()["lesson"]
    lessons.act(action="keep", id=lesson, if_rev=1)
    lessons.ended(NEXT)
    bad = answer()
    bad["lesson"]["why"] = f"{MARK} {TOKEN}"
    lessons.says(bad)
    lessons.press(NEXT)
    until(lambda: len(lessons.sessions.heard) == 2)
    status, refused = lessons.sessions.heard[1]
    assert status == 400 and MARK not in refused["error"] and TOKEN not in refused["error"]
    lessons.sessions.open.clear()
    assert lessons.reflection(NEXT)["reason"] == "session_closed"
    status, reply = lessons.act(action="drop", id=lesson, if_rev=2)
    assert status == 422 and MARK not in json.dumps(reply), "a refusal quotes nothing"
    inline = {"tool_name": "Bash", "tool_input": {"command": f"tldrack turn result <<EOF\n{MARK}\nEOF"}}
    hooks = [
        lessons.rack.call(
            "POST",
            f"/hook?event={event}",
            {"session_id": "x", **(inline if event == "PreToolUse" else {})},
            pane=PANE_OF[session],
        )[1]
        for event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "Stop")
        for session in ("rs-dev-a", "rs-dev-b", "rs-dev-d")
    ]
    lessons.rack.call("GET", "/snapshot")
    elsewhere = [lessons.rack.call("GET", path)[1] for path in ("/snapshot", "/features", "/activity", "/doctor", "/findings")]
    elsewhere.append(json.dumps(lessons.ask("GET", "/lessons/counts")[1]).encode())
    listener.join(0.3)
    conn.close()
    assert MARK in json.dumps(lessons.lessons()), "the page does get it"
    said = b"".join([*hooks, *elsewhere, *heard]).decode() + "".join(capfd.readouterr())
    assert heard and MARK not in said and TOKEN not in said
    assert "invented" not in json.dumps([list(map(str, row)) for row in lessons.stored()])


# ── A session that reads a run itself ─────────────────────────────────────────────────────────────────────────────

#: A session of the rack that no press started, and another one.
ASKER, OTHER = "rs-dev-a", "rs-dev-b"


def say(lessons: Lessons, verb: str, session: str = ASKER, **more: object) -> tuple[int, dict]:
    return lessons.ask("POST", wire.LESSON_SESSION_ROUTE, {"verb": verb, **more}, pane=PANE_OF[session])


@pytest.fixture
def asking(lessons: Lessons) -> Lessons:
    lessons.sessions.open |= set(LINEAGES.values())
    return lessons


def test_a_session_reads_one_run_after_another_and_is_never_closed_for_it(asking: Lessons) -> None:
    asking.ended(NEXT)
    status, page = say(asking, "runs")
    assert status == 200 and {run["run"] for run in page["runs"]} == {RUN, NEXT}
    for run in (RUN, NEXT):
        status, taken = say(asking, "reflect", run=run)
        assert (status, taken["replayed"], taken["run"]["run"]) == (200, False, run)
        status, brief = say(asking, "brief")
        assert (
            status == 200
            and run in brief["text"]
            and "tldrack lesson leave" in brief["text"]
            and "the rack closes this session" not in brief["text"]
        )
        assert say(asking, "answer", answer=answer()) == (200, {"ok": True})
        assert asking.reflection(run)["state"] == "lesson"
    assert {draft["state"] for draft in asking.lessons()} == {"draft"}, "only the operator keeps one"
    assert asking.launches == [] and asking.sessions.done == [], "nothing was started, and nobody may close the asker"
    assert say(asking, "runs")[1]["runs"] == []


def test_who_had_a_part_in_a_run_cannot_read_it(asking: Lessons) -> None:
    asking.ended(NEXT)
    with asking.service.store.db.write() as conn:
        conn.execute("UPDATE lead_steps SET worker_lineage = ? WHERE run_id = ?", (LINEAGES[ASKER], RUN))
        conn.execute("UPDATE lead_runs SET lead_identity = ? WHERE id = ?", (LINEAGES[ASKER], NEXT))
    for run in (RUN, NEXT):
        status, reply = say(asking, "reflect", run=run)
        assert (status, reply["code"]) == (422, "bad_transition") and "another one has to read it" in reply["error"]
    assert say(asking, "reflect", OTHER, run=RUN)[0] == 200


def test_a_session_has_one_run_at_a_time_and_nobody_elses(asking: Lessons) -> None:
    asking.ended(NEXT)
    assert say(asking, "reflect", run=RUN)[1]["replayed"] is False
    assert say(asking, "reflect", run=RUN)[1]["replayed"] is True, "the same one again is the same attempt"
    assert say(asking, "reflect", run=NEXT)[1]["code"] == "bad_transition"
    assert say(asking, "reflect", OTHER, run=RUN)[1]["code"] == "bad_transition"
    assert say(asking, "answer", OTHER, answer=answer())[1]["code"] == "no_reflection"
    assert asking.run()["session"] == READER, "the page can show who reads it"
    assert say(asking, "leave") == (200, {"ok": True})
    left = asking.reflection()
    assert (left["state"], left["reason"]) == ("failed", "cancelled")
    assert say(asking, "answer", answer=answer())[1]["code"] == "no_reflection", "it was given back"
    assert say(asking, "reflect", OTHER, run=RUN)[0] == 200, "so another one can read it"


def test_it_waits_its_turn_and_can_give_the_run_back_while_it_does(asking: Lessons, monkeypatch) -> None:
    monkeypatch.setattr(service, "TURN_SECONDS", 0.05)
    asking.ended(NEXT)
    asking.running()
    assert say(asking, "reflect", run=NEXT)[0] == 200
    status, reply = say(asking, "brief")
    assert (status, reply["code"]) == (403, "no_reflection") and "waits its turn" in reply["error"]
    assert say(asking, "leave")[0] == 200 and asking.run(NEXT)["reflection"]["reason"] == "cancelled"
    assert say(asking, "reflect", run=NEXT)[1]["replayed"] is False, "one it left does not keep it from asking again"
    assert say(asking, "reflect", "rs-dev-e", run=NEXT)[1]["code"] == "bad_transition", "one that REFLECT started has its run"
    asking.hold(False)
    monkeypatch.setattr(service, "TURN_SECONDS", WAIT)
    assert NEXT in say(asking, "brief")[1]["text"]
    assert say(asking, "answer", answer=answer("none"))[0] == 200
    assert asking.reflection(NEXT)["state"] == "none"


def test_a_session_that_forgets_its_run_loses_it_and_holds_no_queue(asking: Lessons) -> None:
    asking.service._reader._asked_seconds = 0.05  # type: ignore[attr-defined]
    assert say(asking, "reflect", run=RUN)[0] == 200
    assert asking.reflection()["reason"] == "timeout"
    assert asking.reflected(if_rev=1)["state"] == "lesson", "the operator can press on it"


def test_a_run_is_refused_to_a_pane_of_no_session_and_one_without_friction_needs_no_reader(asking: Lessons) -> None:
    asking.ended(NEXT, friction=False)
    assert say(asking, "reflect", "rs-dev-e", run=RUN)[1]["code"] == "no_reflection", "it wears no lineage"
    assert asking.ask("POST", wire.LESSON_SESSION_ROUTE, {"verb": "reflect", "run": RUN})[1]["code"] == "no_reflection"
    assert say(asking, "reflect", run=LAST)[1]["code"] == "unknown_run"
    assert say(asking, "reflect", run="../x")[1]["code"] == "invalid"
    assert say(asking, "reflect", run=NEXT)[1]["run"]["friction"] is False
    assert asking.reflection(NEXT)["reason"] == "no_friction"
