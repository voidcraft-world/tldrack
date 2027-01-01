"""All predictions, files and credentials here are synthetic. No network or model is required."""

import contextlib
import importlib.util
import io
import itertools
import json
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from laya_lab import cli, decision_report as report, decision_voters as v, decisions as d
from laya_bridge import paths, rows as row_keys
from tldrack.ledger import store
from conftest import CHECKPOINT


def test_hosted_inputs_are_pinned_before_access(monkeypatch):
    monkeypatch.setattr(d.bench, "load_sets", lambda *a, **kw: pytest.fail("private store read"))
    public = d.datasets(False, True)
    assert {k: len(v) for k, v in public.items()} == {
        "golden": 200,
        "intent": 60,
        "long": 24,
        "matched": 200,
        "signals": 237,
    }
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
    monkeypatch.setattr(d.source, "ledger_sessions", dict)
    found = d.datasets(True, False)["heldout"]
    assert found == load(labels="operator")[0]["heldout"] and found.turns == [d.Turn(None, None, None)]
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
        v.http.client, "HTTPSConnection", lambda host, timeout: fake if host == "openrouter.ai" else pytest.fail(host)
    )
    monkeypatch.setattr(v.time, "sleep", lambda seconds: None)
    return fake


def answer(asked, p=0.6):
    return {"answers": {k: {"noul": p} for k in asked}}


def config(voter, **over):
    return d.check_config(
        {
            "name": "trial",
            "voters": [voter],
            "question_sets": {"panel": list(d.questions("golden"))},
            "datasets": ["golden", "heldout"],
            "repeats": 1,
            **over,
        }
    )


KEV = {"name": "kev-4b", "kind": "kev", "size": "4b"}
HOSTED = {"name": "hosted", "kind": "hosted", "model": "example/decision-v2"}
KEV_RUN = "jaredpalmer/kev-4b@abc"
KEV_CARD = {"run": KEV_RUN, "backend": "mlx", "dtype": "bf16", "device": "mps"}


class FakeKev:
    """`kev_server.serve` and what it yields: a server that names `card` and gives `replies` in turn."""

    url = "http://127.0.0.1:1"

    def __init__(self):
        self.run, self.card, self.replies, self.states, self.which, self.running = KEV_RUN, KEV_CARD, [], [], [], False

    @contextlib.contextmanager
    def serve(self, base, which):
        self.which.append(which)
        self.running = True
        try:
            yield self
        finally:
            self.running = False

    def open(self, url, timeout):
        assert self.running and url == f"{self.url}/v1/models"
        return io.BytesIO(json.dumps({"models": [self.card]}).encode())

    def router(self):
        return self

    def predict(self, state, asked):
        assert self.running
        self.states.append(state)
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


@pytest.fixture
def kev(monkeypatch):
    fake = FakeKev()
    monkeypatch.setattr(v.kev_server, "serve", fake.serve)
    monkeypatch.setattr(v.infer, "LOOPBACK_OPENER", fake)
    return fake


def sample(n):
    return [(str(i), f"never saved {i}", bool(i % 2)) for i in range(n)]


def hosted_reply(cost=0.0001, p=0.6, model="example/decision-v2-release", asked=None):
    return (200, {**answer(asked or d.questions("golden"), p), "model": model, "usage": {"cost": cost}})


# ── the voters ────────────────────────────────────────────────────────────────


def hosted_voter(tmp_path):
    return v.voter_of(HOSTED, device="cpu", base=tmp_path)


def test_hosted_decisions(wire, monkeypatch, tmp_path):
    entry = {"name": "hosted", "kind": "hosted", "model_env": "OPENROUTER_DECISION_MODEL"}
    for name in ("OPENROUTER_DECISION_MODEL", "OPENROUTER_API_KEY"):
        with monkeypatch.context() as blank, pytest.raises(ValueError, match=name):
            blank.setenv(name, " ")
            v.voter_of(entry, device="cpu", base=tmp_path)
    api = v.voter_of(entry, device="cpu", base=tmp_path)
    with pytest.raises(ValueError, match="nonpublic"):
        api.predict("heldout", "", {})
    assert not wire.calls and api.spend.total() == 0
    ok = hosted_reply(asked=["q"])
    wire.responses = [(429, {}), (0, {}), ok, hosted_reply(model="other", asked=["q"]), (200, {**ok[1], "usage": None})]
    assert api.predict("golden", "text", {"q": {}}) == ok[1]
    method, path, body, headers = wire.calls[-1]
    assert headers["Authorization"] == "Bearer dummy" and path == "/api/alpha/decisions"
    assert method == "POST" and json.loads(body) == {"state": "text", "questions": {"q": {}}, "model": "example/decision-v2"}
    assert api.cost == 0.0001 and api.identity("golden", {})["revision"] == "example/decision-v2-release"
    for match in ("model", "cost"):
        with pytest.raises(ValueError, match=match):
            api.predict("golden", "text", {})


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [(302, {}, "HTTP 302"), (200, [], "invalid"), (200, "x" * 65536, "oversized"), (503, {}, "unavailable")],
)
def test_failure_never_redirects_and_stays_charged(wire, tmp_path, status, body, error):
    api = hosted_voter(tmp_path)
    wire.responses = [(status, body)] * 4
    with pytest.raises(ValueError, match=error):
        api.request(b"{}")
    assert len(wire.calls) == (4 if status == 503 else 1)
    assert api.spend.total() == pytest.approx(len(wire.calls) * v.most_it_costs(b"{}"))
    wire.responses = [(0, None)] * 4
    with pytest.raises(TimeoutError):
        api.request(b"{}")


def test_the_spend_ledger_has_one_line_per_request_and_never_guesses_low(wire, tmp_path):
    api = hosted_voter(tmp_path)
    wire.responses = [hosted_reply(0.0003), (503, {}), hosted_reply(0.0002)]
    asked = d.questions("golden")
    api.predict("golden", "a", asked)
    api.predict("golden", "b", asked)
    path = v.spend_path(tmp_path)
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(lines) == len(wire.calls) == 3 and path.stat().st_mode & 0o077 == 0
    assert [line["billed"] for line in lines] == [True, False, True]
    assert (lines[0]["usd"], lines[2]["usd"]) == (0.0003, 0.0002)
    assert api.spend.total() == pytest.approx(sum(line["usd"] for line in lines))
    with pytest.raises(ValueError, match="too long"):
        api.spend.hold("m" * v.WIDTH, 0.1)
    path.write_text(json.dumps({"usd": -1}).ljust(v.WIDTH - 1) + "\n")
    with pytest.raises(ValueError, match="not a cost"):
        api.spend.hold("m", 0.1)


def test_a_reply_dearer_than_its_most_is_charged_and_stops_the_run(wire, tmp_path):
    api = hosted_voter(tmp_path)
    wire.responses = [hosted_reply(1.25)]
    with pytest.raises(ValueError, match="more than its most"):
        api.predict("golden", "a", d.questions("golden"))
    assert api.spend.total() == 1.25


def test_kev_is_started_for_its_voter_says_what_it_runs_and_is_stopped(kev, tmp_path):
    voter = v.voter_of(KEV, device="cpu", base=tmp_path)
    assert kev.running and kev.which == ["4b"]
    assert voter.identity("golden", {}) == {
        "revision": KEV_RUN,
        "runtime": f"kev-mlx@{v.kev_server.KEV_COMMIT[:12]}",
        "precision": "bf16",
        "device": "mps",
    }
    voter.close()
    assert not kev.running
    kev.card = {"run": "another"}
    assert v.voter_of(KEV, device="cpu", base=tmp_path).identity("golden", {})["precision"] == v.UNSTATED


def test_a_kev_folder_is_known_by_its_bytes_and_a_failed_start_stops_the_server(kev, monkeypatch, tmp_path):
    folder = tmp_path / "voters" / "tuned"
    folder.mkdir(parents=True)
    (folder / "head.pt").write_text("weights")
    entry = {"name": "kev-tuned", "kind": "kev", "folder": "voters/tuned"}
    revision = lambda: v.voter_of(entry, device="cpu", base=tmp_path).identity("golden", {})["revision"]
    first = revision()
    (folder / "head.pt").write_text("other weights")
    assert first.startswith("sha256:") and revision() != first and kev.which == [str(folder)] * 2
    with pytest.raises(ValueError, match="missing or empty"):
        v.folder_digest(tmp_path / "none")

    def unreachable(url, timeout):
        raise TimeoutError

    monkeypatch.setattr(kev, "open", unreachable)
    with pytest.raises(TimeoutError):
        revision()
    assert not kev.running


def test_a_loopback_server_and_the_rules(monkeypatch):
    seen = []
    monkeypatch.setattr(v.infer.EndpointRouter, "predict", lambda self, state, asked: seen.append(state) or answer(asked))
    entry = {"name": "other", "kind": "endpoint", "url": "http://127.0.0.1:8010", "revision": "r1"}
    other = v.voter_of(entry, device="cpu")
    assert other.identity("golden", {}) == {**dict.fromkeys(v.IDENTITY, v.UNSTATED), "revision": "r1"}
    assert other.predict("golden", "text", {"q": {}}) == answer(["q"]) and seen == ["text"]
    rules = v.voter_of({"name": "rules", "kind": "rules"}, device="cpu")
    says = lambda dataset, raw: rules.predict(dataset, "", {"q": {}}, raw)["answers"]["q"]["noul"]
    assert says("golden", {"hand_off": "Done.\nShip it?"}) == 1 and says("golden", {"hand_off": "Why? Done."}) == 0
    assert says("intent", {"request": "What broke?"}) == 1 and says("intent", {"request": None}) == 0
    with pytest.raises(ValueError, match="raw state"):
        says("golden", None)


# ── the config ────────────────────────────────────────────────────────────────


def test_every_public_config_is_valid_and_names_nothing_of_this_machine():
    names = [path.stem for path in d.STUDIES.glob("*.json")]
    assert {"first", "roster"} <= set(names)
    for name in names:
        d.read_config(name)
    kinds = {entry["kind"] for entry in d.read_config("roster")["voters"]}
    assert kinds == {"rules", "floor", "laya", "kev", "hosted"}
    assert ["laya-served", "kev-4b"] in d.read_config("roster")["groups"]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"extra": 1}, "nothing else"),
        ({"name": "No Name"}, "a name of"),
        ({"hosted_path": "//elsewhere.example/api/v1/decisions"}, "hosted_path"),
        ({"hosted_path": None}, "hosted_path"),
        ({"question_sets": {}}, "no question sets"),
        ({"voters": []}, "no voters"),
        ({"voters": [KEV, KEV]}, "share a name"),
        ({"voters": [{**KEV, "size": 4}]}, "strings"),
        ({"voters": [{**KEV, "folder": "x"}]}, "keys"),
        ({"voters": [{**KEV, "size": "9b"}]}, "not a Kev size"),
        ({"voters": [{"name": "k", "kind": "kev", "folder": "../x"}]}, "inside the laya store"),
        ({"voters": [{"name": "e", "kind": "endpoint", "url": "http://example.com", "revision": "1"}]}, "this machine"),
        (
            {"voters": [{"name": "e", "kind": "endpoint", "url": "http://127.0.0.1:1", "revision": "1", "record": "/x"}]},
            "inside the laya store",
        ),
        ({"question_sets": {"q": ["q"]}}, "cannot name"),
        ({"question_sets": {"panel": ["q", "unknown"]}}, "known questions"),
        ({"datasets": ["secret"]}, "datasets"),
        ({"repeats": 0}, "repeats"),
        ({"groups": [["kev-4b"]]}, "groups"),
        ({"groups": [["kev-4b", "gone"]]}, "groups"),
        ({"groups": [["kev-4b", "kev-4b"]]}, "groups"),
        ({"groups": {"kev-4b": "rules"}}, "groups"),
    ],
)
def test_a_config_says_what_is_wrong_with_it(change, error):
    with pytest.raises(ValueError, match=error):
        d.check_config({**config(KEV), **change})


# ── collecting ────────────────────────────────────────────────────────────────


@pytest.fixture
def study(kev, monkeypatch, tmp_path):
    """A fake Kev and one fake dataset, `rows`. `go` collects, on a clock that ticks 5 ms a look."""
    ticks = itertools.count()
    monkeypatch.setattr(d.time, "perf_counter", lambda: next(ticks) * 0.005)
    monkeypatch.setattr(d, "code_commit", lambda: "c" * 40)
    here = SimpleNamespace(kev=kev, rows=sample(6), folder=tmp_path / "run", setup=config(KEV))
    monkeypatch.setattr(d, "datasets", lambda *a: {"heldout": here.rows})

    def go(folder=None, answers=None, card=KEV_CARD, setup=None):
        asked = d.questions("heldout")
        kev.states, kev.card = [], card
        kev.run = card["run"]
        kev.replies = [answer(asked, round(0.1 + i / 10, 2)) for i in range(6)] if answers is None else list(answers)
        try:
            d.collect(setup or here.setup, "kev-4b", True, "cpu", folder or here.folder)
        finally:
            assert not kev.running, "the server is stopped however the collection ends"
        return kev.states

    here.go = go
    here.file = here.folder / "kev-4b-heldout.panel.r1.jsonl"
    return here


def test_a_killed_run_resumes_into_the_file_one_run_writes(study, tmp_path):
    whole = tmp_path / "whole"
    assert len(study.go(whole)) == 6
    replies = [answer(d.questions("heldout"), round(0.1 + i / 10, 2)) for i in range(6)]
    with pytest.raises(KeyboardInterrupt):
        study.go(answers=[*replies[:3], KeyboardInterrupt()])
    assert len(d.read_sheet(study.file).answers) == 3
    with study.file.open("a") as handle:
        handle.write('{"i": 3, "p": {"q"')  # torn by the kill
    # The first request warms the model with a row already answered, and is not written.
    assert study.go(answers=[replies[0], *replies[3:]]) == ["never saved 0", "never saved 3", "never saved 4", "never saved 5"]
    assert study.file.read_bytes() == (whole / study.file.name).read_bytes()
    assert study.go(answers=[]) == [], "nothing is owed"
    assert study.file.stat().st_mode & 0o077 == 0 and "never saved" not in study.file.read_text()


def test_the_fingerprint_names_what_answered_and_what_was_asked(study):
    study.go()
    header = d.read_sheet(study.file).header
    assert {key: header[key] for key in (*v.IDENTITY, "rows", "commit")} == {
        "revision": KEV_RUN,
        "runtime": f"kev-mlx@{v.kev_server.KEV_COMMIT[:12]}",
        "precision": "bf16",
        "device": "mps",
        "rows": 6,
        "commit": "c" * 40,
    }
    assert header["inputs"] == d.digest(study.rows) and len(header["asked"]) == 64


@pytest.mark.parametrize("change", ["row", "order", "question", "revision", "precision"])
def test_a_changed_study_is_refused_and_the_file_is_left_alone(study, monkeypatch, change):
    study.go()
    before = study.file.read_bytes()
    card = KEV_CARD
    match = {"row": "inputs", "order": "inputs", "question": "asked"}.get(change, change)
    if change == "row":
        study.rows = [*study.rows[:-1], ("5", "another text", True)]
    elif change == "order":
        study.rows = study.rows[::-1]
    elif change == "question":
        monkeypatch.setitem(d.PANEL, "blocked", "changed")
    elif change == "revision":
        card = {**KEV_CARD, "run": "jaredpalmer/kev-4b@def"}
    else:
        card = {**KEV_CARD, "dtype": "fp32"}
    with pytest.raises(ValueError, match=f"mismatched {match}"):
        study.go(card=card)
    assert study.file.read_bytes() == before


def test_a_resume_at_another_commit_says_so(study, monkeypatch):
    replies = [answer(d.questions("heldout"))]
    with pytest.raises(IndexError):
        study.go(answers=replies * 2)
    monkeypatch.setattr(d, "code_commit", lambda: "d" * 40)
    study.go(answers=replies * 5)
    sheet = d.read_sheet(study.file)
    assert sheet.commits == ["c" * 40, "d" * 40] and len(sheet.answers) == 6


def test_a_run_keeps_its_config(study, tmp_path):
    study.go()
    assert d.run_config(study.folder) == study.setup
    with pytest.raises(ValueError, match="another config"):
        d.run_config(study.folder, "first")
    own = tmp_path / "trial.json"
    own.write_text(json.dumps(study.setup))
    assert d.run_config(study.folder, str(own)) == study.setup
    with pytest.raises(ValueError, match="names itself"):
        d.read_config(str(own.rename(tmp_path / "other.json")))
    kept = json.loads((study.folder / "study.json").read_text())
    kept["config"]["repeats"] = 2
    (study.folder / "study.json").write_text(json.dumps(kept))
    with pytest.raises(ValueError, match="edited"):
        d.run_config(study.folder)
    assert d.run_config(tmp_path / "none")["name"] == "first"


def test_a_file_that_is_not_in_order_is_refused(study):
    study.go()
    lines = study.file.read_text().splitlines(keepends=True)
    seventh = json.dumps({"i": 6, "p": {}, "ms": 1}) + "\n"
    for bad in ([lines[0], lines[2]], lines[1:], [*lines, lines[-1]], [*lines, seventh]):
        study.file.write_text("".join(bad))
        with pytest.raises(ValueError):
            d.read_sheet(study.file)


def test_two_collects_never_write_one_file(study):
    study.go()
    with study.file.open("a") as held:
        d.fcntl.flock(held, d.fcntl.LOCK_EX)
        with pytest.raises(ValueError, match="another collect"):
            study.go()


def test_a_hosted_voter_refuses_private_rows_before_it_opens_a_socket(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")
    monkeypatch.setattr(v.http.client, "HTTPSConnection", lambda *a, **kw: pytest.fail("a socket was opened"))
    monkeypatch.setattr(d.bench, "load_sets", lambda *a, **kw: pytest.fail("the private store was read"))
    with pytest.raises(ValueError, match="public-only"):
        d.collect(config(HOSTED), "hosted", True, "cpu", tmp_path / "run")
    assert not (tmp_path / "run").exists()
    assert [job.dataset for job in d.jobs_of(config(HOSTED), HOSTED)] == ["golden"]


def test_the_hosted_path_is_the_studys_and_a_changed_one_is_refused(wire, monkeypatch, tmp_path):
    monkeypatch.setattr(d, "datasets", lambda *a: {"golden": sample(2)})
    setup = config(HOSTED, question_sets={"alone": ["q"]}, datasets=["golden"], hosted_path="/api/v1/decisions")
    wire.responses = [hosted_reply(0.001, asked=["q"])] * 3
    d.collect(setup, "hosted", False, "cpu", tmp_path)
    assert {call[1] for call in wire.calls} == {"/api/v1/decisions"}
    [file] = tmp_path.glob("hosted-golden.*.jsonl")
    assert json.loads(file.read_text().splitlines()[0])["runtime"] == "openrouter/api/v1/decisions"
    file.write_text("".join(file.read_text().splitlines(True)[:2]))
    (tmp_path / "study.json").unlink()
    with pytest.raises(ValueError, match="mismatched runtime"):
        d.collect({**setup, "hosted_path": v.HOSTED_PATH}, "hosted", False, "cpu", tmp_path)


def test_the_budget_stops_before_the_call_that_would_pass_it(wire, monkeypatch, tmp_path):
    monkeypatch.setattr(d, "datasets", lambda *a: {"golden": sample(6)})
    monkeypatch.setattr(d, "code_commit", lambda: "c" * 40)
    asked, folder = d.questions("golden"), tmp_path / "run"
    body = json.dumps({"model": HOSTED["model"], "state": "never saved 0", "questions": asked}).encode()
    spend = v.Spend(v.spend_path(paths.laya_dir()))
    # Room for the first two requests at what they cost, and not for the third at its most.
    spend.hold("earlier", v.BUDGET_USD - v.most_it_costs(body) - 0.0015)
    wire.responses = [hosted_reply(0.001)] * 6
    with pytest.raises(v.BudgetReached):
        d.collect(config(HOSTED), "hosted", False, "cpu", folder)
    assert len(wire.calls) == 2 and spend.total() <= v.BUDGET_USD
    path = folder / "hosted-golden.panel.r1.jsonl"
    sheet = d.read_sheet(path)
    assert len(sheet.answers) == 2 and sheet.header["revision"] == "example/decision-v2-release"
    # With room again it goes on, unless the service now runs another revision.
    monkeypatch.setattr(v, "BUDGET_USD", 6.0)
    wire.responses = [hosted_reply(0.001, model="example/decision-v2-later")]
    with pytest.raises(ValueError, match="mismatched revision"):
        d.collect(config(HOSTED), "hosted", False, "cpu", folder)
    assert len(d.read_sheet(path).answers) == 2
    wire.responses = [hosted_reply(0.001)] * 4
    d.collect(config(HOSTED), "hosted", False, "cpu", folder)
    assert len(d.read_sheet(path).answers) == 6


# ── the private rows ──────────────────────────────────────────────────────────


def test_a_private_row_carries_its_stratum_grade_and_hashed_session(lab):
    keys = [row_keys.state_key(text) for text in ("a", "b", "c", "d")]
    lab.operator(keys[0], "agree", against_open=False, stratum="uncertain", at="2026-12-01T00:00:00Z")
    conn = store.connect(store.ledger_dir())
    for file_id, session, parent in ((1, "first-session", None), (2, "resumed-session", None), (3, "child", "first-session")):
        ledger_file(conn, file_id, session, parent=parent, started=10.0)
        conn.execute(
            "INSERT INTO laya_links (decision_id, state_key, file_id, seq, thread, method) VALUES (?, ?, ?, 1, NULL, 'id')",
            (f"d{file_id}", keys[file_id - 1], file_id),
        )
    conn.commit()
    conn.close()
    turns = d.turns_of(lab.base, [(key, "state", False) for key in keys], d.source.ledger_sessions())
    assert (turns[0].stratum, turns[0].needs, turns[0].labelled_at) == ("uncertain", "done", "2026-12-01T00:00:00Z")
    assert turns[1][:2] == (None, None)
    assert turns[0].session == turns[1].session == turns[2].session and len(turns[0].session) == 12
    assert turns[3].session is None and "first" not in turns[0].session
    rows = d.PrivateRows(
        [(key, "s", i < 3) for i, key in enumerate(keys)], [], [d.Turn(None, n, "s") for n in "abc"] + [turns[3]]
    )
    rows.turns[0], rows.turns[1] = d.Turn(None, "you", "s"), d.Turn(None, "running", "s")
    found = report.win_rows(rows, [0.1] * 4, 0.4)
    assert found.needs == [True, False, None, False] and found.groups == ["s", "s", "s", 3] and all(found.checked())


# ── the report ────────────────────────────────────────────────────────────────


def first_study(folder, voter, dataset, rows, revision="r", p=lambda y: 0.9 if y else 0.1):
    """A file as the first study wrote it."""
    asked = d.questions(dataset)
    record = {
        "voter": voter,
        "revision": revision,
        "digest": d.digest([rows, asked]),
        "results": [[dict.fromkeys(asked, p(y)), 5.0] for _, _, y in rows],
    }
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{voter}-{dataset}.json").write_text(json.dumps(record))


def test_the_first_studys_files_still_report_and_are_not_asked_again(study, capsys):
    folder = paths.laya_dir() / "evals" / "decisions" / "trial1"
    study.rows = sample(40)
    first_study(folder, "kev-4b", "heldout", study.rows, KEV_RUN)
    first = d.read_config("first")
    assert study.go(folder, answers=[], setup=first) == [] and not (folder / study.file.name).exists()
    capsys.readouterr()
    assert cli.main(["study", "report", "--run", "trial1", "--private"]) == 0
    text = capsys.readouterr().out
    assert "heldout · operator-graded turns · 40, 20 open" in text and "kev-4b/seven" in text and "1.000" in text
    assert cli.main(["study", "status", "--run", "trial1"]) == 0
    assert "40 answered" in capsys.readouterr().out
    assert cli.main(["study", "report", "--run", "trial1", "--private", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["heldout"]["scores"]["kev-4b"]["auc"] == 1
    study.rows = study.rows[::-1]
    assert cli.main(["study", "report", "--run", "trial1", "--private"]) == 0
    text = capsys.readouterr().out
    assert "collected on other inputs, collect again: kev-4b" in text and "kev-4b/seven" not in text
    with pytest.raises(ValueError, match="mismatched"):
        study.go(folder, answers=[], setup=first)


def test_a_file_is_read_only_whole_and_only_with_probabilities(study):
    study.go()
    (job,) = d.jobs_of(study.setup, KEV, ["heldout"])
    read = lambda rows: report.read_answers(study.folder, job, rows)
    columns, times, revision, ms = read(study.rows)
    assert len(ms) == 6 and ms[0] != ms[0] and all(t >= 0 for t in ms[1:]), "the first request pays for a cold start"
    assert columns["q"] == [0.1, 0.2, 0.3, 0.4, 0.5, 0.6] and times["n"] == 5 and revision == KEV_RUN
    with pytest.raises(ValueError, match="mismatched inputs"):
        read(study.rows[::-1])
    first_study(study.folder, "kev-4b", "heldout", study.rows)
    old = study.folder / "kev-4b-heldout.json"
    record = json.loads(old.read_text())
    old.write_text(json.dumps({**record, "results": record["results"] * 2}))
    with pytest.raises(ValueError, match="not this set"):
        read(study.rows)
    old.unlink()
    lines = study.file.read_text().splitlines(keepends=True)
    study.file.write_text("".join(lines[:-1]))
    assert read(study.rows) == 5
    study.file.write_text("".join(lines).replace('"ms": 5.0', '"ms": -5.0'))
    with pytest.raises(ValueError, match="invalid cached"):
        read(study.rows)
    study.file.write_text("".join([*lines[:-1], json.dumps({"i": 5, "p": {}, "ms": 1}) + "\n"]))
    with pytest.raises(ValueError, match="invalid cached"):
        read(study.rows)


def test_question_sets_repeats_and_one_question_voters_in_one_study(monkeypatch, tmp_path, capsys):
    setup = config(
        KEV,
        voters=[
            {"name": "rules", "kind": "rules"},
            {"name": "other", "kind": "endpoint", "url": "http://127.0.0.1:1", "revision": "1"},
        ],
        question_sets={"panel": list(d.questions("golden")), "alone": ["q"]},
        datasets=["golden", "intent"],
        repeats=2,
    )
    rows = d.bench.Rows(sample(40), [{"hand_off": "Go?" if i % 2 else "Done."} for i in range(40)])
    intent = d.bench.Rows(sample(20), [{"request": "Why?" if i % 2 else "Go."} for i in range(20)])
    monkeypatch.setattr(d, "datasets", lambda *a: {"golden": rows, "intent": intent})
    calls = itertools.count()
    monkeypatch.setattr(
        v.infer.EndpointRouter, "predict", lambda self, state, asked: answer(asked, 0.2 + (next(calls) >= 40) * 0.1)
    )
    for voter in ("rules", "other"):
        d.collect(setup, voter, False, "cpu", tmp_path)
    assert sorted(path.name for path in tmp_path.glob("rules-*")) == [
        "rules-golden.q.r1.jsonl",
        "rules-golden.q.r2.jsonl",
        "rules-intent.intent.r1.jsonl",
        "rules-intent.intent.r2.jsonl",
    ]
    capsys.readouterr()
    report.study_report(tmp_path, setup)
    text = capsys.readouterr().out
    assert "golden/panel · invented" in text and "golden/alone" in text and "other: asked again, p moved by up to 0.1" in text
    report.study_report(tmp_path, setup, ranked=False)
    assert "win rule ·" not in capsys.readouterr().out
    scores = report.scored(tmp_path, setup, d.datasets(), ranked=False)["golden/alone"]["scores"]
    assert set(scores) == {"rules", "other"} and scores["rules"]["auc"] == 1
    assert "every system by the win rule" in text and " rules:q " in text and "ranking every system on golden/alone" not in text
    assert scores["rules"]["win_rule"]["misses"]["count"] == 0 and scores["other"]["win_rule"]["misses"]["count"] == 20


def test_a_voter_is_drawn_at_the_codes_cut_unless_its_checkpoint_has_its_own(monkeypatch):
    entry = {"name": "laya-served", "kind": "laya", "model": "served"}
    code = report.Cut(d.WORK.done_threshold)
    monkeypatch.setattr(report.registry, "resolve_model", lambda *a: ("fine", None))
    monkeypatch.setattr(report.infer, "checkpoint_digest", lambda *a: "now")
    monkeypatch.setattr(report.registry, "swept_cut", lambda *a: None)
    assert report.check_cut(entry, "now") == report.check_cut(KEV, "x") == code
    measured = {
        "needs_graded": 1,
        "unsplit_misses": 0,
        "inside_limit": True,
        "needs_inside": True,
        "proven": False,
        "compared": None,
    }
    assert report.standing(measured) == "inside, not proven"

    def gone(*args):
        raise SystemExit("no @previous")

    monkeypatch.setattr(report.registry, "resolve_model", gone)
    assert report.check_cut(entry, "now").at is None


def test_the_floor_trains_on_the_served_rows_and_skips_the_intent_set(lab, monkeypatch):
    monkeypatch.setattr(v.registry, "resolve_model", lambda *a: ("fine", None))
    with pytest.raises(ValueError, match="fine-tune"):
        v.Floor(lab.base)
    monkeypatch.setattr(v.registry, "resolve_model", lambda base, surface, model: ("fine", base / CHECKPOINT))
    texts = [f"{'still open' if i % 2 else 'all finished'} number {i}" for i in range(40)]
    monkeypatch.setattr(v.floor, "checkpoint_rows", lambda *a: (texts, [bool(i % 2) for i in range(40)]))
    floor = v.voter_of({"name": "tfidf-floor", "kind": "floor"}, device="cpu", base=lab.base)
    ask = lambda text: floor.predict("golden", text, {"q": {}})["answers"]["q"]["noul"]
    assert ask("still open") > ask("all finished") and floor.revision.startswith("tfidf-logistic:")
    setup = config({"name": "tfidf-floor", "kind": "floor"}, datasets=["golden", "intent"])
    assert [job.file for job in d.jobs_of(setup, setup["voters"][0])] == ["tfidf-floor-golden.q.r1.jsonl"]


def test_local_cli(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(v.registry, "resolve_model", lambda *a: ("english", None))
    with pytest.raises(ValueError, match="fine-tune"):
        v.Laya("served", "cpu", tmp_path)
    monkeypatch.setattr(v.registry, "resolve_model", lambda *a: ("fine", tmp_path))
    with monkeypatch.context() as unread, pytest.raises(ValueError, match="no readable revision"):
        unread.setattr(v.infer, "checkpoint_digest", lambda name, path: None)
        v.Laya("served", "cpu", tmp_path)
    monkeypatch.setattr(v.infer, "checkpoint_digest", lambda name, path: f"digest-{name}")
    monkeypatch.setattr(v.rows, "checkpoint_keys", lambda *a: frozenset())
    monkeypatch.setattr(v, "trained_on", lambda *a: v.Record())
    calls = []

    def predict(state, asked, model):
        calls.append(model)
        return answer(asked)

    agent = SimpleNamespace(device="cpu", dtype_for=lambda rows: "torch.float32")
    monkeypatch.setattr(v.infer, "open_router", lambda *a: SimpleNamespace(predict=predict, load=lambda name: agent))
    rows = [(str(i), "sample", bool(i % 2)) for i in range(4)]
    monkeypatch.setattr(d, "datasets", lambda *a: {"heldout": rows, "intent": rows})
    monkeypatch.setattr(sys, "argv", ["decisions", "report", "--run", ".."])
    with pytest.raises(SystemExit):
        d.main()
    monkeypatch.setattr(sys, "argv", ["decisions", "report"])
    d.main()
    empty = json.loads(capsys.readouterr().out)["heldout"]
    assert empty["scores"] == {} and empty["unfinished"]["laya-served"] == "0 of 4"
    monkeypatch.setattr(sys, "argv", ["decisions", "laya-base", "--cut", "0.6"])
    with pytest.raises(SystemExit):
        d.main()
    monkeypatch.setattr(sys, "argv", ["decisions", "laya-served"])
    d.main()
    assert calls == ["english"] * 4 + ["fine"] * 4
    folder = d.run_folder("first")
    revisions = [d.read_sheet(path).header["revision"] for path in sorted(folder.glob("laya-served-*.jsonl"))]
    assert revisions == ["digest-fine", "digest-english"]
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["decisions", "report", "--cut", "0.6"])
    d.main()
    result = json.loads(capsys.readouterr().out)
    skipped = {**result["heldout"], "positive": 2}
    assert any("skipped: " in line for line in report.table_lines("heldout", skipped))
    assert cli.main(["study", "status", "--run", "first"]) == 0
    assert "4 of 4  digest-fine" in capsys.readouterr().out
    assert result["heldout"]["threshold"] == 0.6 and result["intent"]["threshold"] == d.INTENT.threshold
    assert "skipped" in result["heldout"]["scores"]["laya-served/six"]
    assert list(result["intent"]["scores"]) == ["laya-served"]


def test_the_study_command_says_why_it_stopped(monkeypatch, capsys):
    def refused(base, which):
        raise v.kev_server.KevRefused("2.0 GB short")

    monkeypatch.setattr(v.kev_server, "serve", refused)
    assert cli.main(["study", "collect", "--run", "short", "--voter", "kev-4b"]) == v.kev_server.REFUSED
    assert "2.0 GB short" in capsys.readouterr().out
    assert cli.main(["study", "collect", "--run", "a.b", "--voter", "rules"]) == 1
    assert cli.main(["study", "collect", "--run", "new", "--voter", "rules", "--study", "missing"]) == 1
    assert cli.main(["study", "collect", "--run", "new", "--voter", "nobody"]) == 1
    out = capsys.readouterr().out
    assert "alphanumeric" in out and "no study config" in out and "no voter 'nobody'" in out
    assert cli.main(["study", "status", "--run", "new"]) == 0
    assert "nothing collected yet" in capsys.readouterr().out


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


def test_a_long_run_says_how_far_it_is(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(d.bench, "head_commit", lambda root: None)
    assert d.code_commit() == v.UNSTATED
    rows = d.bench.Rows(sample(50), [{"hand_off": "Go?"}] * 50)
    monkeypatch.setattr(d, "datasets", lambda *a: {"golden": rows})
    d.collect(config({"name": "rules", "kind": "rules"}), "rules", False, "cpu", tmp_path)
    assert "rules golden q 50\n" in capsys.readouterr().out


# ── what the review of PR 375 reproduced ──────────────────────────────────────


@pytest.fixture
def ledger(tmp_path):
    """A spend ledger of three requests of 1.60 USD."""
    spend = v.Spend(v.spend_path(tmp_path))
    for _ in range(3):
        spend.hold("m", 1.6)
    return spend


def refuses(spend):
    """The ledger is refused by a reader and a spender alike, and left as it was."""
    before = spend.path.read_bytes() if spend.path.exists() else None
    for use in (spend.total, lambda: spend.hold("m", 0.001)):
        with pytest.raises(ValueError, match="spend"):
            use()
    assert (spend.path.read_bytes() if spend.path.exists() else None) == before


@pytest.mark.parametrize("damage", ["cut", "trimmed", "line", "lowered", "edited", "garbled", "emptied", "deleted", "count"])
def test_a_damaged_ledger_is_never_read_low(ledger, damage):
    raw = ledger.path.read_bytes()
    if damage == "deleted":
        ledger.path.unlink()
    elif damage == "count":
        ledger.count_path.unlink()
    else:
        ledger.path.write_bytes(
            {
                "cut": raw[:-1],
                "trimmed": b"".join(line.rstrip() + b"\n" for line in raw.splitlines()),
                "line": raw[: -v.WIDTH],
                "lowered": raw.replace(b"1.6", b"0.6", 1),
                "edited": raw[: v.WIDTH] + b"\0" * v.WIDTH + raw[2 * v.WIDTH :],
                "garbled": raw[: v.WIDTH] + b"x" * (v.WIDTH - 1) + b"\n" + raw[2 * v.WIDTH :],
                "emptied": b"",
            }[damage]
        )
    refuses(ledger)


def test_a_line_torn_as_it_was_written_counts_as_a_whole_request(ledger):
    with ledger.path.open("ab") as handle:
        handle.write(b'{"at": "2026')
    assert ledger.total() == pytest.approx(4.8 + v.MOST_ONE_USD)
    ledger.hold("m", 0.01)
    assert ledger.total() == pytest.approx(4.8 + v.MOST_ONE_USD + 0.01), "the torn line is written whole, not over"
    with pytest.raises(v.BudgetReached):
        ledger.hold("m", 0.18)


@pytest.mark.parametrize("billed", [0.5, 2.0])
def test_a_kill_between_the_ledger_and_its_count_never_locks_it(ledger, monkeypatch, billed):
    place = ledger.hold("m", 0.1)
    for victim in ("_count", "_write"):
        with monkeypatch.context() as killed, pytest.raises(KeyboardInterrupt):
            killed.setattr(v.Spend, victim, lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
            ledger.settle(place, "m", billed)
        assert ledger.total() >= 4.9 or billed < 1.6
    monkeypatch.setattr(v, "BUDGET_USD", 10.0)
    ledger.hold("m", 0.1)


def test_hosted_answers_without_a_ledger_are_refused(tmp_path):
    spend = v.Spend(v.spend_path(tmp_path))
    run = spend.path.parent / "run"
    run.mkdir(parents=True)
    (run / "rules-golden.q.r1.jsonl").write_text('{"runtime": "tldrack"}\n')
    assert spend.total() == 0
    (run / "hosted-golden.panel.r1.jsonl").write_text('{"runtime": "openrouter/api/alpha/decisions"}\n')
    refuses(spend)


def test_a_free_reply_keeps_its_charge_and_an_oversized_request_is_not_sent(wire, tmp_path):
    api = hosted_voter(tmp_path)
    wire.responses = [hosted_reply(0)]
    api.request(b"{}")
    assert api.spend.total() == pytest.approx(v.most_it_costs(b"{}")) == pytest.approx(api.cost)
    with pytest.raises(ValueError, match="too large"):
        api.request(b"x" * (v.BODY_CAP + 1))
    assert len(wire.calls) == 1


@pytest.mark.parametrize("key", ["sk-secret\nX-Other: 1", "sk-secret\r", "sk-sécret", "sk secret"])
def test_a_key_that_cannot_be_one_is_refused_and_never_shown(wire, monkeypatch, tmp_path, key):
    monkeypatch.setenv("OPENROUTER_API_KEY", key + "x")
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY") as error:
        hosted_voter(tmp_path).request(b"{}")
    assert "cret" not in str(error.value) and not wire.calls


def test_one_run_holds_one_hosted_revision(wire, monkeypatch, tmp_path, capsys):
    sets = {"golden": sample(2), "long": sample(2)}
    monkeypatch.setattr(d, "datasets", lambda *a: dict(sets))
    setup = config(HOSTED, question_sets={"alone": ["q"]}, datasets=["golden", "long"], repeats=2)
    wire.responses = [hosted_reply(asked=["q"])] * 4
    with pytest.raises(IndexError):
        d.collect(setup, "hosted", False, "cpu", tmp_path)
    later = hosted_reply(asked=["q"], model="example/decision-v2-later")
    wire.responses = [later]
    with pytest.raises(ValueError, match="mismatched revision"):
        d.collect(setup, "hosted", False, "cpu", tmp_path)
    assert not d.read_sheet(tmp_path / "hosted-long.alone.r1.jsonl").answers
    wire.responses = [hosted_reply(asked=["q"])] * 4
    d.collect(setup, "hosted", False, "cpu", tmp_path)
    capsys.readouterr()
    report.study_report(tmp_path, setup)
    assert "hosted: example/decision-v2-release" in capsys.readouterr().out
    mixed = tmp_path / "hosted-long.alone.r2.jsonl"
    mixed.write_text(mixed.read_text().replace("v2-release", "v2-later"))
    with pytest.raises(ValueError, match="two revisions"):
        report.study_report(tmp_path, setup)


def rules_module(tmp_path, monkeypatch, name, old="", new=""):
    """`tldrack.transcript`, with `old` replaced by `new`, as the module the rules read."""
    path = tmp_path / f"{name}.py"
    source = Path(v.transcript.__file__).read_text()
    assert old in source
    path.write_text(source.replace(old, new))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(v, "transcript", module)


def test_changed_rules_and_changed_raw_states_are_another_study(monkeypatch, tmp_path):
    setup = config({"name": "rules", "kind": "rules"}, datasets=["golden"])
    raws = [{"hand_off": "Go?"}, {"hand_off": "Done."}]
    monkeypatch.setattr(d, "datasets", lambda *a: {"golden": d.bench.Rows(sample(2), raws)})
    go = lambda: d.collect(setup, "rules", False, "cpu", tmp_path / "run")
    go()
    raws[1] = {"hand_off": "Done?"}
    with pytest.raises(ValueError, match="mismatched inputs"):
        go()
    raws[1] = {"hand_off": "Done.", "unread": 1}
    go()
    rules_module(tmp_path, monkeypatch, "inverted", 'return stripped.endswith("?")', 'return not stripped.endswith("?")')
    with pytest.raises(ValueError, match="mismatched revision"):
        go()


def test_the_floor_says_what_fitted_it(lab, monkeypatch):
    monkeypatch.setattr(v.registry, "resolve_model", lambda base, surface, model: ("fine", base / CHECKPOINT))
    texts = [f"{'still open' if i % 2 else 'all finished'} number {i}" for i in range(40)]
    monkeypatch.setattr(v.floor, "checkpoint_rows", lambda *a: (texts, [bool(i % 2) for i in range(40)]))
    before = v.Floor(lab.base).identity("golden", {})
    assert v.np.__version__ in before["runtime"] and "python-3" in before["runtime"]
    monkeypatch.setattr(v, "code_digest", lambda *a: "another")
    assert v.Floor(lab.base).identity("golden", {})["revision"] != before["revision"]


def graded(n=60, needs=("you", "running"), session=lambda i: f"s{i // 2}", at="2026-12-01T00:00:00Z"):
    """Private rows, every third one open, two turns a session."""
    rows = [(str(i), "s", i % 3 == 0) for i in range(n)]
    turns = [d.Turn("uncertain", needs[i // 3 % len(needs)] if y else "done", session(i), at) for i, (_, _, y) in enumerate(rows)]
    return d.PrivateRows(rows, [None] * n, turns)


@pytest.fixture
def one_deal(monkeypatch):
    monkeypatch.setattr(report.decision_stats, "REPEATS", 1)


def test_no_verdict_where_needs_you_was_never_graded(one_deal):
    ps = [0.9 if y else 0.1 for _, _, y in graded()]
    votes = {"laya-served": {"q": ps}, "kev-4b": {"q": ps}}
    invented = report.evaluate(sample(40), "golden", {"laya-served": {"q": [0.9 if i % 2 else 0.1 for i in range(40)]}})
    ungraded = report.evaluate(graded(needs=(None,)), "heldout", votes)
    for name, found in (("golden", invented), ("heldout", ungraded)):
        verdict = found["scores"]["laya-served"]["win_rule"]
        assert verdict["inside_limit"] is verdict["proven"] is verdict["needs_inside"] is None
        text = "\n".join(report.table_lines(name, found))
        assert "NEEDS YOU not measured" in text and "inside" not in text and "proven" not in text
    # Graded in part: a miss nobody split is counted in the table, and nothing is proven by it.
    partly = graded(needs=("you", None))
    missed = [0.1 if i == 3 else p for i, p in enumerate(ps)]
    found = report.evaluate(partly, "heldout", {"laya-served": {"q": ps}, "kev-4b": {"q": missed}})
    verdict = found["scores"]["kev-4b"]["win_rule"]
    assert verdict["unsplit_misses"] == 1 and verdict["needs_graded"] == 10
    row = next(line for line in report.table_lines("heldout", found) if line.startswith("  kev-4b "))
    assert " 1 " in row and "1 miss ungraded" in report.standing({**verdict, "inside_limit": True})


def test_unfinished_voters_are_listed_beside_the_complete_ones(study, capsys):
    study.setup = config(
        KEV, voters=[KEV, {"name": "rules", "kind": "rules"}, {**KEV, "name": "kev-later"}], datasets=["heldout"]
    )
    study.rows = d.bench.Rows(sample(6), [{"hand_off": "Go?"}] * 6)
    study.go()
    d.collect(study.setup, "rules", True, "cpu", study.folder)
    lines = study.file.read_text().splitlines(keepends=True)
    study.file.write_text("".join(lines[:4]))
    capsys.readouterr()
    report.study_report(study.folder, study.setup, private=True)
    text = capsys.readouterr().out
    assert "  rules " in text and "not finished: kev-4b 3 of 6 · kev-later 0 of 6" in text
    found = report.scored(study.folder, study.setup, {"heldout": study.rows})["heldout"]
    assert set(found["scores"]) == {"rules"} and found["unfinished"] == {"kev-4b": "3 of 6", "kev-later": "0 of 6"}


def test_a_stacks_verdict_never_splits_a_session(monkeypatch, one_deal):
    rows = graded(60)
    ps = [0.9 if y else 0.1 for _, _, y in rows]
    votes = {name: dict.fromkeys(d.questions("heldout"), ps) for name in ("laya-served", "kev-4b")}
    dealt = []
    original = report.decision_stats.group_folds

    def folds(groups, *rest):
        found = original(groups, *rest)
        dealt.append(len(set(zip(groups, found))) == len(set(groups)))
        return found

    monkeypatch.setattr(report.decision_stats, "group_folds", folds)
    found = report.evaluate(rows, "heldout", votes)
    panel = found["scores"]["laya-served+kev-4b/panel"]
    assert dealt and all(dealt) and "win_rule" not in panel and "win_rule" in found["scores"]["laya-served+kev-4b/mean"]
    assert panel["by_session"]["misses"]["n"] == 20 and panel["by_session"]["auc"] == 1 and panel["auc"] == 1
    text = "\n".join(report.table_lines("heldout", found))
    assert "inside in" in text and "deals" in text
    few = report.evaluate(
        graded(30, session=lambda i: "one"), "heldout", {name: dict.fromkeys(c, ps[:30]) for name, c in votes.items()}
    )
    assert "sessions" in few["scores"]["laya-served+kev-4b/panel"]["by_session"]["skipped"]
    assert "no verdict: " in "\n".join(report.table_lines("heldout", few))


def test_a_cut_chosen_on_these_rows_says_so_and_a_moved_alias_has_none(monkeypatch, one_deal):
    entry = {"name": "laya-served", "kind": "laya", "model": "served"}
    monkeypatch.setattr(report.registry, "resolve_model", lambda *a: ("fine", None))
    monkeypatch.setattr(report.infer, "checkpoint_digest", lambda *a: "now")
    swept = {"done_at": 0.3, "swept_at": "2026-12-18T00:00:00Z", "labels": "operator"}
    monkeypatch.setattr(report.registry, "swept_cut", lambda *a: swept)
    rows, later = graded(), graded(at="2026-12-19T00:00:00Z")
    ps = [0.9 if y else 0.1 for _, _, y in rows]
    votes = {"laya-served": {"q": ps}, "kev-4b": {"q": ps}}

    def row_of(rows, revision):
        cuts = {"laya-served": report.check_cut(entry, revision)}
        found = report.evaluate(rows, "heldout", votes, None, cuts)
        return found["scores"], next(line for line in report.table_lines("heldout", found) if line.startswith("  laya-served "))

    scores, line = row_of(rows, "now")
    assert scores["laya-served"]["check_at"] == 0.3 and "cut chosen on these rows" in line
    assert "chosen" not in row_of(later, "now")[1]
    swept["labels"] = "sonnet"
    assert "cut chosen on these rows" in row_of(later, "now")[1]
    scores, line = row_of(rows, "before the promotion")
    assert "win_rule" not in scores["laya-served"] and "collect it" in line
    assert scores["kev-4b"]["win_rule"]["needs_inside"] is None, "there is no served Laya to compare with"


def ledger_file(conn, file_id, session, *, kind="main", parent=None, started=None, text=None):
    conn.execute(
        "INSERT INTO files (id, path, source, role, first_seen) VALUES (?, ?, 'codex', 'transcript', 0)",
        (file_id, f"{file_id}.jsonl"),
    )
    conn.execute(
        "INSERT INTO sessions (file_id, source, kind, session_id, parent_session_id, started_at, ended_at, first_prompt) "
        "VALUES (?, 'codex', ?, ?, ?, ?, ?, 'go')",
        (file_id, kind, session, parent, started, file_id),
    )
    conn.execute(
        "INSERT INTO messages (file_id, seq, role, text) VALUES (?, 1, 'agent', ?)", (file_id, text or f"closing {file_id}")
    )


def test_a_resumed_session_and_its_children_are_one_conversation(lab):
    conn = store.connect(store.ledger_dir())
    ledger_file(conn, 1, "first", started=10.0)
    ledger_file(conn, 2, "resumed", started=10.0)
    ledger_file(conn, 3, "child", kind="subagent", parent="resumed", started=11.0)
    ledger_file(conn, 4, "grandchild", kind="subagent", parent="child", started=12.0)
    ledger_file(conn, 5, "other", started=20.0)
    ledger_file(conn, 6, "loop-a", kind="subagent", parent="loop-b", started=30.0)
    ledger_file(conn, 7, "loop-b", kind="subagent", parent="loop-a", started=31.0)
    ledger_file(conn, 8, "orphan", kind="subagent", parent="gone", started=40.0)
    conn.commit()
    conn.close()
    found = d.source.ledger_sessions()
    of = lambda i: found[row_keys.state_key(f"closing {i}")]
    assert of(1) == of(2) == of(3) == of(4) == "first" and of(5) == "other" and of(8) == "gone"
    assert of(6) and of(7), "a loop of parents ends"


def test_an_unreadable_session_ledger_is_refused(monkeypatch):
    monkeypatch.setattr(d.bench, "load_sets", lambda *a, **kw: ({"heldout": [("k", "s", False)]}, None))
    with pytest.raises(ValueError, match="session ledger"):
        d.datasets(True, False)


def test_a_checkpoint_with_no_training_record_never_answers_private_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(v.registry, "resolve_model", lambda *a: ("fine", tmp_path / "checkpoints" / "fine-1"))
    monkeypatch.setattr(v.infer, "checkpoint_digest", lambda name, path: f"digest-{name}")
    agent = SimpleNamespace(device="cpu", dtype_for=lambda rows: "torch.float32")
    monkeypatch.setattr(v.infer, "open_router", lambda *a: SimpleNamespace(load=lambda name: agent))
    laya = v.Laya("fine-1", "cpu", tmp_path)
    assert laya.identity("golden", {})["revision"] == "digest-fine"
    with pytest.raises(ValueError, match="training record"):
        laya.identity("heldout", {})
    monkeypatch.setattr(v.rows, "checkpoint_keys", lambda *a: frozenset())
    laya = v.Laya("fine-1", "cpu", tmp_path)
    assert laya.identity("heldout", {})["revision"] == "digest-fine"


def test_two_first_collects_with_two_configs_cannot_share_a_run(tmp_path):
    d.keep_config(tmp_path, config(KEV))
    d.keep_config(tmp_path, config(KEV))
    with pytest.raises(ValueError, match="another config"):
        d.keep_config(tmp_path, config(KEV, repeats=2))


def test_an_uncommitted_tree_is_named_by_its_changes(monkeypatch, tmp_path):
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True)
    git("init", "-q")
    (tmp_path / "a").write_text("1")
    git("add", "a")
    git("commit", "-qm", "a")
    monkeypatch.setattr(d.siblings, "REPO", tmp_path)
    clean = d.code_commit()
    (tmp_path / "a").write_text("2")
    second = d.code_commit()
    (tmp_path / "a").write_text("3")
    assert len(clean) == 40 and second.startswith(clean + "+") and d.code_commit() != second


# ── what a voter trained on ───────────────────────────────────────────────────


def record(folder, rows, **over):
    """The training record beside a tuned model's `folder`: the states of `rows`."""
    data = folder.with_name(f"{folder.name}.data")
    data.mkdir(parents=True)
    (data / "train.jsonl").write_text("".join(json.dumps({"state": state, **over}) + "\n" for _, state, _ in rows))


def private(n=60):
    """`graded`, each row with a state of its own."""
    rows = graded(n)
    return d.PrivateRows([(key, f"state {key}", y) for key, _, y in rows], [None] * n, rows.turns)


def test_a_tuned_voter_is_scored_only_on_rows_it_never_trained_on(study, one_deal, monkeypatch, capsys):
    rows = study.rows = private()
    monkeypatch.setattr(report, "SERVED", "kev-4b")
    base = paths.laya_dir()
    tuned = base / "voters" / "tuned"
    tuned.mkdir(parents=True)
    (tuned / "head.pt").write_text("weights")
    entries = [
        KEV,
        {"name": "tuned", "kind": "kev", "folder": "voters/tuned"},
        {"name": "lost", "kind": "kev", "folder": "voters/lost"},
    ]
    lost = base / "voters" / "lost"
    lost.mkdir()
    (lost / "head.pt").write_text("other weights")
    record(tuned, rows[:9])
    setup = config(KEV, voters=entries, datasets=["heldout"], question_sets={"alone": ["q"]})
    # The tuned one is right on what it trained on and draws ✅ on every other row, so only the clean ones tell.
    known = lambda i, y: (0.9 if y else 0.1) if i < 9 else 0.1
    for entry, p in ((KEV, lambda i, y: 0.9 if y else 0.1), (entries[1], known), (entries[2], known)):
        study.kev.card, study.kev.run = KEV_CARD, KEV_RUN
        study.kev.replies = [answer(["q"], p(i, y)) for i, (_, _, y) in enumerate(rows)]
        d.collect(setup, entry["name"], True, "cpu", study.folder)
    found = report.scored(study.folder, setup, {"heldout": rows})["heldout"]
    assert found["n"] == 60, "the set itself stays whole"
    scores = found["scores"]
    assert scores["lost"] == {"skipped": "training record missing"}
    assert scores["kev-4b"]["left_out"] == 0 and scores["kev-4b"]["win_rule"]["misses"]["n"] == 20
    # Where they are, so that a study can leave them out: the graded sessions hold two rows each.
    clean = {"trained": [], "calibrated": [], "near_training": []}
    met_rows = {"trained": list(range(9)), "calibrated": None, "near_training": [9]}
    assert found["positions"] == {"kev-4b": clean, "tuned": met_rows, "lost": None}
    assert "positions" not in report.scored(study.folder, setup, {"golden": sample(4)})["golden"]
    verdict = scores["tuned"]["win_rule"]
    assert scores["tuned"]["left_out"] == 9 and verdict["misses"]["count"] == verdict["misses"]["n"] == 17
    assert verdict["checked"]["n"] == 34 and scores["tuned"]["auc"] == 0.5
    assert verdict["needs_inside"] is False and verdict["compared"]["rows"] == 51
    revision = v.folder_digest(tuned)
    (row_keys.record_folder(tuned) / "report.json").write_text(json.dumps({"revision": revision}))
    (tuned / "head.pt").write_text("different weights")
    assert v.trained_on(entries[1], revision, base) is None
    (tuned / "head.pt").unlink()
    tuned.rmdir()
    after = report.scored(study.folder, setup, {"heldout": rows})["heldout"]
    assert after["positions"] == found["positions"] and after["scores"]["tuned"] == scores["tuned"]
    capsys.readouterr()
    report.study_report(study.folder, setup, private=True)
    text = capsys.readouterr().out
    assert "9 rows left out: trained on" in text and "skipped: training record missing" in text


def test_only_a_matching_training_report_can_stand_in_for_removed_weights(lab):
    entry = {"kind": "kev", "folder": "voters/retired"}
    folder = lab.base / entry["folder"]
    record(folder, private(2))
    report_file = row_keys.record_folder(folder) / "report.json"
    report_file.write_text(json.dumps({"revision": "sha256:old"}))
    assert v.trained_on(entry, "sha256:other", lab.base) is None
    folder.touch()
    assert v.trained_on(entry, "sha256:old", lab.base) is None
    folder.unlink()
    for raw in ("broken", "[]", "{}"):
        report_file.write_text(raw)
        assert v.trained_on(entry, "sha256:old", lab.base) is None


def test_a_comparison_and_a_stack_use_only_rows_clean_for_all(one_deal):
    rows = private(90)
    sure = [0.9 if y else 0.1 for _, _, y in rows]
    # Served Laya trained on row 0 and misses row 3; the other trained on row 3 and misses row 0.
    votes = {"laya-served": {"q": [0.1 if i == 3 else p for i, p in enumerate(sure)]}}
    votes["kev-4b"] = {"q": [0.1 if i == 0 else p for i, p in enumerate(sure)]}
    found = report.evaluate(rows, "heldout", votes, None, None, {"laya-served": met([0]), "kev-4b": met([3])})
    scores = found["scores"]
    kev, served = scores["kev-4b"]["win_rule"], scores["laya-served"]["win_rule"]
    assert kev["misses"]["count"] == served["misses"]["count"] == 1 and kev["misses"]["n"] == 29
    assert kev["needs_inside"] is True and kev["compared"]["rows"] == 88, "row 0 is not clean for served Laya"
    assert scores["laya-served+kev-4b/mean"]["left_out"] == scores["laya-served+kev-4b/stack"]["left_out"] == 2
    assert scores["laya-served+kev-4b/stack"]["by_session"]["misses"]["n"] == 28
    unknown = report.evaluate(rows, "heldout", votes, None, None, {"laya-served": None})["scores"]
    assert unknown["laya-served"] == unknown["laya-served+kev-4b/mean"] == {"skipped": "training record missing"}
    assert unknown["kev-4b"]["win_rule"]["needs_inside"] is None, "served Laya has no figure to compare with"
    every = report.evaluate(rows, "heldout", votes, None, None, {"kev-4b": met(range(90))})["scores"]
    assert every["kev-4b"] == {"skipped": "it trained on every row"} and every["laya-served"]["left_out"] == 0
    apart = {"laya-served": met(range(45)), "kev-4b": met(range(45, 90))}
    assert report.evaluate(rows, "heldout", votes, None, None, apart)["scores"]["kev-4b"]["win_rule"]["needs_inside"] is None


def test_each_kind_of_voter_says_what_it_trained_on(lab, monkeypatch):
    rows = private(6)
    keys = {row_keys.state_key(state) for _, state, _ in rows[:2]}

    def of(entry, revision):
        found = v.trained_on(entry, revision, lab.base)
        return found and found.trained

    assert of(KEV, KEV_RUN) == of({"name": "rules", "kind": "rules"}, "rules:1") == frozenset()
    # A server says it in its config, or has no private figure.
    endpoint = {"name": "e", "kind": "endpoint", "url": "http://127.0.0.1:1", "revision": "1"}
    record(lab.base / "voters" / "served", rows[:2])
    assert of(endpoint, "1") is None and of({**endpoint, "record": "released"}, "1") == frozenset()
    assert of({**endpoint, "record": "voters/served"}, "1") == keys and of({**endpoint, "record": "voters/none"}, "1") is None
    # A folder that is gone, or that is not the one that answered.
    assert of({"name": "k", "kind": "kev", "folder": "voters/none"}, "sha256:1") is None
    (lab.base / "voters" / "served").mkdir()
    (lab.base / "voters" / "served" / "head.pt").write_text("x")
    assert of({"name": "k", "kind": "kev", "folder": "voters/served"}, "sha256:1") is None
    # A Laya checkpoint is found by the revision that answered, wherever its alias points now.
    laya = {"name": "laya-served", "kind": "laya", "model": "served"}
    assert of(laya, "english.laya-0.4.19") == frozenset()
    folders = {"old": lab.base / "checkpoints" / "old", "new": lab.base / "checkpoints" / "new"}
    monkeypatch.setattr(v.registry, "available_checkpoints", lambda *a: folders)
    monkeypatch.setattr(v.infer, "checkpoint_digest", lambda name, path: f"sha256:{name}")
    record(folders["old"], rows[:2])
    assert of(laya, "sha256:old") == keys and of(laya, "sha256:new") is None and of(laya, "sha256:gone") is None
    # The floor trained on the served checkpoint's rows, if those are still the ones.
    monkeypatch.setattr(v.registry, "resolve_model", lambda *a: ("fine", folders["old"]))
    monkeypatch.setattr(v.floor, "checkpoint_rows", lambda *a: (["a"], [True]))
    floor = {"name": "tfidf-floor", "kind": "floor"}
    assert (
        of(floor, f"tfidf-logistic:{v.floor_rows(['a'], [True])}:code") == keys and of(floor, "tfidf-logistic:other:code") is None
    )
    monkeypatch.setattr(v.registry, "resolve_model", lambda *a: ("english", None))
    assert of(floor, "tfidf-logistic:other:code") is None


def test_a_row_is_known_by_its_key_or_by_its_state_at_any_question_version():
    raw = {"hand_off": "The export works. " * 400 + "Shall I go on?", "request": "Export it"}
    then = row_keys.state_key(d.WORK.build_state_at(raw, 5))
    now = d.WORK.build_state_at(raw, d.WORK.question_version)
    rows = d.PrivateRows([("a" * 16, now, True), ("b" * 16, "s", False)], [raw, None], [d.Turn(None, None, None)] * 2)
    assert then != row_keys.state_key(now)
    assert report.rows_in(rows, frozenset({then})) == {0} and report.rows_in(rows, frozenset({"b" * 16})) == {1}
    assert report.rows_in(rows, frozenset({"c" * 16})) == frozenset()


def test_a_stacks_row_fold_figures_are_labelled(one_deal):
    ps = [0.9 if y else 0.1 for _, _, y in private()]
    found = report.evaluate(private(), "heldout", {"laya-served": {"q": ps}, "kev-4b": {"q": ps}})
    lines = report.table_lines("heldout", found)
    assert [line.split()[0] for line in lines if "row folds" in line] == ["laya-served+kev-4b/stack"]


# ── what the re-check of PR 375 reproduced ────────────────────────────────────


def met(trained=(), calibrated=(), near=()):
    return report.Seen(frozenset(trained), frozenset(calibrated), frozenset(near))


def line_of(found, system):
    return next(line for line in report.table_lines("heldout", found) if line.startswith(f"  {system} "))


def test_a_stack_is_read_on_every_row_it_is_clean_for(one_deal):
    rows = private(90)
    # Served Laya trained on the first 30 rows, 10 of them open, and Kev's every p there is low.
    ps = [0.9 if y and i >= 30 else 0.1 for i, (_, _, y) in enumerate(rows)]
    votes = {"laya-served": {"q": [0.9 if y else 0.1 for _, _, y in rows]}, "kev-4b": dict.fromkeys(("q", *d.PANEL), ps)}
    found = report.evaluate(rows, "heldout", votes, None, None, {"laya-served": met(range(30))})
    alone, stack = found["scores"]["kev-4b"], found["scores"]["kev-4b/six"]
    assert alone["left_out"] == stack["left_out"] == 0
    assert alone["win_rule"]["misses"]["n"] == stack["by_session"]["misses"]["n"] == 30, "its own clean rows, all of them"
    assert alone["win_rule"]["checked"]["n"] == stack["by_session"]["checked"]["n"] == 60
    assert alone["win_rule"]["compared"]["rows"] == stack["by_session"]["compared"]["rows"] == 60
    assert alone["win_rule"]["compared"]["needs"] == stack["by_session"]["compared"]["needs"] == 10
    # Its misses on the rows served Laya trained on are said, not dropped.
    assert alone["win_rule"]["needs_misses"]["count"] == alone["win_rule"]["compared"]["needs_misses_outside"] == 5
    assert "NEEDS YOU compared on 60 shared rows, 10 of them NEEDS YOU, 5 NEEDS YOU misses outside them" in line_of(
        found, "kev-4b"
    )
    assert "NEEDS YOU compared on 60 shared rows, 10 of them NEEDS YOU, " in line_of(found, "kev-4b/six")


def test_no_verdict_without_a_shared_needs_you_turn(one_deal):
    rows = private(240)
    ps = [0.9 if y else 0.1 for _, _, y in rows]
    votes = {"laya-served": {"q": ps}, "kev-4b": dict.fromkeys(("q", *d.PANEL), ps)}
    needs = [i for i, turn in enumerate(rows.turns) if turn.needs == "you"]
    found = report.evaluate(rows, "heldout", votes, None, None, {"laya-served": met(needs)})
    verdict = found["scores"]["kev-4b"]["win_rule"]
    assert verdict["misses"] == {**verdict["misses"], "count": 0, "n": 80} and verdict["miss_upper"] < 5
    assert verdict["inside_limit"] is verdict["proven"] is verdict["needs_inside"] is None
    for system in ("kev-4b", "kev-4b/six"):
        line = line_of(found, system)
        assert "no verdict: " in line and "0 of them NEEDS YOU" in line and "inside" not in line and "proven" not in line
    assert found["scores"]["kev-4b/six"]["by_session"]["inside_limit"] is None
    whole = report.evaluate(rows, "heldout", votes)
    assert whole["scores"]["kev-4b/six"]["by_session"]["inside_limit"] == 1
    assert "inside, proven" in line_of(whole, "kev-4b") and "misses outside" not in line_of(whole, "kev-4b")


def test_rows_that_calibrated_a_voter_or_share_a_conversation_with_its_training_are_marked(one_deal):
    rows = private()
    ps = [0.9 if y else 0.1 for _, _, y in rows]
    seen = {"laya-served": met([0], [0, 1, 2], [1]), "kev-4b": met([], [2, 3], [1, 5])}
    found = report.evaluate(rows, "heldout", {"laya-served": {"q": ps}, "kev-4b": {"q": ps}}, None, None, seen)
    served, kev, stack = (line_of(found, s) for s in ("laya-served", "kev-4b", "laya-served+kev-4b/stack"))
    # A row left out is neither: it scores nothing.
    assert "1 row left out: trained on" in served and "2 rows used to calibrate or choose the step" in served
    assert "at least 1 row shares a conversation with its training rows" in served
    assert "left out" not in kev and "at least 2 rows share a conversation with its training rows" in kev
    assert "3 rows used to calibrate or choose the step" in stack and "at least 2 rows share" in stack
    unknown = report.evaluate(rows, "heldout", {"kev-4b": {"q": ps}}, None, None, {"kev-4b": report.Seen(calibrated=None)})
    assert "rows used to calibrate: unknown" in line_of(unknown, "kev-4b")


def test_the_calibration_rows_are_the_validation_file_s_or_else_the_eval_file_s(lab):
    rows = private(6)
    tuned, keys = lab.base / "voters" / "t", [row_keys.state_key(state) for _, state, _ in rows]
    entry = {"name": "e", "kind": "endpoint", "url": "http://127.0.0.1:1", "revision": "1", "record": "voters/t"}
    record(tuned, rows[:2])
    assert v.trained_on(entry, "1", lab.base) == v.Record(frozenset(keys[:2]), None)
    for name, theirs in (("eval", rows[2:4]), ("validation", rows[4:])):
        text = "".join(json.dumps({"state": state}) + "\n" for _, state, _ in theirs)
        (lab.base / "voters" / "t.data" / f"{name}.jsonl").write_text(text)
        assert v.trained_on(entry, "1", lab.base).calibrated == {row_keys.state_key(state) for _, state, _ in theirs}
    assert v.trained_on({**entry, "record": "released"}, "1", lab.base) == v.Record() == (frozenset(), frozenset())


def test_a_training_row_s_conversation_is_known_from_the_ledger_or_from_the_set():
    turns = [d.Turn(None, None, session) for session in ("a", "a", d.conversation("thread"), None)]
    keys = [c * 16 for c in "abcd"]
    rows = d.PrivateRows([(key, "s", True) for key in keys], [None] * 4, turns, sessions={"e" * 16: "thread"})
    seen = report.seen_in(rows, v.Record(frozenset({keys[0], "e" * 16}), frozenset({keys[3]})))
    assert seen == met([0], [3], [1, 2])


def test_one_voter_with_other_inputs_does_not_stop_the_report(study, capsys):
    rows = study.rows = private()
    setup = config(KEV, voters=[KEV, {**KEV, "name": "old"}], datasets=["heldout"], question_sets={"alone": ["q"]})
    for name in ("kev-4b", "old"):
        study.kev.card, study.kev.run = KEV_CARD, KEV_RUN
        study.kev.replies = [answer(["q"], 0.9 if y else 0.1) for _, _, y in rows]
        d.collect(setup, name, True, "cpu", study.folder)
    path = study.folder / "old-heldout.alone.r1.jsonl"
    header, *answers = path.read_text().splitlines(keepends=True)
    path.write_text(json.dumps({**json.loads(header), "inputs": "0" * 64}) + "\n" + "".join(answers))
    (study.folder / "study.json").unlink()
    found = report.scored(study.folder, setup, {"heldout": rows})["heldout"]
    assert found["other_inputs"] == ["old"] and list(found["scores"]) == ["kev-4b"]
    assert "  collected on other inputs, collect again: old" in report.table_lines("heldout", found)
    # The first study's one-file form, the same.
    path.unlink()
    asked = dict.fromkeys(d.questions("heldout"), "")
    first = {"voter": "old", "digest": "0", "results": [], "revision": "1"}
    (study.folder / "old-heldout.json").write_text(json.dumps(first))
    panel = {**setup, "question_sets": {"panel": list(asked)}}
    assert report.scored(study.folder, panel, {"heldout": rows})["heldout"]["other_inputs"] == ["old"]
    (study.folder / "old-heldout.json").write_text(json.dumps({**first, "voter": "another"}))
    with pytest.raises(ValueError, match="not this voter's"):
        report.scored(study.folder, panel, {"heldout": rows})


def test_the_rows_a_recorded_checkpoint_trained_on_are_counted(monkeypatch, one_deal):
    monkeypatch.setattr(d.source, "ledger_sessions", dict)
    held = d.bench.Rows([("key", "sample", False)], [None], {"trained": 7, "golden": 1})
    monkeypatch.setattr(d.bench, "load_sets", lambda *a, **kw: ({"heldout": held}, None))
    assert d.datasets(True, False)["heldout"].excluded == {"trained": 7, "golden": 1}
    rows = private()
    rows.excluded = {"trained": 7}
    found = report.evaluate(rows, "heldout", {"kev-4b": {"q": [0.9 if y else 0.1 for _, _, y in rows]}})
    assert "  7 labelled rows are not in this set: a recorded Laya checkpoint trained on them" in report.table_lines(
        "heldout", found
    )
    assert not any("not in this set" in line for line in report.table_lines("heldout", {**found, "never_in": 0}))


@pytest.mark.parametrize("broken", [None, "", "{", "[]", "{}", '{"lines": 3}', '{"lines": "3", "nanos": 1}', "nul", "nul line"])
def test_a_refused_ledger_says_what_to_check_and_how_to_recover(ledger, broken):
    whole = ledger.path.read_bytes()
    if broken is None:
        ledger.count_path.unlink()
    elif broken.startswith("nul"):
        ledger.path.write_bytes(whole + b"\0" * (v.WIDTH if broken == "nul line" else 40))
    else:
        ledger.count_path.write_text(broken)
    refuses(ledger)
    with pytest.raises(ValueError) as refused:
        ledger.total()
    text = str(refused.value)
    assert "no hosted request is sent" in text and str(ledger.path) in text and str(v.WIDTH) in text and "openrouter.ai" in text
    # The way out it names works, and the total is what the lines say.
    ledger.path.write_bytes(whole)
    ledger.count_path.write_text(v.COUNT_AGAIN)
    assert v.COUNT_AGAIN in text and ledger.total() == pytest.approx(4.8)
    ledger.hold("m", 0.01)
    assert json.loads(ledger.count_path.read_text())["lines"] == 4


def test_the_way_to_recover_a_ledger_reaches_the_terminal(wire, monkeypatch, capsys):
    monkeypatch.setattr(d, "datasets", lambda *a, **kw: {"golden": sample(2)})
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")
    monkeypatch.setenv("OPENROUTER_MODEL_1_16", "maker/model")
    spend = v.Spend(v.spend_path(paths.laya_dir()))
    spend.hold("m", 0.1)
    spend.count_path.unlink()
    for verb in (["status"], ["collect", "--study", "roster", "--voter", "hosted-1.16"]):
        assert cli.main(["study", verb[0], "--run", "new", *verb[1:]]) == 1
        text = capsys.readouterr().out
        assert "has lost its count" in text and "Check " in text and "To recover" in text and v.COUNT_AGAIN in text
        assert str(v.Path.home()) not in text
    assert not wire.calls


@pytest.mark.parametrize(("use", "total"), [(lambda spend: spend.hold("m", 0.1), 0.2), (lambda spend: spend.total(), 0.1)])
def test_two_first_requests_at_once_are_both_sent(tmp_path, monkeypatch, use, total):
    spend = v.Spend(v.spend_path(tmp_path))
    exists = v.Path.exists
    races = []

    def another_starts_it(path):
        """The other process makes its first request just after this one saw no ledger."""
        found = exists(path)
        if path == spend.path and not found and not races:
            races.append(1)
            v.Spend(spend.path).hold("other", 0.1)
        return found

    monkeypatch.setattr(v.Path, "exists", another_starts_it)
    use(spend)
    assert races and spend.total() == pytest.approx(total)


@pytest.mark.parametrize("at", [None, "", "yesterday"])
def test_a_swept_cut_without_a_date_counts_as_chosen_on_these_rows(at):
    rows = private()
    assert report.chosen_here(report.Cut(0.3, swept=True, swept_at=at, labels="operator"), rows)
    assert not report.chosen_here(report.Cut(0.3), rows)
    dated = report.Cut(0.3, swept=True, swept_at="2026-12-01T00:00:00+00:00", labels="operator")
    assert report.chosen_here(dated, rows), "one instant, however it is written"
    undated = d.PrivateRows(rows, [None] * 60, [turn._replace(labelled_at="?") for turn in rows.turns])
    assert report.chosen_here(dated, undated)
