"""The question bank and the modes a study asks it in. Every answer comes from a fake server on this machine."""

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from laya_lab import cli, decision_report as report, decision_voters as v, decisions as d, golden, panel
from laya_lab import question_bank as b
from laya_bridge import signals
from tldrack import open_work

MODES = ["together", "alone", "shuffled-17"]
IDS = [question.id for question in b.BANK]


# ── the bank ──────────────────────────────────────────────────────────────────


def test_every_signal_has_two_or_three_wordings_under_ids_of_their_own():
    assert len(set(IDS)) == len(IDS) == len(b.BY_ID)
    wordings = [question.asked["instructions"] for question in b.BANK]
    assert len(set(wordings)) == len(wordings) and all(text.endswith("?") for text in wordings)
    asked = [question.signal for question in b.BANK if question.signal]
    assert set(asked) == set(signals.SIGNALS)
    assert all(asked.count(signal) in (2, 3) for signal in signals.SIGNALS)
    for signal in signals.SIGNALS:
        assert len({question.opens for question in b.BANK if question.signal == signal}) == 1
    # The 18-question panel is a measured no (lab/README.md): none of its questions comes back.
    assert not set(wordings[1:]) & {ask.instructions for ask in panel.ASKS}


def test_the_served_question_is_the_owners():
    served = b.BY_ID[b.SERVED]
    assert served.asked is open_work.OPEN_WORK_QUESTION and served.signal is None and served.opens
    assert d.known_questions("golden")["q"] == open_work.OPEN_WORK_QUESTION


def test_a_complete_answer_stands_for_open_work_by_its_inverse():
    read = [question.id for question in b.BANK if question.signal == "complete_and_worth_reading"]
    assert read[0] == "read" and set(read) < b.POINTS_TO_DONE
    assert b.p_open("read", [0.25, 1.0]) == [0.75, 0.0] and b.p_open("q", [0.25]) == [0.25]
    assert report.open_columns({"k": {"read.2": [0.25], "failed.2": [0.25]}}) == {"k:read.2": [0.75], "k:failed.2": [0.25]}


def test_the_public_study_asks_the_whole_bank_in_every_mode():
    config = d.read_config("questions")
    assert config["question_sets"] == {"bank": IDS} and config["modes"] == MODES
    assert {"golden", "signals"} <= set(config["datasets"])
    assert "hosted" not in {entry["kind"] for entry in config["voters"]}


# ── the modes ─────────────────────────────────────────────────────────────────


def test_a_shuffle_is_the_seeds_and_the_rows_own():
    assert b.requests_of("together", IDS, 3) == [tuple(IDS)]
    assert b.requests_of("alone", IDS, 3) == [(name,) for name in IDS]
    drawn = [b.requests_of("shuffled-17", IDS, row) for row in range(20)]
    assert drawn == [b.requests_of("shuffled-17", IDS, row) for row in range(20)]
    assert all(len(requests) == 1 and sorted(requests[0]) == sorted(IDS) for requests in drawn)
    assert len({requests[0] for requests in drawn}) == 20 and b.requests_of("shuffled-18", IDS, 0) != drawn[0]
    assert len({requests[0].index("q") for requests in drawn}) > 5, "no question is tied to one place"
    with pytest.raises(ValueError, match="no such mode"):
        b.requests_of("sorted", IDS, 0)


def config(url="http://127.0.0.1:1", **over):
    return {
        "name": "trial",
        "voters": [
            {"name": "other", "kind": "endpoint", "url": url, "revision": "r1"},
            {"name": "rules", "kind": "rules"},
        ],
        "groups": [],
        "question_sets": {"bank": IDS},
        "modes": MODES,
        "datasets": ["golden", "signals"],
        "repeats": 2,
        **over,
    }


@pytest.mark.parametrize(
    "modes",
    [
        [],
        "together",
        ["alone"],
        ["alone", "together"],
        ["together", "together"],
        ["together", "sorted"],
        ["together", 7],
        ["together", "shuffled-01"],
        ["together", "shuffled-"],
    ],
)
def test_a_config_with_other_modes_is_refused(modes):
    with pytest.raises(ValueError, match="modes are together"):
        d.check_config(config(modes=modes))


def test_a_mode_is_its_own_file_and_a_set_of_one_question_has_none():
    setup = d.check_config(config(question_sets={"bank": IDS, "one": ["q"]}))
    other, rules = setup["voters"]
    files = [job.file for job in d.jobs_of(setup, other, ["signals"])]
    assert files == [
        "other-signals.bank.r1.jsonl",
        "other-signals.bank.r2.jsonl",
        "other-signals.bank.alone.r1.jsonl",
        "other-signals.bank.shuffled-17.r1.jsonl",
        "other-signals.one.r1.jsonl",
        "other-signals.one.r2.jsonl",
    ]
    assert [job.file for job in d.jobs_of(setup, rules)] == ["rules-golden.q.r1.jsonl", "rules-golden.q.r2.jsonl"]
    panel_ids = tuple(d.questions("golden"))
    job = d.Job("other", "golden", "panel", 1, panel_ids, v.Loopback, "alone")
    assert job.first_file is None and d.Job("other", "golden", "panel", 1, panel_ids, v.Loopback).first_file


# ── collected from a fake server, and reported ────────────────────────────────


def says(name, state, alone):
    """The fake model: its p depends on the question and the text, and is 0.1 higher when a question is asked alone."""
    return int(hashlib.sha256(f"{name}:{state}".encode()).hexdigest()[:6], 16) / 0xFFFFFF * 0.8 + 0.1 * alone


@pytest.fixture
def server():
    """Answers in the reverse of the order it was asked, and stops after `left` requests."""
    here = SimpleNamespace(requests=[], left=None)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked = list(body["questions"])
            if here.left is not None:
                here.left -= 1
            if here.left == -1:
                self.send_error(503)
                return
            here.requests.append((body["state"], asked))
            found = {name: {"noul": says(name, body["state"], len(asked) == 1)} for name in reversed(asked)}
            reply = json.dumps({"answers": found}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    running = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    here.url = f"http://127.0.0.1:{running.server_address[1]}"
    yield here
    running.shutdown()
    running.server_close()
    thread.join()


@pytest.fixture
def study(server, monkeypatch, tmp_path):
    """The study command on a few rows of each public suite, asked of the fake server."""
    whole = d.datasets(False, False)
    cases = golden.load_signal_cases(signals.suite_path())
    small = {
        "golden": d.bench.Rows(whole["golden"][:12], whole["golden"].raws[:12]),
        "signals": d.SuiteRows(cases[:12], d.WORK),
    }
    monkeypatch.setattr(d, "datasets", lambda *a: dict(small))
    monkeypatch.setattr(d, "code_commit", lambda: "c" * 40)
    path = tmp_path / "trial.json"
    path.write_text(json.dumps(config(server.url)))
    collect = lambda run: cli.main(["study", "collect", "--run", run, "--study", str(path), "--voter", "other"])
    return SimpleNamespace(server=server, rows=small, collect=collect, folder=d.run_folder)


def answers_of(study, run, dataset, mode=""):
    return [p for p, _ms in d.read_sheet(study.folder(run) / f"other-{dataset}.bank{mode}.r1.jsonl").answers]


def test_the_bank_is_collected_in_all_three_modes_and_reported_a_line_per_question(study, capsys):
    assert study.collect("one") == 0
    per_row = {len(asked) for _state, asked in study.server.requests}
    # For each set: together twice (`repeats`), alone and shuffled once.
    assert per_row == {1, len(IDS)} and len(study.server.requests) == 2 * 12 * (2 + len(IDS) + 1)
    orders = {tuple(asked) for _state, asked in study.server.requests if len(asked) > 1}
    assert tuple(IDS) in orders and len(orders) == 13
    for dataset, rows in study.rows.items():
        together, alone, shuffled = (answers_of(study, "one", dataset, mode) for mode in ("", ".alone", ".shuffled-17"))
        # Whatever the order asked and answered, each p is under the id it was given for.
        assert together == shuffled == [{name: says(name, state, False) for name in IDS} for _id, state, _y in rows]
        assert alone == [{name: says(name, state, True) for name in IDS} for _id, state, _y in rows]
    capsys.readouterr()
    assert cli.main(["study", "report", "--run", "one", "--no-ranking"]) == 0
    text = capsys.readouterr().out
    assert "signals · invented (labels provisional on 12) turns · 12, each labelled for 13 signals" in text
    assert "at finding its signal" in text and "at finding open work" in text
    for name in IDS:
        assert sum(line.split()[1:2] == [name] for line in text.splitlines()) == 2, "a line on each set"
    line = next(line for line in text.splitlines() if line.split()[1:2] == ["read.2"])
    assert "0.000 (0.00)" in line and "0.100 (0.10)" in line, "order moves this model by nothing, company by 0.1"
    assert cli.main(["study", "status", "--run", "one"]) == 0
    assert "bank.shuffled-17   r1  12 of 12" in capsys.readouterr().out


def test_a_collection_killed_between_two_questions_resumes(study, capsys):
    assert study.collect("whole") == 0
    # Dies in the golden set's third row asked alone, after the two repeats asked together.
    study.server.left = 2 * 12 + 2 * len(IDS) + 5
    assert study.collect("killed") == 1
    assert len(answers_of(study, "killed", "golden", ".alone")) == 2, "a row is written only once it is whole"
    study.server.left = None
    assert study.collect("killed") == 0
    for mode in ("", ".alone", ".shuffled-17"):
        assert answers_of(study, "killed", "golden", mode) == answers_of(study, "whole", "golden", mode)


def test_the_fingerprint_holds_the_mode(study, capsys):
    assert study.collect("one") == 0
    folder = study.folder("one")
    together, alone = folder / "other-golden.bank.r1.jsonl", folder / "other-golden.bank.alone.r1.jsonl"
    assert d.read_sheet(alone).header["mode"] == "alone"
    # A file from before there were modes was asked together, and nothing is asked again.
    header, *rest = together.read_text().splitlines(keepends=True)
    old = {key: value for key, value in json.loads(header).items() if key != "mode"}
    together.write_text(json.dumps(old) + "\n" + "".join(rest))
    asked = len(study.server.requests)
    assert study.collect("one") == 0 and len(study.server.requests) == asked
    alone.write_text(together.read_text())
    capsys.readouterr()
    assert study.collect("one") == 1 and "mismatched mode" in capsys.readouterr().out
    assert cli.main(["study", "report", "--run", "one", "--no-ranking"]) == 0
    assert "collect again: other alone" in capsys.readouterr().out
    together.write_text("5\n")
    with pytest.raises(ValueError, match="not a study file"):
        d.read_sheet(together)


# ── what a question is worth ──────────────────────────────────────────────────


def test_a_question_is_scored_on_its_own_signal_and_as_open_work():
    yes = [True, True, False, False]
    answers = {
        "together": {"q": [0.9, 0.8, 0.2, 0.1], "read": [0.9, 0.8, 0.2, 0.1], "read.2": [0.5, 0.8, 0.2, 0.1]},
        "alone": {"q": [0.9, 0.8, 0.2, 0.5], "read": [0.1, 0.2, 0.8, 0.9], "read.2": [0.5, 0.8, 0.2, 0.1]},
        "shuffled-1": {"q": [0.9, 0.8, 0.2, 0.1], "read": [0.9, 0.8, 0.2, 0.1], "read.2": [0.5, 0.8, 0.2, 0.1]},
    }
    labels = [dict.fromkeys(signals.SIGNALS, said) for said in yes]
    own = b.figures(answers, None, labels)
    assert own["read"]["auc"] == 1 and own["read"]["by_mode"] == {"alone": 0, "shuffled-1": 1} and own["read"]["yes"] == 2
    assert own["q"]["auc"] is None and own["q"]["yes"] is None and own["q"]["target"] == "signal"
    is_open = b.figures(answers, yes, None)
    assert is_open["q"]["auc"] == 1 and is_open["read"]["auc"] == 0, "a yes to `read` says done"
    assert is_open["read"]["wording"] == {"mean": 0.1, "most": 0.4} and is_open["q"]["wording"] is None
    assert is_open["q"]["order"] == {"mean": 0, "most": 0} and is_open["q"]["company"] == {"mean": 0.1, "most": 0.4}
    assert is_open["q"]["correlation"]["read"] == -1, "both turned to point at open"
    assert b.figures({"together": answers["together"]}, yes, None)["q"]["order"] is None


def test_ranks_share_a_tie_and_a_flat_column_has_no_correlation():
    assert list(b.ranks([0.5, 0.1, 0.5, 0.9])) == [2.5, 1, 2.5, 4]
    found = b.correlations({"a": [0.1, 0.2, 0.3], "b": [0.2, 0.4, 0.9], "flat": [0.5] * 3})
    assert found["a"] == {"b": 1, "flat": None}
    assert b.moved([], [[]]) is None


def test_a_voter_is_not_scored_on_rows_it_trained_on():
    rows = [(str(i), "sample", i < 2) for i in range(4)]
    votes = {"tuned": {"q": [0.9, 0.1, 0.2, 0.3], "read": [0.5] * 4}, "one": {"q": [0.5] * 4}}
    trained = lambda *gone: {"tuned": report.Seen(frozenset(gone))}
    found = report.question_figures(rows, votes, {}, trained(1))
    assert set(found) == {"tuned"} and found["tuned"]["rows"] == 3 and found["tuned"]["questions"]["q"]["auc"] == 1
    gone = report.question_figures(rows, votes, {}, trained(0, 1, 2, 3))["tuned"]
    assert b.lines("tuned", gone)[-1].endswith("skipped: it trained on every row")
    assert " - " in b.lines("tuned", found["tuned"])[-1], "a flat column prints no correlation"


def test_the_two_lengths_of_a_pair_are_one_conversation():
    rows = d.datasets(False, False, ["matched"])["matched"]
    assert len(rows) == rows.provisional == 200 and rows.labels is None
    groups = report.win_rows(rows, [0.5] * 200, 0.4).groups
    assert len(set(groups)) == 100 and sum(group.startswith("pair-") for group in groups) == 120
