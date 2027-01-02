"""An approved check's result in the features of its question (`direction.py`, `approved_results.py`), as far as the trail proves it.

First on rows that are written out by hand. Then on a real rack over HTTP: the note of `test_map_followup.py` is on the plan step that a step of a
LEAD run delivers. Every name is invented."""

import copy
from dataclasses import replace
import json

import pytest
from test_map_direction import NOW, Book, by_name, counts, day, feature, override, rules_for, tree_of, worked_out
from test_map_followup import approved as approved, traced
from test_map_merge_scope import Repo
from test_map_proposals import OURS, rack as rack
from test_map_routes import OPERATOR
from test_map_run_sources import MERGED

from tldrack.project_map import direction, direction_routes, followup, history_sources, timeline
from tldrack.project_map.direction import Approved, Mapped, Windows, body_of
from tldrack.project_map.run_sources import record_id

RAIN = {"id": "new-1", "name": "Rain", "globs": ["rain/**"]}
SALE = {"id": "new-2", "name": "Sale", "globs": ["sale/**"]}


PROJECT = "prj-0a0a0a0a0a0a"


# ── By hand ───────────────────────────────────────────────────────────────────────────────────────────────────────


def idea(book, name, *about, at, state="open", paths=()):
    return book.add("idea", {"idea": name}, name, ref=f"{name}@{at}", at=at, state=state, about=about, paths=paths)


def named(step):
    return record_id("result", PROJECT, "R1231-00aa", step)


def mapped(book, *checks, cutoff=NOW, overrides=()):
    """`checks`: the step that a result is of, what asked for it, and the features of the goal."""
    approved = {named(step): [Approved(tuple(asks), tuple(map(feature, goal)))] for step, asks, goal in checks}
    evidence = replace(book.evidence(), approved=approved)
    return Mapped(body_of(evidence, cutoff), rules_for(overrides=overrides), Windows(cutoff, 14))


def told(found, title):
    """The features of an entry, and its place on each question."""
    (entry,) = [each for each in found.body.entries if each.title == title]
    return [*found.places[entry.id].features], {ref: found.body.places.get((entry.id, ref)) for ref in entry.questions}


def test_a_proven_result_goes_where_its_question_is_and_the_goal_speaks_only_where_nothing_does():
    for paths, where in ((("sail/a",), "sail"), ((), "hull")):
        book = Book(PROJECT)
        first = book.report("S1", at=day(87))
        idea(book, "idea-000000000001", first, at=day(88), paths=paths)
        book.report("S2", at=day(90))
        found = mapped(book, ("S2", ["idea-000000000001"], ["hull"]))
        features, questions = told(found, "Step S2")
        assert features == [feature(where)] and questions["idea-000000000001"] == 2
        assert found.tally(found.counted("current")) == {
            "changes": 0,
            "decisions": 0,
            "experiments": 2,
            "verifications": 0,
            "further": 1,
        }
        assert found.breadth()["current"] == 0


def test_a_goal_lends_its_features_to_that_result_alone():
    book = Book(PROJECT)
    first = book.report("S1", at=day(87))
    idea(book, "idea-000000000001", first, at=day(91), state="settled")
    book.report("S2", at=day(90))
    found = mapped(book, ("S2", ["idea-000000000001"], ["hull", "sail"]))
    assert told(found, "Step S2")[0] == [feature("hull"), feature("sail")]
    assert told(found, "Step S1")[0] == told(found, "idea-000000000001")[0] == []
    assert found.breadth()["current"] == 0 and found.tally(found.counted("current"))["experiments"] == 2, (
        "shared work counts once"
    )


def test_a_proven_result_in_two_features_of_a_branch_is_there_once():
    book = Book(PROJECT)
    first = book.report("S1", at=day(87))
    idea(book, "idea-000000000001", first, at=day(88))
    book.report("S2", at=day(90))
    found = mapped(book, ("S2", ["idea-000000000001"], ["hull", "sail"]))
    rows = by_name(worked_out(replace(found, rules=tree_of(found.rules, hull="dock", sail="dock"))))
    for name, own in (("hull", 1), ("sail", 1), ("dock", 0), ("mast", 0)):
        assert counts(rows[name]["current"]) == (0, 0, own, 0, own)
    assert counts(rows["dock"]["own_and_below"]["current"]) == (0, 0, 1, 0, 1)
    assert counts(rows["mast"]["own_and_below"]["current"]) == (0,) * 5


def test_an_override_and_a_merge_stay_as_they_are():
    book = Book(PROJECT)
    idea(book, "idea-000000000001", at=day(88))
    book.report("S2", at=day(90))
    book.merge("S3", "sail/a", at=day(90))
    checks = [(step, ["idea-000000000001"], ["hull"]) for step in ("S2", "S3")]
    found = mapped(book, *checks, overrides=[override(["mast"], record=named("S2"))])
    assert told(found, "Step S2")[0] == [feature("mast")]
    features, questions = told(found, "Step S3")
    assert features == [feature("sail")] and "idea-000000000001" not in questions, "a merge measured nothing"


def test_the_question_of_a_decision_and_of_a_card_is_what_they_are_on():
    book = Book(PROJECT)
    first = book.merge("S1", "sail/a", at=day(86))
    chosen = book.decision("D-1", "S1", at=day(87))
    book.report("S2", at=day(90))
    for asks in ([record_id("decision", PROJECT, "D-1")], ["result-000000000000", first]):
        features, questions = told(mapped(book, ("S2", asks, ["hull"])), "Step S2")
        assert features == [feature("sail")] and questions[chosen] == 3
    assert told(mapped(book, ("S2", ["idea-999999999999"], ["hull"])), "Step S2")[0] == [], "nobody knows what asked"


def test_an_idea_that_was_settled_after_the_cutoff_still_is_the_question():
    book = Book(PROJECT)
    idea(book, "idea-000000000001", at=day(95), state="settled", paths=("sail/a",))
    book.report("S2", at=day(90))
    found = mapped(book, ("S2", ["idea-000000000001"], ["hull"]), cutoff=day(91))
    features, questions = told(found, "Step S2")
    assert features == [feature("hull")] and questions["idea-000000000001"] == 2


def test_it_is_further_evidence_also_when_what_came_before_it_is_no_entry():
    """The operator approved it over a card, which counts for nothing here. By hand, in Hull: the check is further, and so is the decision
    that settles the idea over it."""
    for settled, counted in ((False, (0, 1, 1)), (True, (1, 1, 2))):
        book = Book(PROJECT)
        came = book.report("S2", at=day(90))
        if settled:
            idea(book, "idea-000000000001", came, at=day(91), state="settled", paths=("hull/a",))
        else:
            idea(book, "idea-000000000001", at=day(88))
        found = mapped(book, ("S2", ["idea-000000000001"], ["hull"]))
        cell = found.cells(found.within(feature("hull")))["current"]
        assert (cell["decisions"], cell["experiments"], cell["further"]) == counted
        assert told(found, "Step S2")[1]["idea-000000000001"] == 2 and found.breadth()["current"] == settled


# ── A real rack ───────────────────────────────────────────────────────────────────────────────────────────────────


def ask(rack, op="project_direction", **more):
    asked = {"op": op, "project": rack.project, **more}
    response, text = rack.rack.call("POST", "/map", asked, headers=OPERATOR)
    assert response.status == 200, text
    reply = json.loads(text)
    return timeline.check_reply(reply) if op == "timeline_at" else direction_routes.OPS[op].check(reply)


def features(rack):
    """Two features. Nothing but the operator's goal says that the question is about the first."""
    said = {"press": "press-rules", "if_version": 0, "features": [RAIN, SALE], "overrides": []}
    return [each["id"] for each in rack.map_op("commit_features", **said)["features"]]


def linked(rack, *refs):
    rack.goal = rack.map_op("goals")["goals"][0]
    says = {
        name: rack.goal[name] for name in ("title", "owner", "intent", "cases", "exclusions", "revisit", "plans", "decisions")
    }
    of = {"goal": rack.goal["id"], "if_rev": rack.goal["rev"], "state": "active", "reason": None}
    rack.map_op("revise_goal", press="press-goal-3", **of, says={**says, "features": list(refs)})


def by_title(reply):
    return {entry["title"]: entry for entry in reply["entries"]}


def asks(rack, entry):
    """The place of an entry on the question that was approved."""
    return next((each["place"] for each in entry["questions"] if each["ref"] == rack.kept["question"]["id"]), None)


def seen(rack, feature):
    """What the timeline of a feature has. No file is opened and nothing is stored for it."""
    of = {"cutoff": None, "known_at": None, "ref": None, "file": None}
    return {event["source"]["title"] for event in ask(rack, "timeline_at", feature=feature, **of)["events"]}


def test_a_result_that_the_trail_proves_is_a_further_check_in_the_feature_of_its_question(approved):
    """By hand: S1 is the first thing known of the question. S2 delivers the plan step with the note, so it is the second. S3 only has a title
    like it. All three are experiments, and nothing was changed or decided."""
    rack = approved
    rain, _sale = features(rack)
    linked(rack, rain)
    rack.report("S2", "Ten endings came within a second.", "Push to one phone", plan_step="1.1")
    rack.report("S3", "Two endings never came.", "1.1 Push to a train")
    rack.clock.now += 60
    assert {each["step"]: each["standing"] for each in traced(rack)["work"]} == {"S2": "exact", "S3": "suggested"}
    events = rack.events()
    reply = ask(rack)
    assert rack.events() == events, "a look keeps nothing"
    first, proven, guess = (by_title(reply)[name] for name in ("Fold a hull", "Push to one phone", "1.1 Push to a train"))
    assert [asks(rack, each) for each in (first, proven, guess)] == [1, 2, None]
    assert proven["features"] == [{"feature": rain, "by": "linked"}] and guess["features"] == [], "a guess changes nothing"
    # Changes, decisions, experiments, verifications, further.
    inside, beside = (next(row for row in reply["features"] if row["name"] == name)["current"] for name in ("Rain", "Sale"))
    assert counts(inside) == (0, 0, 1, 0, 1) and counts(beside) == (0, 0, 0, 0, 0)
    assert counts(reply["totals"]["current"])[2:] == (3, 0, 1), "and the project has each of them once"
    assert (reply["breadth"]["current"], reply["breadth"]["of"]) == (0, 2), "a check adds depth, and no breadth"
    assert seen(rack, rain) == {"Push to one phone"} and "Push to one phone" not in seen(rack, None)


def test_a_feature_of_the_question_itself_comes_before_those_of_its_goal(approved):
    rack = approved
    rain, sale = features(rack)
    linked(rack, rain)
    rack.changes(
        rack.project, rack.kept["question"]["id"], scope={"paths": ["sale/bell.md"], "revision": None, "conditions": None}
    )
    rack.report("S2", "Ten endings came within a second.", "Push to one phone", plan_step="1.1")
    rack.clock.now += 60
    assert traced(rack)["work"][0]["standing"] == "exact"
    assert by_title(ask(rack))["Push to one phone"]["features"] == [{"feature": sale, "by": "linked"}]


def test_without_the_note_on_the_step_nothing_is_proven(approved):
    rack = approved
    rain, _sale = features(rack)
    linked(rack, rain)
    path = f"{rack.rows[0]['path']}/{rack.plan_file}"
    with_note = copy.deepcopy(rack.plans.get(rack.plan)["plan"])
    plan = copy.deepcopy(with_note)
    plan["steps"][0]["notes"] = "Something else."
    rack.plans.put(path, plan)
    rack.report("S2", "Ten endings came within a second.", "Push to one phone", plan_step="1.1")
    rack.clock.now += 60
    assert traced(rack)["work"][0]["standing"] == "suggested"
    found = by_title(ask(rack))["Push to one phone"]
    assert (found["features"], asks(rack, found)) == ([], None)
    rack.plans.put(path, with_note)
    assert OURS in json.dumps(rack.plans.get(rack.plan)["plan"])
    assert asks(rack, by_title(ask(rack))["Push to one phone"]) == 2


def test_work_of_the_step_from_before_the_approval_did_not_come_of_it(approved):
    rack = approved
    rain, _sale = features(rack)
    linked(rack, rain)
    now = rack.clock.now
    rack.clock.now = rack.kept["at"] - 300
    rack.report("S2", "Ten endings came within a second.", "Push to one phone", plan_step="1.1")
    rack.clock.now = now + 60
    assert traced(rack)["work"][0]["standing"] == "exact"
    found = by_title(ask(rack))["Push to one phone"]
    assert found["at"] < rack.kept["at"] and (found["features"], asks(rack, found)) == ([], None)


@pytest.mark.parametrize("path", ["sale/bell.md", "elsewhere/bell.md"])
def test_a_merge_that_the_trail_proves_adds_no_check_and_no_further_change(approved, monkeypatch, path):
    """By hand: it is one change where its path is, or in no feature, just as with no approved text. It says that something is there. Neither it
    nor a step that only claims to be done is a check of the question, and the features of the goal get nothing of them."""
    rack = approved
    rain, sale = features(rack)
    linked(rack, rain)
    for step, close in (("S2", {**MERGED, "commit": Repo(rack.rows[0]["path"]).merge(path), "by": "lead merge"}), ("S3", None)):
        rack.step(step, f"Ring {step}", plan_step="1.1")
        rack.close(step, close)
    rack.clock.now += 60
    assert {(each["title"], each["role"], each["by"]["standing"]) for each in traced(rack)["results"]} >= {
        ("Ring S2", "delivery", "exact")
    }
    given, ask_trail = [], followup.exact_results
    monkeypatch.setattr(followup, "exact_results", lambda *asked: given.append(ask_trail(*asked)) or given[-1])
    reply, others = ask(rack), {each: seen(rack, each) for each in (rain, sale, None)}
    (refs,) = given[0].values()
    assert record_id("result", rack.project, rack.run_id, "S2") in refs, "the trail has it"
    change = by_title(reply)["Ring S2"]
    at_sale = path.startswith("sale")
    assert change["kind"] == "change" and change["features"] == ([{"feature": sale, "by": "path"}] if at_sale else [])
    assert asks(rack, change) is None
    inside, beside = (next(row for row in reply["features"] if row["id"] == each)["current"] for each in (rain, sale))
    assert counts(inside) == (0, 0, 0, 0, 0) and counts(beside) == (int(at_sale), 0, 0, 0, 0)
    assert counts(reply["totals"]["current"]) == (1, 1, 1, 0, 0), "the change, an idea that was parked, and the first report"
    monkeypatch.setattr(followup, "approvals_of", lambda _view: [])
    assert ask(rack) == reply and {each: seen(rack, each) for each in (rain, sale, None)} == others


def test_the_project_is_read_once_more_however_many_texts_were_approved(approved, monkeypatch):
    """And not at all more while none was."""
    rack = approved
    read, reads = history_sources.history_records, []
    monkeypatch.setattr(direction, "history_records", lambda *given: reads.append(1) or read(*given))
    ask(rack)
    assert len(reads) == 2
    for place, text in enumerate(("Push to two phones.", "Push on a train."), 1):
        asked = rack.request("preview_followup", target={"plan": rack.plan, "step": "1.1"})
        seen = rack.map_op(**asked, text=text)
        rack.map_op(**{**asked, "op": "approve_text", "press": f"press-more-{place}", "key": seen["key"], "text": text})
    reads.clear()
    ask(rack)
    assert len(reads) == 2
    monkeypatch.setattr(followup, "approvals_of", lambda _view: [])
    reads.clear()
    ask(rack)
    assert len(reads) == 1
