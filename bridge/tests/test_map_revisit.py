"""Which closed branch is worth another look (`project_map/revisit.py`, `revisit_routes.py`, and its place in `question_routes.py`).

The project is the one of `test_map_coverage.py`: a goal of six cases about finished turns, with a decision and two ideas that were closed
for it. The exchange that the browser reads too is what that comes to. The questions are asked on a real rack over HTTP. Every name is
invented."""

import copy
import json
from pathlib import Path

import pytest
from test_map_coverage import BUSY, QUEUED, QUIET, Desk as CaseDesk
from test_map_coverage import no_runs as _no_runs  # noqa: F401  (a fixture)
from test_map_direction import day
from test_map_features import PAGE
from test_map_goals import case, says
from test_map_questions import Rack as Questions, left_out
from test_map_routes import OPERATOR
from test_map_store import BRIDGE, OPERATOR as THE_OPERATOR, SCOPE, edge, idea, read
from test_memory_routes import PANE_OF

from tldrack.project_map import digest, question_routes, questions, revisit, revisit_routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.digest import DigestSlots
from tldrack.project_map.store import MapEvent

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-revisit.json"
HEAD, LATER = "a" * 40, "d" * 40


def fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def scope(conditions="busy, 3D off", revision=HEAD, paths=()):
    return {"paths": list(paths), "revision": revision, "conditions": conditions}


def check_reply(op, status, reply):
    return revisit_routes.OPS[op].check(reply) if status == 200 else wire.check_error_reply(reply)


# ── A project by hand ─────────────────────────────────────────────────────────────────────────────────────────────


class Desk(CaseDesk):
    """A project whose goal names a decision, made a day before anything was measured."""

    def __init__(self, root, monkeypatch):
        super().__init__(root, monkeypatch)
        self.chosen = self.decides("Poll for the end of a turn?", self.tick(), answer="Yes, each second")
        self.goal = self.revise(self.goal, decisions=[self.chosen])
        self.tick()

    def tick(self, by=60):
        self.now += by
        return int(self.now)

    def ask(self, asked, *, status=200, caller=PAGE):
        if asked["op"] not in revisit_routes.OPS:
            return super().ask(asked, status=status, caller=caller)
        answered, reply = self.asks.answer(asked, lambda: caller)
        assert answered == status, reply
        check_reply(asked["op"], status, copy.deepcopy(reply))
        return json.loads(json.dumps(reply))

    def act(self, op, **more):
        """An op that has no check of its own here."""
        status, reply = self.asks.answer({"op": op, "project": self.boats, **more}, lambda: Caller(not_operator=None, page=True))
        assert status == 200, reply
        return reply

    def closes(self, title, state="parked", reason="Polling is enough", goal=True, **more):
        """An idea that the operator closed, linked to the goal before that."""
        said = idea(title, **more)
        kept = self.kept.append_event(self.boats, MapEvent("idea", said, THE_OPERATOR, press=self.named(), asked=title)).item
        if goal:
            self.links(kept)
        return self.decide(kept["id"], state=state, reason=reason)

    def named(self):
        return f"press-hand-{next(self.pressed):04}"

    def links(self, kept, goal=None):
        goal = goal or self.goal
        of = {"idea": kept["id"], "if_rev": kept["rev"], "goal": goal["id"], "goal_rev": goal["rev"]}
        self.act("link_idea", press=self.named(), **of)

    def decide(self, ref, **said):
        self.tick()
        changes = {"subject": ref, "if_rev": self.record(ref)["rev"], "press": self.named(), "asked": said}
        event = MapEvent("idea", lambda now: {**now, **said}, THE_OPERATOR, **changes)
        kept = self.kept.append_event(self.boats, event).item
        self.tick()
        return kept["id"]

    def edge(self, relation, start, end, **more):
        return self.kept.append_event(self.boats, read("edge", edge(relation, start, end, **more))).item["id"]

    def trace(self, step="S1", title="A trace of a busy session", *, conditions="busy, 3D off", revision=HEAD, **more):
        where = scope(conditions, revision) if conditions or revision else None
        return self.report(step, title, at=day(70), scope=where, outcome=more.pop("outcome", "One took 6 seconds."), **more)

    def against(self, number, ref, **more):
        self.tick()
        return self.read(number, ref, "contradicts", more.pop("reason", "One took 6 seconds."), **more)

    def revisits(self, **more):
        return self.ask({"op": "revisits", "project": self.boats}, **more)

    def notices(self):
        return [each for each in self.revisits()["notices"] if not each["dismissed"]]

    def one(self):
        (notice,) = self.notices()
        return notice

    def dismiss(self, notice, dismissed=True, *, press=None, status=200, **more):
        said = {"branch": notice["branch"]["id"], "key": notice["key"], "dismissed": dismissed, **more}
        press = press or f"press-{next(self.pressed):04}"
        return self.ask({"op": "dismiss_revisit", "press": press, "project": self.boats, **said}, status=status)

    def record(self, ref):
        return self.kept.read_as_of(self.boats).items([ref])[ref]


@pytest.fixture
def desk(tmp_path, monkeypatch, _no_runs):  # noqa: F811
    return Desk(tmp_path, monkeypatch)


# ── The exchange ──────────────────────────────────────────────────────────────────────────────────────────────────


def exchange_of(desk):
    """Every step of the fixture, as a store answers it now."""
    of, steps = {"project": desk.boats}, []

    def step(note, asked, status=200):
        reply = desk.ask(asked, status=status)
        steps.append({"note": note, "request": asked, "status": status, "reply": reply})
        return reply

    def press(notice, name, dismissed=True, key=None):
        said = {"branch": notice["branch"]["id"], "key": key or notice["key"], "dismissed": dismissed}
        return {"op": "dismiss_revisit", "press": name, **of, **said}

    step("Nothing came against a decision", {"op": "revisits", **of})
    parked = desk.closes("Would a push notice be quicker?", revisit="When an ending is late", test="Push ten endings")
    trace = desk.trace()
    desk.against(BUSY, trace, conditions="busy, 3D off")
    desk.tick()
    bug = desk.finding("An ending was lost while input was queued", at=day(91))
    desk.against(QUEUED, bug, reason="It never came.")
    desk.edge("contradicts", trace, desk.chosen, reason="Polling missed one")
    both = step("One decision and one parked idea", {"op": "revisits", **of})
    step("The first is dismissed", press(both["notices"][0], "press-0201"))
    step("The same press again", press(both["notices"][0], "press-0201"))
    step("It is last now, and not gone", {"op": "revisits", **of})
    step("Evidence that nobody saw", press(both["notices"][1], "press-0202", key="sha256:" + "0" * 64), 422)
    step("It is brought back", press(both["notices"][0], "press-0203", False))
    step("Nothing of that name", {**press(both["notices"][0], "press-0204"), "branch": "idea-" + "f" * 12}, 422)
    desk.switch_off("finding")
    step("A source of it is switched off", {"op": "revisits", **of})
    assert desk.record(parked)["state"] == "parked"
    return steps


def test_the_exchange_is_what_a_store_answers(desk):
    assert exchange_of(desk) == fixture()["exchange"]


def test_reads_the_exchange():
    for step in fixture()["exchange"]:
        assert revisit_routes.check_revisit_request(copy.deepcopy(step["request"])) == step["request"]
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
        return revisit_routes.check_revisit_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


def test_refuses_where_the_browser_does():
    for each in fixture()["refused"]:
        with pytest.raises(wire.MapInvalid) as refused:
            checked(each)
        assert refused.value.at == each["refused_at"], each["why"]


# ── When there is one ─────────────────────────────────────────────────────────────────────────────────────────────


def test_a_quiet_project_has_none_and_nothing_of_it_is_opened_for_that(desk, monkeypatch):
    assert desk.revisits()["notices"] == []
    desk.revise(desk.goal, decisions=[])
    monkeypatch.setattr(revisit, "board_of", lambda *_: pytest.fail("no goal names a closed branch"))
    reply = desk.revisits()
    assert (reply["notices"], reply["more"], reply["unavailable"]) == ([], 0, 0)


def test_one_changed_premise_is_one_explained_invitation_and_nothing_else_changes(desk):
    desk.decide(desk.closes("Is a push quicker?"), reason="It needs a daemon")
    before = desk.record(desk.chosen)
    trace = desk.trace()
    assert desk.notices() == [], "a record that nobody read against a case is no evidence"
    desk.edge("contradicts", trace, desk.chosen, reason="Polling missed one")
    desk.against(BUSY, trace, conditions="busy, 3D off")
    notice = desk.one()
    branch, (fact,) = notice["branch"], notice["facts"]
    assert (branch["id"], branch["state"], branch["answer"]) == (desk.chosen, "answered", "Yes, each second")
    assert (fact["ref"], fact["said"], fact["conditions"], fact["revision"]) == (
        trace,
        "One took 6 seconds.",
        "busy, 3D off",
        HEAD,
    )
    assert notice["missing"][0]["title"] == desk.goal["cases"][BUSY]["title"]
    assert [each["state"] for each in notice["missing"]] == ["contradicted", *["unmeasured"] * 4]
    assert notice["check"] == {"kind": "repeat", "text": "busy, 3D off", "ref": trace} and notice["turn"] == "replace"
    assert [each["title"] for each in notice["also"]] == ["Is a push quicker?"]
    assert desk.record(desk.chosen) == before and desk.record(notice["also"][0]["id"])["reason"] == "It needs a daemon"


def test_the_same_result_by_several_ways_is_one_fact(desk):
    trace = desk.trace()
    desk.against(BUSY, trace)
    desk.against(QUEUED, trace)
    desk.edge("contradicts", trace, desk.chosen)
    (fact,) = desk.one()["facts"]
    assert sorted(path["by"] for path in fact["paths"]) == ["case", "case", "link"] and fact["repeats"] == 0


def test_a_test_that_was_run_twice_is_one_fact_and_another_test_is_another(desk):
    desk.against(BUSY, desk.trace())
    desk.against(BUSY, desk.trace("S2", "The same trace again", outcome="One took 7 seconds."))
    (fact,) = desk.one()["facts"]
    assert fact["repeats"] == 1
    desk.against(BUSY, desk.trace("S3", "With a slow disk", conditions="busy, slow disk"))
    assert [each["repeats"] for each in desk.one()["facts"]] == [0, 1]


def test_two_results_that_do_not_say_where_they_hold_are_never_taken_for_one(desk):
    for step in ("S1", "S2"):
        desk.against(BUSY, desk.trace(step, "A trace", conditions=None, revision=None))
    assert len(desk.one()["facts"]) == 2


def test_what_the_operator_knew_is_no_change(desk):
    trace = desk.trace()
    desk.against(BUSY, trace)
    later = desk.closes("Is a push quicker?", state="declined")
    assert desk.one()["branch"]["id"] == desk.chosen and later not in json.dumps(desk.one()), "it was declined with that known"
    desk.against(QUEUED, trace)
    assert later not in json.dumps(desk.one()), "another way to the same result is no news"


def test_a_decision_that_the_map_read_late_is_of_when_it_was_made(desk):
    made = desk.tick()
    desk.tick()
    desk.against(BUSY, desk.trace())
    desk.tick()
    late = desk.decides("Keep one timer for all?", made, answer="Yes")
    desk.goal = desk.revise(desk.goal, decisions=[late])
    assert desk.one()["branch"]["id"] == late


def test_what_a_branch_rests_on_already_is_not_against_it(desk):
    trace = desk.trace()
    desk.closes("Is a push quicker?", state="settled", scope=SCOPE, evidence=[trace])
    desk.goal = desk.revise(desk.goal, decisions=[])
    desk.against(BUSY, trace)
    assert desk.notices() == []


def test_evidence_that_the_branch_rests_on_is_nearer_than_a_shared_goal(desk):
    good = desk.trace("S1", "Ten endings", conditions="quiet, 3D off")
    desk.read(QUIET, good, "supports")
    settled = desk.closes("Is polling enough?", state="settled", scope=SCOPE, evidence=[good])
    desk.closes("Is a push quicker?")
    desk.against(QUIET, desk.trace("S2", "One more", conditions="quiet, cold start"))
    notice = desk.one()
    assert (notice["branch"]["id"], notice["order"]["relevance"]) == (settled, "evidence")
    other = desk.trace("S3", "Against the run itself", conditions="quiet, on battery")
    desk.tick()
    desk.edge("contradicts", other, good, reason="It does not repeat")
    assert {path["by"] for fact in desk.one()["facts"] for path in fact["paths"]} == {"case", "evidence"}


def test_two_branches_with_their_own_contrary_result_are_two_invitations(desk):
    parked = desk.closes("Is a push quicker?")
    desk.tick()
    for step, branch in (("S1", desk.chosen), ("S2", parked)):
        desk.edge("contradicts", desk.trace(step, f"Trace {step}", conditions=f"busy {step}"), branch)
    assert {each["branch"]["id"]: [fact["title"] for fact in each["facts"]] for each in desk.notices()} == {
        desk.chosen: ["Trace S1"],
        parked: ["Trace S2"],
    }


# ── What is no reason ─────────────────────────────────────────────────────────────────────────────────────────────


def test_what_sessions_suggest_however_often_is_no_reason(desk):
    trace = desk.trace()
    for _ in range(3):
        desk.edge("contradicts", trace, desk.chosen, standing="suggested", basis="proposed")
    assert desk.notices() == []


def test_support_that_a_changed_head_made_stale_is_missing_proof_and_no_reason_alone(desk):
    good = desk.trace("S1", "Ten endings", conditions="quiet, 3D off")
    desk.read(QUIET, good, "supports")
    desk.change(good, standing="stale")
    assert desk.states()[QUIET] == "unmeasured" and desk.notices() == []
    desk.against(BUSY, desk.trace("S2"))
    quiet = next(each for each in desk.one()["missing"] if each["case"] == desk.goal["cases"][QUIET]["id"])
    assert (quiet["state"], quiet["stale"]) == ("unmeasured", 1)


def test_a_case_that_its_goal_leaves_out_is_no_reason(desk):
    desk.against(5, desk.trace())
    assert desk.notices() == []


def test_a_goal_that_is_not_active_asks_for_nothing(desk):
    desk.against(BUSY, desk.trace())
    assert desk.notices()
    for state in ("parked", "draft", "ended"):
        desk.goal = desk.revise(desk.goal, state=state, reason="Not now")
        assert desk.revisits()["notices"] == []
    desk.goal = desk.revise(desk.goal, state="active")
    assert desk.one()["branch"]["id"] == desk.chosen


def test_an_idea_follows_its_goal_into_the_parts_of_a_split(desk):
    parked = desk.closes("Is a push quicker?")
    desk.goal = desk.revise(desk.goal, decisions=[])
    desk.against(BUSY, desk.trace())
    cases = [{**each} for each in desk.goal["cases"]]
    left = {"exclusions": desk.goal["exclusions"], "features": desk.goal["features"]}
    desk.split(desk.goal, says("Quiet", *cases[:2]), says("Busy", *cases[2:], **left))
    notice = desk.one()
    assert notice["branch"]["id"] == parked and {goal["title"] for goal in notice["goals"]} == {"Quiet", "Busy"}


def test_what_cannot_be_read_now_is_counted_and_says_nothing(desk):
    bug = desk.finding("An ending was lost", at=day(80))
    desk.against(QUEUED, bug, reason="It never came.")
    assert desk.one()["facts"][0]["title"] == "An ending was lost"
    desk.switch_off("finding")
    reply = desk.revisits()
    assert (reply["notices"], reply["unavailable"]) == ([], 1) and bug not in json.dumps(reply)
    desk.against(BUSY, desk.trace())
    assert [fact["kind"] for fact in desk.one()["facts"]] == ["result"] and desk.revisits()["unavailable"] == 1


def test_a_link_whose_source_was_revoked_is_not_evidence(desk):
    trace = desk.trace()
    desk.edge("contradicts", trace, desk.chosen)
    assert desk.notices()
    desk.switch_off("report")
    reply = desk.revisits()
    assert (reply["notices"], reply["unavailable"]) == ([], 1)


def test_what_was_replaced_is_neither_a_branch_nor_against_one(desk):
    trace = desk.trace()
    desk.edge("contradicts", trace, desk.chosen)
    assert desk.notices()
    desk.edge("replaces", desk.trace("S2", "After the fix", outcome="Each came in time."), trace)
    assert desk.notices() == [], "a link from what another result replaced"
    desk.edge("contradicts", desk.trace("S3", "With a slow disk", conditions="busy, slow disk"), desk.chosen)
    assert desk.notices()
    desk.edge("replaces", desk.decides("Push each ending?", desk.tick()), desk.chosen)
    assert desk.notices() == [], "another decision took its place"


def test_a_link_from_a_result_that_does_not_say_where_it_holds_is_none(desk):
    desk.edge("contradicts", desk.trace(conditions=None, revision=None), desk.chosen)
    assert desk.notices() == []


# ── A head that moves, and what the operator does about it ────────────────────────────────────────────────────────


def test_a_contradiction_that_went_stale_still_stands_and_asks_to_be_read_again(desk):
    trace = desk.trace()
    desk.against(BUSY, trace)
    key = desk.one()["key"]
    desk.change(trace, standing="stale")
    notice = desk.one()
    assert notice["key"] == key and notice["facts"][0]["stale"] == ["record"]
    assert (notice["order"]["fresh"], notice["order"]["cost"], notice["check"]["kind"]) == ("stale", "read", "compare")


def test_a_head_that_moves_and_comes_back_says_nothing_twice(desk):
    trace = desk.trace()
    desk.against(BUSY, trace)
    desk.dismiss(desk.one())
    for standing in ("stale", "current"):
        desk.change(trace, standing=standing)
        assert desk.notices() == []
    fixed = desk.trace("S2", "After the revert", outcome="Each came in time.")
    desk.edge("replaces", fixed, trace)
    desk.read(BUSY, fixed, "supports")
    assert desk.notices() == [] and desk.states()[BUSY] == "contradicted", "only the operator takes it back"


def test_a_revert_leaves_the_invitation_until_the_operator_reads_it_again(desk):
    trace = desk.trace()
    first = desk.against(BUSY, trace)
    fixed = desk.trace("S2", "After the revert", outcome="Each came in time.")
    desk.edge("replaces", fixed, trace)
    assert desk.one()["facts"][0]["stale"] == ["replaced"]
    desk.read(BUSY, trace, "elsewhere", "It was of what was reverted.", if_read=first["rev"])
    assert desk.notices() == []


def test_the_operators_own_reading_at_another_revision_is_new(desk):
    trace = desk.trace()
    first = desk.against(BUSY, trace)
    desk.dismiss(desk.one())
    again = desk.against(BUSY, trace, reason="In other words.", if_read=first["rev"])
    assert desk.notices() == [], "the same reading in other words"
    event = MapEvent("result", lambda now: {**now, "scope": scope(revision=LATER)}, BRIDGE, subject=trace)
    desk.kept.append_event(desk.boats, event)
    assert desk.notices() == [], "a source that changed is no reading"
    desk.against(BUSY, trace, reason="It still is.", if_read=again["rev"])
    assert desk.one()["facts"][0]["revision"] == LATER


def test_a_dismissal_covers_what_was_seen_and_a_different_test_asks_again(desk):
    parked, trace = desk.closes("Is a push quicker?"), desk.trace()
    desk.against(BUSY, trace)
    notice = desk.one()
    assert {notice["branch"]["id"], notice["also"][0]["id"]} == {desk.chosen, parked}
    desk.dismiss(notice)
    desk.against(QUEUED, trace)
    desk.against(BUSY, desk.trace("S2", "The same test again"))
    told = desk.trace("S3", "As the trace said", conditions=None, revision=None)
    card = MapEvent("result", lambda now: {**now, "evidence": [*now["evidence"], trace]}, BRIDGE, subject=told)
    desk.kept.append_event(desk.boats, card)
    desk.against(BUSY, told)
    assert desk.notices() == [], "another way, the same test again, and a card that retells it"
    desk.against(BUSY, desk.trace("S4", "With a slow disk", conditions="busy, slow disk"))
    notice = desk.one()
    assert [(fact["title"], fact["known"]) for fact in notice["facts"]] == [
        ("With a slow disk", False),
        ("As the trace said", True),
    ]
    assert notice["facts"][1]["repeats"] == 2


def test_a_dismissed_one_is_last_and_comes_back_when_it_is_asked_back(desk):
    desk.against(BUSY, desk.trace())
    notice = desk.one()
    receipt = desk.dismiss(notice, press="press-gone")
    assert desk.dismiss(notice, press="press-gone") == {**receipt, "replayed": True}
    assert desk.dismiss(notice)["replayed"]
    (gone,) = desk.revisits()["notices"]
    assert gone["dismissed"] and gone["key"] == notice["key"]
    assert not desk.dismiss(gone, False)["replayed"] and desk.one() == notice
    assert desk.dismiss(notice, False, status=422)["code"] == "bad_transition"


def test_a_dismissal_names_the_evidence_that_was_seen(desk):
    desk.against(BUSY, desk.trace())
    seen = desk.one()
    desk.against(BUSY, desk.trace("S2", "With a slow disk", conditions="busy, slow disk"))
    assert desk.dismiss(seen, status=422)["code"] == "bad_transition"
    assert desk.dismiss({**seen, "branch": {"id": "idea-" + "0" * 12}}, status=422)["code"] == "unknown_ref"
    assert len(desk.one()["facts"]) == 2


def test_the_number_of_dismissals_has_an_end(desk, monkeypatch):
    desk.against(BUSY, desk.trace())
    monkeypatch.setattr(revisit, "MAP_REVISIT_CHANGES_MAX", 0)
    assert desk.dismiss(desk.one(), status=507)["code"] == "full"


def test_a_branch_that_was_decided_anew_spends_the_fact_for_the_others_too(desk):
    parked = desk.closes("Is a push quicker?")
    desk.against(BUSY, desk.trace())
    assert desk.one()["branch"]["id"] == parked, "of two at the same distance, the one that was closed last"
    desk.decide(parked, state="open", reason=None)
    assert desk.notices() == []
    desk.decide(parked, state="parked", reason="Still enough")
    assert desk.notices() == []
    desk.against(BUSY, desk.trace("S2", "With a slow disk", conditions="busy, slow disk"))
    assert desk.one()["branch"] == {**desk.one()["branch"], "id": parked, "reason": "Still enough"}


def test_an_edit_of_a_branch_is_no_decision_about_it(desk):
    parked = desk.closes("Is a push quicker?")
    desk.against(BUSY, desk.trace())
    desk.decide(parked, title="Would a push be quicker?")
    assert desk.one()["branch"]["title"] == "Would a push be quicker?"


# ── The order, and the check ──────────────────────────────────────────────────────────────────────────────────────


def test_the_nearest_comes_first_then_what_is_fresh(desk):
    parked = desk.closes("Is a push quicker?")
    stale = desk.trace("S1", "A stale one", conditions="busy one")
    desk.edge("contradicts", stale, desk.chosen)
    desk.change(stale, standing="stale")
    desk.edge("contradicts", desk.trace("S2", "A fresh one", conditions="busy two"), parked)
    notices = desk.notices()
    assert [each["branch"]["id"] for each in notices] == [parked, desk.chosen]
    assert [each["order"]["fresh"] for each in notices] == ["fresh", "stale"]


def test_a_check_is_in_somebodys_words_or_says_that_nobody_wrote_one(desk):
    desk.goal = desk.revise(desk.goal, cases=[case(7, "It is quick")], exclusions=[], decisions=[])
    desk.closes("Is a push quicker?", test="Push ten endings")
    bug = desk.finding("It is slow", at=day(80))
    desk.tick()
    desk.against(0, bug)
    notice = desk.one()
    assert notice["check"] == {"kind": "test", "text": "Push ten endings", "ref": notice["branch"]["id"]}
    desk.decide(notice["branch"]["id"], test=None)
    assert desk.one()["check"] == {"kind": "weakest", "text": "It is quick", "ref": bug}
    assert desk.one()["order"]["cost"] == "unknown"


@pytest.mark.parametrize("op", sorted(revisit_routes.OPS))
def test_no_session_is_told_whatever_it_carries(desk, op):
    asked = {"op": op, "project": desk.boats}
    if op == "dismiss_revisit":
        asked |= {"press": "press-0001", "branch": desk.chosen, "key": "sha256:" + "0" * 64, "dismissed": True}
    for caller in (Caller(not_operator="no secret", page=True), Caller(not_operator=None, page=False, pane="%1")):
        assert desk.ask(asked, caller=caller, status=403)["code"] == "not_operator"


# ── Beside the other questions, on a rack ─────────────────────────────────────────────────────────────────────────


class Rack(Questions):
    """A rack where a parked idea and a settled one have an active goal."""

    def map_op(self, op, *, status=200, **more):
        response, text = self.rack.call("POST", "/map", {"op": op, "project": self.project, **more}, headers=OPERATOR)
        assert response.status == status, text
        return json.loads(text)

    def begin(self):
        self.project = self.enroll()["id"]
        self.read(self.project)
        said = says("Dry boats", case(1, "A boat stays dry", "in rain"))
        named = {"press": "press-goal-1", "state": "active", "reason": None, "says": said}
        self.goal = self.map_op("create_goal", **named)["goals"][0]
        self.parked = self.closed("Would wax help?", state="parked", reason="It costs an hour a boat")
        self.clock.now += 60
        return self.project

    def closed(self, title, **more):
        ref = self.keep(self.project, title, **more)
        rev = self.map.store.read_as_of(self.project).items([ref])[ref]["rev"]
        of = {"idea": ref, "if_rev": rev, "goal": self.goal["id"], "goal_rev": self.goal["rev"]}
        self.map_op("link_idea", press=f"press-link-{rev}", **of)
        return ref

    def wet(self, title, old, conditions):
        self.clock.now += 60
        return self.contradicts(self.project, title, old, scope={"paths": [], "revision": HEAD, "conditions": conditions})

    def invited(self, **more):
        reply = self.asks(self.project, revisits=True, **more)
        return [each for each in reply["questions"] if each["kind"] == "revisit"], reply

    def dismiss(self, notice, press="press-gone"):
        named = {"branch": notice["branch"]["id"], "key": notice["key"], "dismissed": True}
        return self.map_op("dismiss_revisit", press=press, **named)


@pytest.fixture
def world(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    built.begin()
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


def test_the_recap_asks_about_one_decision_once_with_its_notice(world):
    rain = world.wet("Wax keeps rain out", world.parked, "in rain")
    before = world.asks(world.project)
    assert [each["kind"] for each in before["questions"]] == ["contrary"] and "revisits" not in before
    (asked,), reply = world.invited()
    assert len(reply["questions"]) == 1, "the contrary result asks nothing beside it"
    (notice,) = reply["revisits"]["notices"]
    assert asked["id"] == asked["at_stake"]["ref"] == notice["branch"]["id"] == world.parked
    assert notice["branch"]["reason"] == "It costs an hour a boat" and rain in asked["evidence"]
    assert (asked["check"]["kind"], asked["check"]["text"], asked["outcomes"][0]["leads_to"]) == ("repeat", "in rain", "reopen")
    assert left_out(reply) == {} and notice["shown_on"] is not None
    assert world.asks(world.project) == before, "a caller that does not ask for it has what it had"


def test_a_project_where_nothing_changed_has_no_question_of_it(world):
    asked, reply = world.invited()
    assert asked == [] and reply["revisits"] == {"notices": [], "more": 0, "dismissed": 0, "unavailable": 0}


def test_one_that_was_dismissed_is_not_asked_again_as_a_contrary_result(world):
    world.wet("Wax keeps rain out", world.parked, "in rain")
    _asked, reply = world.invited()
    world.dismiss(reply["revisits"]["notices"][0])
    asked, reply = world.invited()
    assert asked == [] and reply["questions"] == [] and reply["revisits"]["dismissed"] == 1
    world.wet("Wax keeps snow out", world.parked, "in snow")
    (_asked,), reply = world.invited()
    facts = reply["revisits"]["notices"][0]["facts"]
    assert [(fact["title"], fact["known"]) for fact in facts] == [("Wax keeps snow out", False), ("Wax keeps rain out", True)]


def test_a_cue_takes_one_slot_of_the_day_that_the_digest_has_too(world):
    slots = DigestSlots(world.map.store)
    slots.set_limit(1)
    settled = world.closed("Would glue help?", state="settled", scope=SCOPE, reason="It was dry")
    world.wet("Wax keeps rain out", world.parked, "in rain")
    world.wet("Glue melts", settled, "in the sun")
    asked, reply = world.invited()
    assert len(asked) == 1 and reply["revisits"]["more"] == 1
    day = digest.local_day(world.clock.now)
    assert slots.room(world.project, day) == (0, {asked[0]["id"]})
    assert world.invited()[0] == asked, "it keeps its slot when it is read again"
    world.clock.now += 24 * 60 * 60
    later, reply = world.invited()
    assert len(later) == 1 and later[0]["id"] != asked[0]["id"], "the other one is new, and the first had its day"
    world.clock.now += 24 * 60 * 60
    assert world.invited()[0] == [] and len(world.map_op("revisits")["notices"]) == 2


def test_with_no_slot_there_is_no_cue_and_the_list_still_has_it(world):
    DigestSlots(world.map.store).set_limit(0)
    world.wet("Wax keeps rain out", world.parked, "in rain")
    asked, reply = world.invited()
    assert asked == [] and reply["revisits"]["more"] == 1
    assert world.map_op("revisits")["notices"][0]["shown_on"] is None


def test_the_last_slot_that_another_tab_took_is_not_taken_twice(world, monkeypatch):
    world.wet("Wax keeps rain out", world.parked, "in rain")
    monkeypatch.setattr(DigestSlots, "take", lambda *_args: False)
    asked, reply = world.invited()
    assert asked == [] and [each["kind"] for each in reply["questions"]] == ["contrary"]


def test_a_day_with_no_slot_left_gives_none_and_a_branch_has_one_for_all_its_evidence(world):
    slots, at = DigestSlots(world.map.store), int(world.clock.now)
    slots.set_limit(1)
    assert slots.take(world.project, "2030-01-01", at, world.parked, ["one", "two"])
    assert slots.take(world.project, "2030-01-01", at, world.parked, ["three"]), "it has its slot already"
    assert not slots.take(world.project, "2030-01-01", at, "idea-" + "f" * 12, ["four"])
    assert not slots.take(world.project, "2030-01-02", at, world.parked, ["one"]), "it was shown on a day before"
    assert slots.days_of(world.project) == dict.fromkeys(["one", "two", "three"], "2030-01-01")


def test_an_invitation_about_what_is_not_in_the_view_asks_nothing(world):
    world.wet("Wax keeps rain out", world.parked, "in rain")
    (notice,) = world.map_op("revisits")["notices"]
    gone = {**notice, "branch": {**notice["branch"], "id": "idea-" + "f" * 12}}
    view = world.map.store.read_as_of(world.project)
    assert questions.next_questions(view, (), None, questions.Invited([notice])).shown
    found = questions.next_questions(view, (), None, questions.Invited([gone], {(world.parked, notice["facts"][0]["ref"])}))
    assert found.shown == []


def test_a_worker_is_told_nothing_and_the_digest_shows_no_branch(world):
    world.wet("Wax keeps rain out", world.parked, "in rain")
    assert world.invited()[0]
    for request in ({"op": "revisits"}, {"op": "next_questions", "revisits": True}):
        sent = {**request, "project": world.project}
        response, _text = world.rack.call("POST", "/map", sent, pane=PANE_OF["rs-dev-a"])
        assert response.status == 403
    shown = world.map_op("digest")["entries"]
    assert world.parked not in {entry["card"]["id"] for entry in shown}


def test_a_question_and_its_notice_come_together(world):
    world.wet("Wax keeps rain out", world.parked, "in rain")
    _asked, reply = world.invited()
    for changed in ({**reply, "revisits": {**reply["revisits"], "notices": []}}, {**reply, "questions": []}):
        with pytest.raises(wire.MapInvalid) as refused:
            question_routes.check_questions_reply(copy.deepcopy(changed))
        assert refused.value.at == "reply.revisits"
