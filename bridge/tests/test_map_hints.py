"""Operator link inspection and correction over HTTP on the map's two-repository fixture."""

import json
import sqlite3
from pathlib import Path

import pytest
from lead_fakes import H2
from test_map_features import new, rules
from test_map_questions import COLD, Rack
from test_map_routes import KITES, OPERATOR
from test_map_run_sources import MERGED, PLAN

from tldrack.plans import plan_key

from tldrack.project_map import features, hint_routes, hints, wire


def test_the_exchange_the_inspector_reads():
    fixture = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-links.json"
    exchange = json.loads(fixture.read_text())
    for key in ("request", "correction"):
        assert hint_routes.check_request(exchange[key]) == exchange[key]
    assert hint_routes.check_links_reply(exchange["reply"]) == exchange["reply"]
    assert hint_routes.check_receipt(exchange["receipt"]) == exchange["receipt"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    rack = Rack(tmp_path, monkeypatch)
    rack.project = rack.enroll()["id"]
    yield rack
    rack.httpd.shutdown()
    rack.httpd.server_close()


def post(world, asked):
    response, raw = world.rack.call("POST", "/map", asked, headers=OPERATOR)
    assert response.status == 200, raw
    assert response.getheader("Cache-Control") == "no-store"
    return hint_routes.OPS[asked["op"]].check(json.loads(raw))


def request(world, record, dismissed=False):
    return {"op": "links", "project": world.project, "record": record, "dismissed": dismissed}


def links(world, record, standing="suggested"):
    reply = post(world, request(world, record, standing in ("hidden", "rejected")))
    return [row for row in reply["links"] if row["standing"] == standing]


def press(world, record, row, action="confirm", number=1):
    return {
        "op": "correct_link",
        "project": world.project,
        "record": record,
        "link": row["link"],
        "action": action,
        "press": f"change-{number}",
        "if_event": row["event"],
    }


def pair(world):
    first = world.write(world.project, "Hinge", scope=COLD)
    second = world.write(world.project, "Wax", scope={**COLD, "paths": ["src/wax.py"]})
    return first, second


def test_mutual_one_event_and_undo_without_changing_records_or_access(world):
    a, b = pair(world)
    wanted = rules(new(1, "Seams", "src/**"))
    features.commit_rules(world.map.store, world.project, wanted, if_version=0, press="feature-1", asked={})
    layout = world.table("map_features")
    before = world.events()
    (row,) = links(world, a)
    (back,) = links(world, b)
    assert row["link"] == back["link"] and row["title"] == "Wax" and back["title"] == "Hinge"
    assert row["why"] == "shared path src/" and len(set(row["sources"])) == 2
    asked = press(world, a, row)
    for request_ in (asked, request(world, a)):
        world.refused("not_operator", request_)
        world.refused("not_operator", request_, session="rs-dev-a", headers=OPERATOR)
        world.refused("invalid", {**request_, "actor": "operator"}, headers=OPERATOR)
    assert post(world, asked) == post(world, asked) == {"ok": True, "event": 1}
    world.refused("press_conflict", {**asked, "action": "hide"}, headers=OPERATOR)
    world.refused("bad_transition", press(world, b, back, "reject", 2), headers=OPERATOR)
    (confirmed,) = links(world, b, "confirmed")
    assert confirmed["event"] == 1
    assert post(world, press(world, b, confirmed, "undo", 2))["event"] == 2
    assert links(world, a) == [{**row, "event": 2}]
    assert world.events() == before and layout and world.table("map_features") == layout
    assert len(world.table("map_link_events")) == 2
    for verb in ("DELETE FROM map_link_events", "UPDATE map_link_events SET action='hide'"):
        with pytest.raises(sqlite3.IntegrityError), world.map.store.db.write() as conn:
            conn.execute(verb)


def test_reject_survives_rebuild_and_unrelated_events_but_not_changed_evidence(world):
    a, b = pair(world)
    source = links(world, a, "exact")[0]["to_id"]
    idea = world.keep(world.project, "Paint", origin=source, scope=COLD)
    assert not any(row["title"] == "Paint" for row in links(world, a))
    row = next(row for row in links(world, b) if row["title"] == "Paint")
    post(world, press(world, b, row, "reject"))
    world.map.store.rebuild_index(world.project)
    world.write(world.project, "Elsewhere")
    assert not links(world, idea)
    (rejected,) = links(world, idea, "rejected")
    assert rejected["link"] == row["link"]
    world.changes(world.project, idea, scope={**COLD, "paths": ["src/wax.py"]})
    (changed,) = links(world, idea)
    assert changed["why"] == "same path src/wax.py" and changed["link"] != row["link"]
    world.refused("unknown_ref", press(world, idea, rejected, "undo", 2), headers=OPERATOR)
    assert world.map.store.read_as_of(world.project).items([idea])[idea]["state"] == "open"


def test_only_visible_terms_and_sources_contribute(world):
    a = world.write(world.project, "Cold seam", outcome="Beeswax under pressure")
    assert not links(world, a)
    world.write(world.project, "Cold seam", outcome="Beeswax under pressure", by="rs-dev-b")
    world.write(world.project, "Mirror", outcome="Beeswax under pressure", by="rs-dev-b")
    assert not links(world, a)
    world.write(world.enroll(KITES)["id"], "Outside", outcome="Beeswax under pressure", by="rs-dev-b")
    hidden = world.read_report(world.project, "S1")
    bad = world.write(world.project, "Unavailable", evidence=[hidden], outcome="Beeswax under pressure", by="rs-dev-b")
    world.refused("unknown_ref", request(world, bad), headers=OPERATOR)
    world.write(world.project, "Seal under pressure", outcome="Try a different seal", by="rs-dev-b")
    assert not links(world, a)


def test_inaccessible_records_neither_match_nor_dilute_a_visible_match(world):
    a = world.write(world.project, "Brass plate", outcome="Steel hinge")
    world.write(world.project, "Brass hinge", outcome="Steel pin", by="rs-dev-b")
    (row,) = links(world, a)
    world.write(world.project, "Brass hinge", outcome="Steel pin")
    missing = world.read_report(world.project, "S1")
    world.write(world.project, "Steel hinge", outcome="Brass plate", evidence=[missing], by="rs-dev-b")
    assert links(world, a) == [row]


def test_shared_words_are_explained_and_self_citations_do_not_corroborate(world):
    a = world.write(world.project, "Brass hinge", outcome="Fits")
    b = world.write(world.project, "Hinge gauge", outcome="Measure brass pin", by="rs-dev-b")
    (row,) = links(world, a)
    assert row["terms"] == ["brass", "hinge"] and row["basis"] == "shared_terms"
    assert row["link"] == links(world, b)[0]["link"]
    world.write(world.project, "Brass hinge again", outcome="Measure", evidence=[a], by="rs-dev-b")
    assert links(world, a) == [row]


def test_an_obsolete_head_disappears_even_before_reindexing(world):
    world.step("S1", "Results")
    world.close("S1", MERGED)
    world.read(world.project)
    merge = world.ref(world.project, "merge", "S1")
    a = world.write(world.project, "First", scope=COLD)
    b = world.write(world.project, "Second", scope=COLD, evidence=[merge])
    (row,) = links(world, a)
    assert row["basis"] == "shared_path"
    world.close("S1", MERGED, claim=H2)
    assert not links(world, a)
    world.refused("unknown_ref", press(world, a, row), headers=OPERATOR)
    world.refused("unknown_ref", request(world, b), headers=OPERATOR)


def title_guess(world):
    world.fill()
    page = world.read(world.project)
    record = next(row["id"] for row in page["records"] if row["title"] == "1.2 Demo")
    return record, next(row for row in links(world, record) if row["basis"] == "title_id")


def test_stored_ids_are_exact_and_title_rules_can_be_hidden_and_restored(world):
    record, row = title_guess(world)
    exact = links(world, record, "exact")
    assert "verified_merge" in {row["basis"] for row in exact}
    world.refused("bad_transition", press(world, record, exact[0]), headers=OPERATOR)
    post(world, press(world, record, row, "hide"))
    assert row not in links(world, record)
    (hidden,) = links(world, record, "hidden")
    post(world, press(world, record, hidden, "undo", 2))
    assert links(world, record, "exact") == exact
    assert any(link["link"] == row["link"] for link in links(world, record))
    world.plans.forget(plan_key(PLAN))
    assert not links(world, record)
    world.refused("unknown_ref", press(world, record, row, "confirm", 3), headers=OPERATOR)


def test_duplicate_sources_malformed_ends_and_unbounded_log_are_refused(world, monkeypatch):
    a, _ = pair(world)
    reply = post(world, request(world, a))
    (row,) = links(world, a)
    for change in ({"sources": row["sources"] * 2}, {"from_id": row["to_id"]}, {"standing": "exact"}, {"why": "bad\nline"}):
        with pytest.raises(wire.MapInvalid):
            hint_routes.check_links_reply({**reply, "links": [{**row, **change}]})
    kept = {**row, "standing": "confirmed", "basis": "operator", "terms": []}
    assert hint_routes.check_links_reply({**reply, "links": [kept]})["links"] == [kept]
    monkeypatch.setattr(hints, "MAP_EVENTS_MAX", 0)
    world.refused("full", press(world, a, row), headers=OPERATOR)


def test_a_suggestion_cannot_change_a_stored_edge_or_supply_a_source(world):
    a, b = pair(world)
    world.joins(world.project, "follows", a, b, standing="suggested", basis="proposed")
    (row,) = links(world, a)
    assert row["basis"] == "shared_path"
    post(world, press(world, a, row))
    edges, _ = world.map.store.read_as_of(world.project).edges([a])
    assert [edge["standing"] for edge in edges] == ["suggested"]
    assert len(links(world, b, "confirmed")) == 1


def test_a_long_citation_chain_is_never_returned_as_an_incomplete_list(world):
    a, b = pair(world)
    chain = b
    for i in range(wire.MAP_EVIDENCE_MAX):
        chain = world.write(world.project, f"Layer {i}", scope=COLD, evidence=[chain])
    world.joins(world.project, "follows", chain, a)
    assert not links(world, chain)
    assert not any(row["title"] == "Layer 19" for row in links(world, a))


def test_repeated_citations_and_oversized_words_are_not_more_evidence(world):
    term = "x" * (wire.MAP_LINE_MAX + 1)
    a = world.write(world.project, "Red", outcome="Dry " + term)
    world.write(world.project, "Blue", outcome=term + " dry", by="rs-dev-b")
    assert not links(world, a)
    source = links(world, a, "exact")[0]["to_id"]
    b = world.write(world.project, "Green", scope=COLD, evidence=[a, source])
    world.write(world.project, "White", scope=COLD)
    (row,) = links(world, b)
    assert len(row["sources"]) == len(set(row["sources"])) == 3


def test_recheck_project_settings_after_matching(world, monkeypatch):
    a, _ = pair(world)
    (row,) = links(world, a)
    load = hints._load

    def changed(call):
        data = load(call)
        call.rack.store.change_project(call.project.id, if_rev=call.project.rev, label="New name")
        return data

    monkeypatch.setattr(hints, "_load", changed)
    world.refused("unknown_project", press(world, a, row), headers=OPERATOR)
    assert not world.table("map_link_events")


@pytest.mark.parametrize("action", ["reject", "hide"])
def test_a_session_never_sees_the_guess_or_learns_of_the_correction(world, action):
    record, guess = title_guess(world)
    asked = press(world, record, guess, action)
    pane = {"session": "rs-dev-a", "headers": OPERATOR}
    world.refused("not_operator", asked, **pane)
    world.refused("not_operator", request(world, record, dismissed=True), **pane)
    assert not world.table("map_link_events")

    def session_reads():
        selection = {"project": world.project, "ref": record, "known_at": None}
        return [world.ask_map({"op": op, **selection}, **pane) for op in ("select", "tree")]

    before = session_reads()
    for shown in (before[0], before[1]["page"]):
        assert shown["edges"] and all(edge["standing"] == "exact" for edge in shown["edges"])
        assert guess["to_id"] not in json.dumps(shown)
    post(world, asked)
    assert session_reads() == before
    assert len(world.table("map_link_events")) == 1
