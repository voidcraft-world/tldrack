"""`/lessons` over real HTTP: a press ends in a draft, in `none` or in a reason, and the end of a run never touches any of it.

The rack is `test_memory_routes.py`'s, the runs in it are invented rows as `test_lesson_store.py` writes them, and the client is
a script made here, on the bench of `test_lesson_reflector.py`: no model, no login and no other host.

The parts have their own tests: the packet, the call, the store. Here is what joins them.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from http.client import HTTPConnection
from itertools import count
from pathlib import Path

import pytest
from test_lesson_compare import CORRECTED, Trial, by_chance
from test_lesson_reflector import ANSWERS, Reflector
from test_lesson_store import EXCHANGE, FIXTURES, HERE, T0, THERE, exchange_rack, settle
from test_lesson_store import Rack as Rows
from test_memory_routes import EVIL, LINEAGES, PANE_OF, Rack, bare, build_rack  # noqa: F401 — `bare` is a fixture
from test_reviewer import TOKEN, reported, stream

from tldrack import main as main_module
from tldrack import sandboxed_call
from tldrack.decision_secret import SECRET_HEADER
from tldrack.features import ADVERSARIAL_REVIEW, LEAD_LESSONS, SHARED_MEMORY
from tldrack.lead.keys import KEY_HEADER
from tldrack.lessons import evidence, service, wire
from tldrack.lessons.reflector import REFLECTOR_LIMITS, ReflectorSetup
from tldrack.lessons.service import LessonService
from tldrack.lessons.store import LessonStore
from tldrack.sandboxed_call import CallLimits, CallLogin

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
#: In every text a run or a model wrote here, and in nothing else.
MARK = "quagga"

#: The client: it keeps what it was sent, may wait to be let go, and prints what the test left for it.
CLIENT = """
here = {here!r}
name = sys.argv[sys.argv.index("--session-id") + 1]
json.dump(packet, open(here + "/packet-" + name + ".part", "w"))
os.replace(here + "/packet-" + name + ".part", here + "/packet-" + name)
open(here + "/launches", "a").write(name + "\\n")
while os.path.exists(here + "/hold"):
    time.sleep(0.01)
out(open(here + "/printed").read())
"""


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


class Lessons:
    """The rack, the runs that ended on it, the client, and the operator's page."""

    def __init__(self, root: Path, build: Callable, bench: Reflector) -> None:
        self.root, self.build, self.bench = root, build, bench
        self.setup: Callable[[], ReflectorSetup] = bench.setup
        self.rows = Rows(root)
        self.rack: Rack = build(lambda: self.setup())
        (bench.tmp_path / "launches").write_text("")
        bench.does(CLIENT.format(here=str(bench.tmp_path)))
        self.says(answer())

    def open(self) -> None:
        """The next bridge on this rack's files."""
        self.rack = self.build(lambda: self.setup())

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

    # ── The client ──

    def says(self, said: object, **more) -> None:
        self.prints(stream(said, **more))

    def prints(self, text: str) -> None:
        (self.bench.tmp_path / "printed").write_text(text, encoding="utf-8")

    @property
    def launches(self) -> list[str]:
        return (self.bench.tmp_path / "launches").read_text().split()

    def packets(self) -> list[dict]:
        return [json.loads((self.bench.tmp_path / f"packet-{name}").read_text()) for name in self.launches]

    def hold(self, held: bool = True) -> None:
        (self.bench.tmp_path / "hold").touch() if held else (self.bench.tmp_path / "hold").unlink()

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
        """A held client: it was sent the run, and it is up."""
        self.hold()
        before = len(self.launches)
        self.press(run)
        until(lambda: len(self.launches) > before)

    def lessons(self) -> list[dict]:
        return self.ask("GET", "/lessons")[1]["lessons"]

    def switch(self, on: bool, feature: str = LEAD_LESSONS) -> None:
        response, _ = self.rack.call("POST", "/features", {"set": {feature: on}}, headers={"Origin": PAGE})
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
    (root / "bench").mkdir()
    opened: list[tuple[Rack, object]] = []

    def build(setup: Callable) -> Rack:
        rack, httpd = build_rack(root, monkeypatch, on=False, lesson_setup=setup)
        opened.append((rack, httpd))
        return rack

    yield Lessons(root, build, Reflector(root / "bench"))
    (root / "bench" / "hold").unlink(missing_ok=True)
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
    assert (reflection["state"], reflection["reason"], reflection["usage"]["list_usd"]) == ("lesson", None, 0.09)
    (packet,) = lessons.packets()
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
    assert counts == {"waiting": 0, "oldest_waiting_at": None, "drafts": 0, "paused": 0, "expired": 0, "stopped": 0}


def test_a_run_that_teaches_nothing_ends_as_none_in_the_models_words(lessons: Lessons) -> None:
    phone = Phone(lessons)
    lessons.says(answer("none"))
    reflection = lessons.reflected()
    assert (reflection["state"], reflection["reason"], reflection["said"]) == ("none", "nothing_new", f"{MARK}: nothing new.")
    assert lessons.lessons() == []
    settled_down(lessons)
    assert phone.published == []


def test_a_run_with_no_friction_ends_as_none_and_nothing_is_asked_of_a_login(lessons: Lessons) -> None:
    def touched() -> ReflectorSetup:
        raise AssertionError("nobody looks for a client or a login")

    lessons.setup = touched
    lessons.ended(NEXT, friction=False)
    reflection = lessons.reflected(NEXT)
    assert (reflection["state"], reflection["reason"], reflection["sent_at"]) == ("none", "no_friction", None)
    assert lessons.launches == []


def test_many_presses_at_once_start_one_client_and_all_get_its_attempt(lessons: Lessons) -> None:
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
    lessons.hold(False)
    assert (lessons.reflection(RUN)["state"], lessons.reflection(NEXT)["state"]) == ("lesson", "lesson")
    first, second = lessons.packets()
    drafted = lessons.run(RUN)["reflection"]["lesson"]
    assert (first["run"], first["known"], second["run"]) == (RUN, [], NEXT)
    assert [known["id"] for known in second["known"]] == [drafted]


def test_a_call_is_held_to_the_reflectors_own_limit() -> None:
    """The most the page says one press may use is the most a call gets: no other limit is named on the way."""
    assert ReflectorSetup(sandboxed_call.CallSetup(client=None)).limits is REFLECTOR_LIMITS
    cost = next(row.cost for row in main_module.FeatureSwitches().known() if row.key == LEAD_LESSONS)
    assert f"at most {REFLECTOR_LIMITS.list_usd:.2f} USD" in cost


# ── Each way it can fail ──────────────────────────────────────────────────────────────────────────────────────────


class NoSandbox:
    def available(self) -> bool:
        return False


def with_call(**changed) -> Callable[[Lessons], None]:
    """The machine lacks something."""

    def change(lessons: Lessons) -> None:
        setup = lessons.bench.setup()
        lessons.setup = lambda: replace(setup, call=replace(setup.call, **changed))

    return change


def with_limits(**limits) -> Callable[[Lessons], None]:
    return lambda lessons: setattr(lessons, "setup", lambda: lessons.bench.setup(limits=CallLimits(**limits)))


def with_answer(said: object, **more) -> Callable[[Lessons], None]:
    return lambda lessons: lessons.says(said, **more)


def with_packet(error: Exception) -> Callable[[Lessons], None]:
    def refuse(*_args: object) -> None:
        raise error

    return lambda lessons: lessons.patch.setattr(service, "collect_run", refuse)  # type: ignore[attr-defined]


def slow(lessons: Lessons) -> None:
    lessons.hold()
    with_limits(seconds=1)(lessons)


def broken(lessons: Lessons) -> None:
    def setup() -> ReflectorSetup:
        raise RuntimeError(MARK)

    lessons.setup = setup


#: Every reason an attempt can fail for, and what brings it about here.
FAILURES: dict[str, Callable[[Lessons], None]] = {
    "platform": with_call(isolation=NoSandbox()),
    "client_version": with_call(client=None),
    "no_login": with_call(login=None),
    "login_refused": with_call(login=None, login_refused=True),
    "not_subscription": with_call(login=CallLogin("one", "sk-" + "ant-api03-" + "invented" * 4)),
    "canary_failed": with_call(canary=lambda _isolation: False),
    "plan_unknown": with_call(usage=lambda _account: None),
    "plan_window": with_call(usage=lambda _account: reported(99.0, 5.0)),
    "no_steps": with_packet(evidence.NoPacket("no_steps")),
    "too_large": with_packet(evidence.NoPacket("too_large")),
    "invalid_packet": with_packet(wire.LessonInvalid("packet", "is not one")),
    "timeout": slow,
    "limit_reached": with_answer(None, result={"subtype": "error_max_budget_usd", "is_error": True}),
    "output_too_large": with_limits(seconds=20, stdout_bytes=64),
    "client_error": lambda lessons: lessons.prints("<html>Bad gateway</html>"),
    "no_answer": with_answer(None, result={"result": "Keep this lesson."}),
    "invalid_answer": with_answer({**answer(), "same_as": MISSING}),
    "bridge_error": broken,
}
#: Those somebody asked for. Each has a test of its own below.
STOPPED = {"off", "cancelled", "interrupted"}


def test_every_reason_of_the_wire_is_brought_about_here() -> None:
    assert FAILURES.keys() | STOPPED == wire.LESSON_FAILED_REASONS.keys()


@pytest.mark.parametrize("reason", FAILURES)
def test_a_failure_is_stored_with_its_reason_and_can_be_pressed_again(lessons: Lessons, monkeypatch, reason: str) -> None:
    phone = Phone(lessons)
    lessons.patch = monkeypatch  # type: ignore[attr-defined]
    with monkeypatch.context() as patched:
        lessons.patch = patched  # type: ignore[attr-defined]
        FAILURES[reason](lessons)
        failed = lessons.reflected()
    assert (failed["state"], failed["reason"], failed["attempt"]) == ("failed", reason, 1)
    sent = failed["sent_at"] is not None
    assert (sent, len(lessons.launches)) == ((True, 1) if wire.LESSON_FAILED_REASONS[reason] == "after" else (False, 0))
    if reason == "limit_reached":
        assert failed["usage"]["list_usd"] == 0.09, "what it used is said"
    waiting = lessons.ask("GET", "/lessons/counts")[1]["waiting"]
    assert waiting == (0 if reason in wire.LESSON_NO_PACKET_REASONS else 1)
    settled_down(lessons)
    assert len(phone.published) == (reason == "limit_reached"), "no other end is a notice"

    (lessons.bench.tmp_path / "hold").unlink(missing_ok=True)
    lessons.setup = lessons.bench.setup
    lessons.says(answer())
    again = lessons.reflected(if_rev=1)
    assert (again["state"], again["attempt"]) == ("lesson", 2)


def test_a_run_with_no_steps_is_no_packet(lessons: Lessons) -> None:
    lessons.ended(NEXT, step=False)
    assert lessons.reflected(NEXT)["reason"] == "no_steps"


def test_an_end_the_store_refuses_ends_as_a_fault_of_the_bridge_with_what_it_used(lessons: Lessons, monkeypatch) -> None:
    """The store holds an answer to the run once more. What it cannot take must not leave the attempt running."""
    monkeypatch.setattr(service, "Answered", lambda said, held, usage: service.Unanswered("no_login", usage))
    failed = lessons.reflected()
    assert (failed["reason"], failed["usage"]["list_usd"]) == ("bridge_error", 0.09)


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


def test_a_thread_that_cannot_start_ends_the_attempt_at_once(lessons: Lessons, monkeypatch) -> None:
    class NoThread(threading.Thread):
        def start(self) -> None:
            if self.name == "lessons-reflect":
                raise RuntimeError("can't start new thread")
            super().start()

    monkeypatch.setattr(service.threading, "Thread", NoThread)
    assert lessons.press()["run"]["reflection"]["reason"] == "bridge_error"
    monkeypatch.undo()
    assert lessons.reflected(if_rev=1)["state"] == "lesson"


# ── The one notice, when a reflection stops at its cap ────────────────────────────────────────────────────────────────


class Phone:
    """The operator's push channel, with notices on. Nothing leaves this machine: `does` stands where the publish would be."""

    name = "invented"

    def __init__(self, lessons: Lessons, *, on: bool = True, does: Callable[[], bool] = lambda: True) -> None:
        self.published: list[dict] = []
        self.does = does
        self.notifier = lessons.rack.handler.phone
        self.notifier._config_store.set_topic("t" * 32)
        self.notifier._config_store.set_enabled(on)
        self.notifier._sink_factory = lambda _config: self

    def publish(self, **notice) -> bool:
        self.published.append(notice)
        return self.does()


def settled_down(lessons: Lessons) -> None:
    """Every attempt is over, and the thread that would tell of it is gone too."""
    assert lessons.service.wait(WAIT)
    until(lambda: not [thread for thread in threading.enumerate() if thread.name == "lessons-reflect"])


CAPPED = FAILURES["limit_reached"]


def test_one_that_stops_at_its_cap_is_one_notice_with_the_cap_and_no_word_of_the_run(lessons: Lessons) -> None:
    phone = Phone(lessons)
    CAPPED(lessons)
    assert lessons.reflected()["reason"] == "limit_reached"
    settled_down(lessons)
    (notice,) = phone.published
    assert notice["title"] == "1 reflection stopped at its cap"
    assert notice["body"] == "One may use at most 2.00 USD at list price. Press REFLECT under LESSONS to try again."
    assert MARK not in str(notice) and RUN not in str(notice) and HERE not in str(notice)
    counts = lessons.ask("GET", "/lessons/counts")[1]
    assert (counts["waiting"], counts["stopped"]) == (1, 1)
    lessons.says(answer())
    assert lessons.reflected(if_rev=1)["state"] == "lesson"
    settled_down(lessons)
    assert lessons.ask("GET", "/lessons/counts")[1]["stopped"] == 0 and len(phone.published) == 1


def test_three_of_one_reflect_all_are_one_notice_that_says_three(lessons: Lessons) -> None:
    phone = Phone(lessons)
    CAPPED(lessons)
    lessons.ended(NEXT)
    lessons.ended(LAST)
    lessons.running(RUN)
    lessons.press(NEXT)
    lessons.press(LAST)
    lessons.hold(False)
    settled_down(lessons)
    assert [notice["title"] for notice in phone.published] == ["3 reflections stopped at their cap"]
    assert lessons.ask("GET", "/lessons/counts")[1]["stopped"] == 3


def test_a_run_pressed_again_before_the_rest_are_read_counts_by_its_last_end(lessons: Lessons) -> None:
    phone = Phone(lessons)
    CAPPED(lessons)
    lessons.ended(NEXT)
    lessons.running(RUN)
    lessons.press(NEXT)
    real, held = lessons.setup, []

    def setup() -> ReflectorSetup:
        """As the second run's turn comes, the first is pressed again, and its next answer is a draft."""
        if not held:
            held.append(lessons.press(RUN, 1))
        elif len(held) == 1:
            held.append(lessons.says(answer()))
        return real()

    lessons.setup = setup
    lessons.hold(False)
    settled_down(lessons)
    assert (lessons.run(RUN)["reflection"]["state"], lessons.run(NEXT)["reflection"]["reason"]) == ("lesson", "limit_reached")
    assert [notice["title"] for notice in phone.published] == ["1 reflection stopped at its cap"]


def explode() -> bool:
    raise RuntimeError("the network is on fire")


@pytest.mark.parametrize(
    ("on", "does", "tries"),
    [(False, lambda: True, 0), (True, lambda: False, 1), (True, explode, 1)],
    ids=["off", "refused", "raises"],
)
def test_a_notice_that_does_not_go_out_changes_no_end_and_is_not_tried_again(
    lessons: Lessons, on: bool, does, tries: int
) -> None:
    phone = Phone(lessons, on=on, does=does)
    CAPPED(lessons)
    assert lessons.reflected()["reason"] == "limit_reached"
    settled_down(lessons)
    lessons.says(answer())
    lessons.ended(NEXT)
    assert lessons.reflected(NEXT)["state"] == "lesson"
    settled_down(lessons)
    assert len(phone.published) == tries and lessons.run()["reflection"]["reason"] == "limit_reached"


def test_a_notifier_that_raises_itself_changes_nothing_either(lessons: Lessons, monkeypatch) -> None:
    monkeypatch.setattr(lessons.service, "_tell", lambda *_said: 1 / 0)
    CAPPED(lessons)
    assert lessons.reflected()["reason"] == "limit_reached"
    lessons.says(answer())
    assert lessons.reflected(if_rev=1)["state"] == "lesson"


def test_a_notice_that_hangs_holds_no_run_back(lessons: Lessons) -> None:
    let_go = threading.Event()
    phone = Phone(lessons, does=lambda: let_go.wait(WAIT))
    try:
        CAPPED(lessons)
        lessons.press()
        until(lambda: phone.published)
        assert lessons.run()["reflection"]["reason"] == "limit_reached", "its end was stored first"
        lessons.says(answer())
        lessons.ended(NEXT)
        assert lessons.reflected(NEXT)["state"] == "lesson" and not let_go.is_set()
    finally:
        let_go.set()
    settled_down(lessons)
    assert len(phone.published) == 1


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
            assert (status, reply) == (step["status"], expected), step["note"]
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
    def touched() -> ReflectorSetup:
        raise AssertionError("off, so nobody looks for a client or a login")

    fresh.setup = touched
    fresh.ended()
    answers = [fresh.ask("GET", path) for path in READS]
    answers += [fresh.act(action="reflect", run=RUN, if_rev=0), fresh.act({"Origin": PAGE}, action="reflect")]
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
    assert lessons.service.wait(WAIT), "the client is gone, though nobody let it go"
    lessons.switch(True)
    first, second = lessons.run(RUN)["reflection"], lessons.run(NEXT)["reflection"]
    assert (first["reason"], second["reason"], second["sent_at"]) == ("cancelled", "cancelled", None)
    assert first["sent_at"] is not None and first["usage"] is None, "it may have been charged, and nobody knows"
    assert len(lessons.launches) == 1 and lessons.lessons() == []
    lessons.hold(False)
    assert lessons.reflected(if_rev=1)["state"] == "lesson"


def test_another_switch_leaves_a_reflection_alone(lessons: Lessons) -> None:
    lessons.running()
    lessons.switch(True, SHARED_MEMORY)
    lessons.hold(False)
    assert lessons.reflection()["state"] == "lesson"


@pytest.mark.parametrize("moment", ["before the packet", "during the canary"])
def test_a_switch_that_goes_off_before_the_launch_sends_nothing(lessons: Lessons, monkeypatch, moment: str) -> None:
    """The file alone is written here, so what is tested is the last reading before the client starts, and not the cancel that
    comes with the page's switch."""

    def off(*_args: object) -> bool:
        lessons.rack.switches.save({"set": {LEAD_LESSONS: False}})
        return True

    if moment == "during the canary":
        with_call(canary=off)(lessons)
    else:
        real = service.collect_run
        monkeypatch.setattr(service, "collect_run", lambda *args: off() and real(*args))
    lessons.press()
    assert lessons.service.wait(WAIT)
    lessons.switch(True)
    reflection = lessons.run()["reflection"]
    assert (reflection["reason"], reflection["sent_at"], lessons.launches) == ("off", None, [])


def test_an_attempt_that_ended_during_the_checks_is_not_sent(lessons: Lessons) -> None:
    def canary(_isolation: object) -> bool:
        lessons.service.store.settle(RUN, 1, service.Unanswered("cancelled"))
        return True

    with_call(canary=canary)(lessons)
    assert (lessons.reflected()["reason"], lessons.launches) == ("cancelled", [])


# ── A restart ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("ending", ["stopped", "killed"])
def test_a_restart_during_a_call_ends_it_and_sends_nothing(lessons: Lessons, monkeypatch, capsys, ending: str) -> None:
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
        assert last.wait(0), "its client is gone with it"
        assert lessons.press(LAST if lessons.ended(LAST) else LAST)["run"]["reflection"]["reason"] == "interrupted"
    capsys.readouterr()
    lessons.open()
    main_module.open_lessons(lessons.service)
    said = capsys.readouterr()
    assert ("2 interrupted" in said.out) == (ending == "killed") and MARK not in said.out + said.err
    first, second = lessons.run(RUN)["reflection"], lessons.run(NEXT)["reflection"]
    assert (first["reason"], second["reason"], second["sent_at"]) == ("interrupted", "interrupted", None)
    lessons.hold(False)
    assert last.wait(WAIT)
    assert lessons.lessons() == [] and len(lessons.launches) == 1, "a late answer matches nothing, and nothing was sent again"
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
    assert fresh.launches == before, "nothing is sent because a run ended"
    if reflector == "on":
        assert fresh.ask("GET", "/lessons/counts")[1]["waiting"] == 1, "it is there to be pressed, read from its own row"
        assert fresh.stored() == []


# ── Where its text goes, and where it does not ────────────────────────────────────────────────────────────────────


def test_a_reflectors_hook_is_no_sessions(lessons: Lessons) -> None:
    lessons.running()
    (conversation,) = lessons.launches
    before = json.loads(lessons.rack.call("GET", "/snapshot")[1])["sessions"]
    for event in ("SessionStart", "UserPromptSubmit", "Stop"):
        payload = {"session_id": conversation, "prompt": MARK}
        response, text = lessons.rack.call("POST", f"/hook?event={event}", payload, pane=PANE_OF["rs-dev-d"])
        assert response.status == 200 and json.loads(text) == {"ok": True, "ignored": "a reflection's own client"}
    assert json.loads(lessons.rack.call("GET", "/snapshot")[1])["sessions"] == before
    assert not lessons.service.is_reflector(None) and not lessons.service.is_reflector("another")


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
    lessons.prints(f"{MARK} {TOKEN}")
    lessons.reflected(NEXT)
    status, reply = lessons.act(action="drop", id=lesson, if_rev=2)
    assert status == 422 and MARK not in json.dumps(reply), "a refusal quotes nothing"
    hooks = [
        lessons.rack.call("POST", f"/hook?event={event}", {"session_id": "x"}, pane=PANE_OF[session])[1]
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
