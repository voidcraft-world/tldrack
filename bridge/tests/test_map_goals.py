"""The goals of a project (`project_map/goals.py`, `goal_routes.py`).

The exchange that the browser reads too is what a store here answers, step by step. `World` is `test_map_store.py`'s. Who may ask, and
that nobody else can tell, is proved over real HTTP on `test_map_routes.py`'s rack. Every name is invented."""

import copy
import itertools
import json
from pathlib import Path

import pytest
from test_map_routes import KITES, OPERATOR, PAGE
from test_map_routes import World as Rack
from test_map_run_sources import plan_with
from test_map_store import BRIDGE, World, fact, idea, make_repository, pin, read, refusal, result
from test_memory_routes import PANE_OF

from tldrack.project_map import goal_routes, goals, routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.features import FeatureRules, commit_rules, rules_of
from tldrack.project_map.goals import Goals
from tldrack.project_map.ops import MapRack
from tldrack.project_map.store import OWN_KINDS, MapEvent

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-goals.json"
FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
EXCHANGE = {step["note"]: step for step in FIXTURE["exchange"]}
OPERATORS_PAGE = Caller(not_operator=None, page=True)
PLAN, THEIR_PLAN = "0123456789abcdef", "fedcba9876543210"


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


def check_reply(op, status, reply):
    return goal_routes.OPS[op].check(reply) if status == 200 else goal_routes.check_goals_error(reply)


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
    if case["of"] == "request":
        return goal_routes.check_goal_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


@pytest.mark.parametrize("step", FIXTURE["exchange"], ids=lambda step: step["note"])
def test_reads_the_exchange(step):
    asked = goal_routes.check_goal_request(copy.deepcopy(step["request"]))
    assert asked == ({"limit": 25, **step["request"]} if step["request"]["op"] == "goal_history" else step["request"])
    assert check_reply(step["request"]["op"], step["status"], copy.deepcopy(step["reply"])) == step["reply"]
    assert step["status"] == (200 if "code" not in step["reply"] else wire.MAP_REFUSALS[step["reply"]["code"]])


@pytest.mark.parametrize("case", FIXTURE["accepted"], ids=lambda case: case["why"])
def test_accepts(case):
    assert checked(case)


@pytest.mark.parametrize("case", FIXTURE["refused"], ids=lambda case: case["why"])
def test_refuses_at_the_same_place(case):
    with pytest.raises(wire.MapInvalid) as refused:
        checked(case)
    assert refused.value.at == case["refused_at"]


# ── A store ───────────────────────────────────────────────────────────────────────────────────────────────────────


class Plans:
    """The mirror of plans, as far as a link asks it. It can only be read."""

    def __init__(self):
        self.held = {}

    def get(self, key):
        return copy.deepcopy(self.held.get(key))


class Shop(World):
    """Two projects whose ids and clock are the same every time, asked as the operator's page does."""

    def __init__(self, root):
        super().__init__(root)
        self.now = 1000.0
        self.plans = Plans()
        made = itertools.count(1)
        ids = {"prj": iter(["prj-0a0a0a0a0a0a", "prj-0b0b0b0b0b0b"])}
        self.kept = self.store(new_id=lambda kind: next(ids[kind]) if kind in ids else f"{kind}-{next(made):012x}")
        self.open()
        self.pressed = itertools.count(1)
        self.boats, self.kites = self.enroll("boats", "Paper boats", PLAN), self.enroll("kites", "Kite shop", THEIR_PLAN)

    def open(self):
        self.asks = routes.MapRoutes(MapRack(self.kept, None, self.plans, lambda: True), log=lambda _line: None)

    def enroll(self, name, label, plan):
        home = self.serve(make_repository(self.root / name))
        self.plans.held[plan] = {"directory": str(home), "plan": {"steps": [{"id": "1.1"}, {"id": "1.2"}]}}
        return self.kept.enroll_project(str(home), label).id

    def feature(self, name, project=None):
        """One more feature, accepted. Its id."""
        project = project or self.boats
        now, _latest = rules_of(self.kept, project)
        rules = FeatureRules(features=(*now.features, {"id": "new-1", "name": name, "globs": []}))
        kept, _ = commit_rules(self.kept, project, rules, if_version=now.version, press=f"press-{name}-1", asked=name)
        return kept.features[-1]["id"]

    def decides(self, title, at, project=None, **more):
        """A decision of the operator at `at`, that the map reads only now. Its id."""
        said = {"kind": "decision", "actor": {"kind": "operator"}, "state": "answered", "detail": None, "answer": "Yes"}
        said = {**fact(title, effective_at=at), **said, **more}
        return self.kept.append_event(project or self.boats, read("decision", said)).item["id"]

    def ask(self, asked, *, status=200, caller=OPERATORS_PAGE):
        answered, reply = self.asks.answer(asked, lambda: caller)
        assert answered == status, reply
        check_reply(asked["op"], status, copy.deepcopy(reply))
        return json.loads(json.dumps(reply))

    def press(self, op, *, project=None, press=None, status=200, **more):
        asked = {"op": op, "press": press or f"press-{next(self.pressed):04}", "project": project or self.boats, **more}
        return self.ask(asked, status=status)

    def create(self, says, state="active", reason=None, **more):
        reply = self.press("create_goal", state=state, reason=reason, says=says, **more)
        return reply["goals"][0] if reply["ok"] else reply

    def revise(self, goal, state=None, reason=None, *, status=200, press=None, if_rev=None, **changes):
        """Send a goal again with these changes."""
        says = {**sent(goal), **changes}
        named = {"goal": goal["id"], "if_rev": if_rev or goal["rev"], "state": state or goal["state"], "reason": reason}
        reply = self.press("revise_goal", **named, says=says, status=status, press=press)
        return reply["goals"][0] if reply["ok"] else reply

    def split(self, goal, *parts, reason=None, state="active", status=200):
        named = {"goal": goal["id"], "if_rev": goal["rev"], "reason": reason}
        return self.press("split_goal", **named, parts=[{"state": state, "says": says} for says in parts], status=status)

    def undo(self, **more):
        return self.press("undo_goals", if_rev=more.pop("if_rev", None) or self.goals()["last"]["rev"], **more)

    def goals(self, project=None, **more):
        return self.ask({"op": "goals", "project": project or self.boats, **more})

    def versions(self, goal, **more):
        return self.ask({"op": "goal_history", "project": self.boats, "goal": goal, **more})["versions"]

    def own_events(self):
        return [event for event in self.events() if event[3] in OWN_KINDS]


@pytest.fixture
def shop(tmp_path):
    return Shop(tmp_path)


def case(number, title, conditions=None):
    return {"id": f"new-{number}", "title": title, "conditions": conditions}


def out(title, *, feature=None, case=None):
    return {"title": title, "feature": feature, "case": case}


def says(title="Boats that float", *cases, **more):
    said = {"title": title, "owner": None, "intent": "A child can sail one.", "cases": list(cases or [case(1, "It floats")])}
    said |= {"exclusions": [], "revisit": None, "features": [], "plans": [], "decisions": []}
    return {**said, **more}


def sent(goal):
    """A goal of a reply as it would be sent again."""
    return {name: goal[name] for name in goals.Says.__annotations__}


def states(reply):
    return [(goal["title"], goal["state"]) for goal in reply["goals"]]


def script(shop):
    """What the exchange is about: a goal that is drafted, accepted, decided about, moved and split. Each step: what it is, and the request."""
    hulls, sails = shop.feature("Hulls"), shop.feature("Sails")
    of = {"project": shop.boats}
    yield "Before there is a goal", {"op": "goals", **of}
    draft = says(
        "Boats that float",
        case(1, "It floats for an hour", "still water"),
        case(2, "It floats for an hour", "rain"),
        owner="Ada",
        intent=None,
        exclusions=[out("No sails yet", feature=sails), out("Rain can wait", case="new-2")],
        features=[hulls],
        plans=[{"plan": PLAN, "step": "1.1"}, {"plan": PLAN, "step": None}],
    )
    create = {"op": "create_goal", "press": "press-0001", **of, "state": "draft", "reason": None, "says": draft}
    made = yield "The operator writes a draft down", create
    yield "The same press again", create
    goal = made["goals"][0]
    accept = {"op": "revise_goal", "press": "press-0002", **of, "goal": goal["id"], "if_rev": goal["rev"], "state": "active"}
    accept |= {"reason": "Worth a summer.", "says": {**sent(goal), "intent": "A child can sail one."}}
    goal = (yield "The operator accepts it", accept)["goals"][0]
    yield "An editor that is late", {**accept, "press": "press-0003", "says": {**accept["says"], "owner": "Bo"}}
    decided = shop.now - 30
    flags = says("Flags on every boat", owner="Bo", features=[hulls, sails], revisit="When a boat has a sail.")
    flags = yield (
        "Another goal, about what the first leaves out",
        {**create, "press": "press-0004", "state": "active", "says": flags},
    )
    flags = flags["goals"][0]
    wax = shop.decides("Is wax allowed?", int(decided))
    moved = {**accept, "press": "press-0005", "if_rev": goal["rev"], "reason": "Ada left."}
    moved |= {"says": {**sent(goal), "title": "Boats that last", "owner": "Cy", "decisions": [wax]}}
    goal = (yield "It gets another name, another owner and a decision", moved)["goals"][0]
    yield "What was meant when that decision was made", {"op": "goals", **of, "decision": wax}
    order = yield "All of it now", {"op": "goals", **of}
    ordered = {"op": "order_goals", "press": "press-0006", **of, "if_rev": order["order"]["rev"]}
    yield "Flags come first", {**ordered, "goals": [flags["id"], goal["id"]]}
    still, rain = goal["cases"]
    parts = [
        {**sent(goal), "title": "In still water", "cases": [still], "exclusions": [goal["exclusions"][0]]},
        {**sent(goal), "title": "In the rain", "cases": [rain, case(1, "It dries")], "exclusions": [goal["exclusions"][1]]},
    ]
    split = {"op": "split_goal", "press": "press-0007", **of, "goal": goal["id"], "if_rev": goal["rev"]}
    split |= {"reason": "Two summers.", "parts": [{"state": "active", "says": each} for each in parts]}
    after = yield "It is split in two", split
    yield "All of it after the split", {"op": "goals", **of}
    yield "The split is taken back", {"op": "undo_goals", "press": "press-0008", **of, "if_rev": after["rev"]}
    yield "Every version of it", {"op": "goal_history", **of, "goal": goal["id"]}
    yield "A goal of nobody", {"op": "goal_history", **of, "goal": "goal-" + "f" * 12}


def play(shop, answer):
    """Run the script. `answer` takes a note and a request and gives the reply."""
    steps, reply = script(shop), None
    while True:
        try:
            note, asked = steps.send(reply)
        except StopIteration:
            return
        reply = answer(note, asked)
        shop.now += 60


def test_the_exchange_is_what_a_store_answers(shop):
    played = []

    def answer(note, asked):
        step = EXCHANGE[note]
        assert asked == step["request"], note
        reply = shop.ask(asked, status=step["status"])
        assert reply == step["reply"], note
        played.append(note)
        return reply

    play(shop, answer)
    assert played == list(EXCHANGE)


# ── A goal, and what it was ───────────────────────────────────────────────────────────────────────────────────────


def test_a_decision_shows_what_was_meant_when_it_was_made_though_the_map_read_it_later(shop):
    first = shop.create(says("Boats that float", owner="Ada"))
    made = int(shop.now) + 100
    shop.now += 200
    second = shop.revise(first, title="Boats that last", owner="Bo", intent="It lasts a summer.")
    shop.now += 200
    decision = shop.decides("Is wax allowed?", made)
    then = shop.goals(decision=decision)
    assert (then["as_of"], then["goals"]) == (made, [first])
    assert shop.goals()["goals"] == [second]
    early = shop.decides("Paper or cloth?", 10)
    assert shop.goals(decision=early)["goals"] == [], "before there was a goal"
    same = shop.decides("And string?", second["at"])
    assert shop.goals(decision=same)["goals"] == [second], "a change in that very second counts"


@pytest.mark.parametrize("more", [{"effective_at": None}, {"state": "asked", "answer": None, "actor": BRIDGE}])
def test_what_was_meant_at_a_time_nobody_knows_is_not_guessed(shop, more):
    shop.create(says())
    decision = shop.decides("When?", int(shop.now), **more)
    reply = shop.ask({"op": "goals", "project": shop.boats, "decision": decision}, status=422)
    assert reply["code"] == "bad_transition"
    gone = {"op": "goals", "project": shop.boats, "decision": "decision-" + "f" * 12}
    assert shop.ask(gone, status=422)["code"] == "unknown_ref"


def test_a_rebuild_changes_nothing_of_the_roadmap_now_or_on_an_old_date(shop):
    one = shop.create(says("One"))
    shop.now += 60
    two = shop.create(says("Two"), "draft")
    then, rev = int(shop.now), shop.goals()["rev"]
    shop.now += 60
    shop.revise(one, "parked", "Winter.")
    shop.press("order_goals", if_rev=shop.goals()["order"]["rev"], goals=[two["id"], one["id"]])
    shop.undo()
    before = [shop.goals(), shop.goals(known_at=then), shop.goals(rev=rev), shop.versions(one["id"])]
    assert states(before[1]) == [("One", "active"), ("Two", "draft")]
    shop.kept.rebuild_index(shop.boats)
    shop.kept = shop.store()  # a bridge that starts again
    shop.open()
    assert [shop.goals(), shop.goals(known_at=then), shop.goals(rev=rev), shop.versions(one["id"])] == before
    for ahead in ({"rev": 99}, {"known_at": int(shop.now) + 1}):
        assert shop.ask({"op": "goals", "project": shop.boats, **ahead}, status=409)["code"] == "ahead"


def test_a_rename_and_a_new_owner_are_new_versions_and_the_old_ones_stand(shop):
    first = shop.create(says("Boats that float", owner="Ada"))
    second = shop.revise(first, title="Boats that last")
    third = shop.revise(second, reason="Ada left.", owner="Bo")
    assert [(each["title"], each["owner"], each["reason"]) for each in shop.versions(first["id"])] == [
        ("Boats that last", "Bo", "Ada left."),
        ("Boats that last", "Ada", None),
        ("Boats that float", "Ada", None),
    ]
    assert third["cases"] == first["cases"], "a case keeps its id"
    page = shop.ask({"op": "goal_history", "project": shop.boats, "goal": first["id"], "limit": 2})
    assert page["next_before"] == second["rev"]
    assert shop.versions(first["id"], limit=2, before=second["rev"]) == [first]


def test_a_project_can_have_a_draft_and_no_active_goal(shop):
    empty = {**says("Kites too"), "intent": None, "cases": []}
    draft = shop.create(empty, "draft")
    assert states(shop.goals()) == [("Kites too", "draft")]
    assert shop.revise(draft, "active", status=400)["error"].startswith("request.says.intent ")
    assert shop.revise(draft, "active", intent="They fly.", status=400)["error"].startswith("request.says.cases ")
    left_out = {"cases": [case(1, "In rain")], "exclusions": [out("Not in rain", case="new-1")]}
    assert shop.revise(draft, "active", intent="They fly.", **left_out, status=400)["error"].startswith("request.says.cases ")
    accepted = shop.revise(draft, "active", intent="They fly.", cases=[case(1, "One flies")])
    assert (accepted["state"], accepted["id"]) == ("active", draft["id"])


def test_a_goal_is_set_aside_ended_and_taken_up_again_with_its_reasons(shop):
    one, two = shop.create(says("One")), shop.create(says("Two"))
    assert shop.revise(one, "parked", status=400)["error"].startswith("request.reason ")
    parked = shop.revise(one, "parked", "Winter.")
    assert states(shop.goals()) == [("One", "parked"), ("Two", "active")], "it keeps its place"
    ended = shop.revise(parked, "ended", "Nobody sails.")
    assert states(shop.goals()) == [("Two", "active"), ("One", "ended")]
    assert shop.split(ended, says("A"), says("B"), status=422)["code"] == "bad_transition"
    shop.revise(ended, "active", "They do.")
    assert shop.goals()["order"]["goals"] == [two["id"], one["id"]], "it comes last"


# ── Two goals ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_goals_may_overlap_and_what_one_leaves_out_of_another_is_said(shop):
    hulls, sails = shop.feature("Hulls"), shop.feature("Sails")
    one = shop.create(says("One", features=[hulls], exclusions=[out("No sails", feature=sails)]))
    two = shop.create(says("Two", features=[hulls, sails]))
    assert [goal["features"] for goal in shop.goals()["goals"]] == [[hulls], [hulls, sails]]
    clash = [{"feature": sails, "linked_by": [two["id"]], "excluded_by": [one["id"]]}]
    assert shop.goals()["conflicts"] == clash
    shop.revise(one, "ended", "Done with.")
    assert shop.goals()["conflicts"] == [], "a goal that is over leaves nothing out"
    assert shop.goals(rev=two["rev"])["conflicts"] == clash


def test_a_goal_cannot_be_about_what_it_leaves_out(shop):
    sails = shop.feature("Sails")
    both = says(features=[sails], exclusions=[out("No sails", feature=sails)])
    assert shop.create(both, status=400)["error"].startswith("request.says.exclusions.0.feature ")
    twice = says(exclusions=[out("No sails", feature=sails), out("None at all", feature=sails)])
    assert shop.create(twice, status=400)["error"].startswith("request.says.exclusions ")
    other = says(exclusions=[out("Not that", case="new-7")])
    assert shop.create(other, status=400)["error"].startswith("request.says.exclusions.0.case ")
    assert shop.own_events() == []


def test_the_order_names_every_open_goal_and_a_late_one_is_refused(shop):
    one, two, three = (shop.create(says(title)) for title in ("One", "Two", "Three"))
    seen = shop.goals()["order"]
    swapped = [three["id"], one["id"], two["id"]]
    shop.press("order_goals", if_rev=seen["rev"], goals=swapped)
    assert [goal["title"] for goal in shop.goals()["goals"]] == ["Three", "One", "Two"]
    late = shop.press("order_goals", if_rev=seen["rev"], goals=[two["id"], one["id"], three["id"]], status=409)
    now = shop.goals()["order"]
    assert (late["code"], late["current"]) == ("stale_rev", {"kind": "goals", "goal": None, "rev": now["rev"]})
    assert shop.press("order_goals", if_rev=seen["rev"], goals=swapped)["replayed"], "it is so already"
    assert shop.press("order_goals", if_rev=now["rev"], goals=swapped[:2], status=400)["error"].startswith("request.goals ")
    strange = ["goal-" + "f" * 12, *swapped]
    assert shop.press("order_goals", if_rev=now["rev"], goals=strange, status=422)["code"] == "unknown_ref"
    assert shop.goals()["goals"][1] == one, "another order is no version of a goal"
    shop.revise(one, title="First")
    assert shop.goals()["order"] == now, "and a goal that is renamed is no other order"


def test_an_editor_is_late_only_for_the_goal_that_somebody_changed(shop):
    one, two = shop.create(says("One")), shop.create(says("Two"))
    changed = shop.revise(one, owner="Ada")
    assert shop.revise(two, owner="Bo")["owner"] == "Bo"
    late = shop.revise(one, owner="Cy", status=409)
    assert (late["code"], late["current"]) == ("stale_rev", {"kind": "goals", "goal": one["id"], "rev": changed["rev"]})
    assert shop.split(one, says("A"), says("B"), status=409)["current"] == late["current"]
    assert shop.goals()["goals"][0]["owner"] == "Ada"


# ── A split, and back ─────────────────────────────────────────────────────────────────────────────────────────────


def wide(shop):
    """A goal with something of everything, between two others."""
    hulls, sails = shop.feature("Hulls"), shop.feature("Sails")
    shop.create(says("Before"))
    cases = [case(1, "It floats", "still water"), case(2, "It floats", "rain")]
    links = {"features": [hulls], "plans": [{"plan": PLAN, "step": "1.1"}], "decisions": [shop.decides("Wax?", 500)]}
    goal = shop.create(says("Wide", *cases, owner="Ada", exclusions=[out("No sails", feature=sails)], **links))
    shop.create(says("After"))
    return goal


def test_a_split_keeps_the_old_border_loses_nothing_and_its_parts_take_the_place(shop):
    goal = wide(shop)
    still, rain = goal["cases"]
    left, right = {**sent(goal), "title": "Still", "cases": [still]}, {**sent(goal), "title": "Rain", "cases": [rain]}
    for name in ("features", "plans", "decisions", "exclusions", "cases"):
        reply = shop.split(goal, {**left, name: []}, {**right, name: []}, state="draft", status=400)
        assert reply["error"].startswith("request.parts ") and name in reply["error"]
    reply = shop.split(goal, left, {**right, "features": []}, reason="Two summers.")
    old, one, two = reply["goals"]
    assert sent(old) == sent(goal) and (old["state"], old["act"]) == ("split", "split")
    assert [each["split_from"] for each in (one, two)] == [goal["id"]] * 2
    assert (one["cases"], two["cases"]) == ([still], [rain]), "a case keeps its id"
    now = shop.goals()
    assert states(now) == [(t, "active") for t in ("Before", "Still", "Rain", "After")] + [("Wide", "split")]
    assert shop.goals(rev=goal["rev"])["goals"][1] == goal
    assert shop.revise(old, "active", status=422)["code"] == "bad_transition"


def test_an_undo_takes_all_of_the_last_change_back_and_another_one_takes_the_undo_back(shop):
    goal = wide(shop)
    before = shop.goals()
    still, rain = goal["cases"]
    shop.split(goal, {**sent(goal), "title": "Still", "cases": [still]}, {**sent(goal), "title": "Rain", "cases": [rain]})
    after = shop.goals()
    shop.undo()
    back = shop.goals()
    assert back["order"]["goals"] == before["order"]["goals"]
    assert states(back) == [*states(before), ("Still", "ended"), ("Rain", "ended")]
    assert sent(back["goals"][1]) == sent(goal) and back["goals"][1]["act"] == "undo"
    shop.undo()
    again = shop.goals()
    assert (states(again), again["order"]["goals"]) == (states(after), after["order"]["goals"])


def test_each_kind_of_change_can_be_undone_and_only_the_last_one(shop):
    assert shop.press("undo_goals", if_rev=1, status=422)["code"] == "bad_transition"
    one = shop.create(says("One"))
    shop.undo()
    assert states(shop.goals()) == [("One", "ended")], "nothing is removed"
    shop.undo()
    two = shop.create(says("Two"))
    stale = shop.press("undo_goals", if_rev=one["rev"], status=409)
    assert stale["current"] == {"kind": "goals", "goal": None, "rev": two["rev"]}
    shop.press("order_goals", if_rev=two["rev"], goals=[two["id"], one["id"]])
    shop.undo()
    assert shop.goals()["order"]["goals"] == [one["id"], two["id"]]
    shop.revise(two, title="Second")
    shop.undo()
    assert states(shop.goals()) == [("One", "active"), ("Two", "active")]


def test_a_case_moves_to_another_goal_with_its_id(shop):
    one, two = shop.create(says("One", case(1, "It floats"), case(2, "It dries"))), shop.create(says("Two"))
    floats, dries = one["cases"]
    shop.revise(one, cases=[floats])
    moved = shop.revise(two, cases=[*two["cases"], dries])
    assert moved["cases"][1] == dries
    strange = {**dries, "id": "case-" + "f" * 12}
    assert shop.revise(moved, cases=[strange], status=422)["code"] == "unknown_ref"


# ── One press, one project ────────────────────────────────────────────────────────────────────────────────────────


def test_a_press_counts_once_and_says_what_it_came_to_then(shop):
    asked = {"state": "active", "reason": None, "says": says("One"), "press": "press-aaaa"}
    first = shop.press("create_goal", **asked)
    shop.revise(first["goals"][0], title="Later")
    assert shop.press("create_goal", **asked) == {**first, "replayed": True}
    assert shop.press("create_goal", **{**asked, "says": says("Two")}, status=409)["code"] == "press_conflict"
    (goal,) = shop.goals()["goals"]
    events = len(shop.own_events())
    same = shop.press("revise_goal", goal=goal["id"], if_rev=1, state="active", reason=None, says=sent(goal))
    assert (same["replayed"], same["goals"]) == (True, [goal]), "what is there already is no version"
    assert len(shop.own_events()) == events
    assert shop.revise(goal, reason="So that it is said.")["reason"] == "So that it is said."


def test_a_press_of_an_idea_is_no_press_of_a_goal_and_the_other_way_round(shop):
    shop.kept.append_event(shop.boats, pin(press="press-idea"))
    assert shop.create(says(), press="press-idea", status=409)["code"] == "press_conflict"
    shop.create(says(), press="press-goal")
    assert refusal(shop.kept.append_event, shop.boats, pin(press="press-goal")).code == "press_conflict"


def test_nothing_of_another_project_can_be_linked_named_or_seen(shop):
    theirs = shop.create(says("Kites that fly"), project=shop.kites)
    feature, decision = shop.feature("Tails", shop.kites), shop.decides("String?", 500, shop.kites)
    before = shop.goals(shop.kites)
    for more in (
        {"features": [feature]},
        {"exclusions": [out("No tails", feature=feature)]},
        {"decisions": [decision]},
        {"plans": [{"plan": THEIR_PLAN, "step": None}]},
        {"plans": [{"plan": PLAN, "step": "9.9"}]},
        {"plans": [{"plan": "0" * 16, "step": None}]},
        {"cases": theirs["cases"]},
    ):
        assert shop.create(says(**more), status=422)["code"] == "unknown_ref", more
    assert shop.revise(theirs, title="Mine", status=422)["code"] == "unknown_ref"
    history = {"op": "goal_history", "project": shop.boats, "goal": theirs["id"]}
    assert shop.ask(history, status=422)["code"] == "unknown_ref"
    assert shop.goals()["goals"] == [] and shop.goals(shop.kites) == before
    assert shop.create(says(), press="press-same")["id"] != shop.create(says(), press="press-same", project=shop.kites)["id"]


def test_a_link_stays_when_what_it_names_is_gone_and_a_new_one_is_refused(shop):
    goal = shop.create(says(plans=[{"plan": PLAN, "step": "1.1"}]))
    plan = shop.plans.held.pop(PLAN)
    goal = shop.revise(goal, title="Still linked")
    assert goal["plans"] == [{"plan": PLAN, "step": "1.1"}]
    both = [*goal["plans"], {"plan": PLAN, "step": "1.2"}]
    assert shop.revise(goal, plans=both, status=422)["code"] == "unknown_ref"
    shop.plans.held[PLAN] = plan
    assert shop.revise(goal, plans=both)["plans"] == both


def test_an_id_that_is_taken_is_made_again(shop):
    one = shop.create(says("One"))
    ids = iter([one["id"], "goal-00000000aaaa", one["cases"][0]["id"], "case-00000000aaaa"])
    shop.kept.new_id = lambda _kind: next(ids)
    two = shop.create(says("Two"))
    assert (two["id"], two["cases"][0]["id"]) == ("goal-00000000aaaa", "case-00000000aaaa")
    assert shop.goals()["goals"] == [one, two]


def test_full_is_a_refusal_and_keeps_all_there_is(shop, monkeypatch):
    one = shop.create(says("One"))
    monkeypatch.setattr(goals, "MAP_GOALS_MAX", 2)
    parts = [{**sent(one), "title": title} for title in ("A", "B")]
    assert shop.split(one, *parts, status=507)["code"] == "full"
    monkeypatch.setattr(goals, "MAP_GOAL_CHANGES_MAX", 1)
    assert shop.revise(one, title="Two", status=507)["code"] == "full"
    assert shop.goals()["goals"] == [one]


def test_a_project_that_is_off_has_no_goals_to_read_or_to_change(shop):
    goal = shop.create(says())
    shop.kept.change_project(shop.boats, if_rev=1, enabled=False)
    assert shop.ask({"op": "goals", "project": shop.boats}, status=503)["code"] == "off"
    assert shop.revise(goal, title="Two", status=503)["code"] == "off"
    change = Goals(shop.kept, shop.boats).undo_goals
    assert refusal(change, if_rev=goal["rev"], press="press-0009", asked={}).code == "off"


# ── What a goal is not ────────────────────────────────────────────────────────────────────────────────────────────


def test_a_goal_is_in_no_view_of_what_the_project_shows(shop):
    kept = shop.kept.append_event(shop.boats, pin(idea()))
    held = shop.kept.read_as_of(shop.boats)
    before = [list(held.current()), held.records(), list(held.observations())], shop.index()["map_index"]
    shop.create(says("Secret goal"), press="press-goal")
    now = shop.kept.read_as_of(shop.boats)
    assert now.rev == held.rev + 1
    assert ([list(now.current()), now.records(), list(now.observations())], shop.index()["map_index"]) == before
    shop.kept.rebuild_index(shop.boats)
    assert shop.index()["map_index"] == before[1]
    assert kept.item in now.records()[0]


def test_a_result_that_lands_changes_no_goal(shop):
    goal = shop.create(says("One", case(1, "It floats")))
    shop.kept.append_event(shop.boats, read("result", result("It floats", proof={"kind": "claim", "pr": None})))
    assert shop.goals()["goals"] == [goal]


def test_no_event_of_a_record_can_pass_for_a_goal(shop):
    session = {"kind": "session", "lineage": "01234567-89ab-4cde-8f01-23456789abcd", "name": "boats-1"}
    for actor in (session, BRIDGE, {"kind": "operator"}):
        said = {**idea(actor=actor), "kind": "goals"}
        with pytest.raises(ValueError):
            shop.kept.append_event(shop.boats, MapEvent("goals", {**said, "id": "goals"}, actor, press="press-0001", if_rev=0))
    with pytest.raises(ValueError):
        shop.kept.change_own(shop.boats, "idea", lambda _held: {}, press="press-0001", asked={})
    assert shop.own_events() == []


# ── Who may ───────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


def over_http(rack, asked, *, status=200, session=None, headers=OPERATOR):
    response, text = rack.rack.call("POST", "/map", asked, pane=PANE_OF.get(session or ""), headers=headers)
    assert response.status == status, text
    assert response.getheader("Cache-Control") == "no-store"
    reply = json.loads(text)
    check_reply(asked["op"], status, copy.deepcopy(reply))
    return reply


def test_an_agent_cannot_read_accept_order_or_change_a_goal_whatever_it_sends(rack):
    boats = rack.enroll()["id"]
    of = {"project": boats, "press": "press-0001"}
    goal = over_http(rack, {"op": "create_goal", **of, "state": "draft", "reason": None, "says": says("Secret goal")})["goals"][0]
    before = over_http(rack, {"op": "goals", "project": boats})
    of["press"] = "press-0002"
    accept = {"goal": goal["id"], "if_rev": goal["rev"], "reason": None}
    parts = [{"state": "active", "says": {**sent(goal), "title": title}} for title in ("A", "B")]
    every = [
        {"op": "goals", "project": boats},
        {"op": "goal_history", "project": boats, "goal": goal["id"]},
        {"op": "create_goal", **of, "state": "draft", "reason": None, "says": says("Mine")},
        {"op": "revise_goal", **of, **accept, "state": "active", "says": sent(goal)},
        {"op": "split_goal", **of, **accept, "parts": parts},
        {"op": "order_goals", **of, "if_rev": goal["rev"], "goals": [goal["id"]]},
        {"op": "undo_goals", **of, "if_rev": goal["rev"]},
    ]
    assert {asked["op"] for asked in every} == set(goal_routes.OPS)
    for asked in every:
        for session in ("rs-dev-a", "rs-dev-c"):
            for headers in ({}, OPERATOR):  # the pane says that it is a session, whatever secret it found
                reply = over_http(rack, asked, session=session, headers=headers, status=403)
                assert reply["code"] == "not_operator" and "Secret" not in json.dumps(reply)
        assert over_http(rack, asked, headers=PAGE, status=403)["code"] == "not_operator"
    for op in ("edit", "decide"):  # nor by the door of an idea
        response, _text = rack.rack.call("POST", "/map", {"op": op, "idea": goal["id"]}, pane=PANE_OF["rs-dev-a"])
        assert response.status == 400
    assert over_http(rack, {"op": "goals", "project": boats}) == before


def test_with_no_goal_there_is_nothing_to_order_revise_split_or_undo(rack):
    boats = rack.enroll()["id"]
    of, gone = {"project": boats, "press": "press-0001", "if_rev": 1}, "goal-" + "f" * 12
    parts = [{"state": "draft", "says": says(title)} for title in ("A", "B")]
    before = over_http(rack, {"op": "goals", "project": boats})
    for code, asked in (
        ("bad_transition", {"op": "order_goals", **of, "goals": []}),
        ("unknown_ref", {"op": "order_goals", **of, "goals": [gone]}),
        ("unknown_ref", {"op": "revise_goal", **of, "goal": gone, "state": "active", "reason": None, "says": says()}),
        ("unknown_ref", {"op": "split_goal", **of, "goal": gone, "reason": None, "parts": parts}),
        ("bad_transition", {"op": "undo_goals", **of}),
    ):
        assert over_http(rack, asked, status=422)["code"] == code, asked["op"]
    assert over_http(rack, {"op": "goals", "project": boats}) == before, "and nothing was kept"
    made = {"op": "create_goal", "project": boats, "press": "press-0001", "state": "active", "reason": None, "says": says()}
    goal = over_http(rack, made)["goals"][0]  # a press that was refused is still free
    ended = {"op": "revise_goal", **of, "press": "press-0002", "goal": goal["id"], "if_rev": goal["rev"]}
    over_http(rack, {**ended, "state": "ended", "reason": "Done with.", "says": sent(goal)})
    reply = over_http(rack, {"op": "order_goals", **of, "press": "press-0003", "goals": []})
    assert (reply["replayed"], reply["goals"], reply["order"]["goals"]) == (True, [], []), "none is open, and that is so already"


def test_nobody_else_can_tell_that_there_is_a_goal(rack):
    boats = rack.enroll()["id"]
    rack.fill()
    run = rack.run_ref(boats)
    rack.select(boats, run)
    asked = [
        {"op": "select", "project": boats, "ref": run, "known_at": None},
        {"op": "select", "project": boats, "ref": None, "known_at": None},
        {"op": "search", "project": boats, "text": "secret", "known_at": None},
        {"op": "features", "project": boats},
    ]

    def told(reply):
        return {name: value for name, value in json.loads(reply[1]).items() if name not in ("rev", "read_at")}

    def everything():
        return [
            told(rack.rack.call("POST", "/map", each, pane=pane, headers=headers))
            for each in asked
            for pane, headers in ((PANE_OF["rs-dev-a"], {}), (None, PAGE))
        ]

    before = everything()
    changes = {"op": "changes_since", "project": boats}
    first = told(rack.rack.call("POST", "/map", changes, headers=OPERATOR))
    made = {"op": "create_goal", "press": "press-0001", "project": boats, "state": "active", "reason": None}
    over_http(rack, {**made, "says": says("Secret goal")})
    assert everything() == before
    after = rack.rack.call("POST", "/map", changes, headers=OPERATOR)
    assert after[0].status == 200 and "Secret" not in str(after[1])
    assert told(after).keys() == first.keys()


def test_a_goal_links_a_plan_of_its_own_repository_and_leaves_the_plan_and_the_files_alone(rack):
    boats = rack.enroll()["id"]
    rack.enroll(KITES, "Kites")
    homes = [Path(row["path"]) for row in rack.rows]
    mine, theirs = (rack.plans.put(str(home / "docs/plan.html"), plan_with("1.1"))["key"] for home in homes)
    plans, files = rack.plans.view(), sorted(homes[0].rglob("*"))
    made = {"op": "create_goal", "project": boats, "state": "active", "reason": None}
    linked = says(plans=[{"plan": mine, "step": "1.1"}])
    goal = over_http(rack, {**made, "press": "press-0001", "says": linked})["goals"][0]
    assert goal["plans"] == linked["plans"]
    strange = says(plans=[{"plan": theirs, "step": "1.1"}])
    assert over_http(rack, {**made, "press": "press-0002", "says": strange}, status=422)["code"] == "unknown_ref"
    assert (rack.plans.view(), sorted(homes[0].rglob("*"))) == (plans, files)
    with rack.runs.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0
