"""What came of an approved follow-up, back beside its question (`project_map/followup.py`, `followup_routes.py`).

The project is the one of `test_map_proposals.py`: a note goes to a step of its plan, two invented workers deliver that step, and the operator reads
what they found. The exchange that the browser reads too is what that comes to. PLAYBOOKS is the real store on the same file. The last part runs on a
real rack over HTTP, with a LEAD run that delivers the plan step. Every name is invented."""

import copy
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_map_goals import PLAN, says, sent
from test_map_next_goal import _no_runs, desk as _desk  # noqa: F401  (fixtures)
from test_map_playbook_handoff import Board
from test_map_proposals import OURS, PUSH, STEP, Rack, bench, desk, rack  # noqa: F401  (fixtures)
from test_map_routes import OPERATOR, PAGE
from test_map_store import OTHER, SESSION, read, result, source
from test_memory_routes import PANE_OF
from test_playbook_store import at_work, press, save

from tldrack.project_map import followup, followup_routes, hint_routes, question_routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import REMOVED

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-followup.json"
QUESTIONS_PATH = FIXTURE_PATH.with_name("map-questions.json")
ANOTHER = "It was read against another case"
CAME_BACK = "An approved check came back"
PHONE = 1


def fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def check_reply(status, reply):
    return followup_routes.check_followup_reply(reply) if status == 200 else wire.check_error_reply(reply)


class Trail:
    """An approved text of the bench, and what workers and the operator do after it."""

    def __init__(self, made):
        self.bench, self.desk = made, made.desk
        self.plan_step = wire.source_id(self.desk.boats, {"kind": "plan_step", **STEP})
        # The runs are the book's. A merge is asked of their store when links are looked for, and it has no such step.
        self.desk.asks.rack = replace(self.desk.asks.rack, runs=SimpleNamespace(steps=lambda _run: []))

    # The operator.

    def approves(self, text=OURS, target=STEP):
        kept = self.bench.approve(self.bench.preview(target=target, text=text))["proposal"]
        self.desk.tick()
        return kept

    def note(self, text=OURS):
        """It is approved for the step, and the operator's command adds it there."""
        kept = self.approves(text)
        self.desk.plans.held[PLAN]["plan"]["steps"][0]["notes"] += "\n" + text
        return kept

    def reads(self, ref, verdict="supports", reason="It timed ten endings.", **more):
        self.desk.read(PHONE, ref, verdict, reason, **more)
        self.desk.tick()

    def says(self, work, action):
        """The press of the links inspector on what the trail asks about."""
        named = {"record": work["link"]["record"], "link": work["link"]["link"], "if_event": work["link"]["event"]}
        return self.desk.act("correct_link", action=action, press=self.desk.named(), **named)

    def follow(self, kept=None, *, status=200):
        asked = {"op": "trace_followup", "project": self.desk.boats}
        if kept is not None:
            name = {"question": followup.question_id(self.desk.boats, kept["question"])}
            asked["follow"] = {**name, "proposal": kept["proposal"], "version": kept["version"]}
        reply = self.bench_ask(asked, status)
        return reply["trail"] if status == 200 else reply

    def bench_ask(self, asked, status=200, caller=None):
        answered, reply = self.desk.asks.answer(asked, lambda: caller or Caller(not_operator=None, page=True))
        assert answered == status, reply
        check_reply(status, copy.deepcopy(reply))
        return json.loads(json.dumps(reply))

    def bench_ask_recap(self, **more):
        reply = self.desk.act("next_questions", **more)
        return question_routes.check_questions_reply(json.loads(json.dumps(reply)))

    def proven(self, approvals=None):
        """What whoever only asks for the results that a link proves is told."""
        kept, boats = self.desk.kept, self.desk.boats
        call = MapCall(self.desk.asks.rack, Caller(not_operator=None), kept.opened(boats))
        return followup.exact_results(call, kept.read_as_of(boats), approvals)

    # Workers.

    def starts(self, step, *, standing="exact", state="working"):
        """A run step that delivers the plan step, or looks like it."""
        desk = self.desk
        locator = desk.book.of_step("step", step)
        ref = wire.source_id(desk.boats, locator)
        desk.kept.append_event(desk.boats, read("source", source(desk.boats, locator, title=f"Step {step}")))
        where = source(desk.boats, {"kind": "plan_step", **STEP}, title="Show the receipt")
        desk.kept.append_event(desk.boats, read("source", where))
        basis = "stored_id" if standing == "exact" else "title_id"
        desk.edge("delivers", ref, self.plan_step, standing=standing, basis=basis)
        desk.book.add("step", locator, f"Step {step}", ref=ref, state=state)
        return ref

    def reports(self, step, title, outcome, actor=SESSION, **more):
        """What a worker's step came to. A run's result cites its report and its step, in that order, once the map has the step."""
        boats = self.desk.boats
        cited = [wire.source_id(boats, self.desk.book.of_step(kind, step)) for kind in ("report", "step")]
        if cited[1] in self.desk.kept.read_as_of(boats).items(cited):
            more["evidence"] = cited
        ref = self.desk.report(step, title, at=self.desk.tick(), outcome=outcome, actor=actor, **more)
        self.desk.tick()
        return ref

    def merges(self, step):
        """The step ended in a merge, and nobody says that anything was measured."""
        desk, commit = self.desk, "e" * 40
        locator = desk.book.of_step("merge", step)
        ref = wire.source_id(desk.boats, locator)
        desk.kept.append_event(desk.boats, read("source", source(desk.boats, locator, title="A push notice", revision=commit)))
        named = followup.record_id("result", desk.boats, locator["run"], step)
        proof = {"kind": "merge", "head": commit, "commit": commit, "pr": None, "by_hand": True}
        said = {"id": named, "proof": proof, "outcome": None, "effective_at": desk.tick()}
        desk.kept.append_event(desk.boats, read("result", result("A push notice", ref, **said)))
        desk.book.add("merge", locator, "A push notice", ref=ref, at=int(desk.now), state="merge", proof="merge", revision=commit)
        desk.overrides(named)
        desk.tick()
        return named

    def events(self):
        with self.desk.kept.db.read() as conn:
            return conn.execute("SELECT COUNT(*) FROM map_events").fetchone()[0]


@pytest.fixture
def trail(bench):  # noqa: F811
    return Trail(bench)


def roles(found):
    return {each["ref"]: each["role"] for each in found["results"]}


def left(found):
    return {(each["why"], each["ref"]) for each in found["left"]}


# ── What answers the question ─────────────────────────────────────────────────────────────────────────────────────


def test_nothing_is_opened_while_nothing_was_approved(trail, monkeypatch):
    monkeypatch.setattr(followup, "_Trace", lambda *_: pytest.fail("there is nothing to follow"))
    reply = trail.bench_ask({"op": "trace_followup", "project": trail.desk.boats})
    assert (reply["followed"], reply["trail"]) == ([], None)


def test_an_approved_note_that_nobody_ran_is_no_answer(trail):
    kept = trail.approves()
    found = trail.follow()
    assert found["approval"]["says"] == kept["says"] and found["approval"]["target"] == kept["target"]
    assert found["answer"] == {"state": "not_run", "sessions": 0} and found["results"] == []
    trail.desk.plans.held[PLAN]["plan"]["steps"][0]["notes"] += "\n" + OURS
    found = trail.follow()
    assert found["approval"]["there"] and found["answer"]["state"] == "not_run", "a note that was added answers nothing"
    trail.desk.plans.held[PLAN]["plan"]["steps"][0]["state"] = "done"
    found = trail.follow()
    assert (found["step"]["state"], found["answer"]["state"]) == ("done", "not_run"), "a ticked step answers nothing"
    assert found["next"]["same"] and found["next"]["asks"]["text"] == PUSH, "so it still is the next question"


def test_two_workers_answer_one_question(trail):
    desk, kept = trail.desk, trail.note()
    for step in ("S5", "S6"):
        trail.starts(step)
    assert trail.follow()["answer"]["state"] == "under_way"
    first = trail.reports("S5", "Ten pushes on one phone", "All ten within a second.", SESSION, limits="One network.")
    other = trail.reports("S6", "Ten pushes on a second phone", "All ten within a second.", OTHER)
    found = trail.follow()
    assert found["answer"]["state"] == "unread" and roles(found) == {first: "unread", other: "unread"}
    assert {("unread", first), ("unread", other)} <= left(found)
    for ref in (first, other):
        trail.reads(ref)
    found = trail.follow()
    assert found["answer"] == {"state": "answered", "sessions": 2}
    assert [each["by"]["standing"] for each in found["results"]] == ["exact", "exact"]
    assert next(each for each in found["results"] if each["ref"] == first)["limits"] == "One network."
    assert (found["case"]["was"], found["case"]["now"]) == ("contradicted", "contradicted")
    assert ("contrary", desk.late) in left(found), "what was against it before still is"
    assert found["approval"]["says"] == kept["says"], "the reasoning is as it was approved"


def test_one_session_that_says_it_twice_is_one(trail):
    trail.note()
    for step in ("S5", "S6"):
        trail.starts(step)
        trail.reads(trail.reports(step, f"Ten pushes, {step}", "All ten in time.", SESSION))
    assert trail.follow()["answer"] == {"state": "answered", "sessions": 1}


def test_contradictory_reports_are_contested_and_settle_nothing(trail):
    desk = trail.desk
    trail.note()
    for step in ("S5", "S6"):
        trail.starts(step)
    good = trail.reports("S5", "Ten pushes on one phone", "All ten within a second.", SESSION)
    bad = trail.reports("S6", "Ten pushes on a train", "Three never came.", OTHER)
    trail.reads(good)
    trail.reads(bad, "contradicts", "Three never came.")
    before = desk.record(desk.pushed)
    found = trail.follow()
    assert found["answer"] == {"state": "contested", "sessions": 2}
    assert ("contrary", bad) in left(found)
    assert found["record"] == {"ref": desk.pushed, "kind": "idea", "title": PUSH, "state": "open"}
    assert desk.record(desk.pushed) == before


def test_a_merge_that_tested_nothing_is_a_delivery(trail):
    trail.note()
    trail.starts("S5", state="closed")
    merged = trail.merges("S5")
    found = trail.follow()
    assert found["answer"]["state"] == "untested" and roles(found) == {merged: "delivery"}
    assert ("delivery", merged) in left(found) and found["case"]["was"] == found["case"]["now"]


def test_a_step_that_ended_with_nothing_says_so(trail):
    trail.note()
    trail.starts("S5", state="abandoned")
    assert trail.follow()["answer"]["state"] == "no_result"


def test_what_was_known_before_the_approval_is_no_answer_to_it(trail):
    desk = trail.desk
    old = desk.report("S4", "An old trace", at=desk.tick(), outcome="On time.", actor=OTHER)
    desk.tick()
    trail.note()
    trail.reads(old)
    found = trail.follow()
    assert roles(found) == {old: "apart"} and found["answer"]["state"] == "not_run"
    assert desk.late in {each["ref"] for each in found["before"]} and desk.late not in roles(found)


def test_an_answer_that_changed_or_is_gone_says_what_is_left(trail):
    trail.note()
    trail.starts("S5")
    ref = trail.reports("S5", "Ten pushes", "All ten in time.")
    trail.reads(ref)
    trail.desk.change(ref, standing="stale")
    found = trail.follow()
    assert found["answer"] == {"state": "lapsed", "sessions": 0} and ("stale", ref) in left(found)
    trail.desk.change(ref, coverage=REMOVED)
    found = trail.follow()
    assert roles(found) == {ref: "lost"} and ("lost", ref) in left(found) and found["answer"]["state"] == "lapsed"
    assert "All ten in time." not in json.dumps(found) and "Ten pushes" not in json.dumps(found)


def test_a_result_of_something_else_answers_nothing(trail):
    trail.note()
    trail.starts("S5")
    ref = trail.reports("S5", "How loud is the bell?", "Very.")
    trail.reads(ref, "elsewhere", "It is about the bell.")
    found = trail.follow()
    assert roles(found) == {ref: "elsewhere"} and found["answer"]["state"] == "untested"


def test_a_problem_that_somebody_reported_since_can_answer_too(trail):
    trail.approves()
    ref = trail.desk.finding("A push came twice", at=trail.desk.tick())
    trail.desk.tick()
    trail.reads(ref, "contradicts", "Twice is not once.")
    found = trail.follow()
    assert roles(found) == {ref: "answer"} and found["answer"] == {"state": "answered", "sessions": 0}


def test_an_answer_outlives_the_case_that_it_was_read_against(trail):
    trail.note()
    trail.starts("S5")
    trail.reads(trail.reports("S5", "Ten pushes", "All ten in time."))
    desk = trail.desk
    desk.goal = desk.revise(desk.goal, cases=[each for n, each in enumerate(desk.goal["cases"]) if n != PHONE])
    found = trail.follow()
    assert found["case"] is None and found["approval"]["says"]["text"] == OURS, "the case is gone, and not what was asked"
    assert [each["title"] for each in found["results"]] == ["Ten pushes"] and found["answer"]["state"] == "unread"


def test_work_of_the_step_that_was_done_before_did_not_come_of_it(trail):
    trail.starts("S5")
    old = trail.reports("S5", "Ten pushes, last week", "All ten in time.")
    trail.note()
    found = trail.follow()
    assert old not in roles(found) and found["answer"]["state"] in ("not_run", "under_way", "no_result")


# ── A result that was read against another case ───────────────────────────────────────────────────────────────────


def recap(trail, **more):
    """The question of the idea in the recap, or in the goal's own comparison."""
    reply = trail.bench_ask_recap(**more)
    return next(each for each in reply["questions"] if each["id"] == trail.desk.pushed)


def test_a_result_read_against_another_case_was_read_and_answers_nothing(trail):
    trail.note()
    trail.starts("S5", state="closed")
    ref = trail.reports("S5", "Ten pushes with one queued", "All ten in time.")
    trail.desk.read(2, ref, "supports", "One queued was timed.", "One queued")
    trail.desk.tick()
    found = trail.follow()
    (came,) = found["results"]
    assert (came["role"], came["reading"]) == ("other_case", None)
    (other,) = came["others"]
    case = trail.desk.goal["cases"][2]
    assert (other["goal"], other["case"]) == (trail.desk.goal["id"], case["id"])
    assert other["reading"]["case"] == {"title": case["title"], "conditions": case["conditions"]}
    assert (other["reading"]["verdict"], other["reading"]["reason"]) == ("supports", "One queued was timed.")
    assert found["answer"] == {"state": "other_case", "sessions": 0}, "it waits for nobody, and answers nothing"
    assert ("unread", ref) not in left(found)
    assert (found["case"]["was"], found["case"]["now"]) == ("contradicted", "contradicted")
    trail.reads(ref)
    found = trail.follow()
    assert found["answer"]["state"] == "answered" and roles(found) == {ref: "answer"}
    assert [each["case"] for each in found["results"][0]["others"]] == [case["id"]]


def test_a_reading_that_was_taken_back_leaves_the_result_waiting(trail):
    trail.note()
    trail.starts("S5")
    ref = trail.reports("S5", "Ten pushes with one queued", "All ten in time.")
    kept = trail.desk.read(2, ref, "supports")
    trail.desk.read(2, ref, "elsewhere", "The timer was wrong.", if_read=kept["rev"])
    found = trail.follow()
    assert found["answer"]["state"] == "unread" and found["results"][0]["others"] == []


def test_another_result_still_waits_and_a_reading_that_went_stale_is_said(trail):
    trail.note()
    for step in ("S5", "S6"):
        trail.starts(step)
    one, two = (trail.reports(step, f"Ten pushes, {step}", "All ten in time.") for step in ("S5", "S6"))
    trail.desk.read(2, one, "contradicts")
    trail.desk.change(one, standing="stale")
    found = trail.follow()
    assert found["answer"]["state"] == "unread" and roles(found) == {two: "unread", one: "other_case"}
    assert {("stale", one), ("unread", two)} <= left(found)


def test_a_result_that_does_not_cover_the_case_and_was_read_against_another_says_both(trail):
    trail.note()
    trail.starts("S5")
    ref = trail.reports("S5", "Ten pushes with one queued", "All ten in time.")
    trail.desk.read(2, ref, "supports")
    trail.reads(ref, "elsewhere", "It was one queued.")
    found = trail.follow()
    assert roles(found) == {ref: "elsewhere"} and len(found["results"][0]["others"]) == 1
    assert found["answer"]["state"] == "other_case"


def test_the_case_of_the_check_keeps_its_answer_in_a_split_and_is_named_with_the_goal_that_it_moved_to(trail):
    desk = trail.desk
    trail.note()
    trail.starts("S5")
    trail.reads(trail.reports("S5", "Ten pushes", "All ten in time."))
    moved = desk.goal["cases"][PHONE]
    rest = {**sent(desk.goal), "cases": [each for each in desk.goal["cases"] if each != moved], "plans": []}
    phone = {**sent(desk.goal), "title": "On a phone", "cases": [moved]}
    first = desk.split(desk.goal, rest, phone)
    assert first["ok"]
    found = trail.follow()
    assert found["answer"]["state"] == "answered" and found["results"][0]["others"] == []
    desk.undo()
    desk.goal = next(each for each in desk.goals()["goals"] if each["id"] == desk.goal["id"])
    desk.goal = desk.revise(desk.goal, cases=rest["cases"])
    other_goal = desk.create({**says("On a phone"), "cases": [moved]})
    found = trail.follow()
    (other,) = found["results"][0]["others"]
    assert found["case"] is None and (other["goal"], other["case"]) == (other_goal["id"], moved["id"])
    assert found["answer"]["state"] == "other_case"


# ── The recap says that the check came back ───────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("goal", [False, True])
def test_a_check_that_came_back_is_said_where_its_question_stands(trail, goal):
    desk = trail.desk
    more = {"goal": desk.goal["id"]} if goal else {}
    trail.note()
    trail.starts("S5", state="closed")
    assert "came_back" not in recap(trail, **more), "a run that is over brought nothing"
    ref = trail.reports("S5", "Ten pushes with one queued", "All ten in time.", OTHER)
    asked = recap(trail, **more)
    assert asked["came_back"] == {"count": 1, "results": [{"ref": ref, "readings": []}]}
    desk.read(2, ref, "supports", "One queued was timed.")
    asked = recap(trail, **more)
    ((came, readings),) = [(each["ref"], each["readings"]) for each in asked["came_back"]["results"]]
    assert came == ref
    assert [(each["case"], each["reading"]["verdict"]) for each in readings] == [(desk.goal["cases"][2]["id"], "supports")]
    assert desk.record(desk.pushed)["state"] == "open", "only the operator settles it"
    assert trail.follow()["next"]["asks"]["came_back"]


def test_when_nothing_is_left_the_recap_and_the_goal_agree(trail):
    """The report's own steps: the other case has support, and then the contrary reading is taken back."""
    desk = trail.desk
    trail.note()
    trail.starts("S5", state="closed")
    ref = trail.reports("S5", "Ten pushes", "All ten in time.", OTHER)
    for n in (0, 1, 2):
        desk.read(n, ref, "supports")
    desk.read(PHONE, desk.late, "elsewhere", "A wrong timer.", if_read=desk.beside(PHONE, desk.late)["reading"]["rev"])
    desk.tick()
    assert trail.bench_ask_recap(goal=desk.goal["id"])["comparison"]["stop"] and trail.follow()["stop"]
    (came,) = recap(trail)["came_back"]["results"]
    assert came["ref"] == ref and {each["reading"]["verdict"] for each in came["readings"]} == {"supports"}


def test_what_no_link_proves_or_nobody_measured_did_not_come_back(trail):
    trail.note()
    trail.starts("S5", state="closed")
    trail.merges("S5")
    trail.starts("S6", standing="suggested")
    ref = trail.reports("S6", "Ten pushes", "All ten in time.")
    assert "came_back" not in recap(trail)
    trail.says(next(each for each in trail.follow()["work"] if each["link"]), "confirm")
    assert [each["ref"] for each in recap(trail)["came_back"]["results"]] == [ref]


def test_what_was_removed_since_is_asked_again(trail):
    trail.note()
    trail.starts("S5")
    ref = trail.reports("S5", "Ten pushes", "All ten in time.")
    trail.reads(ref)
    assert recap(trail)["came_back"]["count"] == 1
    trail.desk.change(ref, coverage=REMOVED)
    assert "came_back" not in recap(trail)


def test_only_the_question_that_was_approved_has_what_came_of_it(trail):
    desk = trail.desk
    trail.note()
    trail.starts("S5")
    trail.reports("S5", "Ten pushes", "All ten in time.")
    other = trail.bench.accepts(trail.bench.suggests("Would a louder bell do?", SESSION, desk.late))
    asked = {each["id"]: each for each in trail.bench_ask_recap()["questions"]}
    assert "came_back" in asked[desk.pushed] and "came_back" not in asked[other]


def test_nothing_is_looked_for_while_no_shown_question_was_approved(trail, monkeypatch):
    monkeypatch.setattr(followup, "_Sent", lambda *_: pytest.fail("there is nothing to follow"))
    assert "came_back" not in recap(trail)


def test_an_earlier_moment_does_not_know_what_came_back(trail):
    trail.note()
    trail.starts("S5")
    trail.reports("S5", "Ten pushes", "All ten in time.")
    now = int(trail.desk.now)
    asked = trail.bench_ask_recap(goal=trail.desk.goal["id"], known_at=now)["questions"]
    assert asked and all("came_back" not in each for each in asked)


# ── The results that a link proves, for whoever asks only that ────────────────────────────────────────────────────


def test_the_proven_results_are_those_of_exact_links_in_the_order_in_which_they_came(trail):
    desk, kept = trail.desk, trail.note()
    for step, standing in (("S5", "exact"), ("S6", "exact"), ("S7", "suggested")):
        trail.starts(step, standing=standing)
    first = trail.reports("S6", "Ten pushes on a train", "Three never came.", OTHER)
    guess = trail.reports("S7", "Ten pushes in a lift", "None came.", OTHER)
    last = trail.reports("S5", "Ten pushes", "All ten in time.")
    said = {kept["proposal"]: (first, last)}
    events = trail.events()
    assert trail.proven() == said and trail.events() == events, "it only reads"
    trail.says(next(each for each in trail.follow()["work"] if each["link"]), "confirm")
    assert {each["ref"] for each in recap(trail)["came_back"]["results"]} == {first, guess, last}
    assert trail.proven() == said, "a link that the operator confirmed is not one that an id proves"
    trail.reads(first, goal=desk.goal)
    assert trail.proven() == said, "a reading changes no link"
    found = {each["ref"] for each in trail.follow()["results"] if each["by"]["standing"] == "exact"}
    assert found == {first, last}, "and the trail says the same"


def test_what_came_before_the_approval_is_proven_of_nothing_however_it_was_read_since(trail):
    trail.starts("S5")
    old = trail.reports("S5", "Ten pushes, last week", "All ten in time.")
    trail.note()
    for verdict, role in (("supports", "apart"), ("elsewhere", "elsewhere")):
        rev = next((each["reading"]["rev"] for each in trail.follow()["results"]), 0)
        trail.reads(old, verdict, if_read=rev)
        assert roles(trail.follow()) == {old: role}
        assert trail.proven() == {} and "came_back" not in recap(trail)


def test_every_approval_is_asked_over_one_reading_of_the_project(trail, monkeypatch):
    read_board, boards = followup.coverage.board_of, []
    monkeypatch.setattr(followup.coverage, "board_of", lambda *given: boards.append(1) or read_board(*given))

    def asked(approvals=None):
        boards.clear()
        return trail.proven(approvals), len(boards)

    assert asked() == ({}, 0)
    trail.approves(target=None)
    assert asked() == ({}, 0), "no link can prove a text that is on no step"
    kept = trail.note()
    trail.note("Push to two phones, ten times.")
    trail.starts("S5")
    ref = trail.reports("S5", "Ten pushes", "All ten in time.")
    found, read_once = asked()
    assert found[kept["proposal"]] == (ref,) and read_once == 1
    assert asked([]) == ({}, 0)


# ── Which work it is ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_link_that_no_id_proves_is_asked_of_the_operator(trail):
    trail.note()
    trail.starts("S5", standing="suggested")
    (work,) = trail.follow()["work"]
    assert (work["standing"], work["link"]) == ("suggested", None), "there is no result yet to say it on"
    ref = trail.reports("S5", "Ten pushes", "All ten in time.")
    found = trail.follow()
    (work,) = found["work"]
    assert work["standing"] == "suggested" and work["link"]["record"] == ref and ("link", work["source"]) in left(found)
    trail.says(work, "confirm")
    (work,) = trail.follow()["work"]
    assert work["standing"] == "confirmed" and work["link"]["event"] == 1
    trail.says(work, "undo")
    (work,) = trail.follow()["work"]
    trail.says(work, "reject")
    found = trail.follow()
    assert found["work"][0]["standing"] == "rejected" and roles(found) == {}, "what it came to is not of this any more"
    trail.reads(ref)
    (came,) = trail.follow()["results"]
    assert (came["role"], came["by"]) == ("answer", None), "the operator read it against the case, and no link is made up for it"


def test_work_on_a_step_without_the_text_is_not_said_to_have_followed_it(trail):
    trail.approves()
    trail.starts("S5")
    trail.reports("S5", "The receipt is there", "It shows.")
    found = trail.follow()
    assert not found["approval"]["there"] and found["work"][0]["standing"] == "suggested"
    assert found["results"][0]["by"]["standing"] == "suggested"


def test_a_text_for_a_new_plan_is_tied_to_nothing_until_the_operator_reads_a_result(trail):
    trail.approves(target=None)
    ref = trail.reports("S5", "Ten pushes", "All ten in time.")
    found = trail.follow()
    assert (found["work"], found["results"], found["nearby"]) == ([], [], 1)
    trail.reads(ref)
    found = trail.follow()
    assert found["answer"]["state"] == "answered" and found["results"][0]["by"] is None and found["nearby"] == 0


def test_the_question_keeps_its_id_and_a_trail_its_version(trail):
    first = trail.note()
    again = trail.approves("Push to two phones. Stop after ten.", None)
    trail.bench.decline(trail.bench.preview(target=STEP, text="Another text."), 1)
    reply = trail.bench_ask({"op": "trace_followup", "project": trail.desk.boats})
    assert [each["proposal"] for each in reply["followed"]] == [again["proposal"], first["proposal"]]
    assert len({each["question"] for each in reply["followed"]}) == 1
    assert reply["trail"]["approval"]["proposal"] == again["proposal"]
    found = trail.follow(first)
    assert "superseded" in found["approval"]["broken"] and found["approval"]["says"]["text"] == OURS, (
        "a decline takes no history away"
    )
    other = {**first, "question": {**first["question"], "id": trail.desk.chosen}}
    assert trail.follow(other, status=422)["code"] == "unknown_ref"
    assert trail.follow({**first, "version": 9}, status=422)["code"] == "unknown_ref"


def test_the_id_of_a_question_never_travels(trail):
    seen = trail.bench.preview(target=STEP, text="Answer question-0123456789ab first.")
    assert (seen["text"]["blocked"], seen["key"]) == ("tracking", None)


def test_removed_words_leave_the_trail_and_say_nothing(trail):
    trail.note()
    trail.desk.kept.purge_quotes(trail.desk.boats)
    found = trail.follow()
    assert found["approval"]["says"] is None and "purged" in found["approval"]["broken"] and OURS not in json.dumps(found)


# ── What is next ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_what_is_next_follows_what_the_answer_changed(trail):
    desk = trail.desk
    trail.note()
    trail.starts("S5")
    ref = trail.reports("S5", "Ten pushes", "All ten in time.", OTHER)
    trail.reads(ref)
    desk.read(PHONE, desk.late, "elsewhere", "It was an old build.", if_read=desk.beside(PHONE, desk.late)["reading"]["rev"])
    desk.tick()
    found = trail.follow()
    assert (found["case"]["was"], found["case"]["now"]) == ("contradicted", "supported")
    assert found["answer"]["state"] == "answered" and "contrary" not in {each["why"] for each in found["left"]}
    assert found["next"]["case"] != found["case"]["id"] and found["next"]["cites"] == [ref] and not found["next"]["same"]
    for n in (0, 2):
        desk.read(n, ref, "supports")
    found = trail.follow()
    assert found["next"] is None and found["stop"], "nothing left to ask is an answer too"


def test_a_goal_that_is_over_has_no_next_check(trail):
    trail.note()
    desk = trail.desk
    desk.goal = desk.revise(desk.goal, state="ended", reason="It is quick enough")
    found = trail.follow()
    assert (found["goal"]["state"], found["next"], found["stop"]) == ("ended", None, False)


# ── PLAYBOOKS ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def board(bench):  # noqa: F811
    """The approved text on its way to a playbook of the project, and the owners of a project's history with it."""
    made = Board(bench)
    made.trail = Trail(bench)
    made.trail.desk.tick()
    object.__setattr__(made.store, "clock", lambda: bench.desk.now)
    owners = SimpleNamespace(books=lambda: made.store if made.on else None)
    made.calls.rack = replace(made.calls.rack, owners=lambda: owners)
    return made


def drafted(board):
    return board.send(board.prepare())["draft"]


def checked_by(board, run):
    """The steps before it are skipped, and a session of the run has the one that was added."""
    for step in ("check1", "Read"):
        held = next(each for each in board.store.run(run)["steps"] if each["step"] == step)
        board.store.settle(press("skip", run, step, held["rev"]))
    return {"kind": "session", "name": "boats-3", "lineage": at_work(board.store, run).lineage}


def test_a_draft_is_found_by_its_text_and_is_no_answer(board):
    trail = board.trail
    assert trail.follow()["books"] == []
    draft = drafted(board)
    (book,) = trail.follow()["books"]
    assert (book["draft"], book["id"], book["state"], book["runs"]) == (draft, board.book, "draft", [])
    board.offers.offers.clear()
    assert trail.follow()["books"] == [book], "it outlives the offer behind it"
    board.store.accept({"draft": draft, "if_rev": 1})
    found = trail.follow()
    assert [(each["state"], each["rev"]) for each in found["books"]] == [("saved", 2)]
    assert found["answer"]["state"] == "not_run", "a draft that was accepted answers nothing"
    board.on = False
    assert trail.follow()["books"] is None


def test_a_superseded_playbook_keeps_the_run_that_asked_it(board):
    trail, store = board.trail, board.store
    store.accept({"draft": drafted(board), "if_rev": 1})
    run = store.start_run({"id": board.book, "if_rev": 2}, board.saved).run["id"]
    trail.desk.tick()
    assert trail.follow()["answer"]["state"] == "not_run", "no session had the step yet"
    worker = checked_by(board, run)
    assert trail.follow()["answer"]["state"] == "under_way"
    came = trail.reports("S7", "Ten pushes", "All ten in time.", worker)
    save(store, board.book, 2, {**board.body, "title": "Without the check"})
    (book,) = (found := trail.follow())["books"]
    assert (book["state"], book["rev"], [each["run"] for each in book["runs"]]) == ("superseded", 2, [run])
    assert found["answer"]["state"] == "unread"
    assert found["results"][0]["by"] == {"ref": run, "standing": "exact"} and found["results"][0]["ref"] == came
    assert [*trail.proven().values()] == [(came,)], "the text itself proves it, on no step of a plan"
    trail.reads(came)
    assert trail.follow()["answer"] == {"state": "answered", "sessions": 1}


def test_a_finished_run_answers_nothing_and_an_edited_text_proves_nothing(board):
    trail, store = board.trail, board.store
    draft = store.draft(drafted(board))
    store.discard({"draft": draft["id"]})
    save(store, board.book, 1, draft["body"])
    done = store.start_run({"id": board.book, "if_rev": 2}, board.saved).run
    checked_by(board, done["id"])
    store.stop({"run": done["id"], "if_rev": store.run(done["id"])["rev"]})
    (book,) = (found := trail.follow())["books"]
    assert [each["ended_at"] is not None for each in book["runs"]] == [True] and found["answer"]["state"] == "no_result"
    edited = copy.deepcopy(draft["body"])
    edited["steps"][-1]["instruction"] += " Use two phones."
    save(store, board.book, 2, edited)
    (book,) = trail.follow()["books"]
    assert (book["state"], book["rev"]) == ("superseded", 2), "what it was edited to is another text"
    abroad = copy.deepcopy(draft["body"])
    abroad["steps"][0]["directory"] = board.saved[1]
    save(store, board.book, 3, abroad)
    (book,) = trail.follow()["books"]
    assert (book["state"], book["rev"]) == ("superseded", 2), "and a playbook that works elsewhere too is not opened"


# ── The exchange ──────────────────────────────────────────────────────────────────────────────────────────────────


def exchange_of(trail):
    """Every step of the fixture, as a store answers it now."""
    steps, ask = [], {"op": "trace_followup", "project": trail.desk.boats}

    def step(note, asked=ask, status=200):
        reply = trail.bench_ask(asked, status)
        steps.append({"note": note, "request": asked, "status": status, "reply": reply})
        return reply

    step("Nothing was approved")
    trail.note()
    name = {key: step("Nobody ran it")["followed"][0][key] for key in ("question", "proposal", "version")}
    step("Another question", {**ask, "follow": {**name, "question": "question-" + "0" * 12}}, 422)
    trail.starts("S5")
    trail.starts("S6", standing="suggested")
    good = trail.reports("S5", "Ten pushes on one phone", "All ten within a second.", SESSION, limits="One network.")
    bad = trail.reports("S6", "Ten pushes on a train", "Three never came.", OTHER)
    trail.starts("S7", state="closed")
    trail.merges("S7")
    step("Two workers and a merge, and nobody read them")
    trail.reads(good)
    step("One was read")
    trail.reads(bad, "contradicts", "Three never came.")
    trail.says(trail.follow()["work"][1], "confirm")
    step("They contradict each other", {**ask, "follow": name})
    trail.desk.change(good, standing="stale")
    trail.desk.change(bad, coverage=REMOVED)
    step("One is stale and one is gone")
    return steps


def exchange_of_another_case(trail):
    """The same, where the one result was read against another case of the goal."""
    trail.note()
    trail.starts("S5", state="closed")
    ref = trail.reports("S5", "Ten pushes with one queued", "All ten within a second.", OTHER)
    trail.desk.read(2, ref, "supports", "One queued was timed.", "One queued")
    trail.desk.tick()
    asked = {"op": "trace_followup", "project": trail.desk.boats}
    return [{"note": ANOTHER, "request": asked, "status": 200, "reply": trail.bench_ask(asked)}]


def test_the_exchange_is_what_a_store_answers(trail):
    assert exchange_of(trail) == fixture()["exchange"][:-1]


def test_the_exchange_of_another_case_is_what_a_store_answers(trail):
    assert exchange_of_another_case(trail) == fixture()["exchange"][-1:]


def test_the_exchange_of_the_recap_is_what_a_store_answers(trail):
    """The one step of `map-questions.json` that has an approved check. It is the same store, just after the look above."""
    exchange_of_another_case(trail)
    asked = {"op": "next_questions", "project": trail.desk.boats}
    kept = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))["exchange"][-1]
    assert kept == {"note": CAME_BACK, "request": asked, "status": 200, "reply": trail.bench_ask_recap()}


def test_reads_the_exchange():
    for step in fixture()["exchange"]:
        assert followup_routes.check_followup_request(copy.deepcopy(step["request"])) == step["request"]
        assert check_reply(step["status"], copy.deepcopy(step["reply"])) == step["reply"], step["note"]


def checked(case):
    step = next(each for each in fixture()["exchange"] if each["note"] == case["step"])
    root = {"it": copy.deepcopy(step[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[int(key)] if isinstance(parent, list) else parent[key]
    parent[int(last) if isinstance(parent, list) else last] = case["value"]
    return (
        followup_routes.check_followup_request(root["it"]) if case["of"] == "request" else check_reply(step["status"], root["it"])
    )


def test_refuses_where_the_browser_does():
    for each in fixture()["refused"]:
        with pytest.raises(wire.MapInvalid) as refused:
            checked(each)
        assert refused.value.at == each["refused_at"], each["why"]


# ── Who may, and what a look does ─────────────────────────────────────────────────────────────────────────────────


def test_a_look_keeps_nothing_and_is_the_operators_alone(trail):
    trail.note()
    trail.starts("S5")
    trail.reports("S5", "Ten pushes", "All ten in time.")
    before, days = trail.events(), trail.bench.days()
    assert trail.follow() == trail.follow()
    assert (trail.events(), trail.bench.days()) == (before, days)
    asked = {"op": "trace_followup", "project": trail.desk.boats}
    directory = trail.desk.plans.held[PLAN]["directory"]
    for refusal in (None, "not you"):
        pane = Caller(not_operator=refusal, pane=True, session="boats-1", lineage=SESSION["lineage"], directory=directory)
        refused = trail.bench_ask(asked, 403, pane)
        assert refused["code"] == "not_operator" and OURS not in json.dumps(refused)


# ── A real rack ───────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def approved(rack):  # noqa: F811
    """The note is approved for the plan step that S2 of a LEAD run delivers, and is on that step."""
    asked = rack.request("preview_followup", target={"plan": rack.plan, "step": "1.1"})
    seen = rack.map_op(**asked, text=OURS)
    said = {"press": "press-note", "key": seen["key"], "text": OURS}
    rack.kept = rack.map_op(**{**asked, "op": "approve_text", **said})["proposal"]
    plan = copy.deepcopy(rack.plans.get(rack.plan)["plan"])
    plan["steps"][0]["notes"] = OURS
    path = f"{rack.rows[0]['path']}/{rack.plan_file}"
    rack.plans.put(path, plan)
    with rack.runs.db.write() as conn:
        conn.execute("UPDATE lead_runs SET plan_path = ? WHERE id = ?", (path, rack.run_id))
    rack.clock.now += 60
    return rack


def traced(rack, **more):  # noqa: F811
    return followup_routes.check_followup_reply(rack.map_op("trace_followup", **more))["trail"]


def reads(rack, ref, verdict):  # noqa: F811
    rack.reads(ref, verdict)
    rack.clock.now += 60


def test_two_runs_steps_are_followed_to_what_they_found_and_nothing_else_moves(approved):
    """One step has the plan step's id. The other one only has a title like it, until the operator says so."""
    rack = approved  # noqa: F811
    assert traced(rack)["answer"]["state"] == "not_run"
    rack.report("S2", "Ten endings came within a second.", "Push to one phone", plan_step="1.1")
    rack.report("S3", "Two endings never came.", "1.1 Push to a train")
    rack.clock.now += 60
    others, sessions, plan = rack.everything_else(), copy.deepcopy(rack.live), rack.plans.get(rack.plan)
    found = traced(rack)
    sure, unsure = (next(each for each in found["work"] if each["step"] == step) for step in ("S2", "S3"))
    assert (sure["standing"], sure["link"], unsure["standing"]) == ("exact", None, "suggested")
    assert found["answer"]["state"] == "unread"
    by = {each["by"]["ref"]: each["ref"] for each in found["results"]}
    said = {"record": unsure["link"]["record"], "link": unsure["link"]["link"], "if_event": unsure["link"]["event"]}
    hint_routes.check_receipt(rack.map_op("correct_link", action="confirm", press="press-link-it", **said))
    reads(rack, by[sure["source"]], "supports")
    assert traced(rack)["answer"]["state"] == "answered"
    reads(rack, by[unsure["source"]], "contradicts")
    found = traced(rack)
    assert found["answer"]["state"] == "contested"
    assert {each["by"]["standing"] for each in found["results"]} == {"exact", "confirmed"}
    assert found["record"]["state"] == "open", "only the operator settles it"
    assert found["approval"]["says"] == rack.kept["says"]
    assert (rack.everything_else(), rack.live, rack.plans.get(rack.plan)) == (others, sessions, plan)
    (rack.folder / "S2.md").unlink()
    found = traced(rack)
    assert roles(found)[by[sure["source"]]] == "lost" and ("lost", by[sure["source"]]) in left(found)
    assert found["answer"]["state"] == "answered", "what can be read still is an answer"


def test_a_run_that_was_over_before_the_approval_is_not_read_for_it(approved, monkeypatch):
    rack = approved  # noqa: F811
    with rack.runs.db.write() as conn:
        conn.execute("UPDATE lead_runs SET ended_at = ? WHERE id = ?", (rack.kept["at"] - 1, rack.run_id))
    monkeypatch.setattr(followup.links, "exact_links", lambda *_a, **_k: pytest.fail("it ended before anything was approved"))
    assert traced(rack)["work"] == []


def test_no_session_learns_of_a_trail(approved):
    """Each answer of a worker, and of the page with no secret, is the same bytes before the trail was opened and after it."""
    rack = approved  # noqa: F811
    rack.report("S2", "Ten endings came within a second.", "Push to one phone", plan_step="1.1")
    rack.clock.now += 60
    rack.read(rack.project)
    named = {"project": rack.project}
    asked = [
        {"op": "trace_followup", **named},
        {"op": "runs", **named},
        {"op": "select", **named, "ref": None, "known_at": None},
        {"op": "search", **named, "text": "push", "known_at": None},
        {"op": "near", "path": "which.py"},
        {"op": "proposals", **named},
    ]

    def answers():
        said = []
        for pane, headers in ((PANE_OF["rs-dev-a"], {}), (PANE_OF["rs-dev-a"], OPERATOR), ("", PAGE)):
            for request in asked:
                response, text = rack.rack.call("POST", "/map", request, pane=pane, headers=headers)
                said.append((response.status, text))
                if request["op"] == "trace_followup":
                    assert response.status == 403 and OURS.encode() not in text and b"question-" not in text
        return said

    now = rack.clock.now
    before = answers()
    found = traced(rack)
    assert found["results"] and json.dumps(found).count(OURS) == 1
    rack.clock.now = now
    assert answers() == before
