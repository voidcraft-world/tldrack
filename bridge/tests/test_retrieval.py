"""Search runs on invented evidence, including a real pane with a report the operator removes."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_ledger import ingest, line, make_tree, user
from test_map_near import boats, world  # noqa: F401
from test_map_routes import KITES, OPERATOR
from test_memory_routes import PANE_OF

from tldrack import embeddings, memory_cli, retrieval
from tldrack.main import main
from tldrack.project_map import cli, recall, wire
from tldrack.retrieval import Passage, rank

SAMPLE = json.loads((Path(__file__).parents[2] / "schemas/tests/fixtures/map-recall.json").read_text())


def run(*args):
    result = CliRunner().invoke(main, args, catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result.output


def test_rank(monkeypatch):
    docs = [
        Passage("a", "Intermittent checks", "A delay"),
        Passage("b", "Flaky tests", "x"),
        Passage("c", "Broken", "Unrelated"),
        Passage("d", "Tests", "A flaky test"),
    ]
    hits = rank("flaky tests", docs)
    assert hits[-1].why.startswith("related") and hits[-1].doc.ref == "a"
    assert {h.doc.ref for h in rank("flaky tests", docs, False)} == {"b", "d"}
    monkeypatch.setattr(retrieval, "_weights", lambda *_: {})
    assert rank("flaky", docs)[0].doc.ref == "b"
    assert not rank("!!!", docs)
    assert not rank("wheels", docs)
    docs = [
        Passage(str(i), "", value)
        for i, value in enumerate(["keel brass hinge", "keel brass hinge", "brass hinge", "x", "y", "z"])
    ]
    assert rank("keel", docs)[-1].why.startswith("context")
    assert len(rank("keel", docs, False)) == 2


def test_map_pane_and_removed_proof(world, boats):
    request = SAMPLE["request"]
    kites = world.enroll(KITES, "Kites")["id"]
    world.write(kites, "Flaky wings", None, by="rs-dev-b")
    world.refused("invalid", {**request, "project": kites}, session="rs-dev-a")
    world.refused("no_session", request, headers=OPERATOR)
    path = world.report("S1")
    world.read(boats)
    card = world.write(boats, "Intermittent failures", evidence=[world.ref(boats, "report", "S1")])

    def get(**kwargs):
        response, raw = world.rack.call("POST", "/map", {**request, **kwargs}, pane=PANE_OF["rs-dev-a"])
        assert response.status == 200, raw
        assert response.getheader("Cache-Control") == "no-store"
        return recall.check_reply(json.loads(raw))

    assert [r["ref"] for r in get()["rows"]] == [card]
    assert get(related=False)["matches"] == 0
    assert get(kind="idea")["matches"] == 0
    path.unlink()
    assert get() == {"project": boats, "matches": 0, "rows": []}


def test_confirmed_conflict_stays_with_both_sides(world, boats):
    old = world.write(boats, "Wax on sails", None)
    world.contradicts(boats, "Wet sails", old, reason="Tested")
    response, raw = world.rack.call("POST", "/map", {**SAMPLE["request"], "text": "sails"}, pane=PANE_OF["rs-dev-a"])
    assert response.status == 200
    rows = recall.check_reply(json.loads(raw))["rows"]
    assert any("disputed by" in row["text"] for row in rows if row["ref"] == old)
    assert any("contradicts " + old in row["text"] for row in rows)


def test_map_commands_and_shape(monkeypatch):
    def answer(route, asked, **kwargs):
        assert route == "/map"
        assert asked["text"].rstrip("?") == "flaky"
        assert asked["kind"] in ("all", "result")
        return SAMPLE["reply"]

    monkeypatch.setattr(cli, "call", answer)
    assert "result-aaa" in run("map", "search", "flaky")
    assert "result · 1 matching record" in run("map", "ask", "Which results about flaky?")
    assert CliRunner().invoke(main, ["map", "ask", "How many decisions?"]).exit_code == 2
    assert CliRunner().invoke(main, ["map", "search", "\x1b"]).exit_code == 2
    row = SAMPLE["reply"]["rows"][0]
    for changed in ({"matches": 2}, {"rows": [{**row, "kind": "idea"}]}, {"rows": [{**row, "text": "\n"}]}):
        with pytest.raises(wire.MapInvalid):
            recall.check_reply({**SAMPLE["reply"], **changed})


def test_memory_pages_and_byte_cap(monkeypatch):
    def answer(*, query):
        assert query["scope"] == "run" and query["prefix"] == "x/"
        rev = 2 if query["before"] is None else 1
        return {
            "records": [{"scope": "run", "rev": rev, "key": f"x/{rev}", "value": "flaky \x1b\n" + "海" * 400}],
            "next_before": 2 if rev == 2 else None,
        }

    monkeypatch.setattr(memory_cli, "memory_call", answer)
    out = run("memory", "search", "flaky", "--scope", "run", "--prefix", "x/", "--budget", "384")
    assert len(out.encode()) <= 384 and "[x/2 rev 2]" in out and "omitted" in out and "\x1b" not in out
    monkeypatch.setattr(embeddings, "scores", lambda q, texts: [0.87, 0.03])
    hybrid = run("memory", "search", "unrelated", "--semantic", "--scope", "run", "--prefix", "x/", "--budget", "384")
    assert len(hybrid.encode()) <= 384 and "MiniLM on 2" in hybrid and "[x/2 rev 2] semantic" in hybrid and "[x/1" not in hybrid
    assert "No matching" in run("memory", "search", "unrelated", "--scope", "run", "--prefix", "x/")
    monkeypatch.setattr(memory_cli, "memory_call", lambda **_: {"records": [{"scope": "session"}], "next_before": None})
    assert CliRunner().invoke(main, ["memory", "search", "abc"]).exit_code == 1


def test_recall_reads_local_dialogue(tmp_path, monkeypatch):
    claude, _, transcript = make_tree(tmp_path)
    transcript.write_bytes(line(user(0, "intermittent wing failure")))
    root = tmp_path / "ledger"
    monkeypatch.setenv("TLDRACK_LEDGER_DIR", str(root))
    ingest(root, roots=[claude], side=[], settle_seconds=0, costs=tmp_path / "costs")
    assert "wing failure" in run("ledger", "recall", "flaky", "--session", "s-1")
    assert "s-1 #" in run("ledger", "ask", "Which sessions had the most turns?")
    assert "No matching" in run("ledger", "ask", "What session had most interruptions?")
    assert CliRunner().invoke(main, ["ledger", "ask", "Which sessions had the most turns; DELETE"]).exit_code == 2
    assert "No matching" in run("ledger", "recall", "flaky", "--literal")
    assert "No matching" in run("ledger", "recall", "flaky", "--session", "another")
    seen = []

    def score(query, texts):
        seen.extend(texts)
        return [0.72] * len(texts)

    monkeypatch.setattr(embeddings, "scores", score)
    assert "No matching" in run("ledger", "recall", "broken sails", "--session", "somebody-else", "--semantic") and not seen
    assert "wing failure" in run("ledger", "recall", "broken sails", "--session", "s-1", "--semantic")
    assert len(seen) == 1 and "s-1" not in seen[0]
    monkeypatch.setattr("tldrack.ledger.recall.fts_enabled", lambda _: False)
    assert "wing failure" in run("ledger", "recall", "flaky")
    transcript.unlink()
    ingest(root, roots=[claude], side=[], settle_seconds=0, costs=tmp_path / "costs")
    assert "No matching" in run("ledger", "recall", "broken sails", "--semantic") and len(seen) == 1
