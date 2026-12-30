"""scripts/speed_cases.py: what a case may report, the block it leaves, the private store and what may be paired. No rack is
started: a trial's rack is a stand-in."""

from __future__ import annotations

import argparse
import contextlib
import json
import stat
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed_cases
from speed_cases import Block, Case, CaseError, Metric, Store, Trial, TrialResult

TOOLS = {"git": "2", "tmux": "3"}


def case(**more) -> Case:
    told = {
        "metrics": (Metric("open", "a press to its content"), Metric("rate", "rows a second", "rows/s", "higher", primary=False))
    }
    return Case(name="fixture", run=lambda trial: None, **{**told, **more})


def trial(of: Case, tmp_path: Path) -> Trial:
    return Trial(of, 1, None, tmp_path / "private")  # type: ignore[arg-type]


def result(run: int, values: list[float], **more) -> TrialResult:
    told = {"owned": True, "fixture": "f", "foreign_writes": 0, "samples": {"open": values, "rate": []}}
    return TrialResult(run=run, **{**told, **more})


def block(*trials: TrialResult, at: str = "20261201T120000Z", product: str = "p", commit: str = "a" * 40, **more) -> Block:
    made = speed_cases.new_block(case(), "linux-x86_64-8c", commit, product, dict(TOOLS))
    return replace(made, **{"started_at": at, "harness": "h", "trials": list(trials), **more})


# -- the registry --------------------------------------------------------------


def test_every_registered_case_is_missing_or_loads_under_its_own_name():
    for name in speed_cases.REGISTRY:
        found = speed_cases.load_case(name)
        assert found is None or found.name == name
    assert speed_cases.load_case("fixture") is not None
    assert not set(speed_cases.REGISTRY) & set(speed_cases.MODES)


def test_a_module_that_is_there_and_holds_no_case_is_a_failure_and_not_a_missing_case():
    with pytest.raises(CaseError, match="holds no CASE named odd"):
        speed_cases.load_case("odd", {"odd": ("speed_cases", "")})
    assert speed_cases.load_case("odd", {"odd": ("speed_nowhere", "")}) is None


@pytest.mark.parametrize(
    "more",
    [
        {"metrics": (Metric("open", ""), Metric("open", ""))},
        {"counters": ("stale",), "must_be_zero": ("stale",)},
        {"counters": ("Not A Name",)},
    ],
    ids=["a metric twice", "a counter twice", "no name"],
)
def test_a_case_that_declares_a_name_twice_or_badly_is_refused(more):
    with pytest.raises(CaseError):
        case(**more)


# -- a trial -------------------------------------------------------------------


def test_a_trial_takes_only_what_its_case_declares_and_only_numbers(tmp_path):
    one = trial(case(), tmp_path)
    for refused in (lambda: one.observe("other", 1), lambda: one.miss("other", ""), lambda: one.count("other")):
        with pytest.raises(CaseError, match="declares no"):
            refused()
    for value in (float("nan"), float("inf"), True, "3"):
        with pytest.raises(CaseError, match="is no number"):
            one.observe("open", value)
    assert one.samples["open"] == []


def test_a_miss_fails_its_trial_and_adds_no_sample(tmp_path):
    one = trial(case(), tmp_path)
    one.observe("open", 3)
    assert one.problems() == []
    one.miss("open", "no answer in 5 s")
    assert one.problems() == ["open: 1 missed, first: no answer in 5 s"]
    assert one.samples["open"] == [3.0]


def test_a_primary_metric_never_observed_fails_its_trial_and_another_does_not(tmp_path):
    assert trial(case(), tmp_path).problems() == ["open: never observed"]


def test_a_counter_that_must_be_zero_fails_when_it_is_not_and_when_nothing_reported_it(tmp_path):
    one = trial(case(must_be_zero=("stale",)), tmp_path)
    one.observe("open", 1)
    assert one.problems() == ["stale must be 0 and was not reported"]
    one.count("stale", 0)
    assert one.problems() == []
    one.count("stale", 2)
    assert one.problems() == ["stale must be 0 and is 2"]


def test_a_watched_counter_is_what_was_gained_during_the_trial(tmp_path):
    kept = [7]
    one = trial(case(counters=("reads",)), tmp_path)
    assert one.counters == {"reads": None}  # null, and never a zero that nobody measured
    one.watch("reads", lambda: kept[0])
    kept[0] = 12
    one.settle()
    one.settle()
    assert one.counters == {"reads": 5}


def test_a_private_file_is_named_for_its_run_and_never_leaves_its_directory(tmp_path):
    one = trial(case(), tmp_path)
    path = one.private_file("trace.json")
    assert path == tmp_path / "private" / "run-1-trace.json"
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    for name in ("../trace.json", "a/b", ".hidden", ""):
        with pytest.raises(CaseError):
            one.private_file(name)


# -- a block and its store -----------------------------------------------------


def test_a_block_is_read_back_as_it_was_and_keeps_every_sample():
    made = block(result(1, [1.0, 2.0], counters={"reads": None}), result(2, [], failure="SpeedError: gone", owned=False))
    assert Block.from_json(made.to_json()) == made
    assert not made.whole and block(result(1, [1.0])).whole and not block().whole


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"format": 2}', '{"format": 1}', '{"format": 1, "trials": [{"odd": 1}]}'])
def test_what_is_no_block_of_this_format_is_refused(text):
    with pytest.raises(CaseError, match="not a block"):
        Block.from_json(text)


def test_the_store_is_private_and_a_block_is_never_written_twice(tmp_path):
    store, made = Store(tmp_path / "store"), block(result(1, [1.0]))
    path = store.save(made)
    assert path.name == f"20261201T120000Z-{'a' * 12}-{made.id}.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert {stat.S_IMODE(folder.stat().st_mode) for folder in (store.root, path.parent)} == {0o700}
    before = path.read_bytes()
    with pytest.raises(CaseError, match="there already"):
        store.save(replace(made, trials=[]))
    assert path.read_bytes() == before
    assert [one.name for one in path.parent.iterdir()] == [path.name]  # no half-written file is left


def test_the_store_lists_its_blocks_newest_first_and_names_each_file_that_is_none(tmp_path):
    store = Store(tmp_path)
    old, new = block(result(1, [1.0])), block(result(1, [1.0]), at="20261202T120000Z")
    for one in (new, old):
        store.save(one)
    (tmp_path / "fixture" / "later.json").write_text('{"format": 99}')
    moved = tmp_path / "fixture" / f"20261203T120000Z-{'a' * 12}-{'0' * 8}.json"
    moved.write_text(old.to_json())
    found, unread = store.blocks("fixture")
    assert [one.id for one in found] == [new.id, old.id]
    assert len(unread) == 2 and "format 1" in unread[0] and "its name is not what it holds" in unread[1]
    assert store.blocks("browser") == ([], [])


def test_the_store_is_never_inside_the_checkout(tmp_path, monkeypatch):
    for inside in (speed_cases.ROOT, speed_cases.ROOT / "bench" / "results"):
        with pytest.raises(CaseError, match="never inside the checkout"):
            speed_cases.store_dir(inside)
    monkeypatch.setenv(speed_cases.STORE_ENV, str(speed_cases.ROOT / "x"))
    with pytest.raises(CaseError):
        speed_cases.store_dir()
    assert speed_cases.store_dir(tmp_path) == tmp_path.resolve()
    monkeypatch.setenv(speed_cases.STORE_ENV, str(tmp_path / "named"))
    assert speed_cases.store_dir() == (tmp_path / "named").resolve()


def test_the_harness_is_the_shared_files_and_the_cases_own(tmp_path):
    for name in (*speed_cases.HARNESS_FILES, "scripts/speed_browser.py", "ui/probe.mjs"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(name)
    browser = Case("browser", lambda trial: None, (), files=("ui/probe.mjs",))
    seen = {speed_cases.harness_digest(browser, tmp_path)}
    for name in ("scripts/speed_cases.py", "scripts/speed_browser.py", "ui/probe.mjs"):
        (tmp_path / name).write_text("changed")
        seen.add(speed_cases.harness_digest(browser, tmp_path))
    assert len(seen) == 4


# -- a pair --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("more", "said"),
    [
        ({"machine": "macos-arm64-10c"}, "machine differs"),
        ({"harness": "other"}, "harness differs"),
        ({"tools": {"git": "3"}}, "tools differs"),
        ({"trials": [result(1, [1.0], fixture="g")]}, "the fixture was not the same"),
        ({"trials": [result(1, [1.0], conditions={"trace": "on"})]}, "the conditions differ"),
        ({"trials": [result(1, [1.0]), result(2, [1.0])]}, "1 runs against 2"),
        ({"trials": [result(1, [1.0], failure="no")]}, "the candidate block is not whole"),
        ({"trials": [result(1, [1.0], foreign_writes=None)]}, "the candidate block is not whole"),
        ({"trials": []}, "the candidate block is not whole"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_two_blocks_that_differ_in_more_than_the_product_are_no_pair(more, said):
    base = block(result(1, [1.0]))
    with pytest.raises(CaseError, match=said):
        speed_cases.pair(base, replace(base, id="0" * 8, **more))


def test_a_pair_is_trial_by_trial_and_counts_how_many_got_better():
    base = block(result(1, [10.0] * 20), result(2, [20.0] * 20), result(3, [30.0] * 20))
    better = block(result(1, [8.0] * 20), result(2, [21.0] * 20), result(3, [25.0] * 20), product="q")
    summary = speed_cases.pair(base, better)
    p50 = next(one for one in summary.metrics if one.stat == "p50")
    assert p50.savings == (2.0, -1.0, 5.0) and p50.improved == 2 and p50.median_saving == 2.0
    assert not summary.unchanged and summary.absent == ("rate",)
    said = "\n".join(summary.lines())
    assert "2 of 3 better, median saving +2.00 ms" in said and "sparse" not in said and "rate: not observed" in said


def test_where_higher_is_better_a_rise_is_a_saving():
    base = block(result(1, [], samples={"open": [1.0], "rate": [100.0]}))
    more = block(result(1, [], samples={"open": [1.0], "rate": [140.0]}), product="q")
    rate = next(one for one in speed_cases.pair(base, more).metrics if one.metric == "rate")
    assert rate.savings == (40.0,)


def test_two_blocks_of_one_product_say_the_noise_and_claim_nothing():
    summary = speed_cases.pair(
        block(result(1, [10.0] * 20), result(2, [10.0] * 20)), block(result(1, [13.0] * 20), result(2, [9.0] * 20))
    )
    said = "\n".join(summary.lines())
    assert summary.unchanged and "A/A" in said and "noise at most 3.00 ms" in said and "better" not in said


def test_a_tail_of_fewer_than_twenty_samples_is_marked_and_its_median_is_not():
    few = speed_cases.pair(block(result(1, [1.0] * 19)), block(result(1, [1.0] * 40)))
    marks = {one.stat: one.sparse for one in few.metrics}
    assert marks == {"p50": False, "p95": True}
    assert "sparse: 19 samples a run" in "\n".join(few.lines())


def test_a_new_block_is_held_to_the_newest_earlier_one_that_fits(tmp_path):
    store = Store(tmp_path)
    fits, other = block(result(1, [1.0])), block(result(1, [1.0]), at="20261202T120000Z", harness="h2")
    new = block(result(1, [2.0]), at="20261203T120000Z", product="q")
    store.save(new)
    assert speed_cases.against_earlier(new, store) == ["fixture: nothing to compare with yet"]
    store.save(other)
    assert "harness differs" in speed_cases.against_earlier(new, store)[0]
    store.save(fits)
    assert speed_cases.against_earlier(new, store)[0].startswith("fixture: 1 pairs")
    assert speed_cases.earlier(fits, [new, other, fits]) is None  # never a later one


def test_compare_names_a_case_with_no_pair_as_missing(tmp_path):
    store = Store(tmp_path)
    store.save(block(result(1, [1.0])))
    lines, code = speed_cases.compare_store(store, ["fixture", "browser"])
    assert code == 1 and lines == [
        "fixture: MISSING, 1 blocks and no two of them can be compared",
        "browser: MISSING, 0 blocks and no two of them can be compared",
    ]
    store.save(block(result(1, [1.0]), at="20261202T120000Z"))
    lines, code = speed_cases.compare_store(store, ["fixture"])
    assert code == 0 and "A/A" in lines[0]


# -- the words -----------------------------------------------------------------

COUNTS = {"rows": 50, "trees": 250, "plans": 40, "leads": 1}


def test_the_fixture_line_says_what_every_run_had():
    whole = block(*(result(n, [1.0], counts=dict(COUNTS)) for n in range(1, 6)))
    assert speed_cases.fixture_line(whole) == (
        "fixture: 5 owned runs with 50 rows, 250 trees, 40 plans, 1 open LEAD and 0 foreign writes"
    )


def test_a_count_that_differs_or_was_never_read_is_not_said_as_the_one_asked_for():
    uneven = block(
        result(1, [1.0], counts=dict(COUNTS)), result(2, [1.0], counts={**COUNTS, "rows": 49, "plans": None}, owned=False)
    )
    assert "1 owned runs with 49-50 rows, 250 trees, ? plans" in speed_cases.fixture_line(uneven)
    failed = block(result(1, [], owned=False, foreign_writes=None, failure="SpeedError: gone"))
    assert "0 owned runs with ? rows" in speed_cases.fixture_line(failed)
    said = speed_cases.block_lines(failed)
    assert (
        "? foreign writes" in said[0] and "  open: not observed, 0 missed" in said and "  run 1 FAILED: SpeedError: gone" in said
    )


def test_a_block_says_what_it_was_measured_with_and_when_that_changed_between_its_runs():
    steady = [result(n, [1.0], conditions={"renderer": "a GPU"}) for n in (1, 2)]
    assert "  with renderer: a GPU" in speed_cases.block_lines(block(*steady))
    changed = block(*steady, result(3, [1.0], conditions={"renderer": "software"}), result(4, [1.0]))
    assert "  with renderer: a GPU | software | not said" in speed_cases.block_lines(changed)


def test_a_block_says_its_raw_counts_its_sparse_tails_and_what_was_not_reported():
    made = block(
        result(1, [1.0, 2.0], misses={"open": ["late"]}, counters={"reads": None, "stale": 0}, unread_files=2),
        must_be_zero=["stale"],
    )
    said = "\n".join(speed_cases.block_lines(made))
    assert "2 samples, 1 missed  p95 sparse: 2 samples in a run" in said
    assert "reads: not reported" in said and "stale: 0, must be 0" in said and "2 changed files" in said


def test_a_block_is_json_with_its_format_first_to_be_read(tmp_path):
    body = json.loads(block(result(1, [1.0])).to_json())
    assert body["format"] == speed_cases.FORMAT and body["trials"][0]["samples"]["open"] == [1.0]


PRINTED = [
    "fixture: 1 owned runs with ? rows, ? trees, ? plans, ? open LEAD and 0 foreign writes",
    "  open: p50 1.00, p95 1.00, worst 1.00 ms, 20 samples, 0 missed",
    "  rate: not observed, 0 missed",
]


def test_a_block_of_a_case_with_no_headline_prints_what_it_always_did() -> None:
    whole = block(result(1, [1.0] * 20))
    assert case().headline is None
    assert speed_cases.block_lines(whole) == speed_cases.block_lines(whole, case().headline) == PRINTED


def test_a_headline_is_printed_under_the_fixture_and_is_no_part_of_the_block_or_of_a_pair() -> None:
    plain, told = case(), case(headline=lambda of: f"  {len(of.trials)} run")
    whole = block(result(1, [1.0] * 20))
    assert speed_cases.block_lines(whole, told.headline) == [PRINTED[0], "  1 run", *PRINTED[1:]]
    made = [speed_cases.new_block(each, "linux-x86_64-8c", "a" * 40, "p", dict(TOOLS)) for each in (plain, told)]
    fields = [{**json.loads(each.to_json()), "id": "", "started_at": ""} for each in made]
    assert fields[0] == fields[1]
    for each in made:
        each.trials.append(result(1, [1.0] * 20))
    assert speed_cases.mismatches(*made) == []


@pytest.mark.parametrize("headline", [None, lambda of: f"  {len(of.trials)} run"])
def test_the_command_prints_the_headline_of_the_case_it_ran_and_only_that(tmp_path, monkeypatch, capsys, headline) -> None:
    import speed
    import speed_fixture

    ran = block(result(1, [1.0] * 20))
    monkeypatch.setattr(speed_cases, "load_case", lambda name: case(headline=headline))
    monkeypatch.setattr(speed_fixture, "built_product", lambda *_args, **_more: contextlib.nullcontext())
    monkeypatch.setattr(speed, "run_case", lambda *_args: ran)
    args = argparse.Namespace(store=tmp_path / "store", case="fixture", tldrack=None, base=None, runs=1, json=False)
    assert speed.run_cases(args, "linux-x86_64-8c", speed.RackOptions(), lambda _line: None) == 0
    own = [] if headline is None else ["  1 run"]
    assert capsys.readouterr().out.splitlines() == [PRINTED[0], *own, *PRINTED[1:], "fixture: nothing to compare with yet"]
