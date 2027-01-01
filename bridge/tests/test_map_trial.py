"""The trial of the map (`project_map/trial.py`): what makes a batch, what is missing until there is one, and what never changes it.

The runs are a real LEAD store's, and the operator's questions a real inbox's (`test_map_return.py` `Rack`)."""

import dataclasses
import json
import sqlite3
from collections import Counter
from itertools import permutations
from math import factorial

import pytest
from test_map_return import Rack
from test_map_routes import BOATS, KITES
from test_map_run_sources import ANSWERED_FROM, MERGED, PR, WORKER
from test_map_store import OPERATOR, SESSION, edge, idea, pin, read, refusal, result, source

from tldrack.lead.runs import LeadRuns
from tldrack.project_map import trial, trial_routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.cards import Work, card_id, save_card
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import record_id
from tldrack.project_map.store import MapStore
from tldrack.rack_db import RackDb
from tldrack.turn_witness import RunningTurn

OTHER = WORKER.replace("2", "3")
YEAR = 86400 * 365


class Trial(Rack):
    """Two projects that are on. Every helper says which one it means by the run that is open."""

    def call(self, project=None):
        return MapCall(self.map, Caller(not_operator=None), self.map.store.opened(project or self.project))

    def begin(self, project=None):
        return trial.begin_pilot(self.call(project))

    def look(self, project=None):
        return trial.batch_ready(self.call(project))

    def merged(self, step, number, title="Build it", **more):
        """A change whose pull request `number` was merged."""
        self.step(step, title, **more)
        url, head = PR.replace("/7", f"/{number}"), f"{number:040x}"
        self.close(step, {**MERGED, "pr": number, "url": url, "head": head}, claim=head)

    def case(self, number, *, answer="The short one", **more):
        """A report, the operator's choice, and the change that came of it."""
        look, build = f"S{number}0", f"S{number}1"
        self.report(look, f"Found {number}.", f"Look into {number}", **more)
        self.step(build, f"Build {number}", **more)
        key = self.ask(f"Which way for {number}?", look, build, answer=answer)
        self.clock.now += 60
        url, head = PR.replace("/7", f"/{number}"), f"{number:040x}"
        self.close(build, {**MERGED, "pr": number, "url": url, "head": head}, claim=head)
        return key

    def night(self):
        """One busy night: three decisions of two workers, and a change that asked nothing."""
        self.case(1)
        self.case(2, lineage=OTHER, session="wt-other")
        self.case(3, answer=None)
        self.merged("S9", 9, "Tidy the shelf")

    def say(self, *events):
        return self.map.store.append_events(self.project, events)

    def restarted(self):
        """The same call on a bridge that starts now, on the same file."""
        db = RackDb(self.map.store.db.path)
        store = MapStore(db, self.map.store.served, clock=self.clock)
        rack = dataclasses.replace(self.map, store=store, runs=LeadRuns(db))
        return MapCall(rack, Caller(not_operator=None), store.opened(self.project))


@pytest.fixture
def world(tmp_path, monkeypatch):
    built = Trial(tmp_path, monkeypatch)
    built.project = built.enroll()["id"]
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


def lacks(answer):
    return {each["what"]: (each["have"], each["need"]) for each in answer["inventory"]["missing"]}


def counted(answer):
    return [row for row in answer["inventory"]["decisions"] if row["counts"]]


# ── What makes a batch ────────────────────────────────────────────────────────────────────────────────────────────


def test_one_busy_night_is_a_batch_and_its_inventory_says_which_proof_makes_it_one(world):
    world.night()
    answer = world.begin()
    assert answer["ready"] and answer["later"] == []
    taken = answer["inventory"]
    assert taken["missing"] == [] and taken["found"] == {"decisions": 3, "quiet": 1} and not taken["gap"]
    assert taken["workers"] == {"counted": 2, "recorded": 2}
    assert [row["choice"] for row in counted(answer)] == ["waiting", "answered", "answered"], "the newest first"
    view = world.map.store.read_as_of(world.project, rev=taken["rev"])
    for row in counted(answer):
        assert (len(row["investigations"]), len(row["outcomes"])) == (1, 2), "a report can be checked too"
        pinned = [[row["id"], row["rev"]], *row["investigations"], *row["outcomes"]]
        assert [[ref, view.items([ref])[ref]["rev"]] for ref, _ in pinned] == pinned
    ((quiet, _),) = taken["quiet"]
    assert view.items([quiet])[quiet]["title"] == "Tidy the shelf"
    assert not any(word in json.dumps(answer) for word in ("shelf", "Which way", "short one", "wt-other", OTHER, "/pull/"))


def test_places_are_resolved_on_an_old_draw_and_only_while_its_work_is_visible(world):
    world.night()
    fixed = world.begin()["inventory"]
    reply = trial_routes._trial(world.restarted(), {"op": "trial", "project": world.project})
    assert reply["batch"] == fixed
    places = reply["places"]
    assert places.keys() == {row["case"] for row in fixed["reading"]}
    assert {here["step"] for here in places.values()} == {"S10", "S20", "S30", "S9"}
    assert all(here["run"] == world.run_id and here["title"] == "Fold the boats" for here in places.values())
    assert {here["name"] for here in places.values()} == {"Look into 1", "Look into 2", "Look into 3", "Tidy the shelf"}
    assert not any(word in json.dumps(places) for word in ("Which way", "short one", "Found", "answered", "waiting", "/pull/"))
    assert trial_routes._trial_batch(world.call(), {"op": "trial_batch", "project": world.project})["places"] == places

    world.give_run_to(KITES)
    moved = trial_routes._trial_batch(world.call(), {"op": "trial_batch", "project": world.project})
    assert moved["inventory"] == fixed and moved["places"] == {}
    assert trial.pilot_of(world.map.store, world.project).batch == fixed


def test_only_a_single_step_of_visible_outcomes_locates_an_unplaced_case(world):
    project = world.project
    world.report("S1", "First test.", "Try paper")
    world.report("S2", "Second test.", "Try cloth")
    key = world.ask("Which material?")
    world.select(project, world.run_ref(project))
    first, second = (record_id("result", project, world.run_id, step) for step in ("S1", "S2"))
    (pinned,) = world.say(pin(idea("Paper?", evidence=[first])))
    decision = record_id("decision", project, key)
    original = world.run_id
    world.run_id = world.start("Other materials", repo=BOATS)
    world.report("S1", "Third test.", "Try wood")
    world.select(project, world.run_ref(project))
    other_run = record_id("result", project, world.run_id, "S1")

    def places(case, *results):
        row = {"id": case, "outcomes": [[ref, 1] for ref in results]}
        inventory = {"reading": [{"case": case}], "decisions": [row]}
        return trial_routes._case_places(world.call(), inventory)

    for case in (pinned.item["id"], decision):
        assert places(case) == {}
        assert places(case, first, second) == places(case, first, other_run) == {case: "multiple"}

    world.give_run_to(KITES)
    for case in (pinned.item["id"], decision):
        assert places(case, other_run) == {}
        place = places(case, other_run, first)[case]
        assert (place["run"], place["step"], place["name"]) == (original, "S1", "Try paper")
        assert places(case, first) == {case: place}


class EveryChance:
    """Stands in for `random.Random` and takes the turns of `path`, so that `every_draw` can walk all of them."""

    def __init__(self, path):
        self.path, self.widths = path, []

    def _one_of(self, ways):
        turn = self.path[len(self.widths)] if len(self.widths) < len(self.path) else 0
        self.widths.append(len(ways))
        return list(ways[turn])

    def sample(self, among, k):
        return self._one_of(list(permutations(among, k)))

    def shuffle(self, items):
        items[:] = self._one_of(list(permutations(items)))


def every_draw(decisions, quiet):
    """Each order that the draw can give for so many cases, with how many of the equally likely draws give it."""
    inventory = {
        "decisions": [{"id": f"d{number}", "counts": True} for number in range(decisions)],
        "quiet": [[f"q{number}", 1] for number in range(quiet)],
    }
    found, todo, widths = Counter(), [()], set()
    while todo:
        path = todo.pop()
        chance = EveryChance(path)
        order = trial.reading_order(inventory, trial.VIEWS, chance)
        if len(path) < len(chance.widths):
            todo.extend((*path, turn) for turn in range(chance.widths[len(path)]))
            continue
        widths.add(tuple(chance.widths))
        found[tuple((each["case"], each["view"]) for each in order)] += 1
    assert len(widths) == 1, "else the draws are not equally likely"
    return found


@pytest.mark.parametrize("quiet", [1, 2])
def test_in_every_smallest_batch_each_case_is_decided_before_a_recap_could_give_it_away(quiet):
    draws = every_draw(3, quiet)
    assignments = Counter()
    for order, ways in draws.items():
        views = dict(order)
        assert views.keys() == {"d0", "d1", "d2", *(f"q{number}" for number in range(quiet))} and len(order) == len(views)
        assert {views[case] for case in ("d0", "d1", "d2")} == set(trial.VIEWS)
        assert [view for _, view in order].index(trial.RECAP) == len(order) - 1, "nothing is left to give away"
        assert order[-1][0].startswith("d")
        assert len({views[f"q{number}"] for number in range(quiet)}) == quiet
        assignments[tuple(sorted(order))] += ways
    assert len(assignments) == 6 * 2 and len(set(assignments.values())) == 1, "each assignment is as likely"
    assert len(draws) == len(assignments) * factorial(2 + quiet), "the rest comes in any order"
    assert len(set(draws.values())) == 1


@pytest.mark.parametrize("decisions", [4, 5, 6])
def test_in_every_batch_of_two_blocks_the_recap_ends_its_own(decisions):
    assignments = Counter()
    for order, ways in every_draw(decisions, 1).items():
        first, second = order[:4], order[4:]
        assert {case for case, _ in first} == {"d0", "d1", "d2", "q0"}, "the older cases come after a whole block"
        assert {case for case, _ in second} == {f"d{number}" for number in range(3, decisions)}
        assert len({view for _, view in second}) == len(second)
        assert first[-1][1] == trial.RECAP
        assert all(view != trial.RECAP for _, view in (*first[:-1], *second[:-1]))
        assignments[tuple(sorted(order))] += ways
    assert len(set(assignments.values())) == 1


def test_a_batch_has_no_more_quiet_cases_than_it_reads(world):
    world.night()
    for number in range(90, 93):
        world.merged(f"S{number}", number)
    taken = world.begin()["inventory"]
    assert taken["found"]["quiet"] == 4 and len(taken["quiet"]) == 2
    assert {ref for ref, _ in taken["quiet"]} < {each["case"] for each in taken["reading"]}
    assert taken["reading"][-1]["view"] == trial.RECAP


def test_an_idea_of_the_operator_is_a_choice_and_an_ordinary_turn_can_be_the_quiet_case(world):
    project = world.project
    world.report("S1")
    world.select(project, world.run_ref(project))
    found = wire.source_id(project, {"kind": "report", "run": world.run_id, "step": "S1"})
    file = source(project, {"kind": "file", "path": "docs/shelf.md"})
    turn = source(project, {"kind": "turn", "conversation": WORKER, "turn": "msg_1"})
    card = {"standing": "settled", "how": "Folded ten.", "next": None}
    said = {"proof": {"kind": "claim", "pr": None}}
    tidy = result(
        "It is tidy",
        turn["id"],
        file["id"],
        id=card_id(project, RunningTurn(WORKER, "msg_1")),
        card=card,
        actor=SESSION,
        **said,
    )
    only_said = result("Only said", file["id"], id="result-000000000003", **said)
    world.say(read("source", file), read("source", turn), read("result", tidy), read("result", only_said))
    world.clock.now += 60
    scope = {"paths": [], "revision": None, "conditions": "Paper"}
    world.say(pin(idea("Wax?", origin=found, state="parked", reason="Later", revisit="Rain", scope=scope)))
    answer = world.begin()
    (row,) = counted(answer)
    assert row["choice"] == "deferred" and lacks(answer) == {"decisions": (1, 3)}
    assert [ref for ref, _ in answer["inventory"]["quiet"]] == [tidy["id"]]

    world.case(2)
    world.case(3)
    reply = trial_routes._trial_batch(world.call(), {"op": "trial_batch", "project": project})
    places = reply["places"]
    assert places[row["id"]]["name"] == "Look into it"
    assert places[row["id"]]["step"] == "S1"
    assert places[tidy["id"]]["session"] == SESSION["name"]
    assert places[tidy["id"]]["run"] is None
    assert not any(word in json.dumps(places) for word in ("Wax?", "Later", "tidy", "Folded"))

    # Ideas can originate in a turn or inbox item too. A file alone identifies no close.
    key = world.ask("Keep it?", "S1")
    world.look()
    question = wire.source_id(project, {"kind": "decision", "decision": key})
    from_turn, from_inbox, from_file = world.say(
        pin(idea("Turn?", origin=turn["id"]), press="press-turn"),
        pin(idea("Inbox?", origin=question), press="press-inbox"),
        pin(idea("File?", origin=file["id"]), press="press-file"),
    )
    reading = [{"case": item.item["id"]} for item in (from_turn, from_inbox, from_file)]
    found_places = trial_routes._case_places(world.call(), {"reading": reading})
    assert found_places == {from_turn.item["id"]: places[tidy["id"]], from_inbox.item["id"]: places[row["id"]]}


def test_a_worker_s_card_on_its_step_is_the_look_before_the_question(world):
    """A question is opened while its step is at work, before any result of the step is there. The card of an earlier turn is."""
    world.step("S1", "Build it")
    actor = {"kind": "session", "lineage": WORKER, "name": "wt-demo"}
    asked = {
        "press": "card-0000000001",
        "title": "Two folds hold",
        "outcome": "It held.",
        "how": "Folded ten.",
        "weakest": "Paper only.",
    }
    blank = {"next": None, "scope": None, "evidence": [], "pr": None}
    work = Work(world.runs.run(world.run_id), world.runs.step(world.run_id, "S1"))
    turn = RunningTurn(WORKER, "msg_1")
    card = save_card(world.map.store, world.project, actor=actor, turn=turn, work=work, asked={**asked, **blank}).item
    world.ask("Which way?", "S1", answer="Left")
    assert world.begin()["inventory"]["decisions"][0]["missing"] == ["outcome"]
    world.close("S1", MERGED)
    (row,) = counted(world.look())
    assert [ref for ref, _ in row["investigations"]] == [card["id"]]
    assert [ref for ref, _ in row["outcomes"]] == [record_id("result", world.project, world.run_id, "S1")]
    actual = trial_routes._case_places(world.call(), {"reading": [{"case": card["id"]}]})
    assert actual[card["id"]]["step"] == "S1"

    # A different session citing S1 does not become its worker.
    cited = save_card(
        world.map.store,
        world.project,
        actor=SESSION,
        turn=RunningTurn(SESSION["lineage"], "msg_2"),
        work=None,
        asked={**asked, **blank, "press": "card-0000000002", "evidence": [card["evidence"][1]]},
    ).item
    other = trial_routes._case_places(world.call(), {"reading": [{"case": cited["id"]}]})
    assert other[cited["id"]]["run"] is None and other[cited["id"]]["session"] == SESSION["name"]


def test_the_report_of_a_step_that_came_before_is_a_look_and_its_merge_is_none(world):
    def reported(step):
        return record_id("result", world.project, world.run_id, step)

    world.report("S1", "Found 1.")
    world.merged("S2", 2, after=["S1"])
    world.step("S3", after=["S2"])
    world.ask("After two steps?", "S3", answer="Left")
    world.close("S3", {**MERGED, "head": "3" * 40}, claim="3" * 40)
    world.merged("S4", 4)
    world.merged("S5", 5, after=["S4"])
    world.ask("After a change?", "S5", answer="Left")
    world.step("S6", "Look", "report")
    world.step("S7", after=["S6"])
    world.ask("Answered before the report?", "S7", answer="Left")
    world.clock.now += 60
    world.runs.save_report(world.run_id, "S6", "Found 6.", world.folder)
    world.close("S6", claim=None, delivered="report")
    world.close("S7", {**MERGED, "url": PR.replace("/7", "/70"), "head": "7" * 40}, claim="7" * 40)
    answer = world.begin()
    (row,) = counted(answer)
    assert [ref for ref, _ in row["investigations"]] == [reported("S1")]
    assert [ref for ref, _ in row["outcomes"]] == [reported("S3")], "what an earlier step proved is no outcome of this one"
    assert [each["missing"] for each in answer["inventory"]["decisions"] if not each["counts"]] == [["investigation"]] * 2
    assert {ref for ref, _ in answer["inventory"]["quiet"]} == {reported("S2"), reported("S4")}, (
        "a question came after each report"
    )


# ── What is no batch ──────────────────────────────────────────────────────────────────────────────────────────────


def nine_reports_on_one_question(world):
    for number in range(1, 10):
        world.report(f"S{number}", f"Found {number}.", "Repeat the check")
    world.ask("Which way?", *(f"S{number}" for number in range(1, 10)), answer="Left")


def nine_questions_on_one_report(world):
    world.report("S1")
    for number in range(1, 10):
        world.ask(f"Which way, {number}?", "S1", answer="Left")


def one_report_saved_nine_times(world):
    for number in range(1, 10):
        world.report(f"S{number}", "The same bytes.")
        world.ask(f"Which way, {number}?", f"S{number}", answer="Left")


def one_question_asked_in_nine_runs(world):
    for number in range(1, 10):
        world.run_id = world.start(f"Night {number}", repo=BOATS)
        world.report(f"S{number}", f"Found {number}.")
        world.ask("Which way?" if number % 2 else "which  WAY", f"S{number}", answer="Left")


def one_pull_request_in_nine_steps(world):
    for number in range(1, 10):
        world.step(f"S{number}0", "Look", "report")
        world.close(f"S{number}0", claim=None, delivered="report")
        world.merged(f"S{number}1", 7)
        world.ask(f"Which way, {number}?", f"S{number}0", f"S{number}1", answer="Left")


@pytest.mark.parametrize(
    "repeats",
    [
        nine_reports_on_one_question,
        nine_questions_on_one_report,
        one_report_saved_nine_times,
        one_question_asked_in_nine_runs,
        one_pull_request_in_nine_steps,
    ],
)
def test_many_repeats_of_one_result_count_once(world, repeats):
    repeats(world)
    world.merged("S99", 99)
    answer = world.begin()
    assert not answer["ready"] and lacks(answer) == {"decisions": (1, 3)}
    (whole,) = counted(answer)
    for row in answer["inventory"]["decisions"]:
        assert row is whole or row["missing"] == ["own_outcome"] or row["same_as"] == whole["id"]


def test_a_result_or_a_question_that_replaces_another_is_the_same_one(world):
    world.report("S1", "First.")
    world.report("S2", "Second.")
    world.ask("Left?", "S1", answer="Yes")
    world.ask("Right?", "S2", answer="Yes")
    assert len(counted(world.begin())) == 2
    questions = {row["id"] for row in counted(world.look())}
    new, old = sorted(questions)
    world.say(read("edge", edge("replaces", new, old, standing="suggested", basis="shared_terms")))
    assert len(counted(world.look())) == 2, "a guess joins nothing"
    sure = edge("replaces", new, old, standing="confirmed", basis="operator", actor=OPERATOR)
    guess = wire.edge_id(world.project, "replaces", new, old)
    (held,) = [each for each in world.map.store.read_as_of(world.project).edges([new])[0] if each["id"] == guess]
    world.say(dataclasses.replace(pin(sure, press="press-sure"), kind="edge", if_rev=held["rev"]))
    answer = world.look()
    (whole,) = counted(answer)
    (again,) = [row for row in answer["inventory"]["decisions"] if row["same_as"]]
    assert again["same_as"] == whole["id"]


def test_a_sparse_project_says_exactly_what_each_decision_lacks(world):
    empty = world.begin()
    assert not empty["ready"] and lacks(empty) == {"decisions": (0, 3), "quiet": (0, 1)}
    assert empty["inventory"]["decisions"] == [] and empty["inventory"]["workers"] == {"counted": 0, "recorded": 0}
    world.step("S1")
    world.ask("With nothing done?", "S1")
    world.step("S2")
    world.close("S2")
    world.ask("With a close that proves nothing?", "S2", answer="Yes")
    world.merged("S3", 3)
    world.ask("With no look before it?", "S3", answer="Yes")
    world.step("S4", "Look", "report")
    world.ask("Chosen too early?", "S4", answer="Yes")
    world.runs.save_report(world.run_id, "S4", "Found late.", world.folder)
    world.close("S4", claim=None, delivered="report")
    world.report("S5", "Found.")
    gone = world.ask("Taken back?", "S5")
    world.inbox.dismiss(gone, "No longer needed", via=ANSWERED_FROM)
    world.ask("Of the whole run?")
    answer = world.look()
    titles = {row["id"]: row for row in answer["inventory"]["decisions"]}
    view = world.map.store.read_as_of(world.project)
    said = {item["title"]: titles[ref]["missing"] for ref, item in view.items(titles).items()}
    assert said == {
        "With nothing done?": ["investigation", "outcome"],
        "With a close that proves nothing?": ["investigation", "outcome"],
        "With no look before it?": ["investigation"],
        "Chosen too early?": ["investigation"],
        "Taken back?": ["choice"],
        "Of the whole run?": ["investigation", "outcome"],
    }
    assert lacks(answer) == {"decisions": (0, 3), "quiet": (0, 1)}, "what somebody asked about is not quiet"


def test_finished_work_is_quiet_only_when_it_asks_nothing(world):
    world.merged("S1", 1)
    world.step("S2")
    world.close("S2")
    assert lacks(world.begin()) == {"decisions": (0, 3)}
    (ref, _rev) = world.look()["inventory"]["quiet"][0]
    step = wire.source_id(world.project, {"kind": "step", "run": world.run_id, "step": "S1"})
    following = {"decision": "Wax them too?", "changes": None, "unless": None}
    card = {"standing": "provisional", "how": "Ten folds.", "next": following}
    asks = result("It folds", step, proof={"kind": "claim", "pr": None}, card=card, actor=SESSION)
    world.say(dataclasses.replace(pin(asks, press="press-card"), kind="result", producer=SESSION))
    assert world.look()["inventory"]["quiet"] == [], f"{ref} has a card that says what to decide"


# ── What changes nothing ──────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("ready", [False, True])
def test_no_answer_depends_on_how_long_ago_anything_was(world, ready):
    if ready:
        world.night()
    else:
        world.case(1)
    before = world.begin()
    assert before["ready"] is ready
    for days in (1, 30, 365, 3650, -3650):
        world.clock.now += days * 86400
        assert world.look() == before


def test_the_last_case_makes_the_batch_whenever_it_comes(world):
    world.case(1)
    world.merged("S9", 9)
    assert lacks(world.begin()) == {"decisions": (1, 3)}
    world.clock.now += YEAR
    world.case(2)
    assert lacks(world.look()) == {"decisions": (2, 3)}
    world.case(3)
    answer = world.look()
    assert answer["ready"] and answer["began_rev"] < answer["inventory"]["rev"]


def test_proof_that_comes_late_counts_until_there_is_a_batch(world):
    world.case(1)
    world.case(2)
    world.merged("S9", 9)
    world.report("S30", "Found 3.")
    path = world.report("S31", "Found 4.")
    path.write_text("Changed", encoding="utf-8")
    world.ask("Which one?", "S31", answer="That")
    answer = world.begin()
    assert lacks(answer) == {"decisions": (2, 3)}
    assert answer["inventory"]["decisions"][-1]["missing"] == ["outcome"], "its bytes are not the recorded ones"
    path.write_text("Found 4.", encoding="utf-8")
    assert world.look()["ready"]


def test_a_correction_never_changes_a_batch_and_is_told_beside_it(world):
    world.night()
    before = world.begin()
    assert before["ready"]
    open_one, second, first = counted(before)
    ((quiet, _),) = before["inventory"]["quiet"]
    with world.runs.db.read() as conn:
        (key,) = conn.execute("SELECT key FROM decisions WHERE state = 'open'").fetchone()
    world.inbox.answer(key, "text", "Right", via=ANSWERED_FROM)
    (world.folder / "S10.md").write_text("Changed", encoding="utf-8")
    world.say(read("edge", edge("contradicts", first["outcomes"][0][0], second["outcomes"][0][0])))
    world.ask("Was that wise?", "S9", answer="No")
    for number in range(4, 7):
        world.case(number)
    after = world.look()
    assert after["inventory"] == before["inventory"] and after["ready"]
    said = {(each["id"], each["what"]) for each in after["later"]}
    lost = record_id("result", world.project, world.run_id, "S10")
    assert said == {(open_one["id"], "decided"), (lost, "changed"), (second["outcomes"][0][0], "contradicted"), (quiet, "asked")}
    world.give_run_to(KITES)
    gone = world.look()
    assert gone["inventory"] == before["inventory"] and {each["what"] for each in gone["later"]} == {"gone"}


def test_a_bridge_that_starts_again_has_the_same_trial(world):
    world.case(1)
    sparse = world.begin()
    assert trial.batch_ready(world.restarted()) == sparse
    world.case(2)
    world.case(3)
    world.merged("S9", 9)
    batch = world.look()
    assert batch["ready"]
    world.map.store.rebuild_index(world.project)
    assert trial.batch_ready(world.restarted()) == batch == trial.begin_pilot(world.restarted())


def test_a_trial_keeps_the_rules_it_began_under(world, monkeypatch):
    world.case(1)
    world.merged("S9", 9)
    world.begin()
    monkeypatch.setattr(trial, "RULES", {**trial.RULES, "decisions": 1})
    assert lacks(world.begin()) == {"decisions": (1, 3)}
    monkeypatch.setattr(trial, "RULES", {**trial.RULES, "version": 3})
    assert refusal(world.look).code == "unsupported"
    trial.withdraw_pilot(world.map.store, world.project)
    assert world.begin()["ready"]
    monkeypatch.setattr(trial, "RULES", {**trial.RULES, "version": 4})
    assert world.look()["ready"], "a batch is read as it was kept"


def test_a_trial_from_before_the_recap_came_last_is_never_drawn_again(world, monkeypatch):
    now = trial.RULES
    monkeypatch.setattr(trial, "RULES", {**now, "version": 1})
    assert not world.begin()["ready"]
    monkeypatch.setattr(trial, "RULES", now)
    world.night()
    for press in (world.look, world.begin):
        assert refusal(press).code == "unsupported"
    assert trial.pilot_of(world.map.store, world.project).batch is None
    trial.withdraw_pilot(world.map.store, world.project)
    assert world.begin()["rules"]["version"] == now["version"] == 2

    monkeypatch.setattr(trial, "RULES", {**now, "version": 3})
    kept = world.look()
    monkeypatch.setattr(trial, "reading_order", None)
    assert world.look() == kept == world.begin()


# ── Each project by itself, and the operator's no ─────────────────────────────────────────────────────────────────


def test_each_project_is_judged_by_its_own_record(world):
    kites = world.enroll(KITES, "Kites")["id"]
    world.night()
    assert world.begin()["ready"]
    sparse = world.begin(kites)
    assert not sparse["ready"] and sparse["inventory"]["found"] == {"decisions": 0, "quiet": 0}
    world.run_id = world.start("Fly the kites", repo=KITES)
    before = world.look()
    world.night()
    assert world.look(kites)["ready"] and world.look() == before
    trial.withdraw_pilot(world.map.store, kites)
    assert world.look() == before and refusal(world.look, kites).code == "off"


def test_what_is_withdrawn_is_gone_and_beginning_again_shows(world):
    store = world.map.store
    assert refusal(world.look).code == "off"
    trial.withdraw_pilot(store, world.project)
    world.night()
    first = world.begin()
    world.operate({"op": "configure", "project": world.project, "if_rev": 1, "label": None, "enabled": False})
    call = MapCall(world.map, Caller(not_operator=None), store.known(world.project))
    assert refusal(trial.batch_ready, call).code == "off"
    for _ in range(2):
        trial.withdraw_pilot(store, world.project)
    with store.db.read() as conn:
        assert tuple(conn.execute("SELECT * FROM map_pilots").fetchone()) == (world.project, 1, None, None, None)
    world.operate({"op": "configure", "project": world.project, "if_rev": 2, "label": None, "enabled": True})
    assert refusal(world.look).code == "off" and trial.pilot_of(store, world.project) is None
    again = world.begin()
    assert (first["begun"], again["begun"]) == (1, 2) and again["ready"]
    assert refusal(trial.withdraw_pilot, store, "prj-000000000000").code == "unknown_project"


def test_a_trial_withdrawn_during_a_look_gets_no_batch(world, monkeypatch):
    world.night()
    order = trial.reading_order

    def withdrawn(*args):
        trial.withdraw_pilot(world.map.store, world.project)
        return order(*args)

    monkeypatch.setattr(trial, "reading_order", withdrawn)
    assert refusal(world.begin).code == "off"
    assert trial.pilot_of(world.map.store, world.project) is None


def test_of_two_looks_at_once_the_first_batch_stays(world, monkeypatch):
    world.night()
    order, first = trial.reading_order, []

    def raced(*args):
        monkeypatch.setattr(trial, "reading_order", order)
        first.append(world.look())
        return order(*args)

    monkeypatch.setattr(trial, "reading_order", raced)
    assert world.begin() == first[0]


def test_a_reader_of_the_map_is_told_nothing_of_a_trial(world):
    world.night()
    ref = world.run_ref(world.project)
    before = world.select(world.project, ref)
    world.begin()
    events = world.events()
    trial.withdraw_pilot(world.map.store, world.project)
    world.begin()
    assert world.events() == events and world.select(world.project, ref)["records"] == before["records"]


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM map_pilots",
        "UPDATE map_pilots SET rules = '{}'",
        "UPDATE map_pilots SET began_rev = began_rev + 1",
        "UPDATE map_pilots SET batch = '{}'",
        "UPDATE map_pilots SET batch = NULL",
        "UPDATE map_pilots SET begun = begun + 1",
        "UPDATE map_pilots SET begun = 2, rules = NULL, began_rev = NULL, batch = NULL",
    ],
)
def test_the_file_itself_keeps_what_was_fixed(world, change):
    world.night()
    before = world.begin()
    with pytest.raises(sqlite3.IntegrityError, match="never"), world.map.store.db.write() as conn:
        conn.execute(change)
    assert world.look() == before


def test_an_inventory_is_bounded_and_says_what_it_left_out(world, monkeypatch):
    world.night()
    world.ask("Of the whole run?")
    monkeypatch.setattr(trial, "LISTED_MAX", 3)
    taken = world.begin()["inventory"]
    assert all(row["counts"] for row in taken["decisions"]) and taken["left_out"] == 1


def test_a_loss_of_history_is_said_and_stops_nothing(world):
    world.night()
    with world.runs.db.write() as conn:
        conn.execute("DELETE FROM lead_events WHERE run_id = ? AND kind = 'started'", (world.run_id,))
    answer = world.begin()
    assert answer["ready"] and answer["inventory"]["gap"]
