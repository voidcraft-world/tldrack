"""`laya-lab study final`: the finalists' one final test, on an invented study whose table is worked out by hand here.
Every turn, voter and number is invented, and no model runs but the word-count floor."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import pytest

from laya_lab import cli, decision_shadow, decision_voters, decisions, infer, study_draw, study_final
from laya_lab import open_work_data as source
from laya_bridge import review_log, rows, study
from tldrack import open_work

from conftest import CHECKPOINT, SURFACE

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
KEV = {"revision": "invented@1", "runtime": "invented", "precision": "invented", "device": "cpu"}
#: Per turn: its conversation, the operator's grade, and which of `live`, `wide` and `bold` draw a ✅ on it.
TURNS = [
    ("a", "you", ""),
    ("a", "you", ""),
    ("b", "you", ""),
    ("c", "you", ""),
    ("d", "running", ""),
    ("e", "running", ""),
    ("f", "running", ""),
    ("g", "running", "bold"),
    ("h", "done", "live wide bold"),
    ("i", "done", "live wide bold"),
    ("j", "done", "wide bold"),
    ("k", "done", "wide bold"),
    ("l", "done", "wide bold"),
    ("m", "done", "wide bold"),
    ("n", "read", "wide bold"),
    ("o", "read", "wide bold"),
    ("o", "done", "wide bold"),
    (None, "done", "bold"),
    ("p", "skip", "live wide bold"),
    (None, "skip", ""),
]
SAID = {key: f"said: {key}" for key in study_final.OUTCOMES}
#: A closing past Laya's window, judged before there was a fit: the draw holds it whole.
LONG = "The index is rebuilt.\n" + "".join(f"Table {i}: rows, keys and links are checked.\n" for i in range(45))


def text_of(i):
    return LONG if i == 3 else f"Turn {i}: a synthetic closing message, long enough to label"


def talk(name):
    return None if name is None else f"{ord(name):08x}-0000-4000-8000-000000000000"


class Fake:
    """Laya and Kev: each knows the states it should be asked about, and nothing else."""

    def __init__(self, entry, tell):
        self.name, self.tell = entry["name"], tell
        tell["log"].append(("open", self.name))

    def identity(self, dataset, asked):
        assert dataset not in decision_voters.PUBLIC_SETS
        return {**self.tell["identity"][self.name], **self.tell["moved"].get(self.name, {})}

    def predict(self, dataset, state, asked, raw=None):
        self.tell["log"].append(("ask", self.name))
        if self.tell["dies_after"] == sum(said == ("ask", self.name) for said in self.tell["log"]):
            raise ValueError("the model is gone")
        marks = self.tell["marks"][state]
        # `read` says yes to a finished turn.
        ps = {"laya": {"q": 0.1 if "live" in marks else 0.8}}.get(
            self.name, {"q": 0.2 if "wide" in marks else 0.7, "read": 0.9 if "bold" in marks else 0.3}
        )
        return {"answers": {question: {"noul": ps[question]} for question in asked}}

    def close(self):
        self.tell["log"].append(("close", self.name))


class Study:
    def __init__(self, lab, tell):
        self.lab, self.tell = lab, tell
        self.path = decision_shadow.finalists_path(lab.base, "main")

    @property
    def digest(self):
        return study.digest_of(self.path.read_bytes())

    @property
    def folder(self):
        return self.path.parent / f"final-main-{self.digest[:12]}"

    def grade(self, turns=TURNS, stop=None):
        written = []
        for i, (_talk, grade, _marks) in enumerate(turns[:stop]):
            opened = None if grade == "skip" else grade in ("you", "running")
            written.append(
                review_log.study_row(
                    answer_id=review_log.new_answer_id(),
                    at="2026-12-20T13:00:00Z",
                    surface=SURFACE,
                    key=rows.state_key(text_of(i)),
                    draw="main",
                    decision_id="20261101T000000-0123456789ab",
                    said=opened,
                    needs=None if grade in ("skip", "done") else grade,
                )
            )
        with review_log.writing(self.lab.base, SURFACE):
            review_log.append_many(self.lab.base, SURFACE, written, source.operator_fold(self.lab.base))

    def run(self, part, *more, digest=None):
        return cli.main(["study", "final", part, "--sha256", digest or self.digest, *more])


@pytest.fixture
def tell():
    return {"log": [], "moved": {}, "identity": {}, "marks": {}, "dies_after": None}


@pytest.fixture
def make(lab, tell, monkeypatch):
    """`make()` draws the invented turns and freezes four finalists on them. `floor_cut` is the word-count floor's: at 0
    it draws no ✅, at 1 every one."""
    monkeypatch.setattr(cli, "base_dir", lambda create=True: lab.base)
    real = decision_voters.voter_of

    def opened(entry, *, device, base=None):
        if entry["kind"] == "floor":
            tell["log"].append(("open", entry["name"]))
            return real(entry, device=device, base=base)
        return Fake(entry, tell)

    monkeypatch.setattr(decision_voters, "voter_of", opened)

    def build(floor_cut=0.0):
        folder = lab.trained_on([])
        record = [
            {"state": f"{'Still open' if i % 2 else 'All finished'} {i}", "questions": {}, "expected": {"q": bool(i % 2)}}
            for i in range(20)
        ]
        lab.write_jsonl(f"checkpoints/{CHECKPOINT}.data/train.jsonl", record)
        # The second and the last finished turn set the baseline's temperature.
        lab.write_jsonl(f"checkpoints/{CHECKPOINT}.data/eval.jsonl", [{"state": text_of(9)}, {"key": "e" * 16, "state": "x"}])
        lab.path("data/x")
        drawn = [
            {
                "key": rows.state_key(text_of(i)),
                "also": ["e" * 16] if i == 17 else [],
                "decision_id": f"20261101T0000{i:02}-0123456789ab",
                "at": "2026-11-01T00:00:00Z",
                "subject": None,
                "conversation": talk(name),
                "text": text_of(i),
                "read": None,
                "version": 1 if i == 3 else 2,
            }
            for i, (name, _grade, _marks) in enumerate(TURNS)
        ]
        payload = study.draw_payload("main", SURFACE, "s", "2026-12-01T12:00:00Z", "2026-11-30T12:00:00Z", 99, {}, drawn)
        path = study.draw_path(lab.base, "main")
        with review_log.writing(lab.base, SURFACE):
            study_draw.record(lab.base, path, payload, study_draw.write_once(path, payload))
        tell["marks"] = {open_work.decide_state(text_of(i)): marks.split() for i, (_talk, _grade, marks) in enumerate(TURNS)}
        served = {**KEV, "revision": infer.checkpoint_digest(CHECKPOINT, folder)}
        tell["identity"] = {"laya": served, "small": KEV}
        frozen = [
            {"name": "laya", "kind": "laya", "model": CHECKPOINT, "asked": ["q"], "identity": served},
            {"name": "small", "kind": "kev", "size": "0.8b", "asked": ["q", "read"], "identity": KEV},
            {
                "name": "words",
                "kind": "floor",
                "asked": ["q"],
                "identity": decision_voters.Floor(lab.base).identity("live", {}),
            },
        ]
        systems = [
            ("live", "laya:q", 0.3),
            ("wide", "small:q", 0.5),
            ("bold", "small:read", 0.5),
            ("floor", "words:q", floor_cut),
        ]
        decision_shadow.write_finalists(
            lab.base,
            "main",
            frozen_voters=frozen,
            finalists=[
                {"name": name, "rule": "mean", "columns": [column], "learned": {}, "temperature": None, "cut": cut}
                for name, column, cut in systems
            ],
            now=NOW,
            test={
                "turns": {"draw": "main", "draw_sha256": study.digest_of(path.read_bytes())},
                "win_rule": {"miss_limit": 0.05},
                "comparisons": {"baseline": "live", "order": ["wide", "bold", "floor"]},
                "said": SAID,
                "chosen_after_seeing_graded_turns": {"wide": "best of 3"},
            },
        )
        return Study(lab, tell)

    return build


def judged(found):
    return json.loads((found.folder / study_final.JUDGED_FILE).read_text())["figures"]


# ── the table, by hand ──


def test_the_table_is_the_one_worked_out_by_hand(make, capsys):
    """8 open turns and 10 finished, 2 skipped. `wide` checks 9 of the 10 and misses none, `bold` all 10 and misses 1 of 8,
    `floor` none. `live` checks 2.

    Against `live`, `wide` checks 7 more turns in 6 conversations: 2 of 64 sign patterns are that far out, p = 1/32.
    `bold` 8 more in 7: 2 of 128, p = 1/64. `floor` 2 fewer in 2: 2 of 4. Holm: 3/64 for `bold`, then 2/32 for `wide`."""
    found = make()
    assert found.run("score") == 0
    found.grade()
    assert found.run("judge") == 0
    figures, out = judged(found), capsys.readouterr().out

    def of(name):
        verdict = figures["systems"][name]
        counts = [(verdict[key]["count"], verdict[key]["n"]) for key in ("misses", "needs_misses", "checked")]
        return *counts, verdict["inside_limit"], verdict["proven"]

    assert of("live") == ((0, 8), (0, 4), (2, 10), True, False)
    assert of("wide") == ((0, 8), (0, 4), (9, 10), True, False)
    assert of("bold") == ((1, 8), (0, 4), (10, 10), False, False)
    assert of("floor") == ((0, 8), (0, 4), (0, 10), True, False)
    assert figures["systems"]["wide"]["miss_upper"] == round(100 * (1 - 0.05 ** (1 / 8)), 2)
    checked = {name: each["checked"] for name, each in figures["comparisons"].items()}
    assert list(checked) == ["wide", "bold", "floor"]
    assert [each["delta"] for each in checked.values()] == [0.7, 0.8, -0.2]
    assert [each["p"] for each in checked.values()] == pytest.approx([1 / 32, 1 / 64, 1 / 2])
    assert [each["p_holm"] for each in checked.values()] == pytest.approx([2 / 32, 3 / 64, 1 / 2])
    assert [each["holds"] for each in checked.values()] == [False, True, False]
    assert figures["winner"] == "wide"
    assert figures["said"] == [SAID["under_59_open"], SAID["a_winner_without_holm"], SAID["a_winner_not_proven"]]
    assert figures["counts"] == {
        "drawn": 20,
        "graded": 18,
        "skipped": 2,
        "missing": 0,
        "missing_before_last": 0,
        # Turns 0 and 1 share one, 15 and 16 another, and 17 is one of its own.
        "you": 4,
        "running": 4,
        "done": 8,
        "read": 2,
        "conversations": 16,
    }
    assert figures["auc"]["wide"]["you"]["value"] == 0.95, "one finished turn of ten ties with the open ones"
    assert "small:read" in figures["auc"], "a question of a voter, beside the systems"
    assert "Winner by the rule: wide." in out and "wide: best of 3" in out


@pytest.mark.parametrize(
    "turn, grade, floor_cut, winner, sentence",
    [
        (8, "you", 1.0, None, "nothing_inside"),  # every system draws a ✅ on it
        (10, "running", 1.0, "live", "nobody_but_laya_live"),  # all but `live`
    ],
)
def test_the_other_outcomes_say_the_frozen_sentence(make, capsys, turn, grade, floor_cut, winner, sentence):
    found = make(floor_cut)
    assert found.run("score") == 0
    turns = [*TURNS]
    turns[turn] = (turns[turn][0], grade, turns[turn][2])
    found.grade(turns)
    assert found.run("judge") == 0
    figures, out = judged(found), capsys.readouterr().out
    assert figures["winner"] == winner and SAID[sentence] in figures["said"]
    assert ("No winner." in out) == (winner is None)
    assert (SAID["a_winner_not_proven"] in out) == (winner is not None)


def test_the_extra_tables_leave_turns_out_and_decide_nothing(make, monkeypatch, capsys):
    trained = rows.state_key("Still open 1")
    monkeypatch.setattr(source, "ledger_sessions", lambda: {trained: talk("a")})
    found = make()
    found.run("score")
    found.grade()
    found.run("judge")
    figures = judged(found)
    temperature, near = figures["extra"]
    assert temperature["left_out"] == 2, "one by its own state, one by another key it goes by"
    assert (temperature["systems"]["live"]["checked"]["count"], temperature["systems"]["wide"]["checked"]["n"]) == (1, 8)
    assert near["left_out"] == 2 and near["systems"]["live"]["misses"]["n"] == 6
    assert figures["winner"] == "wide" and figures["counts"]["graded"] == 18
    assert capsys.readouterr().out.count("EXTRA, decides nothing") == 3


# ── once ──


def test_a_second_run_prints_the_same_figures_and_says_so(make, tell, capsys):
    found = make()
    found.run("score")
    found.grade()
    capsys.readouterr()
    assert found.run("judge") == 0
    first = capsys.readouterr().out.splitlines()
    figures = judged(found)
    found.grade([(name, "you", marks) for name, _grade, marks in TURNS])  # regraded since: nothing moves
    tell["log"].clear()
    assert found.run("judge") == 0
    second = capsys.readouterr().out.splitlines()
    assert "The first run" in first[1] and "a second run" in second[1] and "18 grades" in second[1]
    assert (first[0], first[2:]) == (second[0], second[2:]) and judged(found) == figures and tell["log"] == []
    kept = json.loads((found.folder / study_final.JUDGED_FILE).read_text())
    assert [(run["digest"], run["grades"]) for run in kept["runs"]] == [(found.digest, 18)] * 2
    assert all(study.AT.fullmatch(run["at"]) for run in kept["runs"])


def test_an_ungraded_turn_stops_the_judging_unless_the_early_stop_is_named(make, capsys):
    found = make()
    found.run("score")
    found.grade(stop=17)
    assert found.run("judge") == study_final.REFUSED
    assert "3 of 20 drawn turns are neither graded nor skipped" in capsys.readouterr().out
    assert not (found.folder / study_final.JUDGED_FILE).exists(), "a refusal is no run"
    assert found.run("judge", "--stopped-early") == 0
    out = capsys.readouterr().out
    assert "STOPPED EARLY: 3 turns are not graded, the draw's last." in out
    assert judged(found)["counts"]["graded"] == 17


# ── what is refused ──


def test_a_changed_file_is_refused_before_anything_is_read_from_it(make, tell, capsys):
    found = make()
    frozen = found.digest
    found.path.write_text(found.path.read_text().replace('"cut": 0.3', '"cut": 0.4'))
    for part in ("score", "judge"):
        assert found.run(part, digest=frozen) == study_final.REFUSED
        assert "is not the file --sha256 names" in capsys.readouterr().out
    assert found.run("score") == study_final.REFUSED, "nor under its own digest: a fingerprint does not match"
    assert "is not what was frozen" in capsys.readouterr().out
    assert found.run("score", digest="abc") == study_final.REFUSED
    assert tell["log"] == []


def test_a_file_whose_test_cannot_be_carried_out_is_refused(make):
    payload = json.loads(make().path.read_text())
    frozen = decision_shadow.parse_finalists(payload)
    test = payload["test"]
    assert study_final.checked_test(payload, frozen) == test
    broken = {
        "states no test": None,
        "names no draw": {**test, "turns": {}},
        "which draw file": {**test, "turns": {"draw": "main"}},
        "no miss limit": {**test, "win_rule": {}},
        "the finalists' own": {**test, "comparisons": {"baseline": "live", "order": ["bold", "wide", "floor"]}},
        "no sentence": {**test, "said": {}},
    }
    for why, each in broken.items():
        with pytest.raises(ValueError, match=why):
            study_final.checked_test({**payload, "test": each}, frozen)


def test_another_draw_than_the_frozen_one_is_refused(make, tell, capsys):
    found = make()
    path = study.draw_path(found.lab.base, "main")
    path.write_text(path.read_text().replace("Turn 5:", "Turn five:"))
    assert found.run("score") == study_final.REFUSED
    assert "is not the draw the test was frozen on" in capsys.readouterr().out and tell["log"] == []


@pytest.mark.parametrize("part", decision_voters.IDENTITY)
def test_a_model_that_answers_as_another_version_stops_it(make, tell, capsys, part):
    found = make()
    tell["moved"] = {"small": {part: "other"}}
    assert found.run("score") == study_final.REFUSED
    assert f"small: it answers with another {part} than when it was frozen" in capsys.readouterr().out
    assert tell["log"][-2:] == [("open", "small"), ("close", "small")], "closed, not asked, and nobody after it opened"
    found.grade()
    assert found.run("judge") == study_final.REFUSED
    assert "small answered 0 of 20 turns" in capsys.readouterr().out


def test_the_floor_fitted_with_other_versions_stops_it(make, monkeypatch, capsys):
    found = make()
    monkeypatch.setattr(decision_voters, "FITTED_WITH", "numpy-0 python-0")
    assert found.run("score") == study_final.REFUSED
    assert "words: it answers with another runtime" in capsys.readouterr().out


def test_kept_answers_of_another_identity_are_refused(make, capsys):
    found = make()
    found.run("score")
    found.grade()
    path = found.folder / "small-drawn.asked.r1.jsonl"
    path.write_text(path.read_text().replace("invented@1", "invented@2"))
    for part in ("score", "judge"):
        assert found.run(part) == study_final.REFUSED
        assert "small: it answers with another revision" in capsys.readouterr().out


# ── the scoring part ──


def test_one_model_at_a_time_and_a_killed_run_goes_on(make, tell, capsys):
    found = make()
    tell["dies_after"] = 7
    assert found.run("score") == study_final.REFUSED
    tell["dies_after"] = None
    tell["log"].clear()
    assert found.run("score") == 0
    # The first of a resumed run's requests warms the model and is thrown away.
    assert [who for what, who in tell["log"] if what == "ask"] == ["laya"] * 15 + ["small"] * 20
    assert [said for said in tell["log"] if said[0] != "ask"] == [
        *(("open", "laya"), ("close", "laya"), ("open", "small"), ("close", "small"), ("open", "words"))
    ]
    tell["log"].clear()
    capsys.readouterr()
    assert found.run("score") == 0 and tell["log"] == [], "all kept: no model is opened"
    assert capsys.readouterr().out.count("20 turns answered, 0 asked now") == 3


OPENED: list[str] | None = None


def _watch(event, args):
    if event == "open" and OPENED is not None and isinstance(args[0], (str, bytes)):
        OPENED.append(str(args[0]))


sys.addaudithook(_watch)


def test_the_scoring_part_cannot_reach_the_grades(make, monkeypatch, capsys):
    """Every file the process opens is watched: the operator log, where the grades are, is never one of them."""
    found = make()
    found.grade()
    monkeypatch.setattr(sys.modules[__name__], "OPENED", [])
    assert found.run("score") == 0
    seen, out = [*OPENED], capsys.readouterr().out
    log = review_log.operator_path(found.lab.base, SURFACE).name
    assert any("draw-main.json" in path for path in seen) and not any(log in path for path in seen)
    assert [line for line in out.splitlines() if "tightened" not in line] == [
        f"[laya-lab] study final score: {voter}: 20 turns answered, 20 asked now" for voter in ("laya", "small", "words")
    ]
    found.run("judge")
    assert any(log in path for path in OPENED), "the watch sees the log when it is opened"


def test_no_key_text_or_conversation_is_printed_or_kept(make, capsys):
    found = make()
    found.run("score")
    found.grade()
    found.run("judge")
    said = capsys.readouterr().out + "".join(path.read_text() for path in found.folder.iterdir())
    for i, (name, _grade, _marks) in enumerate(TURNS):
        assert text_of(i)[:20] not in said and rows.state_key(text_of(i)) not in said
        assert name is None or str(talk(name)) not in said
    assert found.folder.stat().st_mode & 0o777 == 0o700
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in found.folder.iterdir())


def test_the_states_are_the_development_rows_own(lab):
    """A development row is the stored text through `TurnSides.raw` and the suite's builder: the same bytes."""
    build = decisions.WORK.build_state
    for i in (0, 3):
        turn = study.Turn("main", "k", (), "d", "t", None, None, text_of(i), None, 1 if i == 3 else 2)
        assert study_final.state_of(turn, 2)[0] == build(source.read_sides(lab.base).raw(None, text_of(i)))
    assert len(study_final.state_of(turn, 2)[0]) == open_work.STATE_MAX_CHARS < len(LONG)
