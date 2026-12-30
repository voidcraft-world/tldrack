"""scripts/speed_compare.py: the order of the runs, the control, the verdict and the table. No rack and no browser is started: the blocks
are made here, so each number in a table can be worked out by hand."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed
import speed_cases
import speed_compare
import speed_probe
from speed_cases import Block, CaseError, Store, TrialResult, percentile
from speed_compare import CASE, GROUPS, NEW, OLD, ROWS, Row

ROOT = speed.ROOT
HERE = ["--machine", "linux-x86_64-8c"]
FINE = {"product_stale": 0, "product_misdirected": 0, "keys_wrong_pane": 0, "presses_lost": 0}


def result(run: int, number: float, **more) -> TrialResult:
    samples = {row.metric: [number, number + 1, number + 2] for row in ROWS}
    told = {"owned": True, "fixture": "f", "foreign_writes": 0, "samples": samples, "counters": dict(FINE)}
    return TrialResult(run=run, **{**told, **more})


def side(name: str, numbers: list[float], **more) -> Block:
    made = speed_cases.new_block(CASE, "linux-x86_64-8c", ("a" if name == OLD else "b") * 40, name, {"git": "2"})
    trials = [result(run, number) for run, number in enumerate(numbers, 1)]
    return replace(made, **{"side": name, "comparison": "c0", "harness": "h", "trials": trials, **more})


def both(before: list[float], after: list[float]) -> tuple[Block, Block]:
    return side(OLD, before), side(NEW, after)


def cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip("|").split("|")]


STEADY = [100.0, 101.0, 100.0, 101.0, 100.0]
FAST = [50.0, 51.0, 50.0, 51.0, 50.0]


# -- the rows and the case -------------------------------------------------------


def test_every_row_is_a_primary_metric_so_a_run_without_it_fails():
    """But those of a press that may have landed elsewhere: `run_presses` asks for them itself."""
    primary = {metric.name for metric in CASE.metrics if metric.primary}
    assert primary | set(speed_compare.LANDINGS) == {row.metric for row in ROWS} and not primary & set(speed_compare.LANDINGS)
    assert len(speed_compare.LANDINGS) == 8 and len(ROWS) == len({row.metric for row in ROWS})
    assert len(GROUPS) == 4


def test_what_the_shorter_case_asks_of_the_browser_exists_there():
    driver = speed_compare.speed_browser.DRIVER.read_text(encoding="utf-8")
    assert all(f"['{part}', () =>" in driver for part in speed_compare.BROWSER["parts"])
    assert set(speed_compare.BROWSER["counts"]) == set(speed_compare.speed_browser.COUNTS)
    assert not set(speed_compare.WORKING) & {f"speed-{n:02d}" for n in range(speed_compare.CHANGES + speed_compare.QUIET_TURNS)}


def presses(tmp_path, monkeypatch, said: list[tuple[str, str]], timed: list[str]) -> speed_cases.Trial:
    """A trial after `run_presses`, whose driver lost `said` and timed `timed`."""
    trial = speed_cases.Trial(CASE, 1, None, tmp_path)

    def driver(_trial, *, lost, **_shorter):
        for metric, why in said:
            speed_compare.speed_terminal.take(trial, {"kind": "miss", "metric": metric, "why": why}, lost)
        for metric in timed:
            trial.observe(metric, 5.0)

    monkeypatch.setattr(speed_compare.speed_terminal, "run_terminals", driver)
    speed_compare.run_presses(trial)
    return trial


def test_a_launch_that_landed_elsewhere_is_counted_and_does_not_fail_the_run(tmp_path, monkeypatch):
    others = [metric for metric in speed_compare.LANDINGS if not metric.startswith("new_")]
    every = speed_compare.TERMINALS["launches"]
    trial = presses(tmp_path, monkeypatch, [("new_key_3d", "it went to another row")] * every, others)
    assert trial.samples["new_elsewhere"] == [100.0] and trial.counters["presses_lost"] == every
    assert not any(trial.misses.values())
    assert "another row" in trial.private_file("presses-lost.txt").read_text(encoding="utf-8")


def test_a_time_that_is_missing_with_no_lost_press_to_explain_it_still_fails_the_run(tmp_path, monkeypatch):
    others = [metric for metric in speed_compare.LANDINGS if not metric.startswith("tree_key")]
    trial = presses(tmp_path, monkeypatch, [("new_key_3d", "it went to another row")], others)
    assert [metric for metric, whys in trial.misses.items() if whys] == ["tree_key_3d"]


# -- the runs, in turn -------------------------------------------------------------


def test_the_side_that_goes_first_changes_every_round():
    assert [speed_compare.order(n) for n in (1, 2, 3)] == [(OLD, NEW), (NEW, OLD), (OLD, NEW)]


def test_a_failed_run_is_made_again_with_its_pair_once_and_both_stay_on_record():
    blocks = {OLD: side(OLD, []), NEW: side(NEW, [])}
    asked: list[str] = []

    def once(name: str, round_: int) -> TrialResult:
        asked.append(name)
        return result(round_, 1.0, failure="a lost key" if len(asked) == 2 else None)

    speed_compare.run_round(blocks, 1, once, lambda _line: None)
    assert asked == [OLD, NEW, OLD, NEW]
    assert [len(blocks[name].trials) for name in (OLD, NEW)] == [1, 1] and blocks[NEW].whole
    assert [trial.failure for trial in blocks[NEW].set_aside] == ["a lost key"] and len(blocks[OLD].set_aside) == 1


def test_a_round_that_fails_twice_is_kept_as_the_failure_it_is():
    blocks = {OLD: side(OLD, []), NEW: side(NEW, [])}
    speed_compare.run_round(blocks, 1, lambda name, n: result(n, 1.0, failure="gone"), lambda _line: None)
    assert not blocks[OLD].whole and len(blocks[OLD].trials) == 1


def test_the_raw_files_of_a_run_made_again_are_kept_apart(tmp_path):
    for name in ("run-1-pages.jsonl", "run-10-pages.jsonl"):
        (tmp_path / name).write_text(name)
    speed_compare.keep_apart(tmp_path, 1)
    assert sorted(file.name for file in tmp_path.iterdir()) == ["aside-run-1-pages.jsonl", "run-10-pages.jsonl"]


@pytest.mark.parametrize(
    ("base", "said"), [(ROOT, "is this checkout"), (ROOT / "bridge", "inside this checkout")], ids=["itself", "inside"]
)
def test_a_base_that_is_this_checkout_is_refused(base, said):
    args = argparse.Namespace(base=base, tldrack=None)
    with pytest.raises(CaseError, match=said), speed_compare.two_products(args, print):
        pass


def test_base_belongs_to_the_waits_case_alone(capsys):
    with pytest.raises(SystemExit):
        speed.main([*HERE, "--case", "fixture", "--base", "/x"])
    assert "--base belongs to --case waits" in capsys.readouterr().err


# -- the control and the verdict ---------------------------------------------------


def test_the_noise_is_the_largest_move_of_one_product_from_a_run_to_its_next():
    assert speed_compare.noise_of([10, 12, 11], [50, 50, 45]) == 5
    assert speed_compare.noise_of([10], [50]) == float("inf")  # one round has no control, so it can prove nothing


@pytest.mark.parametrize(
    ("savings", "noise", "before", "unit", "verdict"),
    [
        ([50, 49, 51, 50, 50], 5, 100, "ms", "better"),
        ([50, 50, 50, 50, -1], 5, 100, "ms", "better"),
        ([50, 50, 50, -1, -1], 5, 100, "ms", "inconclusive"),
        ([-50] * 5, 5, 100, "ms", "worse"),
        ([50] * 5, 60, 100, "ms", "inconclusive"),
        ([1, -1, 2, 0, 1], 3, 100, "ms", "unchanged"),
        ([3, 4, 3, 4, 3], 9, 20, "ms", "unchanged"),
        ([3, 4, 3, 4, 3], 9, 20, "MB", "inconclusive"),
        ([0] * 5, 0, 0, "/min", "unchanged"),
        ([-3] * 5, 1, 0, "/min", "worse"),
    ],
)
def test_a_verdict_needs_the_noise_beaten_and_four_of_five(savings, noise, before, unit, verdict):
    assert speed_compare.verdict_of(savings, noise, before, unit) == verdict


def test_a_change_from_nothing_has_no_percentage():
    assert speed_compare.share([(0, 3)]) == "n/a" and speed_compare.share([(100, 50), (0, 0), (100, 50)]) == "n/a"
    assert speed_compare.share([(100, 50)]) == "-50 %" and speed_compare.share([(100, 110)]) == "+10 %"
    assert speed_compare.share([(100, 100)]) == "+0 %"


def test_a_percentage_is_of_each_rounds_own_old_number():
    """The median saving over the median of all old samples is another number, and with rounds this far apart it said -99 % for -90 %."""
    assert speed_compare.share([(100, 10), (400, 40), (1000, 100)]) == "-90 %"


def test_a_better_middle_never_hides_a_longer_tail():
    old, new = both(STEADY, FAST)
    for trial in new.trials:
        trial.samples["plan_total"] = [50.0] * 9 + [900.0]
    reading = speed_compare.read_row(Row("a plan", "plan_total"), old, new)
    assert reading is not None and reading.verdict == "better, p95 up"


# -- the table ---------------------------------------------------------------------


def test_a_row_says_what_the_raw_samples_say():
    old, new = both([100, 104, 98, 101, 99], [60, 58, 63, 61, 105])
    row = GROUPS["News on the rack"][2]
    reading = speed_compare.read_row(row, old, new)
    assert reading is not None
    raw = {block.side: [trial.samples[row.metric] for trial in block.trials] for block in (old, new)}
    pooled = {name: sorted(sum(each, [])) for name, each in raw.items()}
    assert reading.before == (statistics.median(pooled[OLD]), percentile(pooled[OLD], 95))
    assert reading.after[0] == statistics.median(pooled[NEW])
    assert reading.saving == statistics.median([40, 46, 35, 40, -6]) and reading.improved == 4 and reading.noise == 44
    assert cells(speed_compare.row_line(reading)) == [
        "A plan changes, ms", "101 / 105*", "62.0 / 106*", "-40.0", "-39 %", "44.0", "4 of 5", "inconclusive", "#582, #596",
    ]  # fmt: skip


def test_a_whole_comparison_is_one_table_with_every_row_and_passes():
    lines, code = speed_compare.table(*both(STEADY, FAST))
    assert code == 0
    assert len([line for line in lines if re.match(r"\| [^-*W]", line)]) == len(ROWS)
    assert lines[-1].startswith("1 table, 4 groups, 5 paired runs,")
    assert lines[-1].endswith("0 missing rows, 0 unresolved stale results")
    assert "aaaaaaaaaaaa" in lines[0] and "bbbbbbbbbbbb" in lines[0] and "PLAYBOOKS behind it" in lines[0]


def test_rows_that_got_worse_or_did_not_move_stay():
    old, new = both(FAST, STEADY)
    for trial in new.trials:
        trial.samples["bridge_rss"] = [50.0, 51.0, 52.0]
    said = "\n".join(speed_compare.table(old, new)[0])
    assert said.count("| worse |") == len(ROWS) - 1 and "| Memory, MB |" in said


@pytest.mark.parametrize("metric", ["new_key_3d", "commands"])
def test_a_journey_that_one_run_lacks_is_missing_and_fails(metric):
    old, new = both(STEADY, FAST)
    new.trials[3].samples[metric] = []
    lines, code = speed_compare.table(old, new)
    assert code == 1 and "1 missing rows" in lines[-1] and sum("MISSING" in line for line in lines) == 1


@pytest.mark.parametrize("counter", list(FINE))
def test_a_wrong_result_of_the_new_product_fails_and_one_of_the_old_is_told(counter):
    old, new = both(STEADY, FAST)
    old.trials[0].counters[counter] = 2
    assert speed_compare.table(old, new)[1] == 0
    new.trials[4].counters[counter] = 1
    lines, code = speed_compare.table(old, new)
    assert code == 1 and "1 unresolved stale results" in lines[-1]


@pytest.mark.parametrize(("rounds_lost", "line"), [(1, "better"), (2, "too few landed"), (5, "none landed")])
def test_launches_that_the_old_product_lost_leave_a_row_that_claims_only_what_landed(rounds_lost, line):
    old, new = both(STEADY, FAST)
    for trial in old.trials[:rounds_lost]:
        trial.samples["new_shown_3d"] = []
        trial.counters["presses_lost"] = 3
    lines, code = speed_compare.table(old, new)
    row = next(one for one in lines if one.startswith("| New agent HERE"))
    assert line in row and "MISSING" not in row and code == 0
    assert ("%" in row) is (rounds_lost == 1)


@pytest.mark.parametrize("metric", ["new_shown_3d", "plan_total"])
def test_a_lost_press_excuses_its_own_rows_only(metric):
    old, new = both(STEADY, FAST)
    old.trials[0].samples[metric] = []
    old.trials[0].counters["presses_lost"] = 0 if metric in speed_compare.LANDINGS else 3
    lines, code = speed_compare.table(old, new)
    assert code == 1 and "1 missing rows" in lines[-1]


def test_a_count_of_wrong_results_that_a_run_never_gave_is_not_zero():
    old, new = both(STEADY, FAST)
    new.trials[2].counters["product_stale"] = None
    lines, code = speed_compare.table(old, new)
    assert code == 1 and "? unresolved stale results" in lines[-1]


@pytest.mark.parametrize(
    ("change", "said"),
    [({"harness": "h2"}, "harness differs"), ({"tools": {"git": "3"}}, "tools differs")],
    ids=["another harness", "another git"],
)
def test_two_sides_that_differ_in_more_than_the_product_are_no_comparison(change, said):
    old, new = both(STEADY, FAST)
    lines, code = speed_compare.table(old, replace(new, **change))
    assert code == 1 and any(said in line for line in lines)


def test_fewer_rounds_than_were_asked_for_fail():
    lines, code = speed_compare.table(*both(STEADY[:4], FAST[:4]))
    assert code == 1 and any("4 rounds and not 5" in line for line in lines)


# -- the command ---------------------------------------------------------------------


def test_compare_prints_the_newest_comparison_from_the_store(tmp_path, capsys):
    store = Store(tmp_path)
    for block in both(FAST, FAST):
        store.save(replace(block, started_at="20261201T120000Z"))
    for block in both(STEADY, FAST):
        store.save(replace(block, started_at="20261202T120000Z", comparison="c1", id=f"{'1' if block.side == OLD else '2'}" * 8))
    assert speed.main([*HERE, "--case", "compare", "--runs", "5", "--store", str(tmp_path)]) == 0
    assert f"{len(ROWS)} better" in capsys.readouterr().out


def test_a_comparison_with_one_side_is_refused_and_a_block_of_waits_alone_is_none(tmp_path):
    store = Store(tmp_path)
    store.save(replace(side(NEW, FAST), comparison="", side=""))
    assert speed_compare.newest(store) is None
    store.save(replace(side(OLD, FAST), started_at="29991202T120000Z"))
    with pytest.raises(CaseError, match="only its old side"):
        speed_compare.newest(store)


def test_a_block_keeps_its_side_and_what_was_set_aside_through_the_store(tmp_path):
    block = replace(side(OLD, STEADY), set_aside=[result(1, 1.0, failure="a lost key")])
    assert Block.from_json(block.to_json()) == block
    older = json.loads(block.to_json())
    for name in ("comparison", "side", "set_aside"):
        del older[name]
    assert Block.from_json(json.dumps(older)).comparison == ""  # one from before there were comparisons


# -- the commands that are heard -------------------------------------------------------

CHILD = """\
import subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import speed_probe

before = subprocess.Popen.__init__
probe = speed_probe.install(None, Path(sys.argv[2]), launches_only=True)
assert subprocess.Popen.__init__ is before
for close_fds in (True, False):
    subprocess.run(["/bin/ps", "-p", "1"], capture_output=True, close_fds=close_fds)
probe.flush()
"""


def test_a_command_is_heard_with_a_fork_and_without_one_and_nothing_else_is_patched(tmp_path):
    subprocess.run([sys.executable, "-c", CHILD, str(ROOT / "scripts"), str(tmp_path)], check=True, timeout=60)
    contexts = json.loads((tmp_path / speed_probe.TOTALS).read_text())["contexts"]
    assert speed_compare.speed_bridge.launches_by_kind(contexts) == {"ps": 2}
