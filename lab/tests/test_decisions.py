"""All predictions, files and credentials here are synthetic. No network or model is required."""

import json
import runpy
import sys
from types import SimpleNamespace

import pytest

from laya_lab import decisions as d, decision_report as report


def test_hosted_inputs_are_pinned_before_access(monkeypatch):
    monkeypatch.setattr(d.bench, "load_sets", lambda *a, **kw: pytest.fail("private store read"))
    public = d.datasets(False, True)
    assert {k: len(v) for k, v in public.items()} == {"golden": 200, "intent": 60, "long": 24}
    assert all(raw["hand_off"][:80] in row[1] for raw, row in zip(d.bench.long_rows(d.WORK).raws, public["long"]))
    assert set(d.questions("golden")) == {"q", "approval", "failed", "promised", "asking", "read", "blocked"}
    with pytest.raises(ValueError, match="public-only"):
        d.datasets(True, True)
    monkeypatch.setitem(d.PANEL, "blocked", "changed")
    with pytest.raises(ValueError, match="review changed"):
        d.datasets(False, True)
    monkeypatch.setattr(d.bench, "long_rows", lambda suite: None)
    with pytest.raises(ValueError, match="missing"):
        d.datasets(False, False)


def test_only_operator_holdout(monkeypatch):
    def load(*args, labels):
        assert labels == "operator"
        return {"heldout": [("key", "sample", False)]}, None

    monkeypatch.setattr(d.bench, "load_sets", load)
    assert d.datasets(True, False)["heldout"] == load(labels="operator")[0]["heldout"]
    monkeypatch.setattr(d.bench, "load_sets", lambda *a, **kw: ({}, None))
    with pytest.raises(ValueError, match="holdout"):
        d.datasets(True, False)


@pytest.mark.parametrize("bad", [True, None, -0.01, 1.01, "0.5", float("nan"), float("inf")])
def test_missing_or_invalid_scores_stop_the_run(bad):
    with pytest.raises(ValueError, match="probability"):
        d.unpack({"answers": {"q": {"noul": bad}}}, {"q": {}})
    with pytest.raises(ValueError, match="incomplete"):
        d.unpack({"answers": {}}, {"q": {}})


class Connection:
    def __init__(self):
        self.calls = []
        self.responses = []

    def request(self, *args):
        self.calls.append(args)

    def getresponse(self):
        status, body = self.responses.pop(0)
        if status == 0:
            raise TimeoutError
        return SimpleNamespace(status=status, read=lambda size: json.dumps(body).encode()[:size])

    def close(self):
        pass


@pytest.fixture
def wire(monkeypatch):
    fake = Connection()
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")
    monkeypatch.setenv("OPENROUTER_DECISION_MODEL", "example/decision-v2")
    monkeypatch.setattr(
        d.http.client, "HTTPSConnection", lambda host, timeout: fake if host == "openrouter.ai" else pytest.fail(host)
    )
    monkeypatch.setattr(
        d.http.client, "HTTPConnection", lambda host, port, timeout: fake if host == "127.0.0.1" else pytest.fail(host)
    )
    monkeypatch.setattr(d.time, "sleep", lambda seconds: None)
    return fake


def answer(asked):
    return {"answers": {k: {"noul": 0.6} for k in asked}}


def test_hosted_decisions(wire, monkeypatch):
    with monkeypatch.context() as blank, pytest.raises(ValueError, match="empty hosted model"):
        blank.setenv("OPENROUTER_DECISION_MODEL", " ")
        d.Endpoint("hosted", 8009)
    api = d.Endpoint("hosted", 8009)
    with pytest.raises(ValueError, match="nonpublic"):
        api.predict("heldout", "", {})
    assert not wire.calls
    payload = {**answer({"q": {}}), "model": "example/decision-v2-release", "usage": {"cost": 0.01}}
    wire.responses = [(429, {}), (0, {}), (200, payload), (200, {**payload, "model": "other"}), (200, {**payload, "usage": None})]
    assert api.predict("golden", "text", {"q": {}}) == payload
    method, path, body, headers = wire.calls[-1]
    assert headers["Authorization"] == "Bearer dummy" and path == "/api/alpha/decisions"
    assert method == "POST" and json.loads(body) == {"state": "text", "questions": {"q": {}}, "model": "example/decision-v2"}
    assert api.cost == 0.01
    for match in ("model", "cost"):
        with pytest.raises(ValueError, match=match):
            api.predict("golden", "text", {})


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [(302, {}, "HTTP 302"), (200, [], "invalid"), (200, "x" * 65536, "oversized"), (503, {}, "unavailable")],
)
def test_failure_never_redirects(wire, status, body, error):
    wire.responses = [(status, body)] * 4
    with pytest.raises(ValueError, match=error):
        d.Endpoint("reference", 8009).request("/test")
    assert len(wire.calls) == (4 if status == 503 else 1)
    wire.responses = [(0, None)] * 4
    with pytest.raises(TimeoutError):
        d.Endpoint("reference", 8009).request("/test")


def test_kev_collection_and_cache(wire, monkeypatch, tmp_path):
    wire.responses = [(200, {}), (200, {"models": [{"run": "jaredpalmer/kev-4b@v1.0"}]})]
    with pytest.raises(ValueError, match="checkpoint"):
        d.Endpoint("kev-4b", 8009)
    with pytest.raises(ValueError, match="unknown"):
        d.Endpoint("other", 0)
    rows = [(str(i), "never saved", bool(i % 2)) for i in range(50)]
    asked = d.questions("heldout")
    wire.responses.extend([(200, answer(asked))] * len(rows))
    monkeypatch.setattr(d, "datasets", lambda *a: {"heldout": rows})
    d.collect("kev-4b", True, 8009, "cpu", tmp_path)
    assert all("Authorization" not in call[3] for call in wire.calls)
    assert json.loads(wire.calls[-1][2])["questions"] == asked
    with pytest.raises(ValueError, match="existing"):
        d.collect("kev-4b", True, 8009, "cpu", tmp_path)
    path = tmp_path / "kev-4b-heldout.json"
    assert "never saved" not in path.read_text() and path.stat().st_mode & 0o077 == 0
    read = lambda r: report.read_answers(tmp_path, "kev-4b", "heldout", r)
    assert read(rows)[0]["q"] == [0.6] * 50
    with pytest.raises(ValueError, match="mismatched"):
        read(rows[::-1])
    saved = json.loads(path.read_text())
    saved["results"][0] = [{}, 1]
    path.write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="invalid cached"):
        read(rows)
    saved["results"].pop()
    path.write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="incomplete"):
        read(rows)


def test_local_cli(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(d.registry, "resolve_model", lambda *a: ("english", None))
    with pytest.raises(ValueError, match="fine-tune"):
        d.Laya("laya-served", "cpu")
    monkeypatch.setattr(d.registry, "resolve_model", lambda *a: ("fine", tmp_path))
    calls = []

    def predict(state, asked, model):
        calls.append(model)
        return answer(asked)

    monkeypatch.setattr(d.infer, "open_router", lambda *a: SimpleNamespace(predict=predict))
    rows = [(str(i), "sample", bool(i % 2)) for i in range(4)]
    monkeypatch.setattr(d, "datasets", lambda *a: {"heldout": rows, "intent": rows})
    monkeypatch.setattr(sys, "argv", ["decisions", "report", "--run", ".."])
    with pytest.raises(SystemExit):
        d.main()
    monkeypatch.setattr(sys, "argv", ["decisions", "report"])
    with pytest.raises(ValueError, match="no scores"):
        d.main()
    monkeypatch.setattr(sys, "argv", ["decisions", "laya-base", "--cut", "0.6"])
    with pytest.raises(SystemExit):
        d.main()
    monkeypatch.setattr(sys, "argv", ["decisions", "laya-served"])
    d.main()
    assert calls == ["fine"] * 4 + ["english"] * 4
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["decisions", "report", "--cut", "0.6"])
    d.main()
    result = json.loads(capsys.readouterr().out)
    assert result["heldout"]["threshold"] == 0.6 and result["intent"]["threshold"] == d.INTENT.threshold
    assert "skipped" in result["heldout"]["scores"]["laya-served/six"]
    assert list(result["intent"]["scores"]) == ["laya-served"]


def test_ensembles_and_panel_are_out_of_fold(monkeypatch):
    rows = [(str(i), "sample", bool(i % 2)) for i in range(40)]
    scores = [0.95 if y else 0.05 for _, _, y in rows]
    votes = {v: dict.fromkeys(d.questions("golden"), scores) for v in ("laya-served", "kev-0.8b", "kev-4b", "hosted")}
    fits = []
    original = report.stack.out_of_fold

    def checked(columns, labels, ids):
        result = original(columns, labels, ids)
        assert all(i not in result.trained_on[fold] for i, fold in enumerate(result.folds))
        fits.append(len(columns))
        return result

    monkeypatch.setattr(report.stack, "out_of_fold", checked)
    result = report.evaluate(rows, "golden", votes)["scores"]
    assert {2, 3, 6, 7, 14, 21} <= set(fits)
    for key in ("kev-0.8b+laya-served+kev-4b", "hosted+laya-served+kev-4b"):
        for method in ("mean", "stack", "panel"):
            assert result[key + "/" + method]["auc"] == 1
    assert result["kev-4b/seven"]["paired"]["delta_auc"] == 0
    assert result["kev-4b/inverse-read"]["auc"] == 0
    assert "split_auc" not in result["laya-served+kev-4b/panel"]
    local = report.evaluate(rows, "heldout", {v: votes[v] for v in ("laya-served", "kev-4b")})["scores"]
    assert local["laya-served+kev-4b/panel"]["split_auc"] == {"n": 50, "p10_p50_p90": [1, 1, 1]}


def test_module_entrypoint(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["decisions", "--help"])
    monkeypatch.delitem(sys.modules, d.__name__)
    with pytest.raises(SystemExit) as stop:
        runpy.run_module(d.__name__, run_name="__main__")
    assert stop.value.code == 0
