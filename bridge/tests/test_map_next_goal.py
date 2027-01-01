"""A question at one goal, at two moments, on the invented project of test_map_revisit."""

from copy import deepcopy

import pytest
from test_map_coverage import no_runs as _no_runs  # noqa: F401
from test_map_goals import case, says
from test_map_revisit import Desk

from tldrack.project_map import question_routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.run_index import RunIndex
from tldrack.project_map.run_sources import REMOVED


@pytest.fixture
def desk(tmp_path, monkeypatch, _no_runs):  # noqa: F811
    shop = Desk(tmp_path, monkeypatch)
    monkeypatch.setattr(RunIndex, "runs_of", lambda *_: [])
    monkeypatch.setattr(RunIndex, "sources_of", lambda *_: {item["id"] for item in shop.kept.read_as_of(shop.boats).current()})
    shop.goal = shop.create(
        says(
            "Confirm quickly",
            case(1, "Confirm the ending", "Quiet"),
            case(2, "Show the receipt", "Phone"),
            case(3, "Confirm the ending", "Queued input"),
            decisions=[shop.chosen],
            features=[shop.ending],
        )
    )
    return shop


def compare(desk, **more):
    reply = desk.act("next_questions", goal=desk.goal["id"], **more)
    return question_routes.check_questions_reply(reply)["comparison"]


def test_same_surface_then_another_and_a_reason_to_stop(desk):
    quiet = desk.trace(conditions="Quiet", outcome="One tenth of a second")
    assert compare(desk)["checks"] == []
    desk.read(0, quiet, "supports")
    then = desk.tick()
    earlier = compare(desk)
    first, second = earlier["checks"]
    assert [first["kind"], second["kind"]] == ["deepen", "widen"]
    assert first["basis"]["ref"] == second["basis"]["ref"] == quiet
    assert first["case"] == desk.goal["cases"][2]["id"]
    assert not earlier["stop"]
    other = desk.create(says("Different surface", case(1, "Phone only"), features=[desk.ending]))
    assert desk.act("next_questions", goal=other["id"])["comparison"]["checks"] == []
    desk.tick()
    late = desk.trace("S2", "Late on the phone")
    denial = desk.against(1, late)
    both = desk.trace("S3", "Phone and queue", outcome="Both were immediate")
    for n in (1, 2):
        desk.read(n, both, "supports")
    (conflict,) = compare(desk)["checks"]
    assert conflict["kind"] == "conflict"
    assert [conflict[key]["ref"] for key in ("basis", "against")] == [both, late]
    during = desk.tick()
    desk.tick()
    desk.read(1, late, "elsewhere", "Timed the wrong event", if_read=denial["rev"])
    end = compare(desk)
    assert end["stop"] and not end["checks"]
    assert compare(desk, known_at=then) == {**earlier, "as_of": then}
    assert compare(desk, known_at=during)["checks"] == [conflict]
    assert "comparison" not in desk.act("next_questions")


def test_stale_or_lost_and_an_invitation(desk):
    quiet, late = desk.trace(), desk.trace("S2", "Delayed")
    desk.read(0, quiet, "supports")
    desk.against(2, late)
    desk.tick()
    reply = desk.act("next_questions", goal=desk.goal["id"], revisits=True)
    first = reply["comparison"]["checks"][0]
    assert first["kind"] == "conflict"
    assert reply["questions"][first["question"]]["kind"] == "revisit"
    assert reply["revisits"]["notices"][0]["branch"]["id"] == desk.chosen
    desk.goal = desk.revise(desk.goal, cases=[{**row, "conditions": row["conditions"] + " again"} for row in desk.goal["cases"]])
    against, stale = compare(desk)["checks"]
    assert against["against"]["reading"]["stale"] == ["case"]
    assert stale["kind"] == "stale" and stale["basis"]["ref"] == quiet
    desk.change(late, coverage=REMOVED)
    assert compare(desk)["checks"] == [stale]
    desk.goal = desk.revise(desk.goal, state="parked", reason="Not now")
    assert not compare(desk)["checks"] and not compare(desk)["stop"]


def test_strict_and_private(desk):
    request = {"op": "next_questions", "project": desk.boats, "goal": desk.goal["id"]}
    for change in ({"since": 1}, {"known_at": 0, "revisits": True}, {"goal": "bad"}):
        with pytest.raises(wire.MapInvalid):
            question_routes.check_questions_request({**request, **change})
    status, _ = desk.asks.answer(request, lambda: Caller(not_operator=None, pane=True, page=True))
    assert status == 403
    desk.read(0, desk.trace(), "supports")
    reply = desk.act("next_questions", goal=desk.goal["id"])
    for value in ({"question": 0}, {"basis": None}, {"kind": "stale"}, {"kind": "conflict"}):
        broken = deepcopy(reply)
        broken["comparison"]["checks"][0].update(value)
        with pytest.raises(wire.MapInvalid):
            question_routes.check_questions_reply(broken)


def test_no_direction_from_missing_conditions_or_an_exclusion(desk):
    first, second, third = desk.goal["cases"]
    desk.goal = desk.revise(
        desk.goal,
        cases=[first, second, {**third, "conditions": None}],
        exclusions=[{"case": second["id"], "feature": None, "title": "No phone"}],
    )
    desk.read(0, desk.trace(), "supports")
    assert not compare(desk)["checks"] and not compare(desk)["stop"]


def test_citations_belong_to_this_view(desk):
    desk.read(0, desk.trace(), "supports")
    reply = desk.act("next_questions", goal=desk.goal["id"])
    first = reply["comparison"]["checks"][0]
    for change in (
        {"stop": True},
        {"as_of": 0},
        {"goal_rev": reply["rev"] + 1},
        {"checks": [{**first, "case": first["basis"]["case"], "kind": "stale"}]},
    ):
        with pytest.raises(wire.MapInvalid):
            question_routes.check_questions_reply({**reply, "comparison": {**reply["comparison"], **change}})
