"""Request-scoped model inputs. No weights or runtime needed in CI."""

import hashlib
import json
import subprocess
from types import SimpleNamespace

import pytest
from click.testing import CliRunner
from test_map_near import boats, world  # noqa: F401
from test_map_routes import KITES
from test_memory_routes import PANE_OF

from tldrack import _minilm, embeddings, retrieval
from tldrack.main import main
from tldrack.project_map import cli, recall, wire
from tldrack.retrieval import Passage


def test_local_scoring_uses_a_private_pipe_and_validates_every_score(tmp_path, monkeypatch):
    folder = tmp_path / "model"
    monkeypatch.setattr(embeddings, "directory", lambda: folder)
    assert embeddings.scores("invisible", ["text"]) is None
    folder.mkdir(mode=0o700)

    def run(argv, **kwargs):
        assert "invisible" not in str(argv) and "-I" in argv
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        assert kwargs["cwd"] == folder and kwargs["stderr"] == subprocess.DEVNULL
        assert kwargs["input"] == b"invisible\ntext body"
        assert 0 < kwargs["timeout"] <= 10
        if response is None:
            raise subprocess.TimeoutExpired(argv, 1)
        return SimpleNamespace(stdout=response)

    monkeypatch.setattr(embeddings.subprocess, "run", run)
    for response in (None, b"{}", b"[true]", b"bad", b"[0.5,0.2]", b"[NaN]", b"[1.1]", b"[-1.1]"):
        assert embeddings.scores("invisible", ["text\nbody"]) is None, response
    response = b"[0.7]"
    assert embeddings.scores("invisible", ["text body"]) == [0.7]
    with embeddings._slot:
        assert embeddings.scores("busy", ["text"]) is None
    assert embeddings.scores("too many", ["text"] * 129) is None
    folder.chmod(0o755)
    assert embeddings.scores("wrong mode", ["text"]) is None
    assert not list(folder.iterdir())


def test_explicit_install_checks_bytes_before_publishing(tmp_path, monkeypatch):
    data = b"small test weights"
    monkeypatch.setattr(_minilm, "FILES", {"test.bin": (len(data), hashlib.sha256(data).hexdigest())})
    monkeypatch.setattr(embeddings, "directory", lambda: tmp_path / "model")
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(stdout=download)

    monkeypatch.setattr(embeddings.subprocess, "run", run)
    monkeypatch.setattr(embeddings, "scores", lambda query, docs: [0.8, 0.1])
    download = b"wrong test weights"
    runner = CliRunner()
    setup = ["embeddings", "setup"]
    assert runner.invoke(main, setup).exit_code == 1
    assert not list(embeddings.directory().iterdir())
    download = data
    assert runner.invoke(main, setup).exit_code == 0
    assert (embeddings.directory() / "test.bin").read_bytes() == data
    calls.clear()
    assert runner.invoke(main, setup).exit_code == 0
    assert all(call[0] == "uv" for call in calls)
    calls.clear()
    assert runner.invoke(main, ["embeddings", "status"]).exit_code == 0 and not calls


def test_rank_fusion_keeps_citations_rejects_noise_and_falls_back(monkeypatch):
    docs = [
        Passage("a", "", "dog"),
        Passage("b", "", "dog adoption"),
        Passage("c", "", "take home a puppy"),
        Passage("d", "", "database"),
    ]
    keyword = retrieval.rank("dog", docs)
    assert [h.doc.ref for h in keyword] == ["a", "b"]
    monkeypatch.setattr(embeddings, "scores", lambda q, ts: [0.1, 0.77, 0.81, 0.2])
    result = retrieval.retrieve("dog", docs, True, True)
    assert result.embedded == 4
    assert [h.doc.ref for h in result.hits] == ["b", "a", "c"]
    assert result.hits[0].why.startswith("semantic 0.77 + literal")
    assert result.hits[-1].excerpt == "take home a puppy"
    monkeypatch.setattr(embeddings, "scores", lambda q, ts: None)
    assert retrieval.retrieve("dog", docs, True, True) == retrieval.Ranked(keyword, 0)
    assert retrieval.retrieve("dog", docs, True, False) == retrieval.Ranked(keyword)
    assert retrieval.retrieve("dog", [], True, True) == retrieval.Ranked([])


def test_candidates_reserve_room_beyond_the_keyword_matches(monkeypatch):
    docs = [Passage(str(i), "", "cat" if i < 200 else "kitten") for i in range(500)]

    def score(query, texts):
        assert len(texts) == 128 and sum("kitten" in t for t in texts) == 64
        return [0.6 if "kitten" in t else 0.0 for t in texts]

    monkeypatch.setattr(embeddings, "scores", score)
    result = retrieval.retrieve("cat", docs, True, True)
    assert result.hits[1].doc.ref == "200"
    assert len({h.doc.ref for h in result.hits}) == 264


def test_semantic_pane_uses_visible_evidence_only_and_rechecks_reports(world, boats, monkeypatch):
    kites = world.enroll(KITES, "Kites")["id"]
    world.write(kites, "Foreign marker", None, by="rs-dev-b")
    path = world.report("S1")
    world.read(boats)
    card = world.write(boats, "Puppy", evidence=[world.ref(boats, "report", "S1")])
    asked = {"op": "recall", "text": "dog", "kind": "result", "related": True, "semantic": True}

    def get():
        response, raw = world.rack.call("POST", "/map", asked, pane=PANE_OF["rs-dev-a"])
        assert response.status == 200, raw
        return recall.check_reply(json.loads(raw))

    calls = []

    def score(query, texts):
        assert "Foreign marker" not in str(texts)
        calls.append(texts)
        if len(calls) == 2:
            path.unlink()
        return [0.8 if "Puppy" in text else 0.0 for text in texts]

    monkeypatch.setattr(embeddings, "scores", score)
    result = get()
    assert result["embedded"] > 0 and [r["ref"] for r in result["rows"]] == [card]
    assert get() == {"project": boats, "matches": 0, "rows": [], "embedded": 0}
    assert not get()["rows"] and "Puppy" not in str(calls[2:])
    for extra in ({"related": False}, {"semantic": 1}, {"project": boats}):
        with pytest.raises(wire.MapInvalid):
            recall.check_request({**asked, **extra})
    with pytest.raises(wire.MapInvalid):
        recall.check_reply({**result, "embedded": 129})


def test_only_an_explicit_semantic_request_can_invoke_the_model(monkeypatch):
    def answer(route, asked, **kwargs):
        assert route == "/map" and asked["semantic"] and asked["kind"] == "decision"
        assert kwargs["timeout"] > embeddings.TIMEOUT
        return {"project": "prj-aaaaaaaaaaaa", "matches": 0, "rows": [], "embedded": 0}

    monkeypatch.setattr(cli, "call", answer)
    runner = CliRunner()
    result = runner.invoke(main, ["map", "ask", "What did we decide about storage?", "--semantic"])
    assert result.exit_code == 0 and "MiniLM skipped" in result.output
    for flag in (["--literal"], ["--definition"], ["--xerj-index", "sample"]):
        assert runner.invoke(main, ["code", "search", "x", "--semantic", *flag]).exit_code == 2
