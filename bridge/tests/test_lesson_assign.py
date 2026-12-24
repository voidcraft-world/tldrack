"""What a step is given at its first spawn (`tldrack/lessons/assign.py`, inside `LeadRuns.note_spawn`): one arm for each step,
exactly one of every three held out, the first choice kept, no fault that costs a worker, and a lead that hears nothing.

Every run, step, lesson and repository here is invented."""

from __future__ import annotations

import json
import random
import secrets
import sqlite3
import threading
import uuid
from collections.abc import Callable, Iterator
from itertools import count
from pathlib import Path

import pytest
from held_db import HeldRackDb
from lead_fakes import H1, build, launch_and_start, ok, publish, repo_row, worker_appears
from lead_fakes import Clock as LeadClock
from test_findings import HeldDb
from test_lesson_store import FOREIGN, HERE, NEXT, RUN, T0, THERE, Rack, decide, drafted, head
from test_memory_routes import build_rack

from tldrack import rack_db
from tldrack.features import LEAD_LESSONS
from tldrack.lead.runs import LeadError, LeadRuns
from tldrack.lessons import store as lesson_store
from tldrack.lessons.assign import CHOOSE_SECONDS, StepLessons
from tldrack.lessons.service import LessonService
from tldrack.lessons.store import LessonRefused
from tldrack.rack_db import RackDb

OPEN, OTHER, NOWHERE = "R0201-ab12", "R0201-cd34", "R0201-ef56"
FITS, FITS_NOT = "Files:\n  store/pantry.sql\n\nChange: Count each jar.", "Change: Water the fern."
SCOPE = {"paths": ["store/*.sql"], "terms": []}


class Field(Rack):
    """The lessons' invented rack, with open runs whose steps can be spawned as a bridge spawns them."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.db = HeldRackDb(self.path)
        self.on = True
        self.draw = random.Random(20).random
        self.lessons = self.store(self.db)
        self.lessons.note_on()
        for run, repository in ((RUN, HERE), (NEXT, HERE), (FOREIGN, THERE)):
            self.ended(run, T0 + 10, repository)
        self.clock.now = T0 + 100
        for run, repository in ((OPEN, HERE), (OTHER, THERE), (NOWHERE, None)):
            row = {"title": "A run", "lead_identity": run, "parallel_max": 3, "spawn_cap": 999, "created_at": T0}
            scope = json.dumps({"kind": "whole"})
            self.add("lead_runs", id=run, state="open", repo=repository, scope=scope, **row)

    def add(self, table: str, **row) -> None:
        db = getattr(self, "db", None) or RackDb(self.path)
        with db.write() as conn:
            conn.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))

    def kept(self, run: str = RUN, scope: dict | None = None) -> str:
        lesson = drafted(self.lessons, run, scope=scope or SCOPE)
        decide(self.lessons, "keep", lesson, 1)
        return lesson

    def hook(self, db: RackDb | None = None) -> StepLessons:
        return StepLessons(self.store(db or self.db), on=lambda: self.on, chance=lambda: self.draw())

    def runs_on(self, db: RackDb | None = None) -> LeadRuns:
        """The LEAD's store of a bridge, a new one each time."""
        return LeadRuns(db or self.db, clock=self.clock, first_spawn=self.hook(db))

    def pending(self, step: str, run: str = OPEN, brief: str = FITS, kind: str = "change") -> str:
        row = {"title": f"Step {step}", "brief": brief, "kind": kind, "lane": "claude", "after": "[]", "state": "pending"}
        self.add("lead_steps", run_id=run, step_id=step, ord=int(step[1:]), **row)
        return step

    def spawn(self, step: str, run: str = OPEN, runs: LeadRuns | None = None, state: str = "pending", **more) -> dict:
        claimed = {"branch": "b", "session": "s", "profile": "a", "follow_up": False, **more}
        return (runs or self.runs_on()).note_spawn(run, step, expect=(state,), **claimed)

    def given(self, step: str = "S1", run: str = OPEN) -> tuple[str, list[str]] | None:
        """The arm a step has, and the lessons stored with it."""
        with self.db.read() as conn:
            row = conn.execute("SELECT arm, lessons FROM lesson_assignments WHERE run_id = ? AND step_id = ?", (run, step))
            found = row.fetchone()
        return (found["arm"], [lesson["id"] for lesson in json.loads(found["lessons"])]) if found else None

    def unassigned(self) -> int:
        with self.db.read() as conn:
            return conn.execute("SELECT unassigned FROM lesson_switch").fetchone()[0]


@pytest.fixture
def field(tmp_path: Path) -> Field:
    return Field(tmp_path)


# ── The arms ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_exactly_one_of_every_three_matching_steps_of_a_repository_is_held_out(field):
    """300 matching steps, with another repository's and some that match nothing between them, on a new bridge each time."""
    here, there = field.kept(), field.kept(FOREIGN)
    arms = []
    for n in range(1, 301):
        field.spawn(field.pending(f"S{n}"))
        arm, lessons = field.given(f"S{n}")
        arms.append(arm)
        assert lessons == [here], "a held-out step stores the lesson it would have had"
        if n % 7 == 0:
            field.spawn(field.pending(f"S{n}", OTHER), OTHER)
            assert field.given(f"S{n}", OTHER)[1] == [there]
            field.spawn(field.pending(f"S{1000 + n}", brief=FITS_NOT))
            assert field.given(f"S{1000 + n}") == ("no_match", [])
    threes = [arms[n : n + 3] for n in range(0, 300, 3)]
    assert all(sorted(three) == ["given", "given", "held_out"] for three in threes)
    places = [three.index("held_out") for three in threes]
    assert all(places.count(place) > 20 for place in range(3)), "and its place in the three is not fixed"
    assert field.unassigned() == 0


@pytest.mark.parametrize(
    ("draws", "place"), [([0.33], 0), ([0.34, 0.49], 1), ([0.34, 0.5, 0.999999], 2), ([0.999999, 0.999999, 0.999999], 2)]
)
def test_each_place_of_the_three_has_even_odds(field, draws, place):
    """A third for the first, half of what is left for the second, and the third takes the rest."""
    field.kept()
    left = iter(draws)
    field.draw = lambda: next(left)
    for n in range(1, 4):
        field.spawn(field.pending(f"S{n}"))
    assert [field.given(f"S{n}")[0] == "held_out" for n in range(1, 4)] == [n == place for n in range(3)]


def test_a_step_gets_the_two_that_fit_best(field):
    field.draw = lambda: 0.9
    field.ended("R0104-ab12", T0 + 10)
    loose = field.kept(RUN, {"paths": [], "terms": ["jar"]})
    best = field.kept(NEXT)
    wide = field.kept("R0104-ab12", {"paths": ["**"], "terms": []})
    field.spawn(field.pending("S1"))
    assert field.given() == ("given", [best, wide]) and loose
    match = field.lessons.detail({"id": best})["assignments"][0]["lessons"][0]["match"]
    assert match == {"paths": [{"glob": "store/*.sql", "path": "store/pantry.sql"}], "terms": []}


# ── What is given to nobody ───────────────────────────────────────────────────────────────────────────────────────


def test_another_repositorys_lesson_never_matches(field):
    field.kept(FOREIGN, {"paths": ["**"], "terms": ["jar"]})
    field.spawn(field.pending("S1"))
    assert field.given() == ("no_match", [])


@pytest.mark.parametrize("left", ["a draft", "dropped", "retired", "paused", "expired"])
def test_only_a_kept_lesson_that_is_not_expired_is_given(field, left):
    lesson = drafted(field.lessons, scope=SCOPE)
    if left == "dropped":
        decide(field.lessons, "drop", lesson, 1)
    elif left != "a draft":
        decide(field.lessons, "keep", lesson, 1)
    if left == "retired":
        decide(field.lessons, "retire", lesson, 2)
    if left == "paused":
        field.draw = lambda: 0.9
        field.spawn(field.pending("S9"))
        field.lessons.wrong({"lesson": lesson, "reason": "It is gone."}, OPEN, "S9")
    if left == "expired":
        field.clock.now = head(field.lessons, lesson)["expires_at"]
    field.spawn(field.pending("S1"))
    assert field.given() == ("no_match", [])


@pytest.mark.parametrize("why", ["the switch is off", "a report step", "no repository key", "a key of another form"])
def test_nothing_is_stored(field, why):
    field.kept(scope={"paths": ["**"], "terms": []})
    run = NOWHERE if why == "no repository key" else OPEN
    if why == "the switch is off":
        field.on = False
    if why == "a key of another form":
        with field.db.write() as conn:
            conn.execute("UPDATE lead_runs SET repo = '/srv/recipe-box' WHERE id = ?", (OPEN,))
    field.pending("S1", run, kind="report" if why == "a report step" else "change")
    before = field.rows()
    assert field.spawn("S1", run)["state"] == "spawning"
    assert field.rows() == before


# ── Once ──────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("follow_up", [False, True], ids=["a respawn", "a follow-up"])
@pytest.mark.parametrize("first", ["matched", "matched nothing", "spawned while off"])
def test_a_later_spawn_keeps_the_first_choice(field, first, follow_up):
    if first == "matched":
        field.kept()
    field.on = first != "spawned while off"
    field.spawn(field.pending("S1"))
    chosen = field.given()
    assert (chosen is None) == (first == "spawned while off")
    field.on = True
    field.kept(NEXT, {"paths": ["store/pantry.sql"], "terms": ["jar"]})
    before = field.rows()
    assert field.spawn("S1", state="spawning", follow_up=follow_up)["attempts"] == 2
    assert field.given() == chosen and field.rows() == before
    assert field.unassigned() == 0


def at_once(field: Field, *steps: str) -> list[object]:
    """Two bridges claim: the first stops just before its COMMIT, and the second has to wait for it."""
    held, results = HeldDb(field.path), {}

    def claim(place: int, db: RackDb) -> None:
        try:
            results[place] = field.spawn(steps[place], runs=field.runs_on(db))
        except LeadError as refused:
            results[place] = refused

    one = threading.Thread(target=claim, args=(0, held))
    two = threading.Thread(target=claim, args=(1, RackDb(field.path)))
    one.start()
    assert held.inside.wait(10)
    two.start()
    two.join(0.3)
    assert two.is_alive()
    held.release.set()
    one.join(10)
    two.join(10)
    return [results[0], results[1]]


def test_two_steps_at_once_get_a_row_each_and_never_both_go_without(field):
    field.kept()
    field.draw = lambda: 0.0
    at_once(field, field.pending("S1"), field.pending("S2"))
    assert [field.given(step)[0] for step in ("S1", "S2")] == ["held_out", "given"]


def test_one_step_claimed_twice_at_once_has_one_row_and_one_worker(field):
    field.kept()
    field.pending("S1")
    claimed, refused = at_once(field, "S1", "S1")
    assert claimed["state"] == "spawning" and refused.status == 409
    with field.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lesson_assignments").fetchone()[0] == 1


# ── A fault ───────────────────────────────────────────────────────────────────────────────────────────────────────


def broken(field: Field, _patch) -> None:
    with field.db.write() as conn:
        conn.execute("DROP TABLE lesson_assignments")


def gone(field: Field, _patch) -> None:
    broken(field, _patch)
    with field.db.write() as conn:
        conn.execute("DROP TABLE lesson_switch")


def unreadable(field: Field, _patch) -> None:
    with field.db.write() as conn:
        conn.execute("UPDATE lessons SET words = '{'")


def full(_field: Field, patch) -> None:
    patch.setattr(lesson_store, "LESSON_STORE_MAX_BYTES", lesson_store.LESSON_STORE_DECISION_BYTES)


def locked(field: Field, patch) -> None:
    """The store asks for a lock of its own, which the claim holds."""
    patch.setattr(rack_db, "BUSY_TIMEOUT", 0.05)

    def assign(_store, _conn, _step):
        with RackDb(field.path).write():
            raise AssertionError("the claim holds the lock")

    patch.setattr(lesson_store.LessonStore, "assign", assign)


def undone(field: Field, _patch) -> None:
    """SQLite undoes the whole transaction, as on a full disk."""
    with field.db.write() as conn:
        conn.execute("CREATE TRIGGER planted AFTER INSERT ON lesson_assignments BEGIN SELECT RAISE(ROLLBACK, 'planted'); END")


def undone_twice(field: Field, patch) -> None:
    undone(field, patch)
    with field.db.write() as conn:
        conn.execute("CREATE TRIGGER planted_too AFTER UPDATE ON lesson_switch BEGIN SELECT RAISE(ROLLBACK, 'planted'); END")


@pytest.mark.parametrize(
    ("fault", "counted"),
    [(broken, 1), (gone, None), (unreadable, 1), (full, 1), (locked, 1), (undone, 1), (undone_twice, 0)],
    ids=lambda value: value.__name__ if callable(value) else "",
)
def test_a_fault_of_the_store_costs_the_row_and_never_the_worker(field, monkeypatch, fault: Callable, counted):
    field.kept()
    field.pending("S1")
    fault(field, monkeypatch)
    step = field.spawn("S1", session="wt-1")
    assert (step["state"], step["attempts"], step["worker_session"]) == ("spawning", 1, "wt-1")
    with field.db.read() as conn:
        assert conn.execute("SELECT spawns FROM lead_runs WHERE id = ?", (OPEN,)).fetchone()[0] == 1
        events = conn.execute("SELECT kind FROM lead_events WHERE run_id = ?", (OPEN,)).fetchall()
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert [event["kind"] for event in events] == ["spawned"]
        if "lesson_assignments" in tables:
            assert conn.execute("SELECT COUNT(*) FROM lesson_assignments").fetchone()[0] == 0
    if counted is not None:
        assert field.unassigned() == counted
    monkeypatch.undo()
    assert field.spawn("S1", state="spawning")["attempts"] == 2, "and a respawn is as ever"


def test_a_failed_part_is_undone_alone(field):
    """What `chosen` wrote before it failed goes, and the claim beside it stays."""

    class Listener:
        def chosen(self, conn, _run, _step):
            conn.execute("UPDATE lead_runs SET title = 'changed'")
            raise sqlite3.IntegrityError("planted")

        def missed(self, conn):
            conn.execute("UPDATE lead_runs SET report = 'missed'")

    runs = field.runs_on()
    runs.first_spawn = Listener()
    field.spawn(field.pending("S1"), runs=runs)
    run = runs.run(OPEN)
    assert (run["title"], run["report"], run["spawns"]) == ("A run", "missed", 1)


def test_choosing_that_takes_too_long_is_a_fault_like_any_other(field):
    field.kept()
    field.kept(NEXT)
    ticks = count(0, CHOOSE_SECONDS * 0.6)
    runs = field.runs_on()
    runs.first_spawn = StepLessons(field.lessons, on=lambda: True, elapsed=lambda: next(ticks))
    assert field.spawn(field.pending("S1"), runs=runs)["state"] == "spawning"
    assert field.given() is None and field.unassigned() == 1


def test_a_spawn_that_is_refused_stores_nothing(field):
    field.kept()
    field.pending("S1")
    with field.db.write() as conn:
        conn.execute("UPDATE lead_runs SET spawn_cap = 0 WHERE id = ?", (OPEN,))
    before = field.rows()
    with pytest.raises(LeadError):
        field.spawn("S1")
    assert field.rows() == before


# ── What the lead hears ───────────────────────────────────────────────────────────────────────────────────────────


def told(root: Path, patch, mode: str) -> tuple[str, list[str], list[str]]:
    """One run led from its launch to its end: everything a lead or its worker was answered, was typed or can read of the
    run, as text, but for the workers' briefs; the arms stored when each worker was made; and those briefs. The same names
    and ids every time."""
    names = random.Random(7)
    patch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=names.getrandbits(128), version=4))
    patch.setattr(secrets, "token_hex", lambda n=32: f"{names.getrandbits(8 * n):0{2 * n}x}")
    patch.setattr(secrets, "token_urlsafe", lambda _n=32: f"{names.getrandbits(172):043x}")
    root.mkdir()
    field = Field(root)
    for run in (OPEN, OTHER, NOWHERE):
        with field.db.write() as conn:
            conn.execute("DELETE FROM lead_runs WHERE id = ?", (run,))
    lesson = field.kept(scope={"paths": [], "terms": ["step"]})
    field.clock = LeadClock(field.clock.now)
    service, fake, clock = build(root, field.clock, db=field.db)
    fake.worktree.repos = [repo_row(HERE, "/repo", default=True)]
    draws = iter([0.9, 0.0])
    if mode != "no feature":
        field.on = mode != "off"
        field.draw = lambda: next(draws)
        service.runs.first_spawn = hook = field.hook()
        service.bridge.lessons_for = hook.shown
        if mode == "full":
            patch.setattr(lesson_store, "LESSON_STORE_MAX_BYTES", 0)
    arms, said, briefs = [], [], []
    make = fake.worktree.handle_post

    def handle_post(path, query, body):
        if path == "/create":
            arms.append((field.given(body["branch"].rsplit("-", 1)[-1].upper(), run_id) or ("nothing",))[0])
        return make(path, query, body)

    fake.worktree.handle_post = handle_post

    def say(verb: str, payload: dict, caller: str) -> None:
        said.append((verb, service.handle(verb, payload, caller)))

    def look() -> None:
        clock.now += 30
        service.tick()
        said.append(("state", service.state_view()))
        said.append(("prompts", [service.hook_prompt(row["session"]) for row in fake.rows]))
        said.append(("rows", [service.row_fields(row) for row in fake.rows]))
        say("status", {}, lead)

    lead, run_id = launch_and_start(service, fake)
    ok(service.handle("step", {"steps": [{"id": "S4", "title": "step S4", "brief": "find out", "kind": "report"}]}, lead))
    for step in ("S1", "S2"):
        say("spawn", {"step": step}, lead)
        look()
        worker = worker_appears(service, fake, lead, step, run_id)
        briefs.append(ok(service.handle("brief", {}, worker))["text"].replace(str(root), "ROOT"))
        say("tell", {"step": step, "text": "Mind the jars."}, lead)
        say("peek", {"step": step}, lead)
        say("ask", {"text": "Which jar?", "blocking": True}, worker)
        look()
    branch = service.runs.step(run_id, "S1")["branch"]
    say("ready", {"title": "Done", "body": "All of it.", "head": H1}, service.runs.step(run_id, "S1")["worker_session"])
    publish(fake, branch)
    look()
    say("spawn", {"step": "S3"}, lead)
    say("spawn", {"step": "S3"}, lead)
    say("abandon", {"step": "S3", "reason": "not now"}, lead)
    # A worker says its lesson is wrong. Its own answer may differ from mode to mode, and nothing else may.
    nothing = {"setup": lambda: pytest.fail("nothing is sent"), "tell": lambda *_: None}
    lessons = LessonService(field.lessons, on=lambda: field.on and mode != "no feature", **nothing)
    wrong = {"lesson": lesson, "reason": "The jar is gone."}

    def reported(sent, worker: tuple[str, str] | None) -> tuple[int, dict]:
        try:
            return 200, lessons.wrong(sent, worker)
        except LessonRefused as refused:
            return refused.status, refused.reply()

    service.bridge.lesson_wrong = reported
    status, _ = service.handle("lesson", wrong, service.runs.step(run_id, "S1")["worker_session"])
    assert (status, head(field.lessons, lesson)["state"]) == {
        "on": (200, "paused"),
        "full": (422, "kept"),
    }.get(mode, (503, "kept"))
    say("whoami", {}, lead)
    look()
    with field.db.read() as conn:
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        for table in tables:
            if not table.startswith(("lesson", "sqlite")):
                said.append((table, [tuple(row) for row in conn.execute(f"SELECT * FROM {table}")]))
    said += [("typed", fake.typed), ("pushed", fake.pushes), ("made", fake.worktree.creates), ("asked", fake.worktree.calls)]
    patch.undo()
    return json.dumps(said, indent=1, default=str).replace(str(root), "ROOT"), arms, briefs


def test_a_lead_is_answered_the_same_bytes_whatever_becomes_of_lessons(tmp_path):
    patch = pytest.MonkeyPatch()
    heard, arms, briefs = {}, {}, {}
    for mode in ("no feature", "off", "on", "full"):
        heard[mode], arms[mode], briefs[mode] = told(tmp_path / mode.replace(" ", "-"), patch, mode)
    assert arms["on"] == ["given", "held_out", "given"], "each arm is stored before its worker is made"
    assert arms["no feature"] == arms["off"] == arms["full"] == ["nothing"] * 3
    assert len(heard["no feature"]) > 10_000 and '"spawned"' in heard["no feature"]
    assert heard["off"] == heard["no feature"]
    assert heard["on"] == heard["no feature"]
    assert heard["full"] == heard["no feature"]
    given, held_out = briefs["on"]
    assert "Lessons from earlier runs" in given, "and the lessons were read by a worker, not only stored"
    assert held_out == briefs["no feature"][1]
    assert briefs["off"] == briefs["full"] == briefs["no feature"]


# ── The bridge ────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def bridge(tmp_path, monkeypatch) -> Iterator[tuple]:
    field = Field(tmp_path)
    rack, httpd = build_rack(tmp_path, monkeypatch, on=False)
    yield field, rack
    httpd.shutdown()
    httpd.server_close()


def test_the_bridge_asks_its_own_switch_at_every_spawn(bridge):
    """It is wired, on this machine's clock: the invented rack's is ahead of it, so its lesson is not expired."""
    field, rack = bridge
    field.kept()
    runs = rack.handler.lead.runs
    for step, on in (("S1", False), ("S2", True), ("S3", False)):
        rack.switches.save({"set": {LEAD_LESSONS: on}})
        field.spawn(field.pending(step), runs=runs)
        assert (field.given(step) is not None) == on
        assert len(rack.handler.lead.bridge.lessons_for(OPEN, step)) == (on and field.given(step)[0] == "given")
