"""The finalists' nightly shadow: what is frozen, who is asked, what a failure costs, and what the grades then say.
Every turn, voter and number here is invented, and no model runs."""

from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from laya_lab import cli, decision_ensembles, decision_shadow, decision_stats, decision_voters, infer, nightly
from laya_bridge import lab_files, paths, review_log, rows, study

from conftest import CHECKPOINT, SUITE, SURFACE, decide, synthetic

NOW = datetime.now(timezone.utc)
IDENTITY = {"revision": "english.laya-0.0.0", "runtime": "invented", "precision": "invented", "device": "invented"}
#: One Laya and two Kevs, as a study's config names them.
VOTERS = [
    {"name": "laya", "kind": "laya", "model": "english", "asked": ["q", "read"], "identity": IDENTITY},
    {"name": "small", "kind": "kev", "size": "0.8b", "asked": ["q"], "identity": IDENTITY},
    {"name": "large", "kind": "kev", "size": "4b", "asked": ["q"], "identity": IDENTITY},
]


def finalist(name, rule, columns, learned, cut=0.5, temperature=None):
    return {"name": name, "rule": rule, "columns": columns, "learned": learned, "temperature": temperature, "cut": cut}


def three():
    rng = random.Random(3)
    expected = [i % 2 == 0 for i in range(80)]
    pair = [[min(0.99, max(0.01, (0.7 if e else 0.3) + rng.gauss(0, 0.2))) for e in expected] for _ in range(2)]
    learned = decision_ensembles.learn("cascade", pair, expected, first=1)
    return [
        finalist("laya/mean-2q", "mean", ["laya:q", "laya:read"], {}),
        finalist("small", "mean", ["small:q"], {}, temperature=1.5),
        finalist("small+large/cascade", "cascade", ["small:q", "large:q"], learned),
    ]


def freeze(lab, finalists=None, voters=VOTERS, chosen="main", **more):
    return decision_shadow.write_finalists(
        lab.base,
        chosen,
        frozen_voters=voters,
        finalists=three() if finalists is None else finalists,
        now=NOW - timedelta(days=1),
        **more,
    )


def said_of(name, state, question):
    return int(hashlib.sha256(f"{name}:{question}:{state}".encode()).hexdigest()[:6], 16) / 0xFFFFFF


class Fake:
    """A voter with an answer for every state, unless it is told to break."""

    def __init__(self, name, log, broken=None, identity=IDENTITY):
        self.name, self.log, self.broken, self.stated = name, log, broken, identity
        log.append(("open", name))
        if broken == "start":
            raise infer_error()

    def identity(self, dataset, asked):
        assert dataset == decision_shadow.DATASET
        return self.stated

    def predict(self, dataset, state, asked, raw=None):
        self.log.append(("ask", self.name))
        if self.broken == "crash":
            raise RuntimeError("the model is gone")
        if self.broken == "garbled" or (self.broken and self.broken in state):
            raise ValueError("no such answer")
        return {"answers": {question: {"noul": said_of(self.name, state, question)} for question in asked}}

    def close(self):
        self.log.append(("close", self.name))


def infer_error():
    return SystemExit(infer.LEASE_REFUSED_EXIT)


@pytest.fixture
def fakes(monkeypatch):
    """`fakes(large="crash")` breaks one voter; the log says who was opened, asked and closed, in order."""
    log, state = [], {"broken": {}, "identity": {}}

    def opened(entry, *, device, base=None):
        name = entry["name"]
        return Fake(name, log, state["broken"].get(name), state["identity"].get(name, IDENTITY))

    monkeypatch.setattr(decision_voters, "voter_of", opened)

    def tell(identity=None, **broken):
        log.clear()
        state.update(broken=broken, identity=identity or {})
        return log

    return tell


def everything(base):
    return {
        str(path.relative_to(base)): hashlib.sha256(path.read_bytes()).hexdigest() for path in base.rglob("*") if path.is_file()
    }


def kept(lab):
    found, code = lab_files.read_decision_shadow(lab.base)
    assert code in ("ok", "missing")
    return found


def by_finalist(lab):
    out = {}
    for row in kept(lab):
        out.setdefault(row["finalist"], []).append(row)
    return out


# ── the finalists file ──


def test_a_frozen_finalist_answers_exactly_as_the_system_that_was_fitted(lab):
    rng = random.Random(11)
    expected = [rng.random() < 0.5 for _ in range(120)]
    pair = [[min(0.99, max(0.01, (0.65 if e else 0.35) + rng.gauss(0, 0.2))) for e in expected] for _ in range(2)]
    fits = {**decision_ensembles.RULES, "cascade": decision_ensembles.fit_cascade(1), "stack": decision_stats.fit_stack}
    assert fits.keys() == decision_ensembles.RESTORED.keys(), "a new rule needs a way back"
    columns = ["small:q", "large:q"]
    freeze(lab, [finalist(f"two/{rule}", rule, columns, decision_ensembles.learn(rule, pair, expected, 1)) for rule in fits])
    replies = {"small": {"q": pair[0]}, "large": {"q": pair[1]}}
    for found in decision_shadow.read_finalists(lab.base, "main").finalists:
        assert decision_shadow.answers_of(found, replies) == list(fits[found.rule](pair, expected)(pair)), found.name


def test_a_question_whose_yes_means_finished_is_turned_round_and_a_temperature_applied(lab):
    freeze(lab, [finalist("a", "mean", ["laya:read"], {}), finalist("b", "mean", ["laya:q"], {}, temperature=2.0)])
    a, b = decision_shadow.read_finalists(lab.base, "main").finalists
    replies = {"laya": {"q": [0.9], "read": [0.9]}}
    assert decision_shadow.answers_of(a, replies) == pytest.approx([0.1])
    assert decision_shadow.answers_of(b, replies) == pytest.approx([0.75])  # odds of 9, square root 3


def test_finalists_are_frozen_once_and_an_edit_refuses_them_all(lab):
    path = freeze(lab, test={"order": ["small"]})
    assert json.loads(path.read_text())["test"] == {"order": ["small"]}, "what the study keeps beside them stays"
    with pytest.raises(ValueError, match="frozen once"):
        freeze(lab)
    good = json.loads(path.read_text())
    edits = {
        "not what was frozen": lambda d: d["finalists"][1].update(cut=0.6),
        "is not what": lambda d: d["voters"][1]["identity"].update(revision="other"),
        "question version": lambda d: d.update(question_version="5"),
        "the same": lambda d: d["finalists"].append(d["finalists"][0]),
        "nothing else": lambda d: d["finalists"][0].update(note="x"),
    }
    for why, edit in edits.items():
        payload = json.loads(json.dumps(good))
        edit(payload)
        with pytest.raises(ValueError, match=why):
            decision_shadow.parse_finalists(payload)


@pytest.mark.parametrize(
    "voters, finalists, why",
    [
        ([{"name": "far", "kind": "hosted", "model": "x/y", "asked": ["q"], "identity": IDENTITY}], [], "never leaves"),
        ([{**VOTERS[1], "asked": ["nonsense"]}], [], "known questions"),
        ([{**VOTERS[1], "identity": {}}], [], "no identity"),
        (VOTERS, [finalist("a", "stack", ["small:q"], {"weights": [1.0]})], "does not fit"),
        (VOTERS, [finalist("a", "mean", ["small:read"], {})], "columns"),
        (VOTERS, [finalist("a", "magic", ["small:q"], {})], "rule"),
    ],
)
def test_what_cannot_be_frozen(lab, voters, finalists, why):
    with pytest.raises(ValueError, match=why):
        freeze(lab, finalists or [finalist("a", "mean", [f"{voters[0]['name']}:q"], {})], voters)
    assert not decision_shadow.finalists_path(lab.base, "main").exists()


# ── a night ──


def test_a_sealed_night_writes_rows_for_three_finalists_and_moves_no_other_file(lab, fakes):
    ids = decide(lab, synthetic("live", 6))
    freeze(lab)
    decision_shadow.set_setting(lab.base, "main")
    before, log = everything(lab.base), fakes()
    found = decision_shadow.nightly(SUITE, lab.base, device="cpu")
    assert found["state"] == "ran" and {name: each["new"] for name, each in found["finalists"].items()} == {
        "laya/mean-2q": 6,
        "small": 6,
        "small+large/cascade": 6,
    }
    after = everything(lab.base)
    assert after.keys() - before.keys() == {"shadow/decisions.jsonl"} and before.items() <= after.items()
    assert [event for event in log if event[0] != "ask"] == [
        (what, name) for name in ("laya", "small", "large") for what in ("open", "close")
    ], "one model at a time"
    for name, held in by_finalist(lab).items():
        assert {row["decision_id"] for row in held} == set(ids), name
        assert all(row["served_p"] == 0.8 and row["served_done_threshold"] == 0.3 for row in held)
    assert "synthetic closing" not in (lab.base / "shadow" / "decisions.jsonl").read_text(), "no text"

    # A rerun asks nobody and adds nothing; a new turn is asked alone.
    log = fakes()
    again = decision_shadow.nightly(SUITE, lab.base, device="cpu")
    assert again["state"] == "reused" and log == [] and everything(lab.base) == after
    decide(lab, synthetic("later", 1))
    decision_shadow.nightly(SUITE, lab.base, device="cpu")
    assert log.count(("ask", "laya")) == 1 and len(kept(lab)) == 21


@pytest.mark.parametrize("broken", ["start", "crash", "garbled"])
def test_a_finalist_that_crashes_leaves_the_others_rows(lab, fakes, broken):
    decide(lab, synthetic("live", 5))
    freeze(lab)
    decision_shadow.set_setting(lab.base, "main")
    log = fakes(large=broken)
    found = decision_shadow.nightly(SUITE, lab.base, device="cpu")
    assert found["state"] == "ran" and by_finalist(lab).keys() == {"laya/mean-2q", "small"}
    assert found["finalists"]["small"]["why"] is None and "large" in found["finalists"]["small+large/cascade"]["why"]
    assert log.count(("ask", "large")) == {"start": 0, "crash": 1, "garbled": decision_shadow.STRIKES}[broken]
    assert (("close", "large") in log) == (broken != "start")
    # The next night asks for what is missing and nothing else.
    log = fakes()
    again = decision_shadow.nightly(SUITE, lab.base, device="cpu")
    assert again["finalists"]["small+large/cascade"] == {"new": 5, "rows": 5, "why": None}
    assert ("open", "laya") not in log and len(kept(lab)) == 15


def test_one_bad_reply_costs_that_turn(lab, fakes):
    decide(lab, synthetic("live", 5))
    freeze(lab)
    fakes(small="live 2:")
    found = decision_shadow.run(SUITE, lab.base, "main", device="cpu")
    assert {name: each["new"] for name, each in found["finalists"].items()} == {
        "laya/mean-2q": 5,
        "small": 4,
        "small+large/cascade": 4,
    }


def test_a_voter_that_is_not_the_frozen_one_is_never_asked(lab, fakes):
    decide(lab, synthetic("live", 2))
    freeze(lab)
    log = fakes(identity={"small": {**IDENTITY, "revision": "another"}})
    found = decision_shadow.run(SUITE, lab.base, "main", device="cpu")
    assert "another revision" in found["finalists"]["small"]["why"]
    assert ("ask", "small") not in log and ("open", "large") not in log and by_finalist(lab).keys() == {"laya/mean-2q"}


def test_a_night_where_no_finalist_answered_whole_is_a_failed_step(lab, fakes):
    decide(lab, synthetic("live", 2))
    freeze(lab)
    decision_shadow.set_setting(lab.base, "main")
    fakes(laya="crash", small="crash")
    assert decision_shadow.nightly(SUITE, lab.base, device="cpu")["state"] == "failed" and kept(lab) == []


def test_a_turn_from_before_the_freeze_or_drawn_for_the_study_is_left_out(lab, fakes, monkeypatch):
    from laya_bridge.ledger import Ledger

    old = Ledger(lambda: lab.base, clock=lambda: NOW - timedelta(days=2))
    decide(lab, synthetic("old", 2), book=old)
    decide(lab, synthetic("live", 3))
    freeze(lab)
    fakes()
    found, _skipped = decision_shadow.shadow.live_states(lab.base, decision_shadow.golden.SUITES[SUITE], None)
    drawn = next(live.key for live in found if "live 1:" in live.state)
    monkeypatch.setattr(decision_shadow.source, "require_study", lambda base, surface: study.Study(held=frozenset({drawn})))
    summary = decision_shadow.run(SUITE, lab.base, "main", device="cpu")
    assert (summary["states"], summary["study_held"]) == (2, 1)
    assert drawn not in {row["key"] for row in kept(lab)} and len(kept(lab)) == 6


def test_a_shadow_file_that_does_not_read_is_left_as_it_is(lab, fakes):
    decide(lab, synthetic("live", 1))
    freeze(lab)
    log = fakes()
    target = lab_files.decision_shadow_path(lab.base)
    target.parent.mkdir(parents=True)
    target.symlink_to(lab.base / "elsewhere.jsonl")
    (lab.base / "elsewhere.jsonl").write_text("kept\n")
    with pytest.raises(ValueError, match="left as it is"):
        decision_shadow.run(SUITE, lab.base, "main", device="cpu")
    assert log == [] and (lab.base / "elsewhere.jsonl").read_text() == "kept\n"


def test_the_oldest_rows_go_when_the_file_is_full(lab, fakes, monkeypatch):
    decide(lab, synthetic("live", 4))
    freeze(lab)
    fakes()
    monkeypatch.setattr(decision_shadow, "WRITE_BYTES", 3000)
    decision_shadow.run(SUITE, lab.base, "main", device="cpu")
    assert 0 < len(kept(lab)) < 12 and lab_files.decision_shadow_path(lab.base).stat().st_size <= 3000


# ── the setting ──


def test_the_setting_is_off_until_it_is_turned_on_and_status_shows_it(lab, monkeypatch, capsys):
    monkeypatch.setattr(cli, "base_dir", lambda *a, **k: lab.base)
    (lab.base / decision_shadow.SETTINGS_FILE).write_text('{"another": 1}')
    assert decision_shadow.setting(lab.base) == (None, None)
    assert "nightly shadow off" in decision_shadow.status_line(lab.base)
    assert cli.main(["study", "shadow", "on"]) == decision_shadow.REFUSED, "nothing is frozen yet"
    assert "freezes its finalists first" in capsys.readouterr().out and decision_shadow.setting(lab.base)[0] is None
    freeze(lab)
    assert cli.main(["study", "shadow", "on"]) == 0 and decision_shadow.setting(lab.base) == ("main", None)
    assert cli.main(["status"]) == 0
    assert "nightly shadow ON · 3 finalists of finalists-main.json" in capsys.readouterr().out
    assert cli.main(["study", "shadow", "off"]) == 0
    settings = json.loads((lab.base / decision_shadow.SETTINGS_FILE).read_text())
    assert settings == {"another": 1, "decision_shadow": None}


def test_a_setting_that_does_not_read_is_off_and_is_not_written_over(lab):
    (lab.base / decision_shadow.SETTINGS_FILE).write_text("{")
    chosen, why = decision_shadow.setting(lab.base)
    assert chosen is None and "does not read" in why and "does not read" in decision_shadow.status_line(lab.base)
    freeze(lab)
    with pytest.raises(ValueError):
        decision_shadow.turn_on(lab.base, "main")
    assert (lab.base / decision_shadow.SETTINGS_FILE).read_text() == "{"


# ── the pack ──


def run_pack(lab, run_id, monkeypatch):
    from conftest import FakeRouter

    monkeypatch.setenv(lab_files.EVAL_RUN_ENV, run_id * 12)
    assert nightly.run(SUITE, lab.base, router=FakeRouter(lambda state: 0.8)) == 0
    return lab_files.newest_nightly(lab.base, SUITE)[1]


def test_the_pack_asks_the_finalists_only_when_it_is_on(lab, public_golden, fakes, monkeypatch):
    decide(lab, synthetic("live", 3))
    freeze(lab)
    log = fakes()
    off = run_pack(lab, "a", monkeypatch)
    assert "decision_shadow" not in off["steps"] and log == [] and kept(lab) == []
    decision_shadow.set_setting(lab.base, "main")
    on = run_pack(lab, "b", monkeypatch)
    assert list(on["steps"]) == [*off["steps"], "decision_shadow"] == list(nightly.STEPS)
    assert on["steps"]["decision_shadow"]["finalists"]["small"] == {"new": 3, "rows": 3, "why": None}
    assert any("small+large/cascade +3" in line for line in nightly.report_lines(on))
    decision_shadow.finalists_path(lab.base, "main").unlink()
    gone = run_pack(lab, "c", monkeypatch)["steps"]["decision_shadow"]
    assert gone["state"] == "failed" and "finalists-main.json" in gone["why"]


# ── the report ──


def grade(lab, key, is_open, needs):
    row = review_log.answer_row(
        answer_id=review_log.new_answer_id(),
        at="2026-12-20T01:02:03Z",
        surface=SURFACE,
        key=key,
        stratum="live_sample",
        answer="agree",
        against={"by": "invented", "open": is_open},
        laya=None,
        decision_id=None,
        held_out=True,
        needs=needs,
    )
    with lab.path("data/agent-open-work-operator.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


@pytest.fixture
def judged(lab, monkeypatch):
    """`judged(opened, finished)`: that many shadowed and graded turns, and one ungraded. The finalist checks every
    finished turn and misses none; served Laya drew no ✅ on any."""
    sessions = {}
    monkeypatch.setattr(decision_shadow.source, "ledger_sessions", lambda: sessions)

    def build(opened, finished):
        lab.checkpoint(CHECKPOINT)
        freeze(lab, [finalist("small", "mean", ["small:q"], {})])
        prints = decision_shadow.read_finalists(lab.base, "main").finalists[0].fingerprint
        out = []
        for i in range(opened + finished + 1):
            key, is_open = rows.state_key(f"turn {i}"), i < opened
            sessions[key] = f"talk-{i}"
            out.append(
                lab_files.decision_shadow_row(
                    decision_id=f"20261222T000000-{i:012x}",
                    key=key,
                    at=rows.utc_stamp(NOW - timedelta(minutes=i)),
                    question_version=5,
                    served_model="english",
                    served_checkpoint=CHECKPOINT,
                    served_p=0.8,
                    served_done_threshold=0.3 if i % 2 else None,
                    finalist="small",
                    fingerprint=prints,
                    p=0.9 if is_open else 0.1,
                    cut=0.5,
                    scored_at=rows.utc_stamp(NOW),
                )
            )
            if i < opened + finished:
                grade(lab, key, is_open, ("you" if i % 3 == 0 else "running") if is_open else "read")
        lab.write_jsonl("shadow/decisions.jsonl", out)
        assert len(kept(lab)) == len(out), "the reader takes what the writer writes"
        return out

    return build


def test_too_few_grades_say_how_many_more_and_give_no_figure(lab, judged):
    judged(20, 4)
    found = decision_shadow.report(lab.base, "main")
    each = found["finalists"]["small"]
    assert decision_stats.turns_to_prove() == 59
    assert each == {"turns": 25, "graded": 24, "trained_on": 0, "needed": {"open": 39}}
    text = "\n".join(decision_shadow.report_lines(found))
    assert "not enough grades: 39 more open" in text and "misses" not in text


def test_enough_grades_compare_with_served_laya_by_the_win_rule(lab, judged):
    out = judged(60, 20)
    each = decision_shadow.report(lab.base, "main")["finalists"]["small"]
    mine, served = each["win_rule"], each["served"]
    assert (mine["misses"]["count"], mine["misses"]["n"], mine["checked"]["count"]) == (0, 60, 20) and mine["proven"]
    assert (served["misses"]["count"], served["checked"]["count"]) == (0, 0), "no ✅ cut drew no ✅"
    assert each["vs_served"]["checked"]["delta"] == 1 and each["vs_served"]["checked"]["p_holm"] < 0.05
    text = "\n".join(decision_shadow.report_lines(decision_shadow.report(lab.base, "main")))
    assert "inside, proven" in text and text.index("misses") < text.index("checked") and out[0]["key"] not in text


def test_a_turn_the_served_checkpoint_trained_on_is_left_out(lab, judged):
    out = judged(60, 20)
    lab.write_jsonl(f"checkpoints/{CHECKPOINT}.data/train.jsonl", [{"key": row["key"], "state": "x"} for row in out[:5]])
    each = decision_shadow.report(lab.base, "main")["finalists"]["small"]
    assert (each["trained_on"], each["graded"], each["needed"]) == (5, 75, {"open": 4})


def test_a_voter_with_no_training_record_gets_no_figure(lab, judged, monkeypatch):
    judged(60, 20)
    monkeypatch.setattr(decision_voters, "trained_on", lambda *a: None)
    each = decision_shadow.report(lab.base, "main")["finalists"]["small"]
    assert "training record missing" in each["skipped"] and "win_rule" not in each


def test_the_report_command_reads_and_refuses_in_words(lab, monkeypatch, capsys):
    monkeypatch.setattr(cli, "base_dir", lambda *a, **k: lab.base)
    assert cli.main(["study", "shadow-report"]) == decision_shadow.REFUSED
    assert "there is no finalists-main.json" in capsys.readouterr().out
    freeze(lab)
    before = everything(lab.base)
    assert cli.main(["study", "shadow-report", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["finalists"]["small"]["needed"] == {"open": 59, "NEEDS YOU": 1, "finished": 1}
    assert everything(lab.base) == before


def test_the_report_on_a_machine_with_no_store_says_so_and_makes_none(capsys):
    store = paths.laya_dir()
    assert not store.exists(), "the test's own empty data folder"
    assert cli.main(["study", "shadow-report"]) == decision_shadow.REFUSED
    assert "study: no laya store on this machine yet" in capsys.readouterr().out and not store.exists()
