"""Which question is worth answering next (`project_map/questions.py`, `question_routes.py`): the exchange that the browser reads too, and
the op over real HTTP, on runs that a real LEAD store keeps and cards as the turn that wrote each would leave it."""

import copy
import json
from pathlib import Path

import pytest
from test_map_digest import Rack as Digest
from test_map_return import Rack as Back
from test_map_routes import KITES, OPERATOR, PAGE
from test_map_run_sources import MERGED
from test_map_store import BRIDGE, OTHER, SCOPE, SESSION, fact, idea, read, result, source
from test_memory_routes import PANE_OF

from tldrack.project_map import question_routes, questions, wire
from tldrack.project_map.store import MapEvent

FIXTURE = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-questions.json").read_text(encoding="utf-8")
)
EXCHANGE = {step["note"]: step for step in FIXTURE["exchange"]}
COLD = {"paths": ["src/fold.py"], "revision": None, "conditions": "Below zero"}


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


def checked(case):
    step = EXCHANGE[case["step"]]
    root = {"it": copy.deepcopy(step[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    if case.get("absent"):
        del parent[last]
    else:
        parent[last] = case["value"]
    check = question_routes.check_questions_request if case["of"] == "request" else question_routes.check_questions_reply
    return check(root["it"])


@pytest.mark.parametrize("step", FIXTURE["exchange"], ids=lambda step: step["note"])
def test_reads_the_exchange(step):
    assert question_routes.check_questions_request(copy.deepcopy(step["request"])) == step["request"]
    check = question_routes.check_questions_reply if step["status"] == 200 else wire.check_error_reply
    assert check(copy.deepcopy(step["reply"])) == step["reply"]
    assert step["status"] == (200 if "code" not in step["reply"] else wire.MAP_REFUSALS[step["reply"]["code"]])


@pytest.mark.parametrize("case", FIXTURE["refused"], ids=lambda case: case["why"])
def test_refuses_at_the_same_place(case):
    with pytest.raises(wire.MapInvalid) as refused:
        checked(case)
    assert refused.value.at == case["refused_at"]


# ── A rack ────────────────────────────────────────────────────────────────────────────────────────────────────────


class Rack(Digest, Back):
    def asks(self, project, *, status=200, **more):
        response, text = self.rack.call("POST", "/map", {"op": "next_questions", "project": project, **more}, headers=OPERATOR)
        assert response.status == status, text
        assert response.getheader("Cache-Control") == "no-store"
        reply = json.loads(text)
        return question_routes.check_questions_reply(reply) if status == 200 else reply

    def read(self, project):
        return self.select(project, self.run_ref(project))

    def ref(self, project, kind, step):
        return wire.source_id(project, {"kind": kind, "run": self.run_id, "step": step})

    def proposes(self, project, title, by=SESSION):
        self.made += 1
        said = idea(title, actor=by, state="proposed")
        event = MapEvent("idea", said, by, press=f"draft-{self.made:08}", asked=title)
        return self.map.store.append_event(project, event).item["id"]

    def contradicts(self, project, title, old, *, scope=COLD, **more):
        """A card with a result that says otherwise, and the link that says so."""
        new = self.write(project, title, None, scope=scope)
        self.joins(project, "contradicts", new, old, **more)
        return new

    def settles(self, project, card):
        """What opening a card does once its turn is over (`card_links.py`): the same words, at a later revision."""

        def ended(now):
            return {**now, "card": {**now["card"], "standing": "settled"}}

        self.map.store.append_event(project, MapEvent("result", ended, BRIDGE, subject=card))


@pytest.fixture
def world(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


@pytest.fixture
def boats(world):
    project = world.enroll()["id"]
    world.read(project)
    return project


def left_out(reply):
    return {each["why"]: each["count"] for each in reply["left_out"]}


def titles(reply):
    return [each["question"] for each in reply["questions"]]


# ── What a question has ───────────────────────────────────────────────────────────────────────────────────────────


def test_a_project_with_nothing_open_has_no_question_and_one_that_was_not_read_says_so(world):
    project = world.enroll()["id"]
    unread = world.asks(project)
    assert unread["questions"] == [] and unread["unread"] == 1
    world.read(project)
    events = world.events()
    quiet = world.asks(project)
    assert (quiet["questions"], quiet["left_out"], quiet["answered"], quiet["unread"]) == ([], [], [], 0)
    assert quiet["gap"] is False and world.events() == events


def test_the_first_question_names_a_decision_and_what_either_outcome_would_do(world, boats):
    after = {"decision": "Does wax hold in rain?", "changes": "Which paper is bought", "unless": "No boat is sailed in rain"}
    card = {"standing": "provisional", "how": "By hand.", "next": after}
    step = world.read_report(boats, "S1")
    ref = world.write(boats, "Wax holds", evidence=[step], card=card, outcome="Dry for an hour.", limits="Only in still water.")
    reply = world.asks(boats)
    (only,) = reply["questions"]
    assert only["id"] == ref and only["kind"] == "next_decision"
    assert only["question"] == after["decision"] and only["at_stake"] == {"text": after["changes"], "ref": None}
    assert only["why_now"] == {"text": "Dry for an hour.", "ref": ref, "since": int(world.clock.now)}
    assert only["check"] == {"kind": "weakest", "text": "Only in still water.", "ref": ref}
    assert only["outcomes"] == [
        {"leads_to": "change", "text": after["changes"]},
        {"leads_to": "keep", "text": after["unless"]},
    ]
    assert only["stop"] == after["unless"] and only["evidence"][0] == ref
    assert only["order"] == {"near": "unknown", "consequence": "named", "cost": "unknown", "ahead_by": None}


def test_a_routine_reminder_is_no_question_and_an_idea_with_no_check_is_not_ready(world, boats):
    card = {"standing": "provisional", "how": "By hand.", "next": {"decision": "Run the tests", "changes": None, "unless": None}}
    world.write(boats, "Folded", card=card)
    world.write(boats, "Nothing is left", None)
    world.keep(boats, "Would wax help?")
    reply = world.asks(boats)
    assert reply["questions"] == [] and left_out(reply) == {"routine": 1, "no_check": 1}


def test_an_idea_is_asked_with_the_check_that_was_written_down(world, boats):
    ref = world.keep(boats, "Would wax help?", test="Wax one of two boats")
    (only,) = world.asks(boats)["questions"]
    assert only["check"] == {"kind": "test", "text": "Wax one of two boats", "ref": ref}
    assert [each["leads_to"] for each in only["outcomes"]] == ["settle", "decline"]
    assert only["evidence"] == [ref] and only["stop"] is None


# ── The same question once ────────────────────────────────────────────────────────────────────────────────────────


def test_workers_that_overlap_ask_one_question(world, boats):
    world.step("S1")
    world.step("S2")
    world.read(boats)
    step, other = world.ref(boats, "step", "S1"), world.ref(boats, "step", "S2")
    first = world.write(boats, "Cut by hand", "Which knife is bought", evidence=[step])
    world.clock.now += 60
    same_step = world.write(boats, "Cut again", "Whether a guide is needed", evidence=[step], by="rs-dev-b")
    same_words = world.write(boats, "Cut elsewhere", "which KNIFE is  bought", evidence=[other], by="rs-dev-c")
    reply = world.asks(boats)
    (only,) = reply["questions"]
    assert {only["id"], *only["also"]} == {first, same_step, same_words}
    assert {only["id"], *only["also"]} <= {record["id"] for record in reply["records"]}


def test_how_many_agents_repeat_an_idea_moves_nothing(world, boats):
    repeated = world.keep(boats, "Would wax help?", test="Wax one of two boats")
    world.clock.now += 60
    newer = world.keep(boats, "Would glue help?", test="Glue one of two boats")
    before = titles(world.asks(boats))
    drafts = [world.proposes(boats, "would wax  help?", by) for by in (SESSION, OTHER)]
    world.proposes(boats, "Paint it?")
    world.proposes(boats, "Paint it?", OTHER)
    reply = world.asks(boats)
    assert titles(reply) == before == ["Would glue help?", "Would wax help?"]
    assert reply["questions"][0]["id"] == newer and reply["questions"][1]["id"] == repeated
    assert set(reply["questions"][1]["also"]) == set(drafts) and left_out(reply) == {"proposed": 1}


def test_a_card_that_works_on_an_idea_is_asked_once_with_the_check_of_the_idea(world, boats):
    ref = world.keep(boats, "Would wax help?", test="Wax one of two boats")
    card = world.write(boats, "Wax was bought", "Which paper is bought", evidence=[ref])
    (only,) = world.asks(boats)["questions"]
    assert only["id"] == card and only["also"] == [ref]
    assert only["check"]["ref"] == ref and only["order"]["cost"] == "stated"


def test_the_same_words_about_two_decisions_are_two_questions_unless_an_idea_asks_them(world, boats):
    for number in range(2):
        world.clock.now += 60
        world.write(boats, f"Hull {number}", f"Decision {number}")
    assert titles(world.asks(boats)) == ["What to fold next"] * 2
    world.keep(boats, "What to fold next", test="Fold one of each")
    (only,) = world.asks(boats)["questions"]
    assert len(only["also"]) == 2


def test_something_that_joins_two_questions_makes_them_one(world, boats):
    world.step("S1")
    world.step("S2")
    world.read(boats)
    steps = [world.ref(boats, "step", step) for step in ("S1", "S2")]
    for number, step in enumerate(steps):
        world.clock.now += 60
        world.write(boats, f"Hull {number}", f"Decision {number}", evidence=[step])
    assert len(world.asks(boats)["questions"]) == 2
    world.clock.now -= 600
    world.write(boats, "Both hulls", "Decision 7", evidence=steps)
    (only,) = world.asks(boats)["questions"]
    assert len(only["also"]) == 2


def test_there_are_three_at_most(world, boats):
    for number in range(4):
        world.clock.now += 60
        world.write(boats, f"Hull {number}", f"Decision {number}")
    reply = world.asks(boats)
    assert [each["at_stake"]["text"] for each in reply["questions"]] == ["Decision 3", "Decision 2", "Decision 1"]
    assert [each["order"]["ahead_by"] for each in reply["questions"]] == ["newest", "newest", None]
    reply["questions"].reverse()
    with pytest.raises(wire.MapInvalid, match="in the order"):
        question_routes.check_questions_reply(reply)


# ── What is answered, and what is set aside ───────────────────────────────────────────────────────────────────────


def test_what_is_answered_is_not_asked_again(world, boats):
    world.ask("Which paper is bought", answer="The thick one")
    world.read(boats)
    world.write(boats, "Paper was compared", "Which paper is bought")
    asked = world.keep(boats, "Would wax help?", test="Wax one of two boats")
    proof = result("Wax holds", world.read_report(boats, "S1"), scope=SCOPE, reason="It was dry")
    proven = world.map.store.append_event(boats, read("result", proof)).item["id"]
    reply = world.asks(boats)
    assert titles(reply) == ["Would wax help?"] and left_out(reply) == {"answered": 1}
    world.joins(boats, "settles", proven, asked)
    reply = world.asks(boats)
    assert reply["questions"] == [] and left_out(reply) == {"answered": 2}
    assert world.map.store.read_as_of(boats).items([asked])[asked]["state"] == "open", "only the operator settles an idea"


def test_a_question_that_was_kept_as_a_record_stands_as_that_does(world, boats):
    for state in ("open", "settled", "parked"):
        ref = world.keep(boats, f"Wax, {state}?", test="Wax one", state=state, scope=SCOPE, reason="It was dry")
        world.joins(boats, "raises", world.write(boats, f"Hull, {state}", f"Decision, {state}"), ref)
    reply = world.asks(boats)
    (only,) = reply["questions"]
    assert only["at_stake"]["text"] == "Decision, open" and only["check"]["text"] == "Wax one"
    assert left_out(reply) == {"answered": 1, "parked": 2}


def test_a_card_that_another_one_replaced_asks_nothing_any_more(world, boats):
    held_to = world.keep(boats, "Would wax help?", test="Wax one", state="settled", scope=SCOPE, reason="It was dry")
    old = world.write(boats, "Wax holds", "Which paper is bought", evidence=[held_to])
    world.clock.now += 60
    world.changes(boats, held_to, test="Wax one and leave it out in the rain")
    rev = world.asks(boats)["rev"]
    assert {each["kind"] for each in world.asks(boats)["questions"]} == {"criterion", "next_decision"}
    new = world.write(boats, "Wax holds in rain", None)
    world.joins(boats, "replaces", new, old)
    reply = world.asks(boats, since=rev)
    assert reply["questions"] == [] and reply["answered"] == [{"question": old, "by": new}]


def test_the_last_word_of_a_conversation_on_its_step_ends_what_it_asked_before(world, boats):
    world.step("S1")
    world.read(boats)
    step = world.ref(boats, "step", "S1")
    first = world.write(boats, "Half folded", "Which fold is used", evidence=[step])
    rev = world.asks(boats)["rev"]
    world.write(boats, "Another turn on nothing", None)
    world.write(boats, "Somebody else is done", None, evidence=[step], by="rs-dev-b")
    assert len(world.asks(boats)["questions"]) == 1
    last = world.write(boats, "Folded", None, evidence=[step])
    reply = world.asks(boats, since=rev)
    assert reply["questions"] == [] and reply["answered"] == [{"question": first, "by": last}]


def test_an_answer_that_came_during_the_review_is_named_and_its_question_goes(world, boats):
    card = world.write(boats, "Paper was compared", "Which paper is bought")
    kept = world.keep(boats, "Would wax help?", test="Wax one of two boats")
    shown = world.asks(boats)
    assert len(shown["questions"]) == 2 and shown["answered"] == []
    answer = world.ask("Which paper is bought", answer="The thick one")
    world.changes(boats, kept, state="settled", scope=SCOPE, reason="It was dry")
    world.read(boats)
    reply = world.asks(boats, since=shown["rev"])
    decision = next(record["id"] for record in reply["records"] if record["kind"] == "decision")
    assert answer and reply["questions"] == []
    assert {each["question"]: each["by"] for each in reply["answered"]} == {card: decision, kept: kept}
    assert world.asks(boats, since=reply["rev"])["answered"] == []


def test_an_answer_that_only_the_run_has_is_read_before_the_question_is_shown(world, boats):
    world.ask("Which paper is bought", "S1")
    world.step("S1")
    world.read(boats)
    world.write(boats, "Paper was compared", "Which paper is bought", evidence=[world.ref(boats, "step", "S1")])
    assert len(world.asks(boats)["questions"]) == 1
    with world.runs.db.write() as conn:
        conn.execute("UPDATE decisions SET state = 'answered', answer = 'Thick', answered_at = opened_at")
    reply = world.asks(boats)
    assert reply["questions"] == [] and left_out(reply) == {"answered": 1}


def test_a_parked_idea_stays_parked_however_often_it_is_proposed(world, boats):
    world.keep(boats, "Would wax help?", test="Wax one", state="parked", reason="It costs an hour a boat")
    world.write(boats, "Wax again", "Would wax help?")
    reply = world.asks(boats)
    assert reply["questions"] == [] and left_out(reply) == {"parked": 2}
    world.keep(boats, "Would wax  help?", test="Wax one")
    assert left_out(world.asks(boats)) == {"parked": 3}


# ── What changed ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_cost_objection_that_changed_asks_whether_the_result_still_holds(world, boats):
    world.ask("May a check take an hour?", "S1", answer="No: ten minutes at most")
    world.step("S1")
    records = world.read(boats)["records"]
    decision = next(record["id"] for record in records if record["kind"] == "decision")
    card = world.write(boats, "Only the short check was run", None, evidence=[decision, world.ref(boats, "step", "S1")])
    assert world.asks(boats)["questions"] == []
    world.clock.now += 60
    with world.runs.db.write() as conn:
        conn.execute("UPDATE decisions SET answer = 'Yes, at night'")
    world.read(boats)
    (only,) = world.asks(boats)["questions"]
    assert (only["id"], only["kind"]) == (card, "criterion")
    assert only["at_stake"] == {"text": "May a check take an hour?", "ref": decision}
    assert only["why_now"]["text"] == only["check"]["text"] == "Yes, at night"
    assert only["order"]["consequence"] == "decided" and only["order"]["cost"] == "read"


def test_a_new_adverse_result_comes_before_what_is_only_open(world, boats):
    world.keep(boats, "Would glue help?", test="Glue one of two boats")
    settled = world.keep(boats, "Would wax help?", state="settled", scope=SCOPE, reason="It was dry")
    world.clock.now += 60
    adverse = world.contradicts(boats, "Wax cracks", settled, reason="It cracked in the cold")
    reply = world.asks(boats)
    first, second = reply["questions"]
    assert first["id"] == adverse and first["kind"] == "contrary" and first["question"] == "It cracked in the cold"
    assert first["at_stake"] == {"text": "Would wax help?", "ref": settled}
    assert first["check"] == {"kind": "repeat", "text": "Below zero", "ref": adverse}
    assert [each["leads_to"] for each in first["outcomes"]] == ["replace", "keep"]
    assert first["order"]["ahead_by"] == "consequence" and second["kind"] == "idea"
    world.changes(boats, settled, reason="Only above zero")
    assert world.asks(boats, since=reply["rev"])["answered"] == [{"question": adverse, "by": settled}]


def test_a_contrary_result_asks_about_a_parked_idea_and_one_with_no_scope_about_nothing(world, boats):
    parked = world.keep(boats, "Would wax help?", state="parked", reason="It costs an hour a boat")
    world.contradicts(boats, "Wax is quick", parked, scope=None)
    assert left_out(world.asks(boats)) == {"no_scope": 1, "parked": 1}
    world.contradicts(boats, "Wax takes a minute", parked, scope=SCOPE)
    reply = world.asks(boats)
    (only,) = reply["questions"]
    assert only["outcomes"][0]["leads_to"] == "reopen" and only["at_stake"]["ref"] == parked
    assert only["order"]["cost"] == "unknown" and left_out(reply) == {"no_scope": 1}


def test_a_suggested_link_and_one_to_what_binds_nobody_are_no_contrary_result(world, boats):
    declined = world.keep(boats, "Would wax help?", state="declined", reason="Too slow")
    kept = world.keep(boats, "Would glue help?", state="settled", scope=SCOPE, reason="It was dry")
    world.contradicts(boats, "Wax is quick", declined)
    world.contradicts(boats, "Glue melts", kept, standing="suggested", basis="proposed")
    assert world.asks(boats)["questions"] == []


def test_a_decision_whose_every_proof_went_asks_for_a_check(world, boats):
    path = world.report("S1")
    world.read(boats)
    proof = world.ref(boats, "report", "S1")
    settled = world.keep(boats, "Would wax help?", state="settled", scope=SCOPE, reason="The report", evidence=[proof])
    assert world.asks(boats)["questions"] == []
    world.clock.now += 60
    path.unlink()
    world.read(boats)
    (only,) = world.asks(boats)["questions"]
    assert (only["id"], only["kind"]) == (settled, "missing_check")
    assert only["check"]["ref"] == only["why_now"]["ref"] == proof and proof in only["evidence"]
    assert [each["leads_to"] for each in only["outcomes"]] == ["reopen", "keep"]


def test_a_proof_that_is_left_or_cannot_be_read_now_asks_for_no_check(world, boats):
    unread = {"coverage": {"state": "unavailable", "reason": "unreadable"}}
    shut, there = world.read_report(boats, "S1", **unread), world.read_report(boats, "S2")
    said = {"state": "settled", "scope": SCOPE, "reason": "The reports"}
    world.keep(boats, "Would wax help?", evidence=[shut, there], **said)
    assert world.asks(boats)["left_out"] == []
    world.read_report(boats, "S2", **unread)
    reply = world.asks(boats)
    assert reply["questions"] == [] and left_out(reply) == {"unavailable": 1}
    world.keep(boats, "Would paint help?", test="Paint one", origin=shut)
    assert left_out(world.asks(boats)) == {"unavailable": 2}


def test_a_result_that_lost_its_proof_is_none_and_what_took_the_place_of_a_decision_ends_it(world, boats):
    path = world.report("S1")
    proven = next(record["id"] for record in world.read(boats)["records"] if record["kind"] == "result")
    settled = world.keep(boats, "Would wax help?", state="settled", scope=SCOPE, reason="The report", evidence=[proven])
    path.write_text("Changed", encoding="utf-8")
    world.read(boats)
    reply = world.asks(boats)
    assert [(each["id"], each["check"]["ref"]) for each in reply["questions"]] == [(settled, proven)]
    instead = world.keep(boats, "Would wax help a thick sheet?", state="declined", reason="Nobody sails one")
    world.joins(boats, "replaces", instead, settled)
    assert world.asks(boats, since=reply["rev"])["answered"] == [{"question": settled, "by": instead}]


def test_a_contrary_result_that_nobody_can_open_is_counted(world, boats):
    gone = world.read_report(boats, "S1", coverage={"state": "missing", "reason": "removed"})
    settled = world.keep(boats, "Would wax help?", state="settled", scope=SCOPE, reason="It was dry")
    world.contradicts(boats, "Wax cracks", settled, evidence=[gone])
    reply = world.asks(boats)
    assert reply["questions"] == [] and left_out(reply) == {"unavailable": 1}


def test_a_question_whose_source_went_is_not_shown_and_is_counted(world, boats):
    path = world.report("S1")
    world.read(boats)
    world.write(boats, "Wax holds", "Which paper is bought", evidence=[world.ref(boats, "report", "S1")])
    assert len(world.asks(boats)["questions"]) == 1
    path.unlink()
    reply = world.asks(boats)
    assert reply["questions"] == [] and left_out(reply) == {"unavailable": 1}


# ── The order ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_what_the_operator_opened_last_comes_first_and_stays_where_it_is(world, boats):
    ref = world.keep(boats, "Would wax help?", test="Wax one of two boats")
    world.clock.now += 60
    world.write(boats, "Paper was compared", "Which paper is bought")
    world.step("S1")
    world.read(boats)
    linked = world.write(boats, "A card of the run", "Which fold is used", evidence=[world.ref(boats, "step", "S1")])
    assert titles(world.asks(boats))[-1] == "Would wax help?"
    world.opens(boats, ref, 0)
    left = world.kept()
    reply = world.asks(boats)
    assert [(each["order"]["near"], each["order"]["ahead_by"]) for each in reply["questions"]] == [
        ("same", "near"),
        ("elsewhere", "newest"),
        ("elsewhere", None),
    ]
    assert world.kept() == left
    world.opens(boats, world.run_ref(boats), 1)
    first = world.asks(boats)["questions"][0]
    assert first["id"] == linked and first["order"]["near"] == "linked"


def test_a_focus_that_the_project_no_longer_has_is_none(world, boats):
    world.opens(boats, world.run_ref(boats), 0)
    world.keep(boats, "Would wax help?", test="Wax one of two boats")
    world.give_run_to(KITES)
    (only,) = world.asks(boats)["questions"]
    assert only["order"]["near"] == "unknown"


# ── What came after ───────────────────────────────────────────────────────────────────────────────────────────────

BUY = "Should we buy cotton?"


def cotton(world, boats, **more):
    """A card that asks whether to buy cotton after a test in fresh water."""
    card = {"standing": "provisional", "how": "One basin.", "next": {"decision": BUY, "changes": "The order", "unless": None}}
    return world.write(boats, "Cotton in fresh water", card=card, outcome="It floated.", **more)


def newer(reply, question=BUY):
    return next(each for each in reply["questions"] if each["question"] == question).get("newer")


def named(*results, count=None):
    return {"count": count or len(results), "results": [{"ref": ref, "by": by} for ref, by in results]}


def test_a_question_that_ranks_first_by_nearness_names_the_later_result_of_its_session(world, boats):
    card = cotton(world, boats)
    assert newer(world.asks(boats)) is None
    world.opens(boats, card, 0)
    world.reviews(boats, world.asks(boats)["rev"], 0)
    world.clock.now += 60
    brine = world.write(boats, "Cotton in brine", None, outcome="Cotton sank.")
    world.write(boats, "Linen floats", "Which cloth is bought", by="rs-dev-b")
    world.settles(boats, card)  # it is opened again, and so has a later revision than the result
    reply = world.asks(boats)
    first = reply["questions"][0]
    assert first["id"] == card and (first["order"]["near"], first["order"]["ahead_by"]) == ("same", "near")
    assert first["newer"] == named((brine, "session"))
    assert next(each for each in reply["records"] if each["id"] == brine)["outcome"] == "Cotton sank."
    assert reply["answered"] == [] and left_out(reply) == {}, "nothing is closed by it"


def test_a_later_result_of_another_session_counts_only_on_the_same_step(world, boats):
    world.step("S1")
    world.step("S2")
    world.read(boats)
    step, other = world.ref(boats, "step", "S1"), world.ref(boats, "step", "S2")
    cotton(world, boats, evidence=[step])
    world.write(boats, "The pier clock", None, by="rs-dev-b")
    world.write(boats, "The pump", None, by="rs-dev-b", evidence=[other])
    assert newer(world.asks(boats)) is None
    brine = world.write(boats, "Cotton in brine", None, by="rs-dev-b", evidence=[step])
    assert newer(world.asks(boats)) == named((brine, "step"))


def test_an_idea_has_the_later_results_of_the_step_it_was_found_in(world, boats):
    world.step("S1")
    world.read(boats)
    step = world.ref(boats, "step", "S1")
    world.write(boats, "Before it", None, evidence=[step])
    world.keep(boats, "Would wax help?", test="Wax one", origin=step)
    assert newer(world.asks(boats), "Would wax help?") is None
    wax = world.write(boats, "Wax holds", None, evidence=[step])
    assert newer(world.asks(boats), "Would wax help?") == named((wax, "step"))


def test_a_later_result_that_the_question_rests_on_is_not_named(world, boats):
    fresh = world.write(boats, "Cotton floats", None, scope=COLD)
    brine = world.write(boats, "Cotton in brine", None)
    world.joins(boats, "contradicts", fresh, brine)
    (only,) = world.asks(boats)["questions"]
    assert only["id"] == fresh and only["at_stake"]["ref"] == brine and "newer" not in only
    last = world.write(boats, "Cotton in mud", None)
    assert world.asks(boats)["questions"][0]["newer"] == named((last, "session"))


def test_a_later_card_that_asks_the_same_is_named_beside_the_one_that_stands_first(world, boats):
    world.step("S1")
    world.read(boats)
    step = world.ref(boats, "step", "S1")
    card = cotton(world, boats, evidence=[step])
    world.clock.now += 60
    later = world.write(boats, "Cotton in brine", "Which cloth is bought", by="rs-dev-b", evidence=[step])
    (only,) = world.asks(boats)["questions"]
    assert (only["id"], only["also"]) == (later, [card]) and "newer" not in only
    world.opens(boats, card, 0)
    (only,) = world.asks(boats)["questions"]
    assert (only["id"], only["also"]) == (card, [later])
    assert only["newer"] == named((later, "step"))


def test_later_results_are_named_in_the_order_they_came(world, boats):
    cotton(world, boats)
    brine = world.write(boats, "Cotton in brine", None)
    clock = world.write(boats, "The pier clock", None)
    assert newer(world.asks(boats)) == named((brine, "session"), (clock, "session"))
    world.settles(boats, brine)
    assert newer(world.asks(boats)) == named((brine, "session"), (clock, "session")), "what was settled later was not said later"


def test_the_result_that_followed_the_question_is_named_when_the_same_session_went_on_to_other_work(world, boats):
    """The night of the rehearsal: seven turns of one session, and only the second is about what the first one asks."""
    card = cotton(world, boats)
    world.opens(boats, card, 0)
    world.reviews(boats, world.asks(boats)["rev"], 0)
    later = {}
    for title, changes in (
        ("Cotton in brine", None),
        ("Linen in brine", "Which cloth is bought"),
        ("Spare pump", "Whether the pump is kept"),
        ("Stencil", None),
        ("Inventory", None),
        ("Pier clock", None),
    ):
        world.clock.now += 60
        later[title] = world.write(boats, title, changes, outcome=f"{title}, done.")
    reply = world.asks(boats)
    assert reply["questions"][0]["id"] == card
    shown = [later[title] for title in ("Cotton in brine", "Linen in brine", "Spare pump", "Stencil", "Pier clock")]
    assert newer(reply) == named(*((ref, "session") for ref in shown), count=6)
    assert set(shown) <= {record["id"] for record in reply["records"]}


@pytest.mark.parametrize("past", [-1, 0, 1, 7])
def test_the_first_after_the_question_and_always_the_newest_are_named_and_all_are_counted(world, boats, past):
    cotton(world, boats)
    most = questions.MAP_NEWER_MAX
    later = [world.write(boats, f"Turn {number}", None) for number in range(most + past)]
    told = newer(world.asks(boats))
    shown = later if past <= 0 else [*later[: most - 1], later[-1]]
    assert told == named(*((ref, "session") for ref in shown), count=len(later))


def test_the_run_behind_each_result_that_is_named_is_read_again(world, boats):
    world.step("S1")
    world.read(boats)
    cotton(world, boats)
    world.write(boats, "Cotton in brine", None, evidence=[world.ref(boats, "step", "S1")])
    world.write(boats, "The pier clock", None)
    world.asks(boats)
    world.close("S1", MERGED)
    events = world.events()
    world.asks(boats)
    assert world.events() > events, "what the run of the first one led to since is there now"


def test_an_earlier_card_that_is_settled_later_is_not_newer(world, boats):
    before = world.write(boats, "Cotton was dyed", None)
    cotton(world, boats)
    world.settles(boats, before)
    assert newer(world.asks(boats)) is None


def test_a_later_result_that_was_taken_back_or_that_nobody_may_see_is_not_counted(world, boats):
    cotton(world, boats)
    gone = {"state": "missing", "reason": "removed"}
    world.write(boats, "On a file that went", None, evidence=[world.read_report(boats, "S1", coverage=gone)])
    asked = {**fact("How far?"), "kind": "decision", "actor": BRIDGE, "detail": None, "answer": None, "state": "withdrawn"}
    taken = world.map.store.append_event(boats, read("decision", asked)).item["id"]
    world.write(boats, "On a question that was taken back", None, evidence=[taken])
    assert newer(world.asks(boats)) is None

    world.step("S2")
    world.read(boats)
    hidden = world.write(boats, "Of the run", None, evidence=[world.ref(boats, "step", "S2")])
    assert newer(world.asks(boats)) == named((hidden, "session"))
    world.give_run_to(KITES)
    reply = world.asks(boats)
    assert newer(reply) is None and hidden not in json.dumps(reply)


def test_a_later_result_whose_words_were_removed_is_not_counted(world, boats):
    cotton(world, boats)
    file = source(boats, {"kind": "file", "path": "brine.txt"}, title="Notes")
    world.map.store.append_event(boats, read("source", file))
    world.write(boats, "Cotton in brine", None, evidence=[file["id"]])
    assert newer(world.asks(boats))["count"] == 1
    world.map.store.purge_quotes(boats, file["id"])
    assert newer(world.asks(boats)) is None


def test_the_past_has_only_what_had_come_by_then(world, boats):
    cotton(world, boats)
    then = int(world.clock.now)
    world.clock.now += 60
    first = world.write(boats, "Cotton in brine", None)
    world.clock.now += 60
    world.write(boats, "Cotton in mud", None)

    def at(known_at):
        view = world.map.store.read_as_of(boats, known_at=known_at)
        (only,) = questions.next_questions(view, world.map.index.sources_of(boats), None).shown
        return only.get("newer")

    assert at(then) is None
    assert at(then + 60) == named((first, "session"))
    assert at(None)["count"] == 2


def test_a_worker_hears_the_same_bytes_with_it_and_without_it(world, boats, monkeypatch):
    world.step("S1")
    world.read(boats)
    report = world.read_report(boats, "S1")
    cotton(world, boats, evidence=[report], scope=COLD)
    world.write(boats, "Cotton in brine", None, evidence=[report], scope=COLD)
    assert newer(world.asks(boats))["count"] == 1

    def near():
        return world.rack.call("POST", "/map", {"op": "near", "path": "src/fold.py"}, pane=PANE_OF["rs-dev-a"])[1]

    asked = []
    told = questions._Held.newer_than
    monkeypatch.setattr(questions._Held, "newer_than", lambda held, each: asked.append(told(held, each)) or {})
    without = near()
    monkeypatch.setattr(questions._Held, "newer_than", told)
    assert near() == without and b"newer" not in without
    assert all(each == {} for each in asked)


# ── Who may ask, and what was looked at ───────────────────────────────────────────────────────────────────────────


def test_it_is_the_operators_alone(world, boats):
    request = {"op": "next_questions", "project": boats}
    for headers, pane in ((PAGE, None), (OPERATOR, PANE_OF["rs-dev-a"]), ({}, PANE_OF["rs-dev-a"])):
        response, text = world.rack.call("POST", "/map", request, headers=headers, pane=pane)
        assert response.status == 403 and json.loads(text)["code"] == "not_operator"
    rev = world.asks(boats)["rev"]
    assert world.asks(boats, status=409, since=rev + 1)["code"] == "ahead"
    assert world.asks(boats, status=400, since=-1)["code"] == "invalid"


def test_a_run_that_is_another_projects_now_leaves_a_gap_and_none_of_its_questions(world, boats):
    world.step("S1")
    world.read(boats)
    world.write(boats, "Wax holds", "Which paper is bought", evidence=[world.ref(boats, "step", "S1")])
    assert len(world.asks(boats)["questions"]) == 1
    world.give_run_to(KITES)
    reply = world.asks(boats)
    assert reply["questions"] == [] and reply["gap"] and reply["left_out"] == []


def test_a_long_project_says_that_not_all_was_looked_at(world, boats, monkeypatch):
    for number in range(wire.MAP_PAGE_DEFAULT + 1):
        world.write(boats, f"Hull {number}", None)
    assert world.asks(boats)["gap"] is False
    monkeypatch.setattr(wire, "MAP_SEARCH_LOOK_MAX", wire.MAP_PAGE_DEFAULT)
    assert world.asks(boats)["gap"] is True


def test_a_caller_with_no_focus_learns_of_none(world, boats):
    world.opens(boats, world.run_ref(boats), 0)
    world.keep(boats, "Would wax help?", test="Wax one of two boats")
    found = questions.next_questions(world.map.store.read_as_of(boats), world.map.index.sources_of(boats), None)
    assert [each["order"]["near"] for each in found.shown] == ["unknown"]


def test_a_store_with_no_room_refuses_as_the_map_does(world, boats, monkeypatch):
    world.step("S1")
    world.read(boats)
    world.write(boats, "Wax holds", "Which paper is bought", evidence=[world.ref(boats, "step", "S1")])
    world.close("S1")
    monkeypatch.setattr("tldrack.project_map.store.MAP_EVENTS_MAX", 0)
    assert world.asks(boats, status=507)["code"] == "full"
