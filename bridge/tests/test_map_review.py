"""The worker's bounded lookback, through a real map and the command's checked wire."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_map_questions import COLD, Rack
from test_map_routes import KITES, OPERATOR
from test_memory_routes import PANE_OF

from tldrack.main import main
from tldrack.project_map import cli, near, review, wire

EXCHANGE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-review.json").read_text())
REQUEST = EXCHANGE["request"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    rack = Rack(tmp_path, monkeypatch)
    yield rack
    rack.httpd.shutdown()
    rack.httpd.server_close()


def lookup(world, session="rs-dev-a"):
    response, raw = world.rack.call("POST", "/map", REQUEST, pane=PANE_OF[session])
    assert response.status == 200 and response.getheader("Cache-Control") == "no-store"
    return review.check_reply(json.loads(raw))


def test_project_from_pane_only(world):
    boats = world.enroll()["id"]
    assert lookup(world) == {"project": boats, "open": 0, "rows": []}
    world.refused("no_session", REQUEST, headers=OPERATOR)
    world.refused("no_session", REQUEST, session="rs-dev-e")
    world.refused("unknown_project", REQUEST, session="rs-dev-d")
    kites = world.enroll(KITES, "Kites")["id"]
    world.write(kites, "New kite", None, by="rs-dev-b")
    assert lookup(world, "rs-dev-b")["project"] == kites
    assert lookup(world)["rows"] == []
    world.refused("invalid", {**REQUEST, "project": kites}, session="rs-dev-a")
    world.operate({"op": "configure", "project": boats, "if_rev": 1, "enabled": False, "label": None})
    world.refused("off", REQUEST, session="rs-dev-a")


def test_current_answers_duplicates_and_disputed_decisions_are_only_suggestions(world):
    boats = world.enroll()["id"]
    card = world.write(boats, "Fold in half")
    settled = world.keep(boats, "What to fold next", state="settled", scope=COLD, reason="Dry", evidence=[card])
    adverse = world.contradicts(boats, "Paper splits", settled, reason="Below freezing?")
    first = world.keep(boats, "Try glue?", test="Glue one hull", evidence=[card])
    second = world.keep(boats, "TRY GLUE?", test="Compare paste", evidence=[card])
    world.keep(boats, "Which sail?", evidence=[card])
    world.write(boats, "Another result", None)
    before = world.events()
    reply = lookup(world)
    kinds = {row["kind"]: row for row in reply["rows"]}
    assert reply["open"] == 3
    assert set(kinds) == set(review.LIMITS)
    assert {kinds["duplicate"]["ref"], kinds["duplicate"]["related"]} == {first, second}
    assert kinds["changed"]["ref"] == adverse and kinds["changed"]["related"] == settled
    assert kinds["stale"]["ref"] == card and kinds["stale"]["related"] == settled
    checks = [row for row in reply["rows"] if row["kind"] == "check"]
    assert len(checks) == 2
    assert "Below zero" in checks[0]["text"] and "More at stake" in checks[0]["text"]
    assert lookup(world) == reply and world.events() == before
    world.changes(boats, first, state="parked", reason="Await rain")
    after = lookup(world)
    assert after["open"] == 2 and all(row["kind"] != "duplicate" for row in after["rows"])


def test_visibility_before_counts_and_ranking(world, monkeypatch):
    boats = world.enroll()["id"]
    shown = world.write(boats, "Visible", None, outcome="A\nclaim")
    before = lookup(world)
    assert "A claim" in before["rows"][0]["text"]
    world.opens(boats, shown, 0)
    world.keep(boats, "Uncited", test="Secret")
    report = world.report("S1")
    world.read(boats)
    world.keep(boats, "With proof", evidence=[world.ref(boats, "report", "S1")])
    assert lookup(world)["open"] == 1
    report.unlink()

    def forbidden(*_args, **_kwargs):
        pytest.fail("opened operator history")

    monkeypatch.setattr("tldrack.project_map.return_point.ReturnPoints.of", forbidden)
    assert lookup(world) == before


def test_exchange_and_utf8_limits(monkeypatch):
    assert review.check_request(REQUEST) == REQUEST
    reply = dict(EXCHANGE["reply"])
    assert review.check_reply(reply) == reply
    row = reply["rows"][0]
    for invalid in [[row] * 3, [{**row, "text": "🔥" * 59}], [{**row, "text": "a\n"}], [{**row, "goal": "x"}]]:
        with pytest.raises(wire.MapInvalid):
            review.check_reply({**reply, "rows": invalid})

    def call(path, asked, **_):
        assert (path, asked) == (wire.MAP_ROUTE, REQUEST)
        return reply

    monkeypatch.setattr(cli, "call", call)
    runner = CliRunner()
    longest = {**row, "ref": "decision-" + "a" * 12, "related": "decision-" + "b" * 12, "text": "🔥" * 58}
    reply["rows"] = [{**longest, "kind": kind} for kind, limit in review.LIMITS.items() for _ in range(limit)]
    run = runner.invoke(main, ["map", "review"], catch_exceptions=False)
    assert run.exit_code == 0 and len(run.output.encode()) <= near.MAP_NEAR_MAX_BYTES
    assert "before 2 · after 2" in run.output and row["source"] in run.output
    reply["rows"] = []
    assert "No proposals." in runner.invoke(main, ["map", "review"]).output
    reply["rows"] = [{"approval": True}]
    assert runner.invoke(main, ["map", "review"]).exit_code == 1
