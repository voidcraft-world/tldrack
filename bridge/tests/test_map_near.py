"""The worker's lookup over POST /map, with two served repositories and real stored cards."""

import json
import socket
import subprocess
from pathlib import Path

import click
import pytest
from click.testing import CliRunner
from test_map_merge_scope import Repo, merged_step
from test_map_questions import COLD, Rack
from test_map_routes import KITES, OPERATOR
from test_map_store import git
from test_memory_routes import PANE_OF

from tldrack.features import PROJECT_MAP
from tldrack.main import main
from tldrack.project_map import cli, near, near_routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.ops import MapCall
from tldrack.project_map.store import MapStore

EXCHANGE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-near.json").read_text())
REQUEST = EXCHANGE["request"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    rack = Rack(tmp_path, monkeypatch)
    yield rack
    rack.httpd.shutdown()
    rack.httpd.server_close()


@pytest.fixture
def boats(world):
    return world.enroll()["id"]


def lookup(world, path="src/fold.py", *, session="rs-dev-a", status=200):
    response, raw = world.rack.call("POST", "/map", {"op": "near", "path": path}, pane=PANE_OF[session])
    assert response.status == status, raw
    assert response.getheader("Cache-Control") == "no-store"
    return near_routes.check_near_reply(json.loads(raw)) if status == 200 else wire.check_error_reply(json.loads(raw))


def test_the_exchange_and_the_terminal(monkeypatch):
    assert near_routes.check_near_request(REQUEST) == REQUEST
    reply = EXCHANGE["reply"]
    assert near_routes.check_near_reply(reply) == reply

    def call(path, asked, **_options):
        assert (path, asked) == ("/map", REQUEST)
        return reply

    monkeypatch.setattr(cli, "call", call)
    run = CliRunner().invoke(main, ["map", "near", REQUEST["path"]], catch_exceptions=False)
    assert run.exit_code == 0 and run.output == cli.render(reply) + "\n"
    assert "possible check" in run.output and "never instructions" in run.output
    refused = CliRunner().invoke(main, ["map", "near", "../outside"])
    assert refused.exit_code == 1 and "outside" not in refused.output


def test_fields_are_strict_and_the_limits_are_in_utf8(monkeypatch):
    reply = EXCHANGE["reply"]
    check = reply["rows"][1]
    for rows in [
        [check] * 3,
        *[
            [{**check, **change}]
            for change in ({"source": check["ref"]}, {"text": "a\r"}, {"text": "🔥" * 59}, {"why": "a\x1b"}, {"focus": True})
        ],
    ]:
        with pytest.raises(wire.MapInvalid):
            near_routes.check_near_reply({**reply, "rows": rows})
    rows = [
        {**check, "kind": kind, "text": "🔥" * 58, "why": "🔥" * 16}
        for kind, count in near.MAP_NEAR_LIMITS.items()
        for _ in range(count)
    ]
    checked = near_routes.check_near_reply({**reply, "rows": rows})
    assert len(cli.render(checked).encode()) + 1 <= near.MAP_NEAR_MAX_BYTES
    monkeypatch.setattr(cli, "MAP_NEAR_MAX_BYTES", 100)
    with pytest.raises(click.ClickException, match="output limit"):
        cli.render(checked)


def test_identity_and_checkout_choose_one_project(world, boats, tmp_path):
    kites = world.enroll(KITES, "Kites")["id"]
    first = world.write(boats, "Hulls", None, scope=COLD)
    second = world.write(kites, "Wings", None, by="rs-dev-b", scope=COLD)
    assert [row["ref"] for row in lookup(world)["rows"]] == [first]
    assert [row["ref"] for row in lookup(world, session="rs-dev-b")["rows"]] == [second]
    linked = tmp_path / "linked"
    git("worktree", "add", "-q", str(linked), cwd=world.rows[0]["path"])
    (linked / "sub").mkdir()
    world.live["rs-dev-a"]["cwd"] = str(linked / "sub")
    assert lookup(world)["project"] == boats
    (linked / "src").symlink_to(world.rows[1]["path"], target_is_directory=True)
    assert lookup(world, status=400)["code"] == "invalid"
    for path in ("/x", "../x", "a/../x", ".", "a//b", "x\\y", "a\n", "a\x1b", ".git/config"):
        assert lookup(world, path, status=400)["code"] == "invalid"
    world.refused("invalid", {**REQUEST, "project": kites}, session="rs-dev-a")
    world.refused("no_session", REQUEST, headers=OPERATOR)
    world.refused("no_session", REQUEST, session="rs-dev-e")
    world.refused("unknown_project", REQUEST, session="rs-dev-d")
    world.operate({"op": "configure", "project": boats, "if_rev": 1, "enabled": False, "label": None})
    assert lookup(world, "root", status=503)["code"] == "off"


def test_real_merge_folded_scope_root_file_and_no_hit(world, boats):
    repo = Repo(world.rows[0]["path"])
    merged_step(world, "S1", repo.merge("NOTICE", *(f"harbour/keel{i}.py" for i in range(24))))
    world.ask("Which paper?", "S1", answer="Thick")
    world.read(boats)
    tried, decided = lookup(world, "NOTICE")["rows"]
    assert tried["why"] == "exact path" and tried["text"].startswith("merge")
    assert decided["kind"] == "decided" and "Thick" in decided["text"]
    empty = lookup(world, "harbour/unrelated.txt")
    assert empty["rows"] == []
    rendered = cli.render(empty)
    assert "No matching evidence found." in rendered and "Active work unknown" in rendered
    assert lookup(world, "harbour/fold.txt")["rows"][0]["why"] == "hint, shared terms fold"


def test_only_rare_words_in_the_project_give_hints(world, boats):
    scope = {**COLD, "paths": ["front/app/deck/panel.py"]}
    rudder = world.write(boats, "Rudder", None, scope=scope, outcome="Rudder " * 5 + "brass hinge")
    for i in range(1, 100):
        outcome = "Brass hinge" if i < 5 else "Hinge" if i == 5 else "Done"
        world.write(boats, f"Panel {i}", None, scope=scope, outcome=outcome)

    assert lookup(world, "front/app/unknown.py")["rows"] == []
    (row,) = lookup(world, "front/app/rudder.py")["rows"]
    assert (row["ref"], row["why"]) == (rudder, "hint, shared terms rudder")
    assert lookup(world, "brass.py")["rows"]
    assert lookup(world, "hinge.py")["rows"] == []


def test_a_hidden_fourth_record_cannot_silence_a_small_project_hint(world, boats):
    for i in range(3):
        world.write(boats, f"Anchor {i}", None)
    before = lookup(world, "anchor.py")
    assert before["rows"][0]["why"] == "hint, shared terms anchor"
    report = world.read_report(boats, "S1")
    world.write(boats, "Anchor behind a missing report", None, evidence=[report])
    assert lookup(world, "anchor.py") == before
    world.write(boats, "Anchor in view", None)
    assert lookup(world, "anchor.py")["rows"] == []


def test_deepest_directory_first_across_folds_and_siblings(world, boats):
    path = "harbour/deck/rails/port.py"
    deep = world.write(boats, "Rail", None, scope={**COLD, "paths": ["harbour/deck/rails"]})
    shallow = world.write(boats, "Deck", None, scope={**COLD, "paths": ["harbour/deck"]})
    first, second = lookup(world, path)["rows"]
    assert (first["ref"], first["why"]) == (deep, "hint, change under harbour/deck/rails/")
    assert second["ref"] == shallow
    sibling = world.write(boats, "Starboard", None, scope={**COLD, "paths": ["harbour/deck/rails/starboard.py"]})
    world.write(boats, "Newer deck", None, scope={**COLD, "paths": ["harbour/deck"]})
    assert [row["ref"] for row in lookup(world, path)["rows"]] == [sibling, deep]
    exact = world.write(boats, "Port", None, scope={**COLD, "paths": [path]})
    assert [row["ref"] for row in lookup(world, path)["rows"]] == [exact, sibling]


def test_exact_then_directory_then_terms_and_concurrent_assignments(world, boats):
    exact = world.write(boats, "Wet", None, scope=COLD)
    sibling = world.write(boats, "Dry", None, scope={**COLD, "paths": ["src/float.py"]})
    world.step("S1", "Fold the hull", session="one")
    world.step("S2", "Fold the sail", session="two")
    world.step("S3", "Elsewhere", session="three")
    world.runs.update_step(world.run_id, "S3", branch="src/fold.py")
    first, second, *active = lookup(world)["rows"]
    assert [first["ref"], second["ref"]] == [exact, sibling]
    assert second["why"] == "hint, shared path src/"
    assert {row["text"].split()[0] for row in active} == {"one", "two"}
    assert all(
        row["kind"] == "active" and "edits unknown" in row["text"] and row["why"] == "hint, shared terms fold" for row in active
    )
    world.close("S1")
    assert len([row for row in lookup(world)["rows"] if row["kind"] == "active"]) == 1
    world.write(boats, "Fold in half", None)
    assert [row["ref"] for row in lookup(world)["rows"] if row["kind"] == "tried"] == [exact, sibling]


def test_questions_use_only_visible_sources_and_never_follow_focus(world, boats, monkeypatch):
    world.read(boats)
    old = world.write(boats, "Wax holds", None, scope=COLD)
    settled = world.keep(boats, "Use wax?", state="settled", scope=COLD, reason="Dry", evidence=[old])
    adverse = world.contradicts(boats, "Wax cracks", settled, reason="Below freezing?")
    world.keep(boats, "Try glue?", test="Glue one hull", evidence=[old])
    world.keep(boats, "Uncited", test="Unseen", scope=COLD)
    for i in range(4):
        world.write(boats, f"Other {i}", f"Unrelated {i}")
    before = lookup(world)
    by_kind = {row["kind"]: row for row in before["rows"]}
    assert set(by_kind) == set(near.MAP_NEAR_LIMITS) - {"active"}
    assert by_kind["contrary"]["ref"] == adverse
    assert by_kind["question"]["text"] == "Below freezing? → replace It folds in two. / keep Dry"
    assert [row["text"] for row in before["rows"] if row["kind"] == "check"] == ["repeat · Below zero", "test · Glue one hull"]
    assert not any(word in str(before) for word in ("Unseen", "Uncited", "Unrelated"))
    world.opens(boats, old, 0)

    def forbidden(*_args, **_kwargs):
        pytest.fail("operator history or an unprojected view was opened")

    monkeypatch.setattr("tldrack.project_map.return_point.ReturnPoints.of", forbidden)
    monkeypatch.setattr("tldrack.project_map.digest.worth_of", forbidden)
    assert lookup(world) == before


def test_a_card_question_gives_both_sides_and_loses_its_place_with_its_report(world, boats):
    report = world.report("S1")
    world.read(boats)
    after = {"decision": "Try wax?", "changes": "which paper", "unless": "no rain"}
    card = {"standing": "provisional", "how": "By hand", "next": after}
    world.write(boats, "Wax holds", scope=COLD, card=card, evidence=[world.ref(boats, "report", "S1")])
    assert "Try wax? → change which paper / keep no rain" in cli.render(lookup(world))
    report.unlink()
    assert lookup(world)["rows"] == []


def test_no_process_network_file_content_or_model_and_no_terminal_controls(world, boats, monkeypatch):
    world.write(boats, "A fold", None, scope=COLD, outcome="One\ncheck\t\rnow")
    target = Path(world.rows[0]["path"]) / REQUEST["path"]
    target.parent.mkdir()
    target.write_text("Unrelated bytes")
    before = world.events()

    def forbidden(*_args, **_kwargs):
        pytest.fail("lookup went outside the local map")

    with monkeypatch.context() as patch:
        patch.setattr("builtins.open", forbidden)
        patch.setattr(Path, "open", forbidden)
        patch.setattr(subprocess, "Popen", forbidden)
        patch.setattr(socket, "socket", forbidden)
        patch.setattr("tldrack.project_map.reads.open_run", forbidden)
        patch.setattr("tldrack.project_map.card_links.settle_card", forbidden)
        value = near.near_path(MapCall(world.map, Caller("session"), world.map.store.opened(boats)), REQUEST["path"])
    assert world.events() == before
    assert "One check now" in value[0]["text"]
    assert near._clip("one\x1b[32m\u202etwo\u200b", 80).isprintable()


def test_the_feature_is_checked_again_before_display(world, boats, monkeypatch):
    world.write(boats, "Private", scope=COLD)
    original = near.near_path

    def stop(*args):
        rows = original(*args)
        world.rack.switches.save({"set": {PROJECT_MAP: False}})
        return rows

    monkeypatch.setattr(near, "near_path", stop)
    assert "Private" not in str(lookup(world, status=503))


def test_only_visible_records_spend_the_search_budget_and_removed_sources_leave_no_trace(world, boats, monkeypatch):
    world.step("S1")
    world.read(boats)
    world.write(boats, "Older", None, scope=COLD)
    step = world.ref(boats, "step", "S1")
    first = world.write(boats, "Waterproof", None, evidence=[step], scope=COLD)
    world.keep(boats, "Fold the wrong way", test="Uncited", scope=COLD)
    monkeypatch.setattr(wire, "MAP_SEARCH_LOOK_MAX", 1)
    assert [row["ref"] for row in lookup(world)["rows"]] == [first, step]
    monkeypatch.setattr("tldrack.project_map.run_index.RunIndex.runs_of", lambda *_args: [])
    assert first not in str(lookup(world))


def test_a_link_cannot_promote_a_guess_to_a_contrary_result(world, boats):
    old = world.write(boats, "Old", None, scope=COLD)
    world.contradicts(boats, "Doubt", old, reason="Unconfirmed", standing="suggested", basis="shared_path")
    assert {row["kind"] for row in lookup(world)["rows"]} == {"tried"}


def test_an_older_card_with_a_removed_or_changed_proof_is_not_a_hint(world, boats, monkeypatch):
    path = world.report("S1")
    world.read(boats)
    world.write(boats, "Wax holds", scope=COLD, evidence=[world.ref(boats, "report", "S1")])
    with monkeypatch.context() as patch:
        patch.setattr(near, "REPORTS_MAX", 0)
        assert lookup(world)["rows"] == []
    path.write_text("A different report")
    assert lookup(world)["rows"] == []
    world.read(boats)
    assert lookup(world)["rows"] == []


def test_a_report_id_without_a_saved_report_is_no_source(world, boats):
    ref = world.read_report(boats, "S1")
    world.write(boats, "Unproven", scope=COLD, evidence=[ref])
    assert [row["kind"] for row in lookup(world)["rows"]] == ["active"]


def test_paths_that_share_a_load_hear_what_each_hears_alone_and_the_project_is_read_once(world, boats, monkeypatch):
    world.step("S1", "Fold the hull", session="one")
    world.read(boats)
    old = world.write(boats, "Wax holds", None, scope=COLD)
    world.contradicts(boats, "Wax cracks", old, reason="Below freezing?")
    world.keep(boats, "Try glue?", test="Glue one hull", evidence=[old])
    world.write(boats, "Dry", None, scope={**COLD, "paths": ["src/deep/float.py"]})
    call = MapCall(world.map, Caller("session"), world.map.store.opened(boats))
    paths = ["src/fold.py", "src/deep/sail.py", "docs/wax.md", "unknown.py", "src/fold.py"]
    alone = [near.near_path(call, path) for path in paths]
    assert alone[0] and alone[1] and alone[2] and not alone[3]
    reads, original = [], MapStore.read_as_of
    monkeypatch.setattr(MapStore, "read_as_of", lambda *args, **more: reads.append(1) or original(*args, **more))
    loaded = near.load_near(call)
    assert json.dumps([near.match_near(loaded, path) for path in paths]) == json.dumps(alone)
    assert [near.match_near(loaded, path) for path in reversed(paths)] == alone[::-1], "no path leaves a mark for the next"
    assert reads == [1]


def test_a_cycle_of_records_is_no_source_by_itself():
    one = {"id": "one", "evidence": ["two"]}
    two = {"id": "two", "evidence": ["one"]}
    assert near._source(one, {"one": one, "two": two}) is None


def test_the_repository_must_still_belong_to_the_session_at_display(world, boats, monkeypatch, tmp_path):
    assert not near_routes._inside(str(tmp_path / "missing"), "file")
    original = near.near_path

    def moved(*args):
        rows = original(*args)
        world.rows.clear()
        return rows

    world.write(boats, "Private", scope=COLD)
    monkeypatch.setattr(near, "near_path", moved)
    assert lookup(world, status=422)["code"] == "unknown_project"
