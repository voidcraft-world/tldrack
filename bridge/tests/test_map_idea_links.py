"""An operator's links join independent histories without publishing them to the map."""

import json
import sqlite3

import pytest
from test_map_goals import says
from test_map_routes import KITES, OPERATOR
from test_map_visibility import Rack

from tldrack.findings import FindingDecision
from tldrack.project_map import wire


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


def ask(rack, request):
    response, text = rack.rack.call("POST", "/map", request, headers=OPERATOR)
    assert response.status == 200, text
    return json.loads(text)


def create(rack, project, state="active"):
    request = {"op": "create_goal", "press": "press-goal", "project": project, "state": state, "reason": None, "says": says()}
    return ask(rack, request)["goals"][0]


def requests(idea, goal, finding):
    read = {"op": "idea_links", "project": idea["project"], "idea": idea["id"]}
    change = {**read, "if_rev": idea["rev"]}
    return (
        read,
        {**change, "op": "link_idea", "press": "press-link", "goal": goal["id"], "goal_rev": goal["rev"]},
        {**change, "op": "attach_finding", "press": "press-defect", "finding": finding},
    )


def test_parked_through_resolve_and_reopen_and_invisible_to_sessions(rack):
    project = rack.enroll()["id"]
    goal = create(rack, project)
    parked = rack.decide(rack.pin(project)["idea"], "park", revisit="After rain")
    second = rack.pin(project, "Try oil?", press="press-second")["idea"]
    finding = rack.finding(description="Fold tears")
    read, link, attach = requests(parked, goal, finding)
    before = rack.select(project, None, session="rs-dev-a")
    for request in (read, link, attach, rack.decision(parked, "reopen")):
        rack.refused("not_operator", request, session="rs-dev-a", headers=OPERATOR)
        rack.refused("not_operator", request)
        rack.refused("invalid", {**request, "actor": "operator"}, headers=OPERATOR)
    for change in (link, attach):
        assert ask(rack, change) == {"ok": True, "replayed": False}
        assert ask(rack, change)["replayed"]
        assert ask(rack, {**change, "press": change["press"] + "-again"})["replayed"]
    ask(rack, {**link, "idea": second["id"], "if_rev": second["rev"], "press": "press-link-second"})
    rack.map.store.rebuild_index(project)
    assert rack.select(project, None, session="rs-dev-a") == before
    assert rack.history(parked)[0] == parked
    assert len(rack.history(parked)) == 2
    for rev, decision, state, reason in [(1, "resolve", "resolved", "New fold"), (2, "reopen", "open", "Torn again")]:
        rack.stores.findings.transition(FindingDecision(decision=decision, id=finding, if_rev=rev, reason=reason))
        reply = ask(rack, read)
        assert reply["goals"] == [goal]
        first, other = reply["questions"]
        assert first["idea"] == parked and other["idea"] == second
        assert list(first["goals"]) == list(other["goals"]) == [goal["id"]]
        assert [item["finding"] for item in first["findings"]] == [
            {"id": finding, "title": "Fold tears", "state": state, "actor": "operator", "reason": reason}
        ]
        assert not other["findings"]
    from tldrack.project_map.idea_routes import check_links_reply

    with pytest.raises(wire.MapInvalid):
        check_links_reply({**reply, "findings_on": False})
    rack.switch(finding=False)
    hidden = ask(rack, read)
    assert not hidden["findings_on"] and finding not in json.dumps(hidden)
    assert hidden["questions"][0]["findings"] == [{"link": first["findings"][0]["link"], "finding": None}]
    rack.refused("unknown_ref", attach, headers=OPERATOR)
    rack.switch(finding=True)
    assert ask(rack, read) == reply
    assert rack.decide(parked, "reopen", press="press-back")["state"] == "open"
    assert ask(rack, attach)["replayed"]
    for verb in ("DELETE FROM map_idea_links", "UPDATE map_idea_links SET target = 'wrong'"):
        with pytest.raises(sqlite3.IntegrityError), rack.map.store.db.write() as conn:
            conn.execute(verb)


def test_foreign_unknown_stale_and_conflicting_presses(rack, monkeypatch):
    boats, kites = rack.enroll()["id"], rack.enroll(KITES, "Kites")["id"]
    goal = create(rack, boats)
    idea = rack.pin(boats)["idea"]
    read, link, attach = requests(idea, goal, rack.finding())
    foreign = rack.start("Kites", repo=KITES)
    for bad in (
        {**link, "goal": create(rack, kites)["id"]},
        {**attach, "finding": rack.finding(2, run=foreign)},
        {**attach, "finding": rack.finding(3, step="S9")},
        {**read, "idea": "idea-000000000000"},
        {**link, "project": kites},
    ):
        rack.refused("unknown_ref", bad, headers=OPERATOR)
    rack.refused("invalid", {**attach, "finding": "wrong"}, headers=OPERATOR)
    rack.refused("stale_rev", {**link, "goal_rev": goal["rev"] + 1}, headers=OPERATOR)
    ask(rack, link)
    rack.refused("press_conflict", {**attach, "press": link["press"]}, headers=OPERATOR)
    with monkeypatch.context() as patch:
        patch.setattr(wire, "MAP_REPLY_MAX", 1)
        rack.refused("full", attach, headers=OPERATOR)
    changed = rack.decide(idea, "park")
    assert rack.refused("stale_rev", attach, headers=OPERATOR)["current"] == changed
    assert not ask(rack, read)["questions"][0]["findings"]


def test_switch_changes_and_a_revision_race_leave_no_link(rack, monkeypatch):
    from tldrack.project_map import ideas

    boats = rack.enroll()["id"]
    goal = create(rack, boats)
    idea = rack.pin(boats)["idea"]
    read, link, attach = requests(idea, goal, rack.finding())
    for replies in ((True, False), (True, True, False)):
        with monkeypatch.context() as patch:
            values = iter(replies)
            patch.setattr(ideas, "_on", lambda _call, values=values: next(values))
            rack.refused("unknown_ref", attach, headers=OPERATOR)
    with monkeypatch.context() as patch:
        patch.setattr(ideas, "_newest", lambda *_args: (0, 0))
        rack.refused("bad_transition", link, headers=OPERATOR)
    ask(rack, link)
    token = ask(rack, read)["questions"][0]["goals"][goal["id"]]
    ended = ask(
        rack,
        {
            "op": "revise_goal",
            "project": boats,
            "goal": goal["id"],
            "if_rev": goal["rev"],
            "state": "ended",
            "reason": "Finished",
            "press": "press-end",
            "says": says(),
        },
    )["goals"][0]
    rack.refused("bad_transition", {**link, "goal_rev": ended["rev"], "press": "press-ended"}, headers=OPERATOR)
    ask(rack, removal(idea, token))
    other = rack.pin(boats, press="press-other")["idea"]
    ask(rack, {**attach, "idea": other["id"], "if_rev": other["rev"]})
    assert ask(rack, read)["questions"] == [{"idea": idea, "goals": {}, "findings": []}]


def test_reply_rejects_another_project_missing_goal_and_wrong_selection(rack):
    from tldrack.project_map.idea_routes import check_links_reply

    boats = rack.enroll()["id"]
    idea = rack.pin(boats)["idea"]
    reply = ask(rack, {"op": "idea_links", "idea": idea["id"], "project": boats})
    for changed in (
        {"project": "prj-000000000000"},
        {"questions": [{**reply["questions"][0], "goals": {"goal-000000000000": "sha256:" + "1" * 64}}]},
        {"idea": "idea-000000000000"},
    ):
        with pytest.raises(wire.MapInvalid):
            check_links_reply({**reply, **changed})


def removal(idea, token, press="press-remove"):
    return {
        "op": "remove_idea_link",
        "project": idea["project"],
        "idea": idea["id"],
        "if_rev": idea["rev"],
        "press": press,
        "link": token,
    }


@pytest.mark.parametrize("kind", ["goal", "finding"])
def test_remove_and_restore_only_the_seen_link_even_at_capacity(rack, monkeypatch, kind):
    project = rack.enroll()["id"]
    goal = create(rack, project)
    idea = rack.pin(project)["idea"]
    read, link, attach = requests(idea, goal, rack.finding())
    add = link if kind == "goal" else attach
    events = rack.events()

    def token():
        row = ask(rack, read)["questions"][0]
        return row["goals"].get(goal["id"]) if kind == "goal" else next((entry["link"] for entry in row["findings"]), None)

    ask(rack, add)
    original = token()
    assert original
    remove = removal(idea, original)
    rack.refused("not_operator", remove, session="rs-dev-a", headers=OPERATOR)
    rack.refused("not_operator", remove)
    rack.refused("invalid", {**remove, "link": add[kind]}, headers=OPERATOR)
    rack.refused("stale_rev", {**remove, "if_rev": idea["rev"] + 1}, headers=OPERATOR)
    assert token() == original
    assert not ask(rack, remove)["replayed"]
    assert ask(rack, remove)["replayed"]
    assert ask(rack, {**remove, "press": "press-again"})["replayed"]
    assert ask(rack, add)["replayed"]
    assert token() is None
    assert not ask(rack, {**add, "press": "press-restore"})["replayed"]
    restored = token()
    assert restored and restored != original
    assert ask(rack, {**remove, "press": "press-old"})["replayed"]
    assert token() == restored
    with monkeypatch.context() as patch:
        patch.setattr(wire, "MAP_REPLY_MAX", 3)
        assert not ask(rack, removal(idea, restored, "press-full"))["replayed"]
        rack.refused("full", {**add, "press": "press-too-many"}, headers=OPERATOR)
    assert token() is None
    assert rack.events() == events
    with rack.map.store.db.read() as conn:
        rows = conn.execute("SELECT action FROM map_idea_links WHERE project = ? ORDER BY event", (project,))
        assert [row[0] for row in rows] == ["linked", "removed", "linked", "removed"]


def test_remove_an_unavailable_finding_without_reading_or_disclosing_it(rack, monkeypatch):
    from tldrack.project_map import ideas

    project = rack.enroll()["id"]
    idea = rack.pin(project)["idea"]
    found = rack.finding(description="The paper tears")
    read, _, attach = requests(idea, create(rack, project), found)
    ask(rack, attach)
    with rack.runs.db.write() as conn:
        conn.execute("UPDATE lead_steps SET worker_lineage = NULL WHERE run_id = ? AND step_id = 'S2'", (rack.run_id,))
    reply = ask(rack, read)
    (entry,) = reply["questions"][0]["findings"]
    assert entry["finding"] is None
    assert found not in json.dumps(reply) and "The paper tears" not in json.dumps(reply)
    rack.switch(finding=False)
    with monkeypatch.context() as patch:
        patch.setattr(ideas, "_findings", lambda *_: pytest.fail("removal opened a finding"))
        assert ask(rack, removal(idea, entry["link"])) == {"ok": True, "replayed": False}
    rack.switch(finding=True)
    assert not ask(rack, read)["questions"][0]["findings"]
