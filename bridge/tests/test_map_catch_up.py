"""An operator returning to two runs. The inventory comes straight from the stores, including events beyond LEAD's last 40."""

import copy
import dataclasses
import json
from pathlib import Path

import pytest
from test_map_return import Rack
from test_map_routes import BOATS, KITES, OPERATOR, PAGE
from test_map_run_sources import MERGED, WORKER
from test_map_store import edge, pin, read

from tldrack.lead.runs import LeadRuns
from tldrack.project_map import catch_up, catch_up_routes, routes, store, wire
from tldrack.project_map.access import Caller
from tldrack.rack_db import RackDb


@pytest.fixture
def world(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    built.project = built.enroll()["id"]
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


def ask(world, **more):
    request = {"op": "changes_since", "project": world.project, **more}
    response, text = world.rack.call("POST", "/map", request, headers=OPERATOR)
    assert response.status == 200, text
    return catch_up_routes.check_changes_reply(json.loads(text))


def bounds(page):
    return {"rev": page["rev"], "since": page["since"]}


def pages(world, page):
    rows = list(page["changes"])
    while page["next_after"] is not None:
        more = ask(world, **bounds(page), after=page["next_after"], limit=19)
        for key in ("digest", "total", "latest_investigation", "latest_recorded", "since", "rev"):
            assert more[key] == page[key]
        page = more
        rows.extend(page["changes"])
    assert len(rows) == len({row["id"] for row in rows}) == page["total"]
    return rows


def flags(world, runs):
    with world.runs.db.read() as conn:
        return {
            f"lead-{row['id']}": (row["wakes"], row["woken_at"], row["delivered_at"], row["wake_id"])
            for run in runs
            for row in conn.execute("SELECT * FROM lead_events WHERE run_id = ?", (run,))
        }


def test_all_events_across_runs_retries_ties_late_results_and_restart(world):
    project = world.project
    world.fill()
    first = world.run_id
    world.opens(project, world.question(project, "How far?"), 0)
    before = world.kept()
    other = world.start("Other project", repo=KITES)
    second = world.run_id = world.start("Second run", repo=BOATS)
    world.step("S1", "Repeat the check", session="another", lineage=WORKER.replace("2", "3"))
    world.step("S2", "Still at work")
    for i in range(60):
        for run in (first, second):
            world.runs.event(run, "spawned" if i % 2 else "failed", "S1", {"error": "untrusted detail"})
        world.runs.event(other, "other_project")
    question = world.runs.ask(second, "S2", "another", "Which test?", blocking=True)
    world.clock.now += 1
    world.runs.event(second, "resumed")
    inventory = flags(world, [first, second])
    page = ask(world, limit=5)
    assert not page["gap"] and len(page["digest"]) == 3
    assert world.kept() == before
    assert page["latest_investigation"]["question"] == "Which test?"
    assert page["latest_recorded"]["activity"] == "resumed"
    assert flags(world, [first, second]) == inventory
    with world.map.store.db.read() as conn:
        expected = {
            f"map-{r[0]}" for r in conn.execute("SELECT rev FROM map_events WHERE project=? AND kind <> 'history'", (project,))
        }
    world.runs.settle_question(question["id"], state="answered", resolution="The short one")
    world.clock.now += 86400 * 150
    world.close("S1", MERGED)
    world.runs.event(second, "merged", "S1")
    world.select(project, world.run_ref(project))
    rows = pages(world, page)
    assert {row["id"] for row in rows if row["id"].startswith("map-")} == expected
    assert {row["id"] for row in rows if row["id"].startswith("lead-")} == set(inventory)
    assert not any(word in json.dumps(rows) for word in ("other_project", "Other project", "untrusted detail"))
    assert any(row["kind"] == "active" and row["state"] == "working" for row in rows)
    dates = [row["effective_at"] for row in rows]
    assert dates == sorted(dates, key=lambda at: (at is None, -(at or 0)))
    verified = [row for row in rows if row["kind"] == "verified"]
    decision = next(row for row in rows if row["kind"] == "decision" and row["item"]["title"] == "Which way?")
    assert {row["item"]["proof"]["kind"] for row in verified} == {"merge", "report"}
    assert {row["group"] for row in verified} == {decision["item"]["id"]}
    assert len({row["line"] for row in verified}) == 2
    assert all("pr" not in row["item"]["proof"] for row in verified if row["item"]["proof"]["kind"] == "report")
    assert any(row["group"] is None for row in rows)

    db = RackDb(world.map.store.db.path)
    fresh = store.MapStore(db, world.map.store.served, clock=world.clock)
    fresh.rebuild_index(project)
    restarted = routes.MapRoutes(dataclasses.replace(world.map, store=fresh, runs=LeadRuns(db)), log=pytest.fail)
    sent = {"op": "changes_since", "project": project, **bounds(page), "limit": 5}
    status, again = restarted.answer(sent, lambda: Caller(not_operator=None))
    assert status == 200 and again["changes"] == page["changes"] and again["digest"] == page["digest"]
    world.reviews(project, page["rev"], page["reviewed_rev"])
    later = ask(world)
    assert later["since"] == page["rev"]
    assert [row["item"]["title"] for row in later["changes"] if row["kind"] == "verified"] == ["Repeat the check"]
    assert not {row["id"] for row in rows}.intersection(row["id"] for row in later["changes"])
    assert later["latest_investigation"]["item"]["title"] == "Repeat the check"
    world.reviews(project, later["rev"], later["reviewed_rev"])
    assert ask(world)["total"] == 0
    assert world.left(project)["focus"]["point"]["seen"]["title"] == "How far?"


def test_correction_reversal_and_old_proof_arriving_after_review(world):
    project = world.project
    path = world.report("S1")
    world.step("S2")
    world.close("S2")
    key = world.ask("Which fold?", "S1", "S2", answer="First")
    before = ask(world, limit=100)
    world.reviews(project, before["rev"], 0)
    result = next(row["item"] for row in before["changes"] if row["kind"] == "verified")
    missing = next(row["item"] for row in before["changes"] if row["item"].get("proof", {}).get("kind") == "claim")
    path.write_text("Changed", encoding="utf-8")
    with world.runs.db.write() as conn:
        conn.execute("UPDATE decisions SET state='open', answer=NULL, answered_at=NULL WHERE key=?", (key,))
    world.runs.update_step(world.run_id, "S2", state="reopened")
    world.runs.event(world.run_id, "answered", detail={"decision": key})
    world.map.store.append_event(project, read("edge", edge("contradicts", result["id"], missing["id"])))
    world.map.store.append_event(project, read("edge", edge("replaces", result["id"], missing["id"])))
    idea = world.map.store.append_event(project, pin()).item
    world.map.store.append_event(project, read("edge", edge("raises", missing["id"], idea["id"])))
    page = ask(world)
    changes = pages(world, page)
    assert {row["kind"] for row in changes} >= {"contrary", "reversal", "missing", "decision", "idea"}
    lost = next(row for row in changes if row["item"]["id"] == result["id"])
    assert lost["previous"] == result["rev"] and lost["item"]["proof"]["kind"] == "claim"
    assert any(row["item"].get("state") == "asked" and row["previous"] for row in changes)
    assert any(row["state"] == "reopened" for row in changes)
    world.reviews(project, page["rev"], 1)
    world.clock.now -= 60
    world.runs.event(world.run_id, "ready", "S2")
    late = ask(world)
    assert [row["activity"] for row in late["changes"]] == ["ready"]
    assert late["changes"][0]["effective_at"] < page["read_at"]


def test_missing_history_and_changed_scope(world):
    world.fill()
    before = ask(world)
    with world.runs.db.write() as conn:
        conn.execute("DELETE FROM lead_events WHERE run_id=? AND kind='spawned'", (world.run_id,))
    assert ask(world, **bounds(before))["gap"]
    assert ask(world)["gap"]
    world.give_run_to(KITES)
    lost = ask(world, **bounds(before))
    assert lost["gap"] and lost["latest_investigation"] is None
    assert lost["changes"] == []


def test_guards_unknown_cursor_full_and_empty(world, monkeypatch):
    request = {"op": "changes_since", "project": world.project}
    for extra in ({"headers": PAGE}, {"headers": OPERATOR, "session": "rs-dev-a"}):
        world.refused("not_operator", request, **extra)
    for bad in ({"limit": 0}, {"rev": 1}, {"since": 1}, {"since": 1, "rev": 0}, {"after": "lead-9"}, {"extra": True}):
        world.refused("invalid", {**request, **bad}, headers=OPERATOR)
    assert world.events() == 0
    empty = ask(world, rev=0, since=0)
    assert empty["changes"] == [] and empty["latest_investigation"] is None
    world.refused("unknown_ref", {**request, "rev": 0, "since": 0, "after": "lead-9"}, headers=OPERATOR)
    world.refused("ahead", {**request, "rev": 1, "since": 0}, headers=OPERATOR)
    monkeypatch.setattr(store, "MAP_EVENTS_MAX", 0)
    world.refused("full", request, headers=OPERATOR)


def test_exchange_and_corrupt_pages():
    exchange = json.loads(
        (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-catch-up.json").read_text(encoding="utf-8")
    )
    assert catch_up_routes.check_changes_request(exchange["request"]) == exchange["request"]
    reply = exchange["reply"]
    assert catch_up_routes.check_changes_reply(reply) == reply
    for path, value in exchange["invalid"]:
        broken = copy.deepcopy(reply)
        parent = broken
        *parts, field = path.split(".")
        for key in parts:
            parent = parent[int(key) if key.isdigit() else key]
        parent[field] = value
        with pytest.raises(wire.MapInvalid):
            catch_up_routes.check_changes_reply(broken)
    with pytest.raises(wire.MapInvalid):
        catch_up_routes.check_changes_reply({**reply, "changes": reply["changes"] * 2})


def test_partial_index_and_two_versions_of_the_same_decision(world, monkeypatch):
    world.fill()
    project = world.project
    page = world.select(project, world.run_ref(project))
    assert ask(world, rev=page["rev"], since=0)["gap"]
    with world.runs.db.write() as conn:
        conn.execute(
            "UPDATE decisions SET state='withdrawn',answer='Other path' WHERE run_id=? AND state='open'", (world.run_id,)
        )
    rows = pages(world, ask(world))
    versions = [row for row in rows if row["kind"] == "decision" and row["item"]["title"] == "How far?"]
    assert {row["item"]["state"] for row in versions} == {"asked", "withdrawn"}
    assert len({row["group"] for row in versions}) == 1
    monkeypatch.setattr(catch_up, "read_indexed", lambda *_: None)
    world.refused("unknown_ref", {"op": "changes_since", "project": project}, headers=OPERATOR)


def test_digest_ranks_groups_by_evidence_then_by_the_representatives_time(world):
    for number in range(1, 4):
        world.report(f"S{number}", title=f"Check {number}")
    verified = ask(world)
    for number in range(4, 8):
        world.step(f"S{number}", title=f"Try {number}")
    attempts = ask(world, since=verified["rev"], rev=ask(world)["rev"])
    assert [(row["kind"], row["item"]["title"]) for row in attempts["digest"]] == [
        ("attempt", "Try 7"),
        ("attempt", "Try 6"),
        ("attempt", "Try 5"),
    ]
    # A retry on the oldest report cannot move its evidence ahead of the newer reports.
    world.runs.event(world.run_id, "spawned", "S1")
    assert [(row["kind"], row["item"]["title"]) for row in ask(world)["digest"]] == [
        ("verified", "Check 3"),
        ("verified", "Check 2"),
        ("verified", "Check 1"),
    ]


def test_digest_prefers_report_to_ready_and_drops_superseded_proof(world):
    path = world.report("S1")
    before = ask(world)
    assert before["latest_investigation"]["kind"] == "verified"
    assert before["digest"][0]["kind"] == "verified"
    broken = copy.deepcopy(before)
    broken["latest_investigation"]["rev"] = 1
    with pytest.raises(wire.MapInvalid, match="at this revision"):
        catch_up_routes.check_changes_reply(broken)
    source = next(row for row in broken["changes"] if row["item"].get("locator", {}).get("kind") == "report")
    source["item"]["latest"] = source["item"]["revision"]
    with pytest.raises(wire.MapInvalid, match="unknown in a frozen batch"):
        catch_up_routes.check_changes_reply({**before, "changes": [source]})
    path.unlink()
    lost = ask(world)
    assert lost["latest_investigation"]["kind"] == "missing"
    assert [row["kind"] for row in lost["digest"]] == ["missing"]
    assert {"verified", "missing"} <= {row["kind"] for row in lost["changes"]}
