"""The same selection, guards and time cursor as a result card."""

import pytest
from lead_fakes import H2
from test_map_routes import KITES, boats as boats, world as world
from test_map_run_sources import MERGED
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


def abandon(world, step, reason):
    world.clock.now += 60
    world.runs.update_step(world.run_id, step, state="abandoned", event=("abandoned", {"reason": reason}))


def tree_of(world, project, title, **more):
    """The path of the result with this title, as its own read and not one that was pinned."""
    page = world.select(project, world.run_ref(project))
    ref = next(row["id"] for row in page["records"] if row["kind"] == "result" and row["title"] == title)
    return world.ask_map({"op": "tree", "project": project, "ref": ref, "known_at": None, **more})


def of_kind(page, kind):
    return [source for source in page["sources"] if source["locator"]["kind"] == kind]


def test_an_abandoned_step_is_on_the_path_with_its_reason_cleaned_and_was_not_before(world, boats):
    world.report("S1")
    world.step("S2", "Fold a year of boats at once")
    before = tree_of(world, boats, "Look into it")
    assert all("abandoned" not in source for source in before["page"]["sources"])
    known_at = before["page"]["read_at"]
    token = "gh" + "p_" + "A1b2" * 9
    abandon(world, "S2", f"The pile fell over. {token}")
    after = tree_of(world, boats, "Look into it")
    (step,) = [source for source in after["page"]["sources"] if "abandoned" in source]
    assert (step["locator"]["step"], step["title"]) == ("S2", "Fold a year of boats at once")
    assert step["abandoned"]["at"] == int(world.clock.now)
    assert step["abandoned"]["reason"].startswith("The pile fell over.") and token not in str(after)
    assert after["page"]["records"] == before["page"]["records"], "no result, and no decision of anyone"
    assert after["branches"] == before["branches"] == []
    opened = world.ask_map({"op": "source", "project": boats, "source": step["id"]})
    assert opened["source"]["abandoned"] == step["abandoned"]
    ref = after["page"]["selection"]["ref"]
    then = world.ask_map({"op": "tree", "project": boats, "ref": ref, "known_at": known_at})
    assert all("abandoned" not in source for source in then["page"]["sources"]), "it was not known at that time"
    events = world.events()
    assert tree_of(world, boats, "Look into it")["page"]["sources"] == after["page"]["sources"]
    assert world.events() == events, "a second read keeps nothing twice"
    assert tree_of(world, boats, "Look into it", rev=after["page"]["rev"])["page"]["rev"] == after["page"]["rev"]


def test_an_abandoned_step_whose_work_was_merged_by_hand_is_a_result_again(world, boats):
    world.report("S1")
    world.step("S2", "Fold by hand")
    abandon(world, "S2", "Nobody was folding.")
    assert any("abandoned" in source for source in tree_of(world, boats, "Look into it")["page"]["sources"])
    world.close("S2", MERGED)
    page = tree_of(world, boats, "Fold by hand")["page"]
    assert all("abandoned" not in source for source in page["sources"])


def test_an_abandoned_step_of_another_project_is_never_named(world, boats):
    kites = world.enroll(KITES, "Kites")["id"]
    world.report("S1")
    own, world.run_id = world.run_id, world.start("Fly the kites", repo=KITES)
    world.step("S1", "Fly at night")
    abandon(world, "S1", "walrus-ledger")
    world.select(kites, world.run_ref(kites))
    world.run_id = own
    reply = tree_of(world, boats, "Look into it")
    assert "walrus-ledger" not in str(reply) and "Fly at night" not in str(reply)


def test_a_path_has_the_state_of_its_own_proof_and_a_pinned_one_does_not_guess_it(world, boats):
    """The run has one good report and one good merge, so what was read of the whole run hides each of these."""
    world.report("S1", title="Good report")
    world.report("S2", title="Lost report").unlink()
    world.report("S3", title="Edited report").write_text("Something else.", encoding="utf-8")
    world.step("S4", "Good merge")
    world.close("S4", MERGED)
    world.step("S5", "Stale head")
    world.close("S5", MERGED, claim=H2)
    world.step("S6", "Open pull request")
    world.close("S6", merge="open")
    for title, kind, state, changed in (
        ("Good report", "report", "covered", False),
        ("Lost report", "report", "missing", None),
        ("Edited report", "report", "covered", True),
        ("Good merge", "merge", "covered", False),
        ("Stale head", "merge", "covered", True),
        ("Open pull request", "merge", "missing", None),
    ):
        page = tree_of(world, boats, title)["page"]
        assert next(area for area in page["coverage"] if area["kind"] == kind)["state"] == "covered"
        (proof,) = of_kind(page, kind)
        assert proof["coverage"]["state"] == state, title
        assert wire.freshness(proof) == {None: "unknown", True: "changed", False: "same"}[changed], title
        asked = {"op": "tree", "project": boats, "ref": page["selection"]["ref"]}
        for view in ({"known_at": None, "rev": page["rev"]}, {"known_at": page["read_at"]}):
            (pinned,) = of_kind(world.ask_map({**asked, **view})["page"], kind)
            assert pinned == {**proof, "latest": None}, "what it is at now is not what was known then"
