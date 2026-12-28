"""The lessons' store (`tldrack/lessons/store.py`): the wire's exchange replayed step for step, one result of two presses at
once, attempts that end once, decisions that outlive a restart, caps that refuse and never evict, history that nothing can
edit, repositories kept apart, and a rack.sqlite from before the store that migrates in place."""

from __future__ import annotations

import copy
import json
import re
import sqlite3
import threading
from contextlib import closing
from itertools import count
from pathlib import Path

import pytest
from test_findings import HeldDb
from test_shared_memory import Clock

from tldrack import rack_db
from tldrack.findings import compact_json, utf8_bytes
from tldrack.lessons import store as lesson_store
from tldrack.lessons import wire
from tldrack.lessons.store import Answered, LessonRefused, LessonStore, Unanswered
from tldrack.rack_db import RackDb
from tldrack.review_wire import digest_of

FIXTURES = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures"
EXCHANGE = json.loads((FIXTURES / "lessons-exchange.json").read_text(encoding="utf-8"))
DRAFTS = json.loads((FIXTURES / "lesson-drafts.json").read_text(encoding="utf-8"))
PACKET, ANSWERS = DRAFTS["packet"], DRAFTS["answers"]
KNOWN = ANSWERS["same_as"]["same_as"]
HERE, THERE = "sample-app-0a1b2c3d", "other-app-0a1b2c3d"
RUN, NEXT, FOREIGN, EARLY = "R0102-ab12", "R0103-ab12", "R0102-cd34", "R0101-ab12"
T0 = 1_900_000_000
DIGEST = digest_of("a packet")
USAGE = next(step["settle"]["usage"] for step in EXCHANGE["steps"] if "answer" in step.get("settle", ()))
TABLES = ("lesson_switch", "lessons", "lesson_entries", "lesson_reflections", "lesson_assignments")
#: What the routes answer before the store is asked: the switch, the decision secret, the worker's pane.
ROUTES_OWN = ("off", "not_operator", "no_worker")


class Rack:
    """An invented rack: its file, the runs in it, and stores that open it as another bridge would."""

    def __init__(self, root: Path) -> None:
        self.path, self.runs = root / "rack.sqlite", root / "runs"
        self.clock, self.ids = Clock(T0), count(1)

    def store(self, db: RackDb | None = None) -> LessonStore:
        return LessonStore(db or RackDb(self.path), self.runs, clock=self.clock, new_id=lambda: f"L-{next(self.ids):08x}")

    def add(self, table: str, **row) -> None:
        with RackDb(self.path).write() as conn:
            conn.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))

    def ended(self, run: str, at: float, repository: str | None = HERE, title: str = "A run", friction: bool = True) -> None:
        row = {"title": title, "lead_identity": "i", "parallel_max": 3, "spawn_cap": 9, "created_at": at - 100}
        self.add("lead_runs", id=run, state="ended", ended_at=at, repo=repository, **row)
        if friction:
            self.add("lead_events", run_id=run, at=at - 10, kind="ci", step_id="S1", detail='{"ci":"failing"}', wakes=0)

    def step(self, run: str, step: str, title: str, brief: str, spawned_at: float | None, kind: str = "change") -> None:
        row = {"title": title, "brief": brief, "kind": kind, "lane": "claude", "after": "[]", "state": "closed"}
        self.add("lead_steps", run_id=run, step_id=step, ord=int(step[1:]), spawned_at=spawned_at, **row)

    def rows(self) -> list[tuple]:
        """Every stored row of the five tables: what "nothing was stored" is checked against."""
        with RackDb(self.path).read() as conn:
            return [tuple(row) for table in TABLES for row in conn.execute(f"SELECT * FROM {table}")]


def everything(path: Path) -> tuple[int, dict[str, str], dict[str, list[dict]]]:
    """The version of a store, what each of its tables, indexes and triggers was made with, and every row. Opened as a file, so
    nothing migrates it."""
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        made = {row["name"]: row["sql"] for row in conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL")}
        tables = [row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        rows = {name: [dict(row) for row in conn.execute(f'SELECT * FROM "{name}"')] for name in tables}
        return conn.execute("PRAGMA user_version").fetchone()[0], made, rows


def as_before(rack: Rack, path: Path, version: int, monkeypatch) -> None:
    """At `path`, a store of the bridge that stopped at rung `version`, with the runs and the lessons of `rack` in the columns it
    had. Today's store cannot write it, for it asks for today's columns."""
    with monkeypatch.context() as patch:
        patch.setattr(rack_db, "MIGRATIONS", rack_db.MIGRATIONS[:version])
        patch.setattr(rack_db, "SCHEMA_VERSION", version)
        with RackDb(path).read():
            pass
    _version, _made, rows = everything(rack.path)
    with closing(sqlite3.connect(path)) as conn, conn:
        for table in ("lead_runs", "lead_steps", "lead_events", *TABLES):
            had = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            values = [tuple(row[name] for name in had) for row in rows[table]]
            conn.executemany(f"INSERT INTO {table} ({','.join(had)}) VALUES ({','.join('?' * len(had))})", values)


@pytest.fixture
def rack(tmp_path: Path) -> Rack:
    """Lessons are on, and one run of each of two repositories ended after that."""
    rack = Rack(tmp_path)
    rack.store().note_on()
    rack.ended(EARLY, T0 - 50)
    for run, repository in ((RUN, HERE), (NEXT, HERE), (FOREIGN, THERE)):
        rack.ended(run, T0 + 10, repository)
    rack.clock.now = T0 + 100
    return rack


def test_run_context_keeps_the_rack_name_and_explains_an_older_run_without_a_report(rack):
    store = rack.store()
    with store.db.write() as conn:
        conn.execute("UPDATE lead_runs SET lead_session = 'lead-a-0101-1234', title = 'Spring menu'")
        conn.execute("UPDATE lead_runs SET report = ? WHERE id = ?", ("Served\n" + "x" * 1200, RUN))
        conn.execute("UPDATE lead_runs SET lead_session = 'kitchen' WHERE id = ?", (FOREIGN,))
    rack.step(NEXT, "S1", "Serve\nthe soup", "private brief", T0)
    pr = "https://github.com/example/shop/pull/12"
    for run, kind, detail in [(RUN, "ended", {"lead_name": "spring-menu-2"}), (NEXT, "asked", {}), (NEXT, "merged", {"pr": pr})]:
        rack.add("lead_events", run_id=run, at=T0, kind=kind, detail=json.dumps(detail), wakes=0)
    rows = {row["run"]: row["context"] for row in store.runs({"runs": "waiting", "limit": 25})["runs"]}
    assert rows[RUN]["lead_name"] == "spring-menu-2" and "inferred" not in rows[RUN]
    assert len(rows[RUN]["report"]) == wire.LESSON_EXCERPT_MAX
    assert rows[FOREIGN]["lead_session"] == "kitchen" and "lead_name" not in rows[FOREIGN]
    assert rows[NEXT] == {
        "lead_session": "lead-a-0101-1234",
        "lead_name": "spring-menu",
        "inferred": True,
        "first_step": "Serve the soup",
        "merged_pr": pr,
        "steps": 1,
        "merges": 1,
        "questions": 1,
        "failed_checks": 1,
    }
    assert press(store, NEXT).run["context"] == rows[NEXT]


def press(store: LessonStore, run: str = RUN, if_rev: int = 0):
    return store.reflect({"action": "reflect", "run": run, "if_rev": if_rev})


def answered(outcome: str = "lesson", **changes) -> Answered:
    answer = copy.deepcopy(ANSWERS[outcome])
    if outcome == "lesson":
        answer["lesson"].update(changes)
    elif changes:
        answer.update(changes)
    return Answered(answer, copy.deepcopy(PACKET["evidence"]), USAGE)


def drafted(store: LessonStore, run: str = RUN, **changes) -> str:
    """A run read to its end: the id of the lesson it drafted."""
    press(store, run)
    store.sending(run, 1, DIGEST)
    return store.settle(run, 1, answered(**changes)).reflection["lesson"]


def decide(store: LessonStore, decision: str, lesson: str, if_rev: int, **more):
    return store.decide({"action": decision, "id": lesson, "if_rev": if_rev, **more})


def give(store: LessonStore, lesson: str | None, step: str = "S1", run: str = "R0104-ab12", repository: str = HERE, arm="given"):
    match = {"paths": [], "terms": ["view"]}
    lessons = [{"id": lesson, "match": match}] if lesson else []
    chosen = {"run": run, "step": step, "title": "A step", "repository": repository, "arm": arm, "lessons": lessons}
    with store.db.write() as conn:
        return store.assign(conn, chosen)


def head(store: LessonStore, lesson: str) -> dict:
    return store.detail({"id": lesson})["lesson"]


def refusal(call, *args, **more) -> LessonRefused:
    with pytest.raises(LessonRefused) as refused:
        call(*args, **more)
    return refused.value


# ── The wire's exchange, replayed against the store ───────────────────────────────────────────────────────────────


def exchange_rack(root: Path) -> Rack:
    """The rack of the exchange: the past steps its previews look at, the newest start first."""
    rack = Rack(root)
    rack.clock.now = EXCHANGE["switched_on"]
    rack.store().note_on()
    ends = {step["end"]["run"] for step in EXCHANGE["steps"] if "end" in step}
    for place, past in enumerate(EXCHANGE["past"]):
        files = "".join(f"\n  {path}" for path in past["paths"])
        listed = f"Files:{files}\n\n" if files else ""
        rack.step(past["run"], past["step"], past["title"], f"{listed}Change: {past['words']}", 1_750_000_000 - place)
        if past["run"] not in ends:
            ends.add(past["run"])
            rack.ended(past["run"], 1_750_000_000, past["repository"])
    # What a preview leaves out: a step nobody started, and a report.
    rack.step("R0408-0c3d", "S8", "Rename column", "store/a.sql", None)
    rack.step("R0409-0b2c", "S9", "Rename column in a view", "store/a.sql", 1_760_000_000, kind="report")
    return rack


def answer(rack: Rack, store: LessonStore, step: dict) -> tuple[int, object]:
    try:
        if "act" in step:
            action = wire.check_action(step["act"])
            if action["action"] == "reflect":
                return 200, {"ok": True, **store.reflect(action)._asdict()}
            return 200, {"ok": True, "lesson": store.decide(action)}
        if "wrong" in step:
            worker = EXCHANGE["workers"][step["as"]]
            return 200, {"ok": True, **store.wrong(wire.check_wrong(step["wrong"]), worker["run"], worker["step"])._asdict()}
        if "brief" in step:
            worker = EXCHANGE["workers"][step["as"]]
            return 200, {"lessons": store.brief(worker["run"], worker["step"])}
        if "count" in step:
            return 200, store.counts()
        if "read" in step:
            read = wire.read_request(step["read"])
            kind = next((name for name in ("id", "preview", "runs") if name in read), "page")
            return 200, {"id": store.detail, "preview": store.preview, "runs": store.runs, "page": store.page}[kind](read)
        if "import" in step:
            return 200, store.import_kept(step["import"])._asdict()
        if "assign" in step:
            with store.db.write() as conn:
                return 200, store.assign(conn, step["assign"])
        return 200, settle(rack, store, step["settle"])
    except LessonRefused as refused:
        return refused.status, refused.reply()
    except wire.LessonInvalid:
        return 400, {"ok": False, "code": "invalid", "error": ""}


def before_context(reply: dict) -> dict:
    """A reply as both exchanges have it, which are from before a finished run said what it went through: each run in it without its
    `context`, which is always there."""
    for run in (reply.get("run"), *(reply.get("runs") or [])):
        if isinstance(run, dict) and "friction" in run:
            context = run.pop("context")
            assert context["failed_checks"] == int(run["friction"]) and not context["questions"]
    return reply


def before_applied(reply: dict) -> dict:
    """A reply as `EXCHANGE` has it, which is from before a lesson could be applied or come from a problem
    (`schemas/tests/reference-lessons.ts`): each lesson in it without the seven fields that say so. All seven are always there."""
    before_context(reply)
    for lesson in (reply.get("lesson"), *(reply.get("lessons") or [])):
        if isinstance(lesson, dict) and "seq" in lesson:
            fate = [
                lesson.pop(name)
                for name in ("runs", "claim", "applied", "came_back", "again_problems", "came_back_problems", "back")
            ]
            assert isinstance(fate[0], int) and fate[1:] == [None] * 6
    return reply


def settle(rack: Rack, store: LessonStore, said: dict) -> dict:
    (run,) = [run for run in store.runs({"runs": "all", "limit": 100})["runs"] if run["run"] == said["run"]]
    attempt, now = run["rev"], rack.clock.now
    if said["sent_at"] is not None:
        rack.clock.now = said["sent_at"]
        assert store.sending(said["run"], attempt, said["packet_digest"]).changed
        rack.clock.now = now
    end = (
        Answered(said["answer"], said["evidence"], said["usage"])
        if "answer" in said
        else Unanswered(said["reason"], said["usage"])
    )
    settled = store.settle(said["run"], attempt, end)
    assert settled.changed
    return settled.reflection


@pytest.mark.parametrize("reopened", [False, True], ids=["one bridge", "a restart before every step"])
def test_the_wire_exchange_replays_against_the_store(tmp_path, reopened):
    """Every status and every reply, field for field, but for a refusal's wording."""
    rack = exchange_rack(tmp_path)
    store, asked = rack.store(), 0
    for step in EXCHANGE["steps"]:
        rack.clock.now = step["at"]
        if "end" in step:
            ended = step["end"]
            rack.ended(ended["run"], step["at"], ended["repository"], ended["title"], ended["friction"])
            continue
        if step["reply"].get("code") in ROUTES_OWN:
            continue
        if reopened:
            store = rack.store()
        status, reply = answer(rack, store, step)
        expected = dict(step["reply"])
        if status != 200:
            assert reply.pop("error") is not None and expected.pop("error")
        assert (status, before_applied(reply)) == (step["status"], expected), step["note"]
        asked += 1
    assert asked == sum("reply" in step and step["reply"].get("code") not in ROUTES_OWN for step in EXCHANGE["steps"]) > 80


# ── Two at once ───────────────────────────────────────────────────────────────────────────────────────────────────


def race(rack: Rack, first, second) -> tuple[object, object]:
    """`first(store)` stops just before its COMMIT; `second(store)` starts meanwhile on a store of its own and must wait."""
    held, results = HeldDb(rack.path), {}

    def run(name, call, store):
        try:
            results[name] = call(store)
        except LessonRefused as refused:
            results[name] = refused

    one = threading.Thread(target=run, args=("one", first, rack.store(held)))
    one.start()
    assert held.inside.wait(10)
    two = threading.Thread(target=run, args=("two", second, rack.store()))
    two.start()
    two.join(0.3)
    assert two.is_alive(), "the second writer waits for the first one's transaction"
    held.release.set()
    one.join(10)
    two.join(10)
    return results["one"], results["two"]


def test_two_presses_at_once_start_one_attempt(rack):
    first, second = race(rack, press, press)
    assert (first.replayed, second.replayed) == (False, True)
    assert first.run == second.run and first.run["rev"] == 1


@pytest.mark.parametrize("one, other, state", [("keep", "drop", "kept"), ("drop", "keep", "dropped")])
def test_keep_and_drop_at_one_rev_give_one_decision(rack, one, other, state):
    lesson = drafted(rack.store())
    decided, refused = race(rack, lambda s: decide(s, one, lesson, 1), lambda s: decide(s, other, lesson, 1))
    assert decided["state"] == state
    assert refused.code == "stale_rev" and refused.reply()["lesson"] == decided == head(rack.store(), lesson)


def test_one_report_sent_twice_at_once_is_one_report(rack):
    store = rack.store()
    lesson = drafted(store)
    decide(store, "keep", lesson, 1)
    give(store, lesson)
    said = {"lesson": lesson, "reason": "It is gone."}
    first, second = race(rack, *[lambda s: s.wrong(said, "R0104-ab12", "S1")] * 2)
    assert (first.rev, first.replayed) == (3, False) and (second.rev, second.replayed) == (3, True)


def test_a_cancel_and_an_answer_at_once_give_one_end(rack):
    store = rack.store()
    press(store)
    store.sending(RUN, 1, DIGEST)
    cancelled, late = race(
        rack, lambda s: s.settle(RUN, 1, Unanswered("cancelled")), lambda s: s.settle(RUN, 1, answered("lesson"))
    )
    assert cancelled.changed and not late.changed
    assert late.reflection == cancelled.reflection and late.reflection["state"] == "failed"
    assert store.page({"limit": 25})["lessons"] == []


def test_an_arm_is_chosen_once(rack):
    store = rack.store()
    first, second = race(rack, lambda s: give(s, None, arm="no_match"), lambda s: give(s, None, arm="no_match"))
    assert first == second
    lesson = drafted(store)
    decide(store, "keep", lesson, 1)
    assert give(store, lesson) == first, "a later spawn keeps the first choice"


# ── An attempt ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_what_a_stopped_bridge_left_running_ends_as_interrupted_and_can_be_pressed_again(rack):
    store = rack.store()
    press(store)
    press(store, NEXT)
    store.sending(NEXT, 1, DIGEST)
    again = rack.store()  # another bridge, on the same file
    unsent, sent = again.recover()
    assert [(one["run"], one["state"], one["reason"]) for one in (unsent, sent)] == [
        (RUN, "failed", "interrupted"),
        (NEXT, "failed", "interrupted"),
    ]
    assert unsent["sent_at"] is None and (sent["sent_at"], sent["packet_digest"], sent["usage"]) == (T0 + 100, DIGEST, None)
    assert again.recover() == ()
    assert again.counts()["waiting"] == 3 and again.counts()["stopped"] == 0
    assert press(again, if_rev=1).run["reflection"]["attempt"] == 2


def test_an_attempt_is_sent_once_and_not_after_its_end(rack):
    store = rack.store()
    press(store)
    assert store.sending(RUN, 1, DIGEST).changed
    assert not store.sending(RUN, 1, digest_of("another")).changed
    store.settle(RUN, 1, Unanswered("timeout"))
    press(store, NEXT)
    store.settle(NEXT, 1, Unanswered("cancelled"))
    assert not store.sending(NEXT, 1, DIGEST).changed


@pytest.mark.parametrize(
    "sent, end",
    [
        (True, Unanswered("no_login")),
        (True, Unanswered("no_friction")),
        (False, Unanswered("timeout")),
        (False, Unanswered("cancelled", USAGE)),
        (False, answered("none")),
    ],
    ids=["known before sending", "no call", "known after sending", "unsent, and used something", "an unsent answer"],
)
def test_an_end_that_cannot_be_is_a_fault_and_stores_nothing(rack, sent, end):
    store = rack.store()
    press(store)
    if sent:
        store.sending(RUN, 1, DIGEST)
    before = rack.rows()
    with pytest.raises(ValueError):
        store.settle(RUN, 1, end)
    assert rack.rows() == before


def test_an_answer_is_held_to_its_evidence_and_to_the_lessons_of_its_repository(rack):
    store = rack.store()
    foreign = drafted(store, FOREIGN)
    press(store)
    store.sending(RUN, 1, DIGEST)
    for bad in (answered(evidence=["e999"]), answered("same_as", same_as=KNOWN), answered("same_as", same_as=foreign)):
        with pytest.raises(wire.LessonInvalid):
            store.settle(RUN, 1, bad)
    assert head(store, foreign)["again"] == 0
    assert store.settle(RUN, 1, Unanswered("invalid_answer", USAGE)).changed


def test_an_unknown_reason_or_attempt_is_a_fault(rack):
    with pytest.raises(ValueError):
        Unanswered("tired")
    with pytest.raises(ValueError):
        rack.store().settle(RUN, 1, Unanswered("cancelled"))


def test_a_run_is_there_only_when_it_ended_after_the_first_switch_on_with_a_repository_key(tmp_path):
    rack = Rack(tmp_path)
    rack.ended(RUN, T0 + 0.4)
    store = rack.store()
    assert store.runs({"runs": "all", "limit": 25})["runs"] == [], "lessons were never on"
    rack.clock.now = T0 + 0.5
    store.note_on()
    rack.clock.now = T0 + 900
    store.note_on()  # switched off and on again: the first time counts
    rack.ended(NEXT, T0 + 0.6, title="Two\nlines\u0085 and a bell\x07", friction=False)
    rack.ended(FOREIGN, T0 + 5, "/a/path")
    rack.ended(EARLY, T0 + 6, None)
    rack.add(
        "lead_runs",
        id="R0105-ab12",
        title="t",
        lead_identity="i",
        parallel_max=1,
        spawn_cap=1,
        state="open",
        created_at=T0 + 1,
        repo=HERE,
    )
    (run,) = store.runs({"runs": "waiting", "limit": 25})["runs"]
    assert (run["run"], run["title"], run["friction"]) == (NEXT, "Two lines and a bell", False)
    for other in (RUN, FOREIGN, EARLY, "R0105-ab12", "R0999-ffff"):
        assert refusal(press, store, other).code == "unknown_run"


# ── What outlives what ────────────────────────────────────────────────────────────────────────────────────────────


def test_each_decision_survives_a_restart_and_says_why(rack):
    lesson = drafted(rack.store())
    decide(rack.store(), "keep", lesson, 1, cue="a step moves a column")
    decide(rack.store(), "renew", lesson, 2)
    decide(rack.store(), "retire", lesson, 3, reason="It is fixed.")
    detail = rack.store().detail({"id": lesson})
    assert detail["lesson"]["state"] == "retired" and detail["lesson"]["cue"] == "a step moves a column"
    said = [(entry["rev"], entry.get("decision"), entry.get("reason")) for entry in detail["history"]]
    assert said == [(4, "retire", "It is fixed."), (3, "renew", None), (2, "keep", None), (1, None, None)]


def test_an_id_already_given_is_never_given_again(rack):
    ids = iter(["L-0000000a", "L-0000000a", "L-0000000b"])
    store = LessonStore(RackDb(rack.path), rack.runs, clock=rack.clock, new_id=lambda: next(ids))
    assert [drafted(store, run) for run in (RUN, NEXT)] == ["L-0000000a", "L-0000000b"]


def test_an_id_the_store_makes_is_the_wires(rack):
    assert wire.LESSON_ID_RE.fullmatch(drafted(LessonStore(RackDb(rack.path), rack.runs)))


@pytest.mark.parametrize("table", TABLES)
def test_nothing_is_ever_removed(rack, table):
    full(rack)
    with pytest.raises(sqlite3.IntegrityError, match="never removed"), RackDb(rack.path).write() as conn:
        conn.execute(f"DELETE FROM {table}")


@pytest.mark.parametrize(
    "change",
    [
        "lesson_switch SET first_on = 0",
        "lessons SET made = '{}'",
        "lessons SET repository = 'other-app-0a1b2c3d'",
        "lesson_entries SET entry = '{}'",
        "lesson_entries SET at = 0",
        "lesson_reflections SET state = 'failed', reason = 'timeout', lesson = NULL",
        "lesson_reflections SET usage = NULL",
        "lesson_assignments SET arm = 'held_out'",
        "lesson_assignments SET lessons = '[1]'",
        "lesson_assignments SET read_at = 1",
    ],
)
def test_nothing_that_was_recorded_is_ever_edited(rack, change):
    full(rack)
    before = rack.rows()
    with pytest.raises(sqlite3.IntegrityError, match="never"), RackDb(rack.path).write() as conn:
        conn.execute(f"UPDATE {change}")
    assert rack.rows() == before


def full(rack: Rack) -> str:
    """A row in each table, all of them over: a kept lesson, given and read."""
    store = rack.store()
    lesson = drafted(store)
    decide(store, "keep", lesson, 1)
    give(store, lesson)
    assert [shown["id"] for shown in store.brief("R0104-ab12", "S1")] == [lesson]
    return lesson


def test_the_states_the_tables_take_are_the_wires():
    (rung,) = [rung for rung in rack_db.MIGRATIONS if "CREATE TABLE lessons " in rung]
    taken = [tuple(re.findall(r"'(\w+)'", names)) for names in re.findall(r"TEXT NOT NULL CHECK \(\w+ IN \(([^)]*)\)", rung)]
    assert taken == [wire.LESSON_STATES, wire.LESSON_REFLECTION_STATES, wire.LESSON_ARMS]


# ── One repository ────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_lesson_of_one_repository_is_never_returned_for_another(rack):
    store = rack.store()
    here, there = drafted(store, scope={"paths": [], "terms": ["view"]}), drafted(store, FOREIGN)
    decide(store, "drop", here, 1)
    assert [lesson["id"] for lesson in store.known(HERE)] == [here], "a dropped one is named too, so it is not written again"
    assert [lesson["id"] for lesson in store.known(THERE)] == [there]
    assert store.known("no-app-0a1b2c3d") == []
    rack.step(FOREIGN, "S1", "Change the view", "Change: the view", T0)
    assert store.preview({"preview": here}) == {"steps": 0, "matched": 0, "shown": []}


def test_a_step_is_given_only_a_kept_lesson_of_its_own_repository(rack):
    store = rack.store()
    lesson = drafted(store)
    with pytest.raises(ValueError):
        give(store, lesson)
    kept = decide(store, "keep", lesson, 1)
    with pytest.raises(ValueError):
        give(store, lesson, repository=THERE)
    rack.clock.now = kept["expires_at"]
    with pytest.raises(ValueError):
        give(store, lesson)
    assert refusal(give, store, "L-0000ffff").code == "unknown_lesson"
    with RackDb(rack.path).read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lesson_assignments").fetchone()[0] == 0


def test_an_assignment_goes_with_the_transaction_it_is_part_of(rack):
    store = rack.store()
    with pytest.raises(RuntimeError), store.db.write() as conn:
        chosen = {"run": RUN, "step": "S1", "title": "\x07", "repository": HERE, "arm": "no_match", "lessons": []}
        assert store.assign(conn, chosen)["title"] == "S1"
        raise RuntimeError("the spawn failed")
    with RackDb(rack.path).read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lesson_assignments").fetchone()[0] == 0


def test_a_step_that_started_with_no_assignment_is_counted(rack):
    store = rack.store()
    for times in (1, 2):
        with store.db.write() as conn:
            store.note_unassigned(conn)
        assert store.page({"limit": 25})["unassigned"] == times


# ── The import ────────────────────────────────────────────────────────────────────────────────────────────────────


def kept_before(run: str = EARLY, **changes) -> dict:
    said = answered()
    times = {"started_at": T0 - 40, "sent_at": T0 - 40, "ended_at": T0 - 30}
    kept = {"run": run, "repository": HERE, **times, "packet_digest": DIGEST, "usage": USAGE}
    return {**kept, "answer": said.answer, "evidence": said.evidence, **changes}


def test_an_import_run_again_imports_nothing_and_undoes_no_decision(rack):
    store = rack.store()
    first = store.import_kept(kept_before())
    assert (first.lesson["state"], first.lesson["rev"], first.lesson["expires_at"]) == (
        "kept",
        2,
        T0 + 100 + wire.LESSON_KEEP_SECONDS,
    )
    retired = decide(store, "retire", first.lesson["id"], 2)
    before = rack.rows()
    assert store.import_kept(kept_before()) == (first.reflection, retired)
    assert rack.rows() == before
    assert EARLY not in [run["run"] for run in store.runs({"runs": "all", "limit": 25})["runs"]]
    assert refusal(press, store, EARLY, 1).code == "unknown_run"


def test_two_imports_at_once_make_one_lesson(rack):
    first, second = race(rack, *[lambda s: s.import_kept(kept_before())] * 2)
    assert first == second


def test_an_import_that_does_not_fit_stores_nothing(rack, monkeypatch):
    store = rack.store()
    before = rack.rows()
    assert refusal(store.import_kept, kept_before(RUN)).code == "bad_transition", "that run is read with a press"
    assert refusal(store.import_kept, kept_before(repository=THERE)).code == "unknown_run"
    assert refusal(store.import_kept, kept_before("R0999-ffff")).code == "unknown_run"
    with pytest.raises(ValueError):
        store.import_kept(kept_before(answer=ANSWERS["none"]))
    with pytest.raises(wire.LessonInvalid):
        store.import_kept(kept_before(evidence=[]))
    monkeypatch.setattr(lesson_store, "LESSON_STORE_MAX_BYTES", wire.LESSON_STORE_DECISION_BYTES + 100)
    assert refusal(store.import_kept, kept_before()).code == "full"
    assert rack.rows() == before


def test_another_import_of_a_run_is_a_fault(rack):
    store = rack.store()
    store.import_kept(kept_before())
    with pytest.raises(ValueError):
        store.import_kept(kept_before(packet_digest=digest_of("another packet")))


# ── Full ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def held(rack: Rack) -> int:
    with RackDb(rack.path).read() as conn:
        return LessonStore._held(conn)


def test_a_store_with_no_room_refuses_all_but_decisions_and_the_end_of_an_attempt(rack, monkeypatch):
    store = rack.store()
    lesson = drafted(store)
    decide(store, "keep", lesson, 1)
    give(store, lesson)
    press(store, NEXT)
    store.sending(NEXT, 1, DIGEST)
    # Not one byte is left but the room for decisions.
    monkeypatch.setattr(lesson_store, "LESSON_STORE_MAX_BYTES", held(rack) + wire.LESSON_STORE_DECISION_BYTES)
    before = rack.rows()
    refused = [
        refusal(press, store, FOREIGN),
        refusal(give, store, None, step="S2", arm="no_match"),
        refusal(store.wrong, {"lesson": lesson, "reason": "r"}, "R0104-ab12", "S1"),
        refusal(store.import_kept, kept_before()),
    ]
    assert {(one.code, one.status) for one in refused} == {("full", 507)}
    assert rack.rows() == before, "nothing was stored, and nothing was evicted"
    assert decide(store, "renew", lesson, 2)["rev"] == 3
    assert store.settle(NEXT, 1, answered()).reflection["state"] == "lesson"
    assert give(store, None, step="S2", arm="no_match"), "an attempt that is over gives back what it did not use"


def test_the_last_bytes_run_out_for_decisions_too(rack, monkeypatch):
    store = rack.store()
    lesson = drafted(store)
    monkeypatch.setattr(lesson_store, "LESSON_STORE_MAX_BYTES", held(rack))
    assert refusal(decide, store, "keep", lesson, 1).code == "full"
    assert head(store, lesson)["state"] == "draft"


def test_the_most_an_attempt_can_say_fits_the_room_it_was_given(rack):
    """Every character of what was tried is escaped, and it cites every text of the largest packet."""
    evidence = [{**PACKET["evidence"][0], "id": f"e{n}", "text": "\x01" * 100, "digest": DIGEST} for n in range(1, 321)]
    spare = wire.LESSON_PACKET_MAX_BYTES - utf8_bytes(compact_json(evidence))
    for item in evidence[: spare // 5400]:
        item["text"] = "\x01" * 1000
    assert utf8_bytes(compact_json(evidence)) > wire.LESSON_PACKET_MAX_BYTES - 8192
    wide, long = "\x01" * wire.LESSON_TEXT_MAX, "🍲" * 200
    tried = [
        {"what": wide, "verdict": "confounded", "why": wide, "evidence": [f"e{n}" for n in range(8 * row + 1, 8 * row + 9)]}
        for row in range(wire.LESSON_TRIED_MAX)
    ]
    scope = {"paths": [f"{n}{'🍲' * 199}" for n in range(6)], "terms": [f"{n}{'🍲' * 59}" for n in range(8)]}
    lesson = {"cue": long, "lesson": long, "evidence": ["e1"], "confidence": "low", "why": wide, "scope": scope}
    store = rack.store()
    press(store)
    store.sending(RUN, 1, DIGEST)
    assert store.settle(RUN, 1, Answered({"tried": tried, "lesson": lesson}, evidence, USAGE)).reflection["state"] == "lesson"
    assert lesson_store.ATTEMPT_ROOM_BYTES * 0.8 < held(rack) <= lesson_store.ATTEMPT_ROOM_BYTES


def test_a_store_of_the_most_lessons_takes_no_press_that_could_draft_one(rack, monkeypatch):
    monkeypatch.setattr(lesson_store, "LESSON_STORE_MAX", 2)
    store = rack.store()
    lesson = drafted(store)
    press(store, NEXT)
    assert refusal(press, store, FOREIGN).code == "full", "the running one may draft the last"
    assert refusal(store.import_kept, kept_before()).code == "full"
    store.sending(NEXT, 1, DIGEST)
    store.settle(NEXT, 1, answered("same_as", same_as=lesson))
    assert press(store, FOREIGN).run["rev"] == 1


def test_workers_cannot_use_up_the_history_that_decisions_need(rack, monkeypatch):
    monkeypatch.setattr(lesson_store, "LESSON_WRONG_MAX", 2)
    monkeypatch.setattr(lesson_store, "LESSON_HISTORY_MAX", 5)
    store = rack.store()
    lesson = drafted(store)
    decide(store, "keep", lesson, 1)
    give(store, lesson)
    for reason in ("one", "two"):
        store.wrong({"lesson": lesson, "reason": reason}, "R0104-ab12", "S1")
    assert refusal(store.wrong, {"lesson": lesson, "reason": "three"}, "R0104-ab12", "S1").code == "full"
    assert store.wrong({"lesson": lesson, "reason": "two"}, "R0104-ab12", "S1").replayed, "it is there, full or not"
    assert decide(store, "keep", lesson, 4)["rev"] == 5
    assert refusal(decide, store, "renew", lesson, 5).code == "full"


def test_a_long_history_is_read_page_by_page(rack):
    store = rack.store()
    lesson = drafted(store)
    decide(store, "keep", lesson, 1)
    for rev in range(2, wire.LESSON_HISTORY_PAGE + 11):
        decide(store, "renew", lesson, rev)
    first = store.detail({"id": lesson})
    assert len(first["history"]) == wire.LESSON_HISTORY_PAGE and first["next_before"] == 12
    second = store.detail({"id": lesson, "before": 12})
    assert [entry["rev"] for entry in second["history"]] == list(range(11, 0, -1)) and second["next_before"] is None


def test_the_newest_assignments_are_shown_and_all_are_counted(rack):
    store = rack.store()
    lesson = drafted(store)
    decide(store, "keep", lesson, 1)
    for n in range(wire.LESSON_ASSIGNMENTS_SHOWN + 5):
        give(store, lesson, step=f"S{n}", arm="held_out" if n % 3 == 0 else "given")
    give(store, None, step="S99", arm="no_match")
    detail = store.detail({"id": lesson})
    assert (detail["given"], detail["held_out"]) == (36, 19)
    assert [row["step"] for row in detail["assignments"]] == [f"S{n}" for n in range(54, 4, -1)]


# ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_refusal_has_a_code_of_the_wire_and_never_quotes_what_it_refused(rack):
    with pytest.raises(ValueError):
        LessonRefused("nope", "x")
    store = rack.store()
    lesson = drafted(store)
    refused = refusal(decide, store, "keep", lesson, 1, cue="sentinel " * 40 + "end")
    assert refused.code == "invalid" and "sentinel" not in json.dumps(refused.reply())


# ── The migration ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_rack_db_from_before_the_store_is_migrated_in_place_and_reopens(tmp_path):
    rack = Rack(tmp_path)
    (before,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE lessons " in rung]
    conn = sqlite3.connect(rack.path, isolation_level=None)
    for step, script in enumerate(rack_db.MIGRATIONS[:before]):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {step + 1};\nCOMMIT;")
    conn.execute(
        "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at, ended_at, repo)"
        " VALUES (?, 'written before', 'x', 2, 4, 'ended', 0, ?, ?)",
        (EARLY, T0 - 50, HERE),
    )
    conn.close()

    store = rack.store()
    nothing = {"drafts": 0, "paused": 0, "expired": 0, "stopped": 0, "queued": 0, "reading": 0}
    assert store.counts() == {"waiting": 0, "oldest_waiting_at": None, **nothing}
    store.note_on()
    assert store.runs({"runs": "all", "limit": 25})["runs"] == [], "no run from before waits"
    kept = store.import_kept(kept_before())
    with RackDb(rack.path).read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        assert conn.execute("SELECT title FROM lead_runs").fetchone()[0] == "written before"
    assert head(rack.store(), kept.lesson["id"]) == kept.lesson
