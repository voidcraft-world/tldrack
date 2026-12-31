"""The same selection, guards and time cursor as a result card."""

import pytest
from test_map_routes import KITES, boats as boats, world as world
from test_map_store import idea, pin

from tldrack.project_map import reads, wire
from tldrack.project_map.tree import decision_tree


def request_for(world, project):
    world.fill()
    row = world.ask_map({"op": "runs", "project": project})["runs"][0]
    return {"op": "tree", "project": project, "ref": row["record"]["id"], "known_at": None}


def test_one_shared_decision_both_steps_and_no_unrelated_question(world, boats, monkeypatch):
    asked = request_for(world, boats)
    answer = world.ask_map(asked, session="rs-dev-a")
    page = answer["page"]
    assert page["selection"]["ref"] == asked["ref"]
    assert sorted(row["title"] for row in page["records"]) == ["1.2 Demo", "Look into it", "Which way?"]
    assert not answer["branches"]  # the inbox answer carries no scope
    assert {s["locator"]["step"] for s in page["sources"] if s["locator"]["kind"] == "step"} == {"S1", "S2"}
    assert decision_tree(page) == decision_tree(world.select(boats, asked["ref"]))

    def no_read(*_args):
        pytest.fail("a pinned view opened a run")

    monkeypatch.setattr(reads, "open_run", no_read)
    pinned = world.ask_map({**asked, "rev": page["rev"], "known_at": page["read_at"]})
    assert pinned["page"]["records"] == page["records"]
    world.refused("unknown_ref", {**asked, "known_at": 0})
    world.refused("ahead", {**asked, "rev": page["rev"] + 1})


def test_tree_is_one_authorized_result(world, boats):
    asked = request_for(world, boats)
    world.refused("no_session", asked, headers={"Accept": "application/json"})
    world.refused("unknown_project", asked, session="rs-dev-b")
    world.refused("unknown_ref", {**asked, "project": world.enroll(KITES)["id"]})
    world.refused("unknown_ref", {**asked, "ref": "result-aaaaaaaaaaaa"})
    for ref in (None, world.run_ref(boats), "decision-aaaaaaaaaaaa"):
        world.refused("invalid", {**asked, "ref": ref})
    world.refused("invalid", {**asked, "before": 1})
    world.operate({"op": "configure", "project": boats, "if_rev": 1, "label": None, "enabled": False})
    world.refused("off", asked)


def test_a_cross_project_record_cannot_leave_the_route(world, boats, monkeypatch):
    asked = request_for(world, boats)
    world.ask_map(asked)
    original = reads.visible_records

    def tamper(*args, **kwargs):
        seen = original(*args, **kwargs)
        seen.records[0]["project"] = "prj-000000000000"
        return seen

    monkeypatch.setattr(reads, "visible_records", tamper)
    assert "page" not in world.ask_map(asked, status=500)


def test_the_anchor_survives_more_than_a_page_of_ideas(world, boats):
    asked = request_for(world, boats)
    world.select(boats, asked["ref"])
    count = wire.MAP_PAGE_MAX + 10
    world.map.store.append_events(
        boats, [pin(idea(f"Question {n}", evidence=[asked["ref"]]), press=f"press-{n:04}") for n in range(count)]
    )
    first = world.select(boats, asked["ref"])
    assert first["next_before"] and all(item["id"] != asked["ref"] for item in first["records"])
    tree = world.ask_map({**asked, "rev": first["rev"]})
    assert len(tree["branches"]) == count
    assert tree["page"]["next_before"] is None
    assert all(branch["status"] == "open" for branch in tree["branches"])
    with pytest.raises(wire.MapInvalid, match="records"):
        wire.check_select_reply(tree["page"])


def test_an_anchor_missing_from_the_page_never_falls_back_to_the_next_result(world, boats, monkeypatch):
    asked = request_for(world, boats)
    original = reads.visible_records

    def missing(*args, **kwargs):
        seen = original(*args, **kwargs)
        seen.records[:] = [record for record in seen.records if record["id"] != asked["ref"]]
        seen.absent.append({"id": asked["ref"], "state": "elsewhere", "reason": None})
        return seen

    monkeypatch.setattr(reads, "visible_records", missing)
    world.refused("unknown_ref", asked)
