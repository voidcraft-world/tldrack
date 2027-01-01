"""Which cases of a goal something shows (`project_map/coverage.py`, `case_routes.py`).

One goal runs through it: a finished turn is confirmed on time, in a quiet, a busy and a queued session, with the 3D view on and off. What is
beside its cases is a book of `test_map_direction.py` and the records of a real store. The exchange that the browser reads too is what those
come to. The last part runs on a real rack over HTTP. Every name is invented."""

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest
from test_map_direction import NOW, RUN, Book, day
from test_map_features import PAGE
from test_map_goals import Shop, case, out, says, sent
from test_map_routes import OPERATOR
from test_map_store import OPERATOR as THE_OPERATOR, edge, read, result, source
from test_map_visibility import Rack
from test_memory_routes import PANE_OF

from tldrack.project_map import case_routes, coverage, goal_routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.run_sources import REMOVED, UNREADABLE, record_id
from tldrack.project_map.store import MapEvent

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-cases.json"
OFF = wire.Coverage(state="unavailable", reason="off")
ON_TIME = "The end of a turn is confirmed within a second"
QUIET, QUIET_3D, BUSY, BUSY_3D, QUEUED, QUEUED_3D = range(6)
CONDITIONS = [f"{load}, 3D {view}" for load in ("quiet", "busy", "queued input") for view in ("off", "on")]
CPU = "Processor time of a busy session with 3D on"


def fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


# ── A project by hand ─────────────────────────────────────────────────────────────────────────────────────────────


class Desk(Shop):
    """A project with one goal of six cases, of which the last is left out."""

    def __init__(self, root, monkeypatch):
        super().__init__(root)
        self.book = Book(self.boats)
        monkeypatch.setattr(coverage, "evidence_of", lambda _call, _view: self.book.evidence())
        self.now = float(day(60))
        self.ending = self.feature("Endings")
        cases = [case(number, ON_TIME, each) for number, each in enumerate(CONDITIONS, 1)]
        left = [out("Nobody queues with 3D on", case="new-6")]
        self.goal = self.create(says("Turns that end on time", *cases, exclusions=left, features=[self.ending]))
        self.now = float(NOW)

    # What there is to read.

    def report(self, step, title, *, at, scope=None, near=True, **more):
        """A report that a run ended with, in the store and among what its owner has. `near`: it names a file of the feature."""
        ref = self.book.report(step, at=at, title=title)
        row = self.book.rows[-1]
        pinned = {"revision": row.revision, "latest": row.revision, "effective_at": at, "title": title}
        self.kept.append_event(self.boats, read("source", source(self.boats, dict(row.locator), **pinned)))
        named = record_id("result", self.boats, RUN, step)
        proof = {"kind": "report", "digest": row.revision, "commit": None}
        kept = self.kept.append_event(
            self.boats, read("result", result(title, ref, id=named, effective_at=at, scope=scope, proof=proof, **more))
        )
        if near:
            self.overrides(kept.item["id"])
        return kept.item["id"]

    def overrides(self, ref):
        """The operator says that a record is of the feature."""
        held = self.ask_feature({"op": "features", "project": self.boats})
        asked = {"op": "commit_features", "press": f"press-put-{next(self.pressed)}", "project": self.boats}
        asked |= {
            "if_version": held["version"],
            "features": [{k: f[k] for k in ("id", "name", "globs")} for f in held["features"]],
        }
        before = [{k: each[k] for k in ("path", "record", "features")} for each in held["overrides"]]
        self.ask_feature({**asked, "overrides": [*before, {"path": None, "record": ref, "features": [self.ending]}]})

    def ask_feature(self, asked):
        status, reply = self.asks.answer(asked, lambda: Caller(not_operator=None, page=True))
        assert status == 200, reply
        return reply

    def finding(self, title, *, at, state="open"):
        ref = f"f-{len(self.book.rows):012x}"
        about = (wire.source_id(self.boats, self.book.of_step("step", "S1")),)
        return self.book.add("finding", {"finding": ref}, title, ref=ref, at=at, state=state, about=about)

    def change(self, ref, **said):
        """What its owner says of a record from now on."""
        rows = self.book.rows
        place = next(n for n, row in enumerate(rows) if ref in (row.id, coverage.map_record(self.boats, row)))
        rows[place] = replace(rows[place], **said)

    def switch_off(self, kind):
        self.book.rows = [row for row in self.book.rows if row.kind != kind]
        self.book.coverage[kind] = OFF

    # What the operator does.

    def ask(self, asked, *, status=200, caller=PAGE):
        if asked["op"] not in case_routes.OPS:
            return super().ask(asked, status=status)
        answered, reply = self.asks.answer(asked, lambda: caller)
        assert answered == status, reply
        check_reply(asked["op"], status, copy.deepcopy(reply))
        return json.loads(json.dumps(reply))

    def of_case(self, number, goal=None):
        goal = goal or self.goal
        return {"project": self.boats, "goal": goal["id"], "goal_rev": goal["rev"], "case": self.goal["cases"][number]["id"]}

    def read(
        self, number, ref, verdict, reason="It timed the end.", conditions=None, *, if_read=0, status=200, goal=None, press=None
    ):
        said = {"ref": ref, "if_read": if_read, "verdict": verdict, "reason": reason, "conditions": conditions}
        press = press or f"press-{next(self.pressed):04}"
        return self.ask({"op": "read_case", "press": press, **self.of_case(number, goal), **said}, status=status)

    def cases(self, **more):
        return self.ask({"op": "cases_at", "project": self.boats, **more})

    def states(self, **more):
        return [each["state"] for each in self.cases(**more)["cases"]]

    def evidence(self, number, goal=None, **more):
        return self.ask({"op": "case_evidence", **self.of_case(number, goal), **more})

    def beside(self, number, ref, **more):
        return next(each for each in self.evidence(number, **more)["evidence"] if each["ref"] == ref)

    def own_cases(self):
        return [event for event in self.own_events() if event[3] == "cases"]


def check_reply(op, status, reply):
    return case_routes.OPS[op].check(reply) if status == 200 else case_routes.check_cases_error(reply)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    return Desk(tmp_path, monkeypatch)


# ── The exchange ──────────────────────────────────────────────────────────────────────────────────────────────────


def exchange_of(desk):
    """Every step of the fixture, as a store answers it now."""
    of = {"project": desk.boats}
    steps = []

    def step(note, asked, status=200):
        reply = desk.ask(asked, status=status)
        steps.append({"note": note, "request": asked, "status": status, "reply": reply})
        return reply

    def reading(number, ref, verdict, reason, conditions, press, if_read=0):
        said = {"ref": ref, "if_read": if_read, "verdict": verdict, "reason": reason, "conditions": conditions}
        return {"op": "read_case", "press": press, **desk.of_case(number), **said}

    step("Nothing was measured yet", {"op": "cases_at", **of})
    cpu = desk.report(
        "S1",
        CPU,
        at=day(80),
        scope={"paths": [], "revision": "c" * 40, "conditions": "busy, 3D on, nobody scrolled"},
        outcome="It took 4% of one core.",
    )
    quiet = desk.report("S2", "Ten endings in a quiet session", at=day(81), outcome="Each was confirmed in 0.3 seconds.")
    trace = desk.report("S3", "A trace of a busy session", at=day(90), outcome="One ending was confirmed after 6 seconds.")
    bug = desk.finding("An ending was late while input was queued", at=day(91))
    step("What was measured is near every case, and shows none", {"op": "cases_at", **of, "goal": desk.goal["id"]})
    step("What is near one", {"op": "case_evidence", **desk.of_case(BUSY_3D)})
    apart = reading(BUSY_3D, cpu, "elsewhere", "It has processor time, and no ending.", "busy, 3D on", "press-0101")
    step("The processor result is read as one of something else", apart)
    step("The same press again", apart)
    step("It is for a quiet session", reading(QUIET, quiet, "supports", "Ten endings were timed.", "quiet, 3D off", "press-0102"))
    desk.now += 60
    first = step("It is for a busy one", reading(BUSY, quiet, "supports", "I took it for a busy one.", None, "press-0103"))
    desk.now += 60
    step(
        "The trace is against a busy one",
        reading(BUSY, trace, "contradicts", "One took 6 seconds.", "busy, 3D off", "press-0104"),
    )
    against = step(
        "A bug is against queued input", reading(QUEUED, bug, "contradicts", "It was late.", "queued input", "press-0105")
    )
    step("A page that is late", reading(BUSY, quiet, "elsewhere", "It was quiet.", None, "press-0106"), 409)
    desk.switch_off("finding")
    step("Bugs are switched off", {"op": "cases_at", **of})
    step("What is left of a bug", {"op": "case_evidence", **desk.of_case(QUEUED)})
    step("One for it and one against it", {"op": "case_evidence", **desk.of_case(BUSY)})
    step("A reading is taken back", reading(BUSY, quiet, "elsewhere", "It was quiet.", None, "press-0107", first["rev"]))
    step("Before the first reading", {"op": "cases_at", **of, "known_at": NOW - 1})
    step("No such record", reading(BUSY, "result-" + "0" * 12, "supports", "It is not there.", None, "press-0108"), 422)
    apart = reading(QUEUED, bug, "elsewhere", "It was another bug.", None, "press-0109", against["rev"])
    step("One of a bug that is switched off is taken back", apart)
    return steps


@pytest.fixture
def no_runs(monkeypatch):
    """A project whose runs nobody can open: a record that is not in the store has none."""

    def have(call, refs):
        held = call.rack.store.read_as_of(call.project.id).items(list(refs))
        if set(refs) - held.keys():
            raise coverage.MapRefused("unknown_ref", "this project has none of it")

    monkeypatch.setattr(case_routes, "have_refs", have)


@pytest.fixture(autouse=True)
def _by_hand(request):
    if "desk" in request.fixturenames:
        request.getfixturevalue("no_runs")


def test_the_exchange_is_what_a_store_answers(desk):
    assert exchange_of(desk) == fixture()["exchange"]


def test_reads_the_exchange():
    for step in fixture()["exchange"]:
        assert case_routes.check_case_request(copy.deepcopy(step["request"])) == step["request"]
        assert check_reply(step["request"]["op"], step["status"], copy.deepcopy(step["reply"])) == step["reply"], step["note"]
        assert step["status"] == (200 if "code" not in step["reply"] else wire.MAP_REFUSALS[step["reply"]["code"]])


def checked(case):
    step = next(each for each in fixture()["exchange"] if each["note"] == case["step"])
    root = {"it": copy.deepcopy(step[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    if case.get("absent"):
        del parent[last]
    else:
        parent[last] = case["value"]
    if case["of"] == "request":
        return case_routes.check_case_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


def test_accepts_and_refuses_where_the_browser_does():
    cases = fixture()
    for each in cases["accepted"]:
        assert checked(each), each["why"]
    for each in cases["refused"]:
        with pytest.raises(wire.MapInvalid) as refused:
            checked(each)
        assert refused.value.at == each["refused_at"], each["why"]


# ── What a case comes to ──────────────────────────────────────────────────────────────────────────────────────────


def test_a_processor_result_is_near_and_shows_no_case_until_it_is_read_and_then_says_why_it_does_not(desk):
    cpu = desk.report("S1", CPU, at=day(80), outcome="It took 4% of one core.")
    reply = desk.cases()
    assert [each["state"] for each in reply["cases"]] == ["unmeasured"] * 5 + ["excluded"]
    assert [each["counts"]["unread"] for each in reply["cases"]] == [1] * 6
    assert (reply["goals"][0]["of"], reply["goals"][0]["tally"]["unmeasured"]) == (5, 5)
    beside = desk.beside(BUSY_3D, cpu)
    assert (beside["group"], beside["near"], beside["reading"]) == ("unread", ["feature"], None)
    desk.read(BUSY_3D, cpu, "elsewhere", "It has processor time, and nobody scrolled.", "busy, 3D on")
    row = desk.cases()["cases"][BUSY_3D]
    assert (row["state"], row["counts"]["elsewhere"], row["counts"]["supports"]) == ("unmeasured", 1, 0)
    said = desk.beside(BUSY_3D, cpu)["reading"]
    assert (said["reason"], said["conditions"]) == ("It has processor time, and nobody scrolled.", "busy, 3D on")
    assert desk.beside(QUIET, cpu)["group"] == "unread", "a reading is of one case"


def test_a_contrary_trace_is_never_outvoted_and_what_is_for_the_case_stays(desk):
    good = [desk.report(f"S{n}", f"Run {n}", at=day(70 + n)) for n in range(1, 4)]
    trace = desk.report("S9", "A trace", at=day(60))
    for ref in good:
        desk.read(BUSY, ref, "supports")
    assert desk.states()[BUSY] == "supported"
    desk.read(BUSY, trace, "contradicts")
    row = desk.cases()["cases"][BUSY]
    assert (row["state"], row["conflicting"], row["counts"]["supports"], row["counts"]["contradicts"]) == (
        "contradicted",
        True,
        3,
        1,
    )
    assert {each["ref"] for each in desk.evidence(BUSY)["evidence"]} == {*good, trace}


def test_an_excluded_case_is_in_sight_and_not_in_the_denominator(desk):
    trace = desk.report("S1", "A trace", at=day(80))
    desk.read(QUEUED_3D, trace, "contradicts")
    reply = desk.cases()
    row, goal = reply["cases"][QUEUED_3D], reply["goals"][0]
    assert (row["state"], row["excluded"], row["counts"]["contradicts"]) == ("excluded", "Nobody queues with 3D on", 1)
    assert (goal["of"], goal["tally"]["excluded"], goal["tally"]["contradicted"]) == (5, 1, 0)


def test_what_may_not_be_read_is_unavailable_and_no_gap(desk):
    bug, other = desk.finding("It was late", at=day(80)), desk.finding("Another", at=day(81))
    desk.read(QUEUED, bug, "contradicts", "It was late.")
    desk.read(QUIET, other, "elsewhere", "It is of a start.")
    assert desk.states()[QUEUED] == "contradicted"
    desk.switch_off("finding")
    reply = desk.cases()
    assert [each["state"] for each in reply["cases"]][QUEUED] == "unavailable"
    assert reply["goals"][0]["tally"]["unmeasured"] == 4, "the other three, and the one whose record said nothing of it"
    assert {"kind": "finding", "state": "unavailable", "reason": "off"} in reply["coverage"]
    left = desk.beside(QUEUED, bug)
    assert (left["title"], left["said"], left["state"], left["coverage"]) == (None, None, None, OFF)
    assert left["reading"]["reason"] == "It was late.", "the operator's own words"
    assert desk.read(BUSY, bug, "supports", status=422)["code"] == "unknown_ref"
    assert desk.read(BUSY, bug, "elsewhere", status=422)["code"] == "unknown_ref", "there is no reading of it to take back"


def test_a_reading_of_what_is_gone_is_taken_back_and_nothing_else_is_said_of_it(desk):
    bug = desk.finding("It was late", at=day(80))
    first, held = desk.read(QUEUED, bug, "contradicts", "It was late."), desk.book.rows
    desk.switch_off("finding")
    assert desk.read(QUEUED, bug, "supports", if_read=first["rev"], status=422)["code"] == "unknown_ref"
    desk.read(QUEUED, bug, "elsewhere", "It was another bug.", if_read=first["rev"])
    assert desk.states()[QUEUED] == "unmeasured" and desk.beside(QUEUED, bug)["group"] == "unavailable"
    desk.book.rows = held
    back = desk.beside(QUEUED, bug)
    assert (back["group"], back["title"], back["reading"]["stale"]) == ("elsewhere", "It was late", [])


def test_a_lost_report_still_conflicts_and_neither_shows_nor_denies_the_case(desk):
    good, trace = desk.report("S1", "Ten endings", at=day(80)), desk.report("S2", "A trace", at=day(81))
    desk.read(BUSY, good, "supports")
    desk.read(BUSY, trace, "contradicts")
    for lost in (REMOVED, UNREADABLE):
        desk.change(trace, coverage=lost)
        row = desk.cases()["cases"][BUSY]
        assert (row["state"], row["conflicting"], row["counts"]["unavailable"]) == ("supported", True, 1)
        beside = desk.beside(BUSY, trace)
        assert (beside["group"], beside["reading"]["verdict"], beside["coverage"]) == ("unavailable", "contradicts", lost)
        held = ("title", "state", "said", "limits", "scope", "actor", "effective_at", "link")
        assert {beside[name] for name in held} == {None}, "nothing of what it held"
    assert desk.read(QUIET, trace, "supports", status=422)["code"] == "bad_transition"


# ── Stale ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_case_that_was_reworded_keeps_its_reading_and_its_support_is_stale(desk):
    good = desk.report("S1", "Ten endings", at=day(80))
    desk.read(QUIET, good, "supports")
    words = [dict(each) for each in desk.goal["cases"]]
    words[QUIET]["title"] = "The end of a turn is confirmed within half a second"
    goal = desk.revise(desk.goal, cases=words)
    row = desk.cases()["cases"][QUIET]
    assert (row["state"], row["counts"]["supports"], row["stale"]) == ("unmeasured", 1, 1)
    said = desk.beside(QUIET, good, goal=goal)["reading"]
    assert (said["stale"], said["case"]["title"]) == (["case"], ON_TIME)
    desk.read(QUIET, good, "supports", "They took 0.3 seconds.", if_read=said["rev"], goal=goal)
    assert desk.states()[QUIET] == "supported"


def test_a_stale_contradiction_still_stands(desk):
    trace = desk.report("S1", "A trace", at=day(80))
    desk.read(BUSY, trace, "contradicts")
    desk.change(trace, standing="stale")
    row = desk.cases()["cases"][BUSY]
    assert (row["state"], row["stale"]) == ("contradicted", 1)
    assert desk.beside(BUSY, trace)["reading"]["stale"] == ["record"]


def test_a_result_that_says_something_else_is_stale_and_one_that_was_only_read_again_is_not(desk):
    good = desk.report("S1", "Ten endings", at=day(80))
    desk.read(QUIET, good, "supports")
    item = desk.kept.read_as_of(desk.boats).items([good])[good]
    again = {name: value for name, value in item.items() if name not in ("rev", "observed_at", "project")}
    desk.now += 60
    desk.kept.append_event(desk.boats, read("result", {**again, "reason": "Read again"}))
    assert desk.beside(QUIET, good)["reading"]["stale"] == []
    desk.kept.append_event(desk.boats, read("result", {**again, "outcome": "Nine of ten."}))
    assert desk.beside(QUIET, good)["reading"]["stale"] == ["record"]


def test_a_bug_that_was_settled_since_is_stale_and_one_that_another_result_replaced_is_too(desk):
    bug, old, new = desk.finding("Late", at=day(80)), *(desk.report(f"S{n}", f"Run {n}", at=day(80 + n)) for n in (1, 2))
    desk.read(QUEUED, bug, "contradicts")
    desk.read(QUIET, old, "supports")
    desk.change(bug, state="resolved")
    assert desk.beside(QUEUED, bug)["reading"]["stale"] == ["record"]
    guess = edge("replaces", new, old, standing="suggested", basis="shared_terms")
    guessed = desk.kept.append_event(desk.boats, read("edge", guess))
    assert desk.states()[QUIET] == "supported", "a guess changes nothing"
    sure = {**guess, "standing": "confirmed", "basis": "operator", "actor": THE_OPERATOR}
    desk.kept.append_event(desk.boats, MapEvent("edge", sure, THE_OPERATOR, press="press-edge", asked="yes", if_rev=guessed.rev))
    assert desk.beside(QUIET, old)["reading"]["stale"] == ["replaced"]
    assert desk.states()[QUIET] == "unmeasured"


# ── What is near ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_what_contradicts_a_reading_is_near_it_and_a_delivery_is_not(desk):
    good = desk.report("S1", "Ten endings", at=day(80))
    trace = desk.report("S2", "A trace", at=day(81), near=False)
    far = desk.report("S3", "Something else", at=day(82), near=False)
    desk.book.merge("S4", "endings/a.py", at=day(83))
    desk.kept.append_event(desk.boats, read("edge", edge("contradicts", trace, good)))
    assert trace not in {each["ref"] for each in desk.evidence(QUIET)["evidence"]}
    desk.read(QUIET, good, "supports")
    shown = desk.evidence(QUIET)["evidence"]
    assert [(each["ref"], each["near"]) for each in shown] == [(good, ["feature"]), (trace, ["contradicts"])]
    assert far not in {each["ref"] for each in shown}
    assert desk.states()[QUIET] == "supported", "a link is no reading"


def test_work_on_a_linked_plan_step_is_near(desk):
    plan = desk.book.plan("1.1")
    step = desk.book.report("S5", at=day(85), plan=(plan,), title="Does it end?")
    goal = desk.revise(desk.goal, features=[], plans=[{"plan": "0123456789abcdef", "step": "1.1"}])
    assert desk.evidence(QUIET, goal)["evidence"] == [], "the plan of another repository"
    desk.book.rows = [
        replace(row, locator={**row.locator, "plan": "0123456789abcdef"}) if row.id == plan else row for row in desk.book.rows
    ]
    (near,) = desk.evidence(QUIET, goal)["evidence"]
    assert (near["near"], near["source"], near["title"]) == (["plan"], step, "Does it end?")


def test_more_than_a_reply_shows_is_counted(desk, monkeypatch):
    monkeypatch.setattr(case_routes, "MAP_CASE_NEAR_MAX", 2)
    refs = [desk.report(f"S{n}", f"Run {n}", at=day(70 + n)) for n in range(1, 6)]
    desk.read(QUIET, refs[0], "supports")
    reply = desk.evidence(QUIET)
    assert [each["ref"] for each in reply["evidence"]] == [refs[0], refs[4], refs[3]]
    assert (reply["more"], reply["case"]["counts"]["unread"]) == (2, 4)


# ── Readings ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_last_reading_counts_a_mistaken_one_is_taken_back_and_none_is_removed(desk):
    good = desk.report("S1", "Ten endings", at=day(80))
    first = desk.read(QUIET, good, "supports")
    stale = desk.read(QUIET, good, "contradicts", status=409)
    assert stale["current"] == {"kind": "cases", "goal": desk.goal["id"], "goal_rev": desk.goal["rev"], "read": first["rev"]}
    second = desk.read(QUIET, good, "elsewhere", "It was a start.", if_read=first["rev"])
    assert desk.read(QUIET, good, "elsewhere", "It was a start.", if_read=second["rev"])["replayed"]
    assert desk.states()[QUIET] == "unmeasured" and desk.beside(QUIET, good)["group"] == "elsewhere"
    desk.read(QUIET, good, None, None, if_read=second["rev"], status=400)
    assert len(desk.own_cases()) == 2


def test_a_goal_that_changed_is_opened_again_before_it_is_read(desk):
    good = desk.report("S1", "Ten endings", at=day(80))
    desk.revise(desk.goal, owner="Bo")
    assert desk.read(QUIET, good, "supports", status=409)["current"]["goal_rev"] > desk.goal["rev"]
    assert desk.ask({"op": "case_evidence", **desk.of_case(QUIET)}, status=409)["code"] == "stale_rev"
    assert not desk.own_cases()


def test_a_case_keeps_its_readings_when_its_goal_is_split(desk):
    good = desk.report("S1", "Ten endings", at=day(80))
    desk.read(QUIET, good, "supports")
    cases, left = desk.goal["cases"], desk.goal["exclusions"]
    parts = [
        {**sent(desk.goal), "title": "Quiet", "cases": cases[:2], "exclusions": []},
        {**sent(desk.goal), "title": "Under load", "cases": cases[2:], "exclusions": left},
    ]
    _was, quiet, load = desk.split(desk.goal, *parts)["goals"]
    reply = desk.cases(goal=quiet["id"])
    assert [each["state"] for each in reply["cases"]] == ["supported", "unmeasured"]
    assert {goal["id"]: goal["of"] for goal in reply["goals"]} == {quiet["id"]: 2, load["id"]: 3}
    assert desk.cases(goal=desk.goal["id"])["goal"] == desk.goal["id"], "one that is over is there when it is asked for"


def test_another_time_has_the_goal_the_readings_and_the_results_of_then(desk):
    good = desk.report("S1", "Ten endings", at=day(80))
    desk.read(QUIET, good, "supports")
    then = int(desk.now)
    desk.now += 60
    trace = desk.report("S2", "A trace", at=int(desk.now))
    desk.read(QUIET, trace, "contradicts")
    desk.revise(desk.goal, cases=desk.goal["cases"][:2], exclusions=[])
    assert desk.states() == ["contradicted", "unmeasured"]
    before = desk.cases(known_at=then)
    assert [each["state"] for each in before["cases"]][:2] == ["supported", "unmeasured"] and len(before["cases"]) == 6
    assert trace not in {each["ref"] for each in desk.evidence(QUIET, known_at=then)["evidence"]}
    assert desk.ask({"op": "cases_at", "project": desk.boats, "known_at": then + 10_000}, status=409)["code"] == "ahead"


def test_the_number_of_readings_has_an_end(desk, monkeypatch):
    first, second = (desk.report(f"S{n}", f"Run {n}", at=day(80 + n)) for n in (1, 2))
    monkeypatch.setattr(coverage, "MAP_CASE_READ_MAX", 1)
    rev = desk.read(QUIET, first, "supports")["rev"]
    assert desk.read(QUIET, second, "supports", status=507)["code"] == "full"
    desk.read(QUIET, first, "elsewhere", if_read=rev)


def test_a_project_has_no_case_and_no_goal_of_another(desk):
    theirs = {"op": "cases_at", "project": desk.kites}
    empty = desk.ask(theirs)
    assert (empty["goals"], empty["goal"], empty["cases"]) == ([], None, [])
    assert desk.ask({**theirs, "goal": desk.goal["id"]}, status=422)["code"] == "unknown_ref"
    asked = {"op": "case_evidence", **desk.of_case(QUIET), "project": desk.kites}
    assert desk.ask(asked, status=422)["code"] == "unknown_ref"


@pytest.mark.parametrize("op", list(case_routes.OPS))
def test_no_session_is_told_whatever_it_carries(desk, op):
    asked = {"cases_at": {"project": desk.boats}, "case_evidence": desk.of_case(QUIET)}.get(op) or {
        **desk.of_case(QUIET),
        "press": "press-9999",
        "ref": "f-" + "0" * 12,
        "if_read": 0,
        "verdict": "supports",
        "reason": "Mine.",
        "conditions": None,
    }
    for caller in (Caller("no secret", page=True), Caller(None, pane=True, session="rs-dev-a")):
        assert desk.ask({"op": op, **asked}, status=403, caller=caller)["code"] == "not_operator"
    assert not desk.own_cases()


# ── A real rack ───────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    built.project = built.enroll()["id"]
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


def ask(rack, op, *, pane=None, status=200, **more):
    response, text = rack.rack.call("POST", "/map", {"op": op, "project": rack.project, **more}, pane=pane, headers=OPERATOR)
    assert response.status == status, text
    assert response.getheader("Cache-Control") == "no-store"
    reply = json.loads(text)
    checks = {**goal_routes.OPS, **case_routes.OPS}
    return checks[op].check(reply) if status == 200 else reply


def test_a_rack_opens_the_run_of_a_result_that_is_read_and_a_switch_takes_a_bug_away(rack):
    made = says("Turns that end", case(1, ON_TIME, "quiet"), case(2, ON_TIME, "busy"))
    (goal,) = ask(rack, "create_goal", press="press-0001", state="active", reason=None, says=made)["goals"]
    of = {"goal": goal["id"], "goal_rev": goal["rev"]}
    quiet, busy = (each["id"] for each in goal["cases"])
    bug = rack.finding(description="An ending was late")
    report = record_id("result", rack.project, rack.run_id, "S1")
    assert report not in rack.map.store.read_as_of(rack.project).items([report]), "nobody opened the run"
    said = {"if_read": 0, "reason": "It timed the end.", "conditions": "quiet"}
    ask(rack, "read_case", press="press-0002", **of, case=quiet, ref=report, verdict="supports", **said)
    ask(rack, "read_case", press="press-0003", **of, case=busy, ref=bug, verdict="contradicts", **said)
    assert [each["state"] for each in ask(rack, "cases_at")["cases"]] == ["supported", "contradicted"]
    (shown,) = [each for each in ask(rack, "case_evidence", **of, case=busy)["evidence"] if each["ref"] == bug]
    assert (shown["title"], shown["owner"]) == ("An ending was late", bug)
    rack.switch(finding=False)
    assert [each["state"] for each in ask(rack, "cases_at")["cases"]] == ["supported", "unavailable"]
    response, text = rack.rack.call(
        "POST", "/map", {"op": "case_evidence", "project": rack.project, **of, "case": busy}, headers=OPERATOR
    )
    assert response.status == 200 and b"An ending was late" not in text
    assert ask(rack, "cases_at", pane=PANE_OF["rs-dev-a"], status=403)["code"] == "not_operator"
