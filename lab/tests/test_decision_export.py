"""`laya-lab study export`: invented runs (`study_fixture.py`) and the published aggregate file."""

import copy
import importlib.util
import json
import math
import os
import platform
import sys

import pytest

import study_fixture
from laya_lab import cli, decision_export as export, decision_report as report, decision_stats as ds, decisions as d, metrics
from laya_bridge import paths
from tldrack import open_work


#: The two fixtures below take 20 seconds: owned by scripts/projects.py — see the note there.
ONE_SHARE = True


@pytest.fixture(scope="module")
def studies():
    with study_fixture.sealed():
        yield study_fixture.runs()


@pytest.fixture(scope="module")
def whole(studies):
    return study_fixture.fixture(studies)


@pytest.fixture
def payload(whole):
    return copy.deepcopy(whole)


def keys_of(value):
    if isinstance(value, dict):
        return set(value) | {key for inner in value.values() for key in keys_of(inner)}
    return {key for inner in value for key in keys_of(inner)} if isinstance(value, list) else set()


def block(payload, name, kind=export.GRADED):
    return next(one for one in payload["blocks"] if one["block"] == name and one.get("dataset", {"kind": kind})["kind"] == kind)


def system(found, name):
    return next(one for one in found["systems"] if one["name"] == name)


# ── the fixture ──


def same(mine, theirs, where="file"):
    """Equal, but for the last digit of a fitted figure: two machines' linear algebra may round it apart."""
    assert type(mine) is type(theirs) or {type(mine), type(theirs)} <= {int, float}, where
    if isinstance(mine, dict):
        assert list(mine) == list(theirs), where
        for key in mine:
            same(mine[key], theirs[key], f"{where}.{key}")
    elif isinstance(mine, list):
        assert len(mine) == len(theirs), where
        for at, (one, other) in enumerate(zip(mine, theirs)):
            same(one, other, f"{where}[{at}]")
    elif isinstance(mine, float):
        assert mine == pytest.approx(theirs, abs=2e-4), where
    else:
        assert mine == theirs, where


def test_the_committed_fixture_is_what_the_exporter_writes(whole):
    committed = json.loads(study_fixture.FIXTURE.read_text(encoding="utf-8"))
    same(json.loads(json.dumps(whole)), committed)
    # The strict schema reads that file (schemas/tests/study-results.test.ts), so its keys are the schema's.
    published = json.loads((study_fixture.FIXTURE.parent / "2026-12-29.json").read_text(encoding="utf-8"))
    assert keys_of(committed) | keys_of(published) == export.KEYS


def test_every_block_is_there_for_both_kinds_of_turn(whole):
    kinds = {}
    for one in whole["blocks"]:
        kinds.setdefault(one["block"], []).append(one.get("dataset", {}).get("kind"))
    assert kinds.pop("gap") == [None] and set(kinds) == set(export.BLOCKS) - {"gap"}
    assert kinds["ensembles"].pop() == export.GRADED, "the final test, which is on drawn turns alone"
    assert all(found == [export.INVENTED, export.GRADED] for found in kinds.values())


def test_a_block_says_what_the_report_says(studies, whole):
    scored = studies[0].scored["heldout"]
    mine, theirs = system(block(whole, "models"), "kev-4b"), scored["scores"]["kev-4b"]
    assert {key: mine[key] for key in ("misses", "needs_misses", "checked")} == {
        key: theirs["win_rule"][key] for key in ("misses", "needs_misses", "checked")
    }
    assert (
        mine["auc"]["value"] == theirs["auc"] and mine["pr_auc"] == theirs["pr_auc"] and mine["cut"]["at"] == theirs["check_at"]
    )
    board = block(whole, "ensembles")
    assert [one["name"] for one in board["systems"]] == list(scored["ranking"]["systems"])
    assert board["winner"] == scored["ranking"]["winner"] and board["dataset"]["turns"] == scored["ranking"]["n"]
    for one in board["systems"]:
        figures = scored["ranking"]["systems"][one["name"]]
        assert one["misses"] == figures["misses"]["share"] and one["deals"] == {
            "inside": figures["inside_limit"],
            "of": figures["repeats"],
        }
        assert (one["vs_served"] is None) == (one["name"] == "laya-served (live)")
    route = system(block(whole, "routing"), "laya-served+kev-4b/cascade")
    assert route["first"] == ["laya-served"] and route["later"] == ["kev-4b"] and 0 < route["passed_on"] < 1
    assert route["first_alone"]["name"] == "laya-served:q" and route["everyone"]["name"] == "laya-served+kev-4b/stack"
    assert route["latency"]["mean_ms"] < route["everyone"]["latency"]["mean_ms"]
    read = [one for one in block(whole, "questions")["systems"] if one["question"] == "read"]
    assert len(read) == 3 and not any(one["opens"] for one in read)


def test_the_learning_curve_starts_at_the_released_voter_and_leaves_out_what_each_trained_on(whole):
    curve = block(whole, "learning_curve")["systems"]
    assert [one["training_rows"] for one in curve] == [0, 85, 85, 255, 255, 510, 510]
    assert (curve[0]["name"], curve[0]["arm"], curve[0]["seed"]) == ("kev-0.8b", None, None)
    assert {(one["arm"], one["seed"]) for one in curve[1:]} == {("same-rows", 0), ("same-rows", 1)}
    turns = [one["misses"]["n"] + one["checked"]["n"] for one in curve]
    assert turns == [150, *[148] * 6], "each was tuned on two of the graded turns"


def test_two_blocks_share_an_id_exactly_when_their_figures_compare(studies, whole):
    ids = {(one["block"], one.get("dataset", {}).get("name")): one["protocol"]["id"] for one in whole["blocks"]}
    assert ids["models", "golden"] == ids["resources", "golden"] != ids["models", "heldout"]
    assert ids["ensembles", "golden"] == ids["routing", "golden"] == ids["questions", "golden"] != ids["models", "golden"]
    first = export.parts_of(studies[0], print)[0]
    before = export.protocol_entry([first], "golden", export.OWN, [160])["id"]
    turned = first._replace(rows=[(key, state, not y) for key, state, y in first.rows])
    assert before != export.protocol_entry([turned], "golden", export.OWN, [160])["id"]
    assert all(len(one["protocol"]["id"]) <= 64 for one in whole["blocks"])


# ── what never leaves ──


def refused(payload, studies, tmp_path, match, notes=""):
    with pytest.raises((ValueError, RuntimeError), match=match) as error:
        export.write(payload, studies[0].sets, tmp_path / "out", "2026-01-02", notes)
    assert "nothing was written" in str(error.value) and not (tmp_path / "out").exists()
    return str(error.value)


def test_a_planted_row_id_text_or_key_is_refused(payload, studies, tmp_path):
    key, state, _ = studies[0].sets["heldout"][5]
    talk = d.conversation("an invented session")
    for planted in (key, state, talk, "0123456789abcdef", "20260102T030405-0123456789ab", "a few words"):
        bad = copy.deepcopy(payload)
        block(bad, "models")["systems"][0]["name"] = planted
        assert planted not in refused(bad, studies, tmp_path, "reached the results file|where a name belongs")
    for at in (payload, payload["blocks"][0], block(payload, "models")["systems"][0], block(payload, "gap")["datasets"]):
        at["positions"] = [3, 7]
        refused(payload, studies, tmp_path, "a key no study file has")
        del at["positions"]
    # The one sentence of a block is composed here, and is read for rows and notes all the same.
    payload["blocks"][0]["protocol"]["description"] += f" {state}"
    refused(payload, studies, tmp_path, "rows' ids or text")


def test_a_line_of_the_operators_notes_is_refused(payload, studies, tmp_path):
    payload["blocks"][0]["protocol"]["description"] += " A plan is never done before its PR merges."
    refused(payload, studies, tmp_path, "operator notes", notes="- A plan is never done before its PR merges.\n")


def test_a_block_without_its_protocol_or_row_count_is_refused(payload, studies, tmp_path):
    for name in export.BLOCKS:
        sets = ("datasets", export.GRADED) if name == "gap" else ("dataset",)
        for *way, gone in (("protocol",), ("protocol", "id"), sets[:1], (*sets, "turns"), (*sets, "kind")):
            bad = copy.deepcopy(payload)
            at = block(bad, name)
            for step in way:
                at = at[step]
            del at[gone]
            refused(bad, studies, tmp_path, "no protocol|no row count or dataset kind")


def test_the_same_block_twice_is_refused(payload, studies, tmp_path):
    payload["blocks"].append(payload["blocks"][0])
    refused(payload, studies, tmp_path, "the same block of one study")


# ── the command ──


@pytest.fixture
def store(monkeypatch, tmp_path):
    """One small invented run in this test's store, exported to `out`. `asked` holds what the export loaded."""
    sets = study_fixture.invented_sets()
    small = {name: d.rows_at(rows, range(60)) for name, rows in sets.items()}
    small |= {"intent": small["golden"], "merged": small["heldout"]}
    config = study_fixture.study("small", study_fixture.RELEASED[1:], ["q"], [])
    config["datasets"] = ["golden", "intent", "heldout", "merged"]
    study_fixture.collected(d.run_folder("small1"), config, small, study_fixture.STRENGTH)
    asked = []

    def datasets(private, hosted, names):
        asked.append(private)
        return {name: rows for name, rows in small.items() if private or name not in d.PRIVATE_SETS}

    monkeypatch.setattr(d, "datasets", datasets)
    monkeypatch.setattr(export.paths, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(export.bench, "head_commit", lambda root: "c" * 40)
    return asked


def written(tmp_path):
    (found,) = (tmp_path / "bench" / "studies").glob("*.json")
    return json.loads(found.read_text(encoding="utf-8"))


def test_the_command_writes_the_public_sets_and_only_asked_for_the_operators(store, tmp_path, capsys):
    ask = ["study", "export", "--run", "small1", "--blocks", "models,gap,resources"]
    assert cli.main(ask) == 0
    out, found = capsys.readouterr().out, written(tmp_path)
    assert store == [False] and found["commit"] == "c" * 40 and "fixture" not in found
    assert [(one["block"], one["dataset"]["name"]) for one in found["blocks"]] == [("models", "golden"), ("resources", "golden")]
    assert "intent: another question" in out and "operator's turns" not in out and str(tmp_path) not in out

    assert cli.main([*ask, "--private"]) == 0
    out, found = capsys.readouterr().out, written(tmp_path)
    assert [one["block"] for one in found["blocks"]] == ["models", "models", "gap", "resources", "resources"]
    assert "merged: its labels are not all the operator's" in out and "only they decide whether it is committed" in out
    assert not any("merged" in json.dumps(one) for one in found["blocks"])


@pytest.mark.parametrize(
    "ask, says",
    [
        (["--run", "small1", "--blocks", "models,rows"], "no such block: rows"),
        (["--run", "nothing"], "no run 'nothing'"),
        (["--run", "small1", "--run", "small1", "--blocks", "models"], "the same block of one study"),
        (["--run", "small1", "--blocks", "learning_curve"], "no block to write"),
    ],
)
def test_the_command_says_why_it_wrote_nothing(store, tmp_path, capsys, ask, says):
    assert cli.main(["study", "export", *ask]) == 1
    assert says in capsys.readouterr().out and not (tmp_path / "bench").exists()


def test_the_help_names_every_block():
    parser = cli.build_parser()
    assert parser.parse_args(["study", "export", "--run", "a"]).blocks.split(",") == list(export.BLOCKS)


# ── one figure at a time ──


@pytest.mark.parametrize(
    "misses, over, measured, proven, says",
    [
        ((0, 0), False, True, True, None),
        ((6, 100), False, True, False, "over"),
        ((5, 100), False, True, False, "inside"),
        ((0, 100), True, True, True, "over"),
        ((0, 100), False, False, True, "misses_only"),
        ((0, 100), False, True, True, "proven"),
    ],
)
def test_the_standing(misses, over, measured, proven, says):
    assert export.standing_of(ds.share(*misses), over, measured, proven) == says


def test_a_cut_chosen_on_these_turns_proves_nothing(studies):
    part = next(part for part in export.parts_of(studies[1], print) if part.dataset == "heldout")
    name = next(
        v for v in part.found["scores"] if not isinstance(e := export.model_entry(part, v), str) and e["standing"] == "proven"
    )
    found = copy.deepcopy(part.found)
    found["scores"][name]["cut_chosen_here"] = True
    entry = export.model_entry(part._replace(found=found), name)
    assert entry["standing"] == "inside" and entry["cut"]["chosen_here"] is True
    found["scores"][name]["win_rule"]["unsplit_misses"] = 1
    assert export.model_entry(part._replace(found=found), name)["standing"] == "misses_only"
    found["scores"][name] = {"skipped": "training record missing"}
    assert export.model_entry(part._replace(found=found), name) == "training record missing"


def test_what_a_question_is_worth_comes_from_the_report_where_nothing_was_ranked(studies):
    """A set labelled for signals has no open label, no ranking and no score: its questions are all it has."""
    part = export.parts_of(studies[0], print)[0]
    rows = d.rows_at(part.rows, range(20))
    rows.labels = [{"asks_a_question": i % 2 == 0, "complete_and_worth_reading": i % 3 == 0} for i in range(20)]
    rows.provisional = 20
    votes = {"kev-4b": {"q": [0.5] * 20, "asking": [0.9 - i % 2 / 2 for i in range(20)], "read": [i / 20 for i in range(20)]}}
    found = {**report.signals_scored(rows), "questions": report.question_figures(rows, votes, {}, {})}
    made = export.questions_block(part._replace(rows=rows, found=found), print)
    by_name = {one["question"]: one for one in made["systems"]}
    assert list(by_name) == ["q", "asking", "read"] and {one["voter"] for one in made["systems"]} == {"kev-4b"}
    assert (by_name["asking"]["finds"], by_name["asking"]["signal"], by_name["asking"]["target"]) == (
        1.0,
        "asks_a_question",
        "signal",
    )
    assert by_name["q"]["finds"] is None and by_name["q"]["correlation"][0] == {"question": "asking", "rho": None}
    assert not any(one["alone"] or one["kept"] for one in made["systems"])
    assert {key: made["dataset"][key] for key in ("turns", "open", "done", "needs_you", "provisional")} == {
        "turns": 20,
        "open": None,
        "done": None,
        "needs_you": None,
        "provisional": 20,
    }


def test_the_drop_between_two_sets_by_hand():
    invented, graded = {"value": 0.9, "lo": 0.86, "hi": 0.93}, {"value": 0.5, "lo": 0.42, "hi": 0.53}
    drop = export.drop_of(invented, graded)
    assert drop == {"value": 0.4, "lo": round(0.4 - math.hypot(0.04, 0.03), 4), "hi": round(0.4 + math.hypot(0.03, 0.08), 4)}
    assert export.drop_of({"value": 0.9, "lo": None, "hi": None}, graded) == {"value": 0.4, "lo": None, "hi": None}


def test_the_auc_interval_redraws_whole_conversations():
    rows = study_fixture.invented_sets()["heldout"]
    ps = [row["q"] for row in study_fixture.answers("kev-4b", rows, ["q"], 0.3)]
    read = report.win_rows(rows, [round(p, 1) for p in ps], 0.5)  # rounded, so that some tie
    found = ds.auc_interval([read.probabilities], read.expected, read.groups, resamples=200)
    slow = ds.paired_bootstrap({"a": read}, lambda r: metrics.auc(r.probabilities, r.expected), "a", resamples=200)["a"]
    assert found == pytest.approx({key: slow[key] for key in ("value", "lo", "hi")}, abs=1.1e-4)
    twice = ds.auc_interval([read.probabilities] * 2, read.expected, read.groups, resamples=200)
    assert twice == found, "a second deal that says the same is no more evidence"
    assert ds.auc_interval([[0.1, 0.9]], [False, True], ["a", "a"]) == {"value": 1.0, "lo": None, "hi": None}
    assert ds.auc_interval([[0.1, 0.9]], [True, True], ["a", "b"]) is None


def test_a_time_names_where_it_was_measured(studies):
    study = studies[0]
    hosted = study._replace(config={"voters": [*study.config["voters"], {"name": "far", "kind": "hosted"}]})
    here = study_fixture.HARDWARE
    assert export.hardware_of(hosted, ["kev-4b"]) == here and export.hardware_of(hosted, ["far"]) == "hosted"
    assert export.hardware_of(hosted, ["kev-4b", "far"]) == f"{here}+hosted"
    assert export.latency_entry(here, {"n": 0, "p50": None, "p90": None}) is None and export.latency_entry(here, None) is None


def test_measured_times_replace_the_runs_own_for_every_voter(studies):
    part = export.parts_of(studies[0], print)[0]
    timed = {"mean_ms": 100, "p50_ms": 90, "p90_ms": 120, "p99_ms": 300}
    perf = {"laya-served": {"latency": {"panel": timed}}, "kev-4b": {"resident_mb": 1, "peak_mb": 2}}
    found = {
        one["name"]: one for one in export.resources_block(part._replace(study=studies[0]._replace(perf=perf)), print)["systems"]
    }
    assert (
        found["laya-served"]["latency"] == {"hardware": study_fixture.HARDWARE, **timed}
        and found["laya-served"]["memory"] is None
    )
    assert found["kev-4b"]["latency"] is None and found["kev-4b"]["memory"]["peak_mb"] == 2 and "kev-0.8b" not in found


def test_the_measurements_of_another_machine_or_another_shape_are_refused(tmp_path):
    here = study_fixture.HARDWARE

    def read(value):
        (tmp_path / export.PERF_FILE).write_text(json.dumps(value))
        return export.read_perf(tmp_path, here)

    assert export.read_perf(tmp_path, here) == {}
    assert read({"hardware": here, "voters": {"a": {"peak_mb": 5}}}) == {"a": {"peak_mb": 5}}
    for bad in (
        {"hardware": "linux-x86_64-4c", "voters": {}},
        {"voters": {}},
        {"hardware": here, "voters": {"a": 5}},
        {"hardware": here, "voters": {"a": {"peak_mb": -1}}},
        {"hardware": here, "voters": {"a": {"latency": {"panel": {"p50_ms": "fast"}}}}},
    ):
        with pytest.raises(ValueError, match=export.PERF_FILE):
            read(bad)


def test_the_machines_label_is_the_speed_checks():
    path = study_fixture.FIXTURE.parents[2] / "scripts" / "speed.py"
    spec = importlib.util.spec_from_file_location("speed", path)
    speed = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    sys.modules["speed"] = speed  # its dataclasses look their module up
    try:
        spec.loader.exec_module(speed)
    finally:
        sys.path.remove(str(path.parent))
        del sys.modules["speed"]
    assert export.machine_label() == speed.machine_label()
    assert platform.node() not in export.machine_label() and str(os.cpu_count()) in export.machine_label()


def test_the_layout_changes_no_value(whole):
    assert json.loads(export.compact(whole)) == whole
    assert max(map(len, export.compact(whole).splitlines())) < 700
    assert (
        paths.REPO_ROOT in study_fixture.FIXTURE.parents
        and whole["blocks"][0]["protocol"]["question_version"] == open_work.QUESTION_VERSION
    )


def test_published_study_keeps_only_approved_aggregates():
    published = json.loads((study_fixture.FIXTURE.parent / "2026-12-29.json").read_text(encoding="utf-8"))
    export.refuse(published)
    final, gap = published["blocks"]
    assert [final["block"], gap["block"]] == ["ensembles", "gap"]
    allowed = {"kind", "name", "misses", "checked", "standing"}
    extras = {"laya-live": {"running", "auc"}, "kev-0.8b-tuned": {"misses_without_near"}}
    assert len(final["systems"]) == 7
    for row in final["systems"]:
        assert set(row) == allowed | extras.get(row["name"], set())
        assert export.blind_checks(row | {"vs_served": None}) == {key: row[key] for key in allowed}
        for metric in ("misses", "checked"):
            share = row[metric]
            assert share == ds.share(share["count"], share["n"])
    public = gap["datasets"]["invented"]
    assert gap == export.blind_gap(final, public, "kev-4b", (0.966, 0.939, 0.987), (0.694, 0.612, 0.770))
    with pytest.raises(ValueError, match="AUC interval"):
        export.blind_gap(final, public, "kev-4b", (0.5, 0.6, 0.7), (0.5, 0.4, 0.6))
    with pytest.raises(ValueError, match="invented"):
        export.blind_gap(final, final["dataset"], "kev-4b", (), ())
