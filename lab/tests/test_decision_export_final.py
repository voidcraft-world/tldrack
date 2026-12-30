"""`laya-lab study export` of the blind final test: the invented study of `test_study_final.py`, judged and then exported.
Its table is worked out by hand there."""

from __future__ import annotations

import json

import pytest

from laya_lab import cli, decision_export as export, study_final
from laya_bridge import rows

from test_study_final import TURNS, judged, make, talk, tell, text_of  # noqa: F401  (`make` and `tell` are its fixtures)


@pytest.fixture
def exported(lab, make, monkeypatch, tmp_path, capsys):  # noqa: F811
    """`exported(study, *more)`: the exit code, what was printed, and the file or None."""

    def run(found, *more, name=None):
        capsys.readouterr()
        with monkeypatch.context() as patched:  # for the export alone: scoring asks for the commit too
            patched.setattr(export.paths, "laya_dir", lambda: lab.base)
            patched.setattr(export.paths, "REPO_ROOT", tmp_path)
            patched.setattr(export.bench, "head_commit", lambda root: "c" * 40)
            code = cli.main(["study", "export", "--run", name or found.folder.name, *more])
        written = [*(tmp_path / "bench").rglob("*.json")]
        return code, capsys.readouterr().out, json.loads(written[0].read_text(encoding="utf-8")) if written else None

    return run


@pytest.fixture
def judged_study(make):  # noqa: F811
    found = make()
    assert found.run("score") == 0
    found.grade()
    assert found.run("judge") == 0
    return found


def test_the_export_says_what_the_judging_kept_and_judges_nothing(judged_study, exported):
    record = judged_study.folder / study_final.JUDGED_FILE
    before, figures = record.read_bytes(), judged(judged_study)
    code, out, file = exported(judged_study, "--private")
    assert code == 0 and record.read_bytes() == before, "an export is no run of the judging"
    (block,) = file["blocks"]
    assert "18 operator-graded turns (drawn)" in out and "only they decide whether it is committed" in out
    assert (block["block"], block["winner"]) == ("ensembles", "wide")
    assert block["dataset"] == {
        "name": "drawn",
        "kind": "operator_graded",
        "turns": 18,
        "open": 8,
        "done": 10,
        "needs_you": 4,
        "conversations": 16,
        "provisional": None,
    }
    assert "18 operator-graded turns of the 20 drawn" in block["protocol"]["description"]
    assert (block["protocol"]["asked"], block["protocol"]["study"]) == (["q", "read"], "final-main")
    assert (block["interval"]["resamples"], block["interval"]["seed"]) == (study_final.RESAMPLES, study_final.SEED)

    systems = {one["name"]: one for one in block["systems"]}
    assert list(systems) == ["live", "wide", "bold", "floor"], "every finalist, in the frozen order"
    # One miss of 8 is over the limit, and none of 8 is too few turns to prove it.
    assert [one["standing"] for one in systems.values()] == ["inside", "inside", "over", "inside"]
    for name, mine in systems.items():
        kept = figures["systems"][name]
        assert {key: mine[key] for key in ("misses", "needs_misses", "checked", "miss_upper")} == {
            key: kept[key] for key in ("misses", "needs_misses", "checked", "miss_upper")
        }
        assert mine["auc_by_grade"] == {"needs_you": figures["auc"][name]["you"], "running": figures["auc"][name]["running"]}
        assert mine["auc"] is mine["brier"] is mine["latency"] is None, "the judging kept none"
    assert systems["live"]["vs_served"] is None and systems["wide"]["voters"] == ["small"]
    assert systems["wide"]["vs_served"]["checked"]["value"] == 70 and systems["wide"]["vs_served"]["p_holm"] == 0.0625

    text = json.dumps(file)
    for i, (name, _grade, _marks) in enumerate(TURNS):
        assert not any(kept in text for kept in (rows.state_key(text_of(i)), text_of(i), talk(name) or text_of(i)))


def test_the_final_test_stays_out_unless_it_is_named_and_private(judged_study, exported, monkeypatch):
    code, out, file = exported(judged_study)
    assert code == 1 and file is None and "drawn: the operator's turns, and --private was not given" in out
    # Another run, private or not, never brings it along.
    asked = []
    monkeypatch.setattr(export, "load_final", lambda *named: asked.append(named))
    for more in ([], ["--private"]):
        code, out, file = exported(judged_study, *more, name="nothing1")
        assert code == 1 and file is None and "no run 'nothing1'" in out
    assert asked == []


def test_a_set_nobody_named_has_no_kind():
    assert export.kind_of_set("drawn") == export.kind_of_set("heldout") == export.GRADED
    assert export.kind_of_set("golden") == export.INVENTED
    assert export.kind_of_set("merged") is export.kind_of_set("live") is None, "never taken for an invented set"


def test_a_turn_that_reached_the_block_stops_the_export(judged_study, exported, monkeypatch):
    whole = export.final_head

    def leaky(trial, counts):
        found = whole(trial, counts)
        found["protocol"]["description"] += f" {text_of(5)}"
        return found

    monkeypatch.setattr(export, "final_head", leaky)
    code, out, file = exported(judged_study, "--private")
    assert code == 1 and file is None and "rows' ids or text" in out and text_of(5) not in out


def test_what_is_not_this_judging_is_refused(make, exported):  # noqa: F811
    found = make()
    assert found.run("score") == 0
    assert "is not judged yet" in exported(found, "--private")[1]
    found.grade()
    assert found.run("judge") == 0
    record = found.folder / study_final.JUDGED_FILE
    kept = json.loads(record.read_text())
    fewer = {name: each for name, each in kept["figures"]["systems"].items() if name != "bold"}
    for bad, says in (
        ({**kept, "digest": "0" * 64}, "is not the judging of these finalists"),
        ({**kept, "figures": {**kept["figures"], "systems": fewer}}, "is not the judging of these finalists"),
        ({**kept, "figures": {**kept["figures"], "counts": {}}}, "does not hold the figures"),
        ([], "is not the judging of these finalists"),
    ):
        record.write_text(json.dumps(bad))
        code, out, file = exported(found, "--private")
        assert code == 1 and file is None and says in out
    record.write_text(json.dumps(kept))
    assert "no finalists 'main' with the digest" in exported(found, "--private", name=f"final-main-{'0' * 12}")[1]
    assert "an ensembles block and no other" in exported(found, "--private", "--blocks", "models")[1]
    assert exported(found, "--private")[0] == 0


def test_a_finalist_without_an_open_turn_or_the_needs_you_half_is_never_inside(judged_study, exported):
    record = judged_study.folder / study_final.JUDGED_FILE
    kept = json.loads(record.read_text())
    systems, none = kept["figures"]["systems"], {"count": 0, "n": 0, "value": None, "lo": None, "hi": None}
    systems["live"]["needs_misses"] = none
    systems["wide"] |= {"misses": none, "miss_upper": None}
    systems["floor"]["needs_inside"] = False
    record.write_text(json.dumps(kept))
    found = {one["name"]: one["standing"] for one in exported(judged_study, "--private")[2]["blocks"][0]["systems"]}
    assert found == {"live": "misses_only", "bold": "over", "floor": "over"}
