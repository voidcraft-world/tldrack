"""A lesson from a problem that keeps being reported: what a press starts and what it is refused, the packet of a problem, what
such a lesson says of itself, and the rung that made room for it (`rack_db.py` V30).

`schemas/tests/fixtures/lesson-problems.json` is the wire's exchange of it, replayed here step for step: its `about` says how. Over
HTTP a double reads one, as in `test_lesson_routes.py`. No agent is started and no model is called. All of it is invented."""

from __future__ import annotations

import copy
import json
import sqlite3
from itertools import count
from pathlib import Path

import pytest
from test_findings import agent
from test_findings import report as submission
from test_lesson_routes import MARK, READER, Lessons, NoThread, answer, fresh, until  # noqa: F401 — one is a fixture
from test_lesson_store import (
    DIGEST,
    FIXTURES,
    HERE,
    NEXT,
    RUN,
    T0,
    THERE,
    Rack,
    answered,
    as_before,
    decide,
    drafted,
    everything,
    give,
    head,
    press,
    refusal,
)

from tldrack import rack_db
from tldrack.fixes.brief import brief_text
from tldrack.features import LEAD_LESSONS, SHARED_MEMORY
from tldrack.findings import (
    FindingDecision,
    FindingEvidence,
    FindingFixClaim,
    FindingLink,
    FindingMember,
    FindingPromotion,
    FindingStore,
)
from tldrack.lessons import problem as problem_module
from tldrack.lessons import service, wire
from tldrack.lessons.store import Answered, LessonRefused, LessonStore, LessonSubjects, Unanswered
from tldrack.rack_db import RackDb
from tldrack.shared_memory import MemoryAuthor, MemoryScope, MemoryStore

EXCHANGE = json.loads((FIXTURES / "lesson-problems.json").read_text(encoding="utf-8"))
PULL = "https://github.com/sample-org/recipe-box/pull/31"
AGENTS = {name: agent(f"{name * 8}-0000-4000-8000-0000000000{name * 2}", f"rs-dev-{name}") for name in "abcd"}
P, OTHER = "f-000000000001", "f-000000000002"


class World(Rack):
    """The invented rack of the lessons, with findings in the same file."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.store().note_on()
        made = count(1)
        self.findings = FindingStore(RackDb(self.path), clock=self.clock, new_id=lambda: f"f-{next(made):012x}")
        self.sent = count(1)

    def report(self, by: str = "a", of: str | None = None, **said) -> str:
        """A report `by` an agent, one second after what was before it: a new finding, or a repeat `of` one."""
        self.clock.now += 1
        sent = submission(f"sub-problem-{next(self.sent):03d}", repeats=of, **said)
        return self.findings.capture(sent, AGENTS[by]).id

    def reported(self, times: int = 5, **said) -> str:
        """A problem with so many reports, by two agents in turn."""
        first = self.report("a", **said)
        for n in range(1, times):
            self.report("ab"[n % 2], first, **said)
        return first

    def noted(self, text: str, by: str) -> str:
        """A note by an agent, made a finding by the operator."""
        author = MemoryAuthor(AGENTS[by].source_lineage, AGENTS[by].source_label)
        MemoryStore(RackDb(self.path), clock=self.clock).set(
            MemoryScope.rack(), "observations/1", if_rev=0, value=text, author=author
        )
        return self.findings.promote(FindingPromotion("observations/1", 1)).id

    def rev(self, finding: str) -> int:
        with RackDb(self.path).read() as conn:
            return conn.execute("SELECT rev FROM findings WHERE id = ?", (finding,)).fetchone()["rev"]

    def group(self, finding: str, under: str) -> None:
        self.clock.now += 1
        self.findings.link(FindingLink(finding, self.rev(finding), "repeat", under))

    def decided(self, decision: str, finding: str, *members: str, reason: str = "Seen") -> None:
        self.clock.now += 1
        rest = tuple(FindingMember(member, self.rev(member)) for member in members)
        self.findings.decide_problem(FindingDecision(decision, finding, self.rev(finding), reason, rest))

    def fixed(self, finding: str, by: str = "a", link: str = PULL) -> None:
        self.clock.now += 1
        self.findings.claim(FindingFixClaim(f"sub-problem-{next(self.sent):03d}", finding, link), AGENTS[by])


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def make(store: LessonStore, finding: str = P, if_rev: int = 0, repository: str = HERE):
    return store.reflect_problem({"action": "reflect_problem", "problem": finding, "repository": repository, "if_rev": if_rev})


def read(store: LessonStore, finding: str = P, outcome: str = "lesson", if_rev: int = 0, **changes) -> dict:
    """A problem read to its end: its attempt."""
    pressed = make(store, finding, if_rev).problem
    store.sending(pressed["problem"], pressed["rev"], DIGEST)
    return store.settle(pressed["problem"], pressed["rev"], answered(outcome, **changes)).reflection


def shown(store: LessonStore, finding: str = P) -> dict:
    return store.problem({"problem": finding})["problem"]


# ── The wire's exchange ───────────────────────────────────────────────────────────────────────────────────────────


def step_of(world: World, store: LessonStore, step: dict) -> tuple[int, dict] | None:
    """What a step does, and what is answered to it. What only the findings hear has no reply."""
    if "report" in step:
        said = step["report"]
        evidence = (FindingEvidence(said["seen"]),)
        world.clock.now -= 1  # `report` moves it
        world.report(said["by"], said.get("of"), description=said["description"], evidence=evidence)
        return None
    if "group" in step:
        world.clock.now -= 1
        return world.group(step["group"]["finding"], step["group"]["under"])
    try:
        if "settle" in step:
            said = step["settle"]
            found = shown(store, said["problem"])
            if "answer" in said:
                store.sending(found["problem"], found["rev"], DIGEST)
                end = Answered(said["answer"], EXCHANGE["evidence"], None)
            else:
                end = Unanswered(said["reason"])
            return 200, store.settle(found["problem"], found["rev"], end).reflection
        if "count" in step:
            return 200, store.counts()
        if "read" in step:
            asked = wire.read_request(step["read"])
            return 200, (store.problem if "problem" in asked else store.detail if "id" in asked else store.page)(asked)
        action = wire.check_action(step["act"])
        if action["action"] == "reflect_problem":
            return 200, {"ok": True, **store.reflect_problem(action)._asdict()}
        return 200, {"ok": True, "lesson": store.decide(action)}
    except LessonRefused as refused:
        return refused.status, refused.reply()


@pytest.mark.parametrize("reopened", [False, True], ids=["one bridge", "a restart before every step"])
def test_the_wire_exchange_replays_against_the_store(world, reopened):
    store = world.store()
    for step in EXCHANGE["steps"]:
        world.clock.now = step["at"]
        if reopened:
            store = world.store()
        answered_with = step_of(world, store, step)
        if "reply" not in step:
            assert answered_with is None, step["note"]
            continue
        status, reply = answered_with
        expected = dict(step["reply"])
        assert (reply.pop("error", None) is None) == (expected.pop("error", None) is None) == (status == 200), step["note"]
        assert (status, reply) == (step["status"], expected), step["note"]


@pytest.mark.parametrize("case", EXCHANGE["invalid"], ids=lambda case: case["why"])
def test_an_invalid_request_is_refused(case):
    with pytest.raises(wire.LessonInvalid):
        wire.check_action(copy.deepcopy(case["act"])) if "act" in case else wire.read_request(case["read"])


# ── The rung ──────────────────────────────────────────────────────────────────────────────────────────────────────

(BEFORE,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE lessons_v30 " in rung]
MOVED = ("lessons", "lesson_entries", "lesson_reflections")


def every_state(world: World) -> None:
    """A lesson in each state and an attempt in each, a wrong report, a claim, and one that a later run taught again."""
    store = world.store()
    runs = iter(f"R{n:04d}-ab12" for n in range(200, 240))

    def lesson(*decisions: str) -> str:
        run = next(runs)
        world.ended(run, T0 + 10)
        made = drafted(store, run)
        for rev, decision in enumerate(decisions, 1):
            decide(store, decision, made, rev, **({"link": PULL} if decision == "applied" else {}))
        return made

    lesson()
    lesson("drop")
    lesson("keep", "retire")
    lesson("keep", "applied")
    paused, kept = lesson("keep"), lesson("keep")
    give(store, paused, "S1", run="R0104-ab12")
    store.wrong({"lesson": paused, "reason": "It is gone."}, "R0104-ab12", "S1")
    with store.db.write() as conn:
        LessonSubjects(conn).claim(kept, {"lineage": "d" * 8, "name": "wt-fix-1"}, PULL, T0 + 90)
    for outcome in ("same_as", "none"):
        run = next(runs)
        world.ended(run, T0 + 20)
        press(store, run)
        store.sending(run, 1, DIGEST)
        store.settle(run, 1, answered(outcome, **({"same_as": kept} if outcome == "same_as" else {})))
    failed, running = next(runs), next(runs)
    for run in (failed, running):
        world.ended(run, T0 + 30)
        press(store, run)
    store.settle(failed, 1, Unanswered("bridge_error"))
    press(store, failed, 1)  # its second attempt runs too


def plain(sql: str) -> str:
    """What a table, an index or a trigger was made with, but for how it is laid out and its name quoted."""
    return " ".join(sql.replace('"', "").split())


def test_the_rung_keeps_every_row_index_and_trigger(tmp_path, world, monkeypatch):
    every_state(world)
    path = tmp_path / "before.sqlite"
    as_before(world, path, BEFORE, monkeypatch)
    version, made, rows = everything(path)
    assert version == BEFORE
    assert {row["state"] for row in rows["lessons"]} == set(wire.LESSON_STATES)
    assert {row["state"] for row in rows["lesson_reflections"]} == set(wire.LESSON_REFLECTION_STATES)
    kinds = {json.loads(row["entry"])["kind"] for row in rows["lesson_entries"]}
    assert kinds == {"drafted", "decided", "reported", "claimed"}

    # Up to this rung and no further, so a later one changes nothing here.
    monkeypatch.setattr(rack_db, "MIGRATIONS", rack_db.MIGRATIONS[: BEFORE + 1])
    monkeypatch.setattr(rack_db, "SCHEMA_VERSION", BEFORE + 1)
    with RackDb(path).read() as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    version, made_after, rows_after = everything(path)
    assert version == BEFORE + 1
    added = {"lessons": {"problem"}, "lesson_reflections": {"problem", "repository"}}
    for name, stored in rows.items():
        new = dict.fromkeys(added.get(name, ()))
        assert rows_after[name] == [{**row, **new} for row in stored] or name == "sqlite_sequence", name
    assert rows_after.keys() == rows.keys()

    assert made_after.keys() - made.keys() == {
        "lessons_problem",
        *(f"lesson_reflections_problem_{name}" for name in ("attempt", "running", "read")),
    }
    assert not made.keys() - made_after.keys()
    changed = {name for name in made if plain(made[name]) != plain(made_after[name])}
    assert changed == {"lessons", "lesson_reflections", "lessons_made_once", "lesson_reflections_asked_once"}


def test_a_store_that_came_up_the_rung_takes_a_problem_and_still_guards_what_it_holds(tmp_path, world, monkeypatch):
    every_state(world)
    path = tmp_path / "before.sqlite"
    as_before(world, path, BEFORE, monkeypatch)
    world.path = path
    world.findings = FindingStore(RackDb(path), clock=world.clock)
    finding = world.reported(3)
    world.ids = count(100)
    store = world.store()
    assert len(store.recover()) == 2, "the attempts that ran before it are ended after it"
    assert read(store, finding)["state"] == "lesson"
    for statement in (
        "DELETE FROM lessons",
        "UPDATE lessons SET problem = 'f-ffffffffffff'",
        "UPDATE lessons SET run_id = 'R9999-ab12' WHERE problem IS NOT NULL",
        "DELETE FROM lesson_entries",
        "UPDATE lesson_entries SET at = 1",
        "DELETE FROM lesson_reflections",
        "UPDATE lesson_reflections SET repository = 'x' WHERE problem IS NOT NULL",
        "UPDATE lesson_reflections SET state = 'failed'",
        "INSERT INTO lessons SELECT 999, 'L-ffffffff', repository, NULL, NULL, state, rev, expires_at, words, again, reports,"
        " wrong, created_at, updated_at, made, bytes FROM lessons LIMIT 1",
        "INSERT INTO lesson_reflections (run_id, problem, repository, attempt, state, started_at, bytes)"
        " VALUES ('R9999-ab12', 'f-ffffffffffff', 'x', 1, 'running', 1, 1)",
        "INSERT INTO lesson_reflections (problem, attempt, state, started_at, bytes) VALUES ('f-ffffffffffff', 1, 'running', 1, 1)",
    ):
        with pytest.raises(sqlite3.IntegrityError), RackDb(path).write() as conn:
            conn.execute(statement)


# ── A press ───────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_second_press_gets_the_attempt_that_runs(world):
    world.reported()
    store = world.store()
    first, second = make(store), make(store, repository=THERE)
    assert (first.replayed, second.replayed) == (False, True)
    assert first.problem == second.problem and first.problem["repository"] == HERE
    assert (first.problem["rev"], first.problem["reflection"]["run"], first.problem["reflection"]["problem"]) == (1, None, P)


def test_a_press_is_refused_below_the_number_and_for_what_is_no_finding(world):
    world.reported(wire.LESSON_PROBLEM_REPORTS - 1)
    store, before = world.store(), world.rows()
    assert refusal(make, store).code == "too_few_reports"
    assert refusal(make, store, "f-ffffffffffff").code == "unknown_problem"
    assert world.rows() == before
    world.report("c", P)
    assert make(store).replayed is False


@pytest.mark.parametrize("decision", ["resolve", "dismiss", "defer"])
def test_a_problem_can_be_read_wherever_it_stands(world, decision):
    world.reported()
    world.decided(decision, P)
    assert make(world.store()).problem["rev"] == 1


def test_a_problem_is_read_once_and_a_failed_attempt_is_no_reading(world):
    world.reported()
    store = world.store()
    make(store)
    store.settle(P, 1, Unanswered("bridge_error"))
    stale = refusal(make, store)
    assert (stale.code, stale.reply()["problem"]) == ("stale_rev", shown(store))
    assert read(store, if_rev=1)["attempt"] == 2
    world.report("c", P)
    assert refusal(make, store, if_rev=2).code == "bad_transition", "more reports do not make it a new problem"


def test_what_was_read_stays_with_a_problem_that_is_grouped_and_leaves_with_a_finding_that_goes(world):
    """The reading is found by any finding in the problem. A head that was never read shows the member's."""
    store = world.store()
    first, second = world.reported(), world.reported()
    lesson = read(store, second)["lesson"]
    assert shown(store, first)["rev"] == 0
    world.group(second, first)
    now = shown(store, first)
    assert (now["problem"], now["reports"], now["reflection"]["lesson"], now["reflection"]["problem"]) == (
        first,
        10,
        lesson,
        second,
    )
    assert refusal(make, store, first, now["rev"]).code == "bad_transition"
    assert shown(store, second) == now


def test_a_failed_attempt_of_a_member_never_takes_the_number_of_the_heads(world):
    store = world.store()
    first, second = world.reported(), world.reported()
    for finding, tries in ((first, 1), (second, 3)):
        for rev in range(tries):
            make(store, finding, rev)
            store.settle(finding, rev + 1, Unanswered("bridge_error"))
    world.group(second, first)
    assert shown(store, first)["rev"] == 3
    pressed = make(store, second, 3).problem
    assert (pressed["problem"], pressed["rev"]) == (first, 4)


def test_a_bridge_that_starts_ends_what_was_being_read(world):
    world.reported()
    make(world.store())
    (ended,) = world.store().recover()
    assert (ended["problem"], ended["state"], ended["reason"]) == (P, "failed", "interrupted")


# ── What such a lesson says of itself ─────────────────────────────────────────────────────────────────────────────


def test_a_problem_that_a_run_taught_already_adds_to_no_count_of_runs(world):
    store = world.store()
    world.ended(RUN, T0 + 10)
    lesson = drafted(store)
    world.reported()
    said = read(store, outcome="same_as", same_as=lesson)
    assert (said["state"], said["lesson"]) == ("same_as", lesson)
    now = head(store, lesson)
    assert (now["run"], "problem" in now, now["again"]) == (RUN, False, 0)
    assert now["again_problems"] == {"problems": 1, "problem": P, "at": said["ended_at"]}
    assert now["came_back"] is None and now["came_back_problems"] is None


def test_a_lesson_of_a_problem_counts_in_no_runs_place(world):
    store = world.store()
    world.ended(RUN, T0 + 10)
    world.ended(NEXT, T0 + 11)
    before = store.counts()
    world.reported()
    make(store)
    assert store.counts() == before, "it is neither queued nor being read: those are runs"
    store.sending(P, 1, DIGEST)
    lesson = store.settle(P, 1, answered()).reflection["lesson"]
    assert store.counts() == {**before, "drafts": 1}
    assert {run["run"] for run in store.runs({"runs": "all", "limit": 100})["runs"]} == {RUN, NEXT}
    assert (head(store, lesson)["run"], head(store, lesson)["problem"], head(store, lesson)["runs"]) == (None, P, 0)


def test_a_lesson_of_a_problem_is_given_to_steps_by_the_same_rules(world):
    store = world.store()
    world.ended(RUN, T0 + 10)
    of_run = drafted(store)
    world.reported()
    of_problem = read(store)["lesson"]

    def given(repository: str = HERE) -> list[str]:
        with store.db.read() as conn:
            return sorted(one["id"] for one in store.given_now(conn, repository))

    assert given() == []
    for lesson in (of_run, of_problem):
        decide(store, "keep", lesson, 1)
    assert given() == sorted([of_run, of_problem]) and given(THERE) == []
    give(store, of_problem)
    assert [one["id"] for one in store.brief("R0104-ab12", "S1")] == [of_problem]
    assert store.wrong({"lesson": of_problem, "reason": "It is gone."}, "R0104-ab12", "S1").replayed is False
    assert head(store, of_problem)["state"] == "paused" and given() == [of_run]


def test_an_applied_lesson_comes_back_with_the_next_report_of_a_problem_that_taught_it(world):
    store = world.store()
    world.reported()
    lesson = read(store)["lesson"]
    decide(store, "keep", lesson, 1)
    world.clock.now += 5
    decide(store, "applied", lesson, 2, link=PULL)
    assert head(store, lesson)["came_back_problems"] is None
    world.report("c", P)
    back = head(store, lesson)
    assert back["came_back_problems"] == {"problems": 1, "problem": P, "at": int(world.clock.now)}
    assert (back["came_back"], back["again"], back["state"]) == (None, 0, "retired")

    # One that only taught it again counts too, and two that are one problem by now are one.
    other = world.reported()
    read(store, other, "same_as", same_as=lesson)
    assert head(store, lesson)["came_back_problems"]["problems"] == 2
    world.group(other, P)
    assert head(store, lesson)["came_back_problems"]["problems"] == 1


def test_one_that_a_report_brought_back_is_a_subject_again_with_the_reports_since(world):
    store = world.store()
    world.reported()
    lesson = read(store)["lesson"]
    decide(store, "keep", lesson, 1)
    world.clock.now += 5
    decide(store, "applied", lesson, 2, link=PULL)
    other = world.reported(description="Of another problem")

    def asked() -> tuple[str, list[str]]:
        with store.db.read() as conn:
            subjects = LessonSubjects(conn)
            since = [one.said["description"] for one in subjects.reported_since(lesson)]
            return subjects.standings([lesson])[lesson], since

    assert asked() == ("retired", [])
    world.report("c", P, description="It is back")
    world.report("d", P, description="And once more")
    assert asked() == ("applied_came_back", ["And once more", "It is back"])
    world.group(other, P)
    assert len(asked()[1]) == 7, "what is one problem by now counts too"
    world.clock.now += 5
    decide(store, "applied", lesson, 3, link=f"{PULL}3")
    assert asked() == ("retired", []) and head(store, lesson)["came_back_problems"] is None
    world.report("c", P, description="A third time")
    assert asked() == ("applied_came_back", ["A third time"])


def test_one_retired_by_hand_does_not_come_back(world):
    store = world.store()
    world.reported()
    lesson = read(store)["lesson"]
    decide(store, "keep", lesson, 1)
    decide(store, "retire", lesson, 2)
    world.report("c", P)
    assert head(store, lesson)["came_back_problems"] is None


def test_its_job_is_told_what_was_done_about_the_problem_and_by_no_name(world):
    store = world.store()
    world.reported()
    lesson = read(store)["lesson"]
    decide(store, "keep", lesson, 1)
    world.reported()
    read(store, OTHER, "same_as", same_as=lesson)
    with store.db.read() as conn:
        about = LessonSubjects(conn).for_a_job(lesson)
    text = brief_text({"job": "FIX-00000001", "lesson": about})
    assert "## What was done about the problem it comes from\n" in text and "What the run it comes from tried" not in text
    assert "Reported problems that taught it again: 1\n" in text and "Later runs" not in text
    assert "f-0000" not in text


# ── The packet ────────────────────────────────────────────────────────────────────────────────────────────────────


def packet_of(world: World, finding: str = P, known=()) -> dict:
    with RackDb(world.path).read() as conn:
        return problem_module.collect_problem(conn, finding, HERE, known)


def test_a_packet_holds_the_reports_the_fix_and_the_decisions_in_their_order(world):
    first = world.report("a", description="The first test fails.", evidence=(FindingEvidence("refused", PULL),))
    world.clock.now += 1
    second = world.noted("The tests need the database.", "b")  # a note that the operator made a finding of says no more
    world.group(second, first)
    world.report("a", first)
    world.decided("defer", first, second, reason="After the release")
    world.fixed(second)
    world.decided("resolve", first, second, reason="It is in")
    known = [{"id": "L-00c0ffee", "cue": "a step adds an image", "lesson": "Resize it."}]
    packet = packet_of(world, second, known)
    assert packet["problem"] == {
        "id": first,
        "reports": 3,
        "sessions": 2,
        "standing": "resolved",
        "first_at": T0 + 1,
        "last_at": T0 + 4,
    }
    assert (packet["repository"], packet["known"], packet["omissions"]) == (HERE, known, [])
    assert [(item["id"], item["kind"], item["step"]) for item in packet["evidence"]] == [
        ("e1", "finding", None),
        ("e2", "finding", None),
        ("e3", "finding", None),
        ("e4", "decision", None),
        ("e5", "pr", None),
        ("e6", "decision", None),
    ], "a decision on the whole problem is one, not one for each finding"
    texts = [item["text"] for item in packet["evidence"]]
    assert texts[0] == (
        "Report 1 of 3, by session 1 of 2\nWhat is wrong:\nThe first test fails.\nWhat it costs:\nAn empty row\n"
        f"Seen:\nrefused\n{PULL}\nHow to check it:\nRename one"
    )
    assert texts[1] == "Report 2 of 3, by session 2 of 2\nWhat is wrong:\nThe tests need the database."
    assert texts[2].startswith("Report 3 of 3, by session 1 of 2\n")
    assert texts[3:] == [
        "The operator: defer\nAfter the release",
        f"Named as its fix by a session\n{PULL}",
        "The operator: resolve\nIt is in",
    ]


def test_a_packet_names_no_session_and_no_run(world):
    world.reported()
    text = json.dumps(packet_of(world))
    assert not any(name in text for by in AGENTS.values() for name in (by.source_lineage, by.source_label))


def test_a_secret_in_a_report_is_taken_out_and_said(world):
    token = "ghp_" + "a1B2c3D4e5" * 4
    world.reported(3, description=f"It printed {token}")
    packet = packet_of(world)
    assert token not in json.dumps(packet)
    assert [row["reason"] for row in packet["omissions"]] == ["secret"] * 3


def test_a_packet_that_is_too_large_keeps_the_first_and_the_newest_reports(world):
    evidence = tuple(FindingEvidence(f"{n} " + "x" * 1900) for n in range(3))
    first = world.report("a", evidence=evidence)
    for _ in range(99):
        world.report("b", first, evidence=evidence)
    more = world.report("c", evidence=evidence)  # one finding holds only so many repeats
    for _ in range(39):
        world.report("b", more, evidence=evidence)
    world.group(more, first)
    world.decided("resolve", first, more, reason="It is in")
    packet = packet_of(world)
    heads = [item["text"].split(",")[0] for item in packet["evidence"] if item["kind"] == "finding"]
    kept = len(heads)
    assert heads == ["Report 1 of 140", *(f"Report {n} of 140" for n in range(142 - kept, 141))] and 50 < kept < 140
    assert sum(row["reason"] == "too_large" for row in packet["omissions"]) == 140 - kept
    assert packet["problem"]["reports"] == 140 and packet["evidence"][-1]["kind"] == "decision"


def test_only_so_many_reports_are_read_at_all(world, monkeypatch):
    monkeypatch.setattr(problem_module, "PROBLEM_REPORTS_READ", 3)
    world.reported(6)
    packet = packet_of(world)
    assert [item["text"].split(",")[0] for item in packet["evidence"]] == [f"Report {n} of 6" for n in (1, 5, 6)]
    assert packet["omissions"] == [{"kind": "finding", "step": None, "reason": "too_large"}]


# ── Over HTTP, with a double ──────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def page(fresh: Lessons, monkeypatch) -> Lessons:  # noqa: F811 — the fixture imported above
    """Both switches are on, and the rack serves one repository."""
    for feature in (LEAD_LESSONS, SHARED_MEMORY):
        fresh.switch(True, feature)
    monkeypatch.setattr(fresh.service, "_serves", {HERE}.__contains__)
    return fresh


@pytest.fixture
def reports(page: Lessons) -> World:
    """The findings of that rack: a problem with five reports."""
    world = World(page.root)
    world.reported(description=f"The {MARK} is down.")
    return world


def pressed(page: Lessons, headers: dict | None = None, **changes) -> tuple[int, dict]:
    said = {"action": "reflect_problem", "problem": P, "repository": HERE, "if_rev": 0, **changes}
    return page.act(headers, **said)


def standing(page: Lessons, finding: str = P) -> dict:
    status, reply = page.ask("GET", f"/lessons?problem={finding}")
    assert status == 200, reply
    return reply["problem"]


def test_a_double_turns_a_problem_of_five_reports_into_a_draft_that_is_kept_and_applied(page, reports):
    status, reply = pressed(page)
    assert (status, reply["replayed"], reply["problem"]["rev"]) == (200, False, 1), reply
    assert page.service.wait(20)
    (packet,) = page.sessions.packets
    assert (packet["problem"]["reports"], packet["problem"]["sessions"], packet["repository"]) == (5, 2, HERE)
    ((text, repository),) = page.sessions.asked
    assert "MAKE A LESSON" in text and MARK not in text and P not in text and repository == HERE

    lesson = standing(page)["reflection"]["lesson"]
    detail = page.ask("GET", f"/lessons?id={lesson}")[1]["lesson"]
    assert (detail["state"], detail["run"], detail["problem"], detail["repository"]) == ("draft", None, P, HERE)
    status, kept = page.act(action="keep", id=lesson, if_rev=1)
    assert (status, kept["lesson"]["state"], kept["lesson"]["problem"]) == (200, "kept", P)
    status, applied = page.act(action="applied", id=lesson, if_rev=2, link=PULL)
    assert (status, applied["lesson"]["state"], applied["lesson"]["applied"]["link"]) == (200, "retired", PULL)


def test_a_report_that_comes_while_it_is_read_is_not_in_what_is_read(page, reports):
    page.hold()
    assert pressed(page)[0] == 200
    until(lambda: page.sessions.packets and standing(page)["reflection"]["sent_at"])
    now = standing(page)
    assert (now["session"], now["reports"], now["reflection"]["state"]) == (READER, 5, "running")
    reports.report("c", P)
    status, again = pressed(page)
    assert (status, again["replayed"], again["problem"]["reports"], again["problem"]["rev"]) == (200, True, 6, 1)
    page.hold(False)
    assert page.service.wait(20)
    after = standing(page)
    assert (after["reports"], after["reflection"]["state"], "session" in after) == (6, "lesson", False)
    assert len(page.launches) == 1 and page.sessions.packets[0]["problem"]["reports"] == 5


def test_a_problem_and_a_run_are_read_one_at_a_time(page, reports):
    page.ended()
    page.hold()
    page.press()
    assert pressed(page)[0] == 200
    until(lambda: page.sessions.packets)
    assert len(page.launches) == 1 and standing(page)["reflection"]["sent_at"] is None
    page.hold(False)
    assert page.service.wait(20)
    assert ["run" in packet for packet in page.sessions.packets] == [True, False]
    assert len(page.lessons()) == 2


def test_only_the_operator_makes_one_and_only_for_a_repository_the_rack_serves(page, reports):
    before = page.stored()
    for headers in ({}, {"Origin": "http://127.0.0.1:7791"}):
        status, reply = pressed(page, headers)
        assert (status, reply["code"]) == (403, "not_operator")
    status, reply = pressed(page, repository=THERE)
    assert (status, reply["code"]) == (422, "unknown_repository")
    assert page.stored() == before and page.launches == []


def test_with_the_findings_off_no_problem_is_read(page, reports):
    page.switch(False, SHARED_MEMORY)
    for status, reply in (pressed(page), page.ask("GET", f"/lessons?problem={P}")):
        assert (status, reply["code"], reply["feature"]) == (503, "off", SHARED_MEMORY)
    assert page.ask("GET", "/lessons")[0] == 200, "the lessons themselves are not off"
    assert page.launches == []


def test_a_reading_that_cannot_start_says_so_at_once_and_can_be_pressed_again(page, reports, monkeypatch):
    with monkeypatch.context() as patched:
        patched.setattr(service.threading, "Thread", NoThread)
        reply = pressed(page)[1]
    reflection = reply["problem"]["reflection"]
    assert (reflection["state"], reflection["reason"]) == ("failed", "bridge_error")
    assert standing(page)["reflection"] == reflection and page.sessions.asked == []
    assert pressed(page, if_rev=1)[0] == 200 and page.service.wait(20)
    assert standing(page)["reflection"]["state"] == "lesson"


def test_an_unknown_problem_is_no_404(page):
    assert page.ask("GET", "/lessons?problem=f-ffffffffffff") == (200, {"problem": None})


def test_a_problem_that_teaches_nothing_ends_in_the_models_words(page, reports):
    page.says(answer("none"))
    assert pressed(page)[0] == 200
    assert page.service.wait(20)
    ended = standing(page)["reflection"]
    assert (ended["state"], ended["said"]) == ("none", f"{MARK}: nothing new.")


def test_its_text_is_on_its_own_routes_and_nowhere_else(page, reports, capfd):
    assert pressed(page)[0] == 200
    assert page.service.wait(20)
    said = capfd.readouterr()
    snapshot = page.rack.call("GET", "/snapshot")[1].decode()
    assert MARK not in said.out + said.err and MARK not in snapshot
    assert P not in said.out + said.err and P not in snapshot
