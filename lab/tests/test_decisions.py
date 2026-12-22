"""All predictions, files and credentials here are synthetic. No network or model is required."""

import contextlib
import io
import itertools
import json
import runpy
import sys
from types import SimpleNamespace

import pytest

from laya_lab import cli, decision_report as report, decision_voters as v, decisions as d
from laya_bridge import paths, rows as row_keys
from tldrack.ledger import store
from conftest import CHECKPOINT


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
    # A line torn by a kill was never followed by its request.
    with path.open("a") as handle:
        handle.write('{"usd": 4')
    before = api.spend.total()
    assert before == pytest.approx(sum(line["usd"] for line in lines))
    api.spend.hold("m", 0.5)
    assert api.spend.total() == pytest.approx(before + 0.5)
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
        ({"question_sets": {"q": ["q"]}}, "cannot name"),
        ({"question_sets": {"panel": ["q", "unknown"]}}, "known questions"),
        ({"datasets": ["secret"]}, "datasets"),
        ({"repeats": 0}, "repeats"),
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
        conn.execute(
            "INSERT INTO files (id, path, source, role, first_seen) VALUES (?, ?, 'codex', 'transcript', 0)",
            (file_id, f"{file_id}.jsonl"),
        )
        conn.execute(
            "INSERT INTO sessions (file_id, source, kind, session_id, parent_session_id) VALUES (?, 'codex', 'main', ?, ?)",
            (file_id, session, parent),
        )
        conn.execute("INSERT INTO messages (file_id, seq, role, text) VALUES (?, 1, 'agent', ?)", (file_id, f"text {file_id}"))
        conn.execute(
            "INSERT INTO laya_links (decision_id, state_key, file_id, seq, thread, method) VALUES (?, ?, ?, 1, ?, 'id')",
            (f"d{file_id}", keys[file_id - 1], file_id, "first-session" if file_id == 2 else None),
        )
    conn.commit()
    conn.close()
    turns = d.turns_of(lab.base, [(key, "state", False) for key in keys])
    assert (turns[0].stratum, turns[0].needs) == ("uncertain", "done") and turns[1][:2] == (None, None)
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
    assert cli.main(["study", "report", "--run", "trial1", "--private"]) == 1
    assert "mismatched" in capsys.readouterr().out
    with pytest.raises(ValueError, match="mismatched"):
        study.go(folder, answers=[], setup=first)


def test_a_file_is_read_only_whole_and_only_with_probabilities(study):
    study.go()
    (job,) = d.jobs_of(study.setup, KEV, ["heldout"])
    read = lambda rows: report.read_answers(study.folder, job, rows)
    columns, times, revision = read(study.rows)
    assert columns["q"] == [0.1, 0.2, 0.3, 0.4, 0.5, 0.6] and times["n"] == 5 and revision == KEV_RUN
    with pytest.raises(ValueError, match="mismatched inputs"):
        read(study.rows[::-1])
    lines = study.file.read_text().splitlines(keepends=True)
    study.file.write_text("".join(lines[:-1]))
    with pytest.raises(ValueError, match="incomplete"):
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
    scores = report.scored(tmp_path, setup, d.datasets())["golden/alone"]["scores"]
    assert set(scores) == {"rules", "other"} and scores["rules"]["auc"] == 1
    assert scores["rules"]["win_rule"]["misses"]["count"] == 0 and scores["other"]["win_rule"]["misses"]["count"] == 20


def test_a_laya_voter_is_drawn_at_the_cut_of_the_checkpoint_that_answered(monkeypatch):
    entry = {"name": "laya-served", "kind": "laya", "model": "served"}
    monkeypatch.setattr(d.voters.registry, "resolve_model", lambda *a: ("fine", None))
    monkeypatch.setattr(report.infer, "checkpoint_digest", lambda *a: "now")
    monkeypatch.setattr(report.registry, "served_done_threshold", lambda *a: (0.25, "swept"))
    assert report.check_cut(entry, "now") == 0.25
    assert report.standing({"inside_limit": True, "needs_inside": True, "proven": False}) == "inside, not proven"
    assert report.check_cut(entry, "before the promotion") == report.check_cut(KEV, "x") == d.WORK.done_threshold

    def gone(*args):
        raise SystemExit("no @previous")

    monkeypatch.setattr(report.registry, "resolve_model", gone)
    assert report.check_cut(entry, "now") == d.WORK.done_threshold


def test_the_floor_trains_on_the_served_rows_and_skips_the_intent_set(lab, monkeypatch):
    monkeypatch.setattr(v.registry, "resolve_model", lambda *a: ("fine", None))
    with pytest.raises(ValueError, match="fine-tune"):
        v.Floor(lab.base)
    monkeypatch.setattr(v.registry, "resolve_model", lambda base, surface, model: ("fine", base / CHECKPOINT))
    texts = [f"{'still open' if i % 2 else 'all finished'} number {i}" for i in range(40)]
    monkeypatch.setattr(v.floor, "checkpoint_rows", lambda *a: (texts, [bool(i % 2) for i in range(40)]))
    floor = v.voter_of({"name": "tfidf-floor", "kind": "floor"}, device="cpu", base=lab.base)
    assert floor.identity("golden", {})["runtime"] == "numpy"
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
    with pytest.raises(ValueError, match="no scores"):
        d.main()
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


def test_the_commit_is_marked_when_the_tree_differs_and_a_long_run_says_how_far_it_is(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(d.bench, "head_commit", lambda root: None)
    assert d.code_commit() == v.UNSTATED
    monkeypatch.setattr(d.bench, "head_commit", lambda root: "e" * 40)
    for changed, commit in (("", "e" * 40), (" M lab/x.py", "e" * 40 + "+changes")):
        monkeypatch.setattr(d.subprocess, "run", lambda *a, out=changed, **kw: SimpleNamespace(returncode=0, stdout=out))
        assert d.code_commit() == commit
    rows = d.bench.Rows(sample(50), [{"hand_off": "Go?"}] * 50)
    monkeypatch.setattr(d, "datasets", lambda *a: {"golden": rows})
    d.collect(config({"name": "rules", "kind": "rules"}), "rules", False, "cpu", tmp_path)
    assert "rules golden q 50\n" in capsys.readouterr().out
