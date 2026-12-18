"""scripts/ratchet.py: a rise fails, a drop is banked, and a baseline is written one way."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ratchet


def test_a_rise_fails_and_a_drop_is_reported():
    risen, dropped = ratchet.compare({"a": 3, "b": 1, "c": 1}, {"a": 2, "b": 1, "c": 4})
    assert risen == ["a"]
    assert dropped == ["c"]


def test_a_key_the_baseline_does_not_name_must_be_zero():
    assert ratchet.compare({"new": 1}, {}) == (["new"], [])
    assert ratchet.compare({"new": 0}, {}) == ([], [])
    assert ratchet.compare({"new": 1}, {}, tolerance=0.5) == (["new"], [])


def test_a_key_that_is_gone_counts_as_zero():
    assert ratchet.compare({}, {"gone": 1}) == ([], ["gone"])


def test_a_rise_inside_the_tolerance_passes_and_one_past_it_fails():
    baseline = {"bundle.js": 1000}
    assert ratchet.compare({"bundle.js": 1049}, baseline, tolerance=0.05) == ([], [])
    assert ratchet.compare({"bundle.js": 1050}, baseline, tolerance=0.05) == ([], [])
    assert ratchet.compare({"bundle.js": 1051}, baseline, tolerance=0.05) == (["bundle.js"], [])
    assert ratchet.compare({"bundle.js": 1001}, baseline) == (["bundle.js"], [])


def test_a_rise_inside_the_slack_but_past_the_tolerance_passes_and_one_past_both_fails():
    small, large = {"small.js": 10_000}, {"large.js": 500_000}
    room = {"tolerance": 0.02, "slack": 2048}
    assert ratchet.compare({"small.js": 12_048}, small, **room) == ([], [])  # 2 KiB beats 2% of 10 000
    assert ratchet.compare({"small.js": 12_049}, small, **room) == (["small.js"], [])
    assert ratchet.compare({"large.js": 510_000}, large, **room) == ([], [])  # 2% beats 2 KiB
    assert ratchet.compare({"large.js": 510_001}, large, **room) == (["large.js"], [])


def test_an_unnamed_key_must_be_zero_at_any_slack():
    assert ratchet.compare({"new.js": 1}, {}, tolerance=0.02, slack=2048) == (["new.js"], [])
    assert ratchet.compare({"new.js": 1}, {}, slack=2048) == (["new.js"], [])


def test_a_negative_slack_is_refused():
    for room in ({"tolerance": -0.1}, {"slack": -1}):
        with pytest.raises(ValueError, match="^tolerance and slack .*0 or more$"):
            ratchet.compare({}, {}, **room)


def test_tighten_banks_every_drop_and_keeps_every_other_entry():
    baseline = {"lower": 5, "same": 2, "risen": 1, "clean": 3}
    counts = {"lower": 4, "same": 2, "risen": 7, "unnamed": 2}
    assert ratchet.tighten(counts, baseline) == {"lower": 4, "same": 2, "risen": 1}


def test_a_baseline_is_sorted_one_key_per_line_and_reads_back(tmp_path):
    path = tmp_path / "demo-baseline.json"
    ratchet.save(path, {"b.py": 2, "a.py": 1, "c.js": 1250.5})
    assert path.read_text() == '{\n  "a.py": 1,\n  "b.py": 2,\n  "c.js": 1250.5\n}\n'
    assert ratchet.load(path) == {"a.py": 1, "b.py": 2, "c.js": 1250.5}


def test_a_missing_baseline_is_empty_and_a_malformed_one_is_an_error(tmp_path):
    assert ratchet.load(tmp_path / "absent.json") == {}
    for text in ('["a.py"]', '{"a.py": "3"}', '{"a.py": true}', "{"):
        (tmp_path / "bad.json").write_text(text)
        with pytest.raises(ValueError):
            ratchet.load(tmp_path / "bad.json")


def flags(*given: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    ratchet.add_flags(parser)
    return parser.parse_args(list(given))


def test_settle_judges_a_run_and_writes_nothing_without_a_flag(tmp_path):
    path = tmp_path / "beds-baseline.json"
    ratchet.save(path, {"herbs": 5, "roots": 9})
    before = path.read_text()
    baseline, risen, dropped = ratchet.settle(path, {"herbs": 7, "roots": 4}, flags())
    assert (baseline, risen, dropped) == ({"herbs": 5, "roots": 9}, ["herbs"], ["roots"])
    assert path.read_text() == before


def test_settle_with_tighten_banks_the_drops_keeps_the_rise_and_reports_no_drop(tmp_path):
    path = tmp_path / "beds-baseline.json"
    ratchet.save(path, {"herbs": 5, "roots": 9})
    baseline, risen, dropped = ratchet.settle(path, {"herbs": 7, "roots": 4}, flags("--tighten"))
    assert (baseline, risen, dropped) == ({"herbs": 5, "roots": 4}, ["herbs"], [])
    assert ratchet.load(path) == {"herbs": 5, "roots": 4}


def test_settle_with_record_writes_today_s_counts_a_rise_included(tmp_path):
    path = tmp_path / "beds-baseline.json"
    ratchet.save(path, {"herbs": 5})
    baseline, risen, dropped = ratchet.settle(path, {"herbs": 7, "vines": 2}, flags("--record"))
    assert (baseline, risen, dropped) == ({"herbs": 7, "vines": 2}, [], [])
    assert ratchet.load(path) == {"herbs": 7, "vines": 2}


def test_settle_passes_a_rise_inside_the_tolerance(tmp_path):
    path = tmp_path / "beds-baseline.json"
    ratchet.save(path, {"herbs": 100})
    assert ratchet.settle(path, {"herbs": 102}, flags(), tolerance=0.02)[1] == []
    assert ratchet.settle(path, {"herbs": 103}, flags(), tolerance=0.02)[1] == ["herbs"]


def test_the_report_names_each_rise_with_its_details_then_the_drops():
    counts = {"a.py": 3, "new.py": 1}
    baseline = {"a.py": 2, "gone.py": 4}
    risen, dropped = ratchet.compare(counts, baseline)
    lines = ratchet.report(
        risen,
        dropped,
        counts,
        baseline,
        name="demo",
        unit="errors",
        keys="files",
        details={"a.py": ["a.py:1: error: x"]},
    )
    assert lines.splitlines() == [
        "a.py: 3 errors, the baseline allows 2",
        "  a.py:1: error: x",
        "new.py: 1 errors, the baseline allows 0",
        "demo: 4 fewer errors than the baseline in 1 files; bank them with --tighten",
    ]


def test_the_report_of_a_noisy_number_shows_its_tolerance_and_nothing_when_all_is_well():
    lines = ratchet.report(["app.js"], [], {"app.js": 1100.25}, {"app.js": 1000}, unit="bytes", tolerance=0.05)
    assert lines == "app.js: 1100 bytes, the baseline allows 1000 (+5%)"
    assert ratchet.report([], [], {"a": 1}, {"a": 1}) == ""
    both = ratchet.report(["s.js"], [], {"s.js": 13_000}, {"s.js": 10_000}, unit="bytes", tolerance=0.02, slack=2048)
    assert both == "s.js: 13000 bytes, the baseline allows 10000 (+2% or +2048 bytes)"
    unnamed = ratchet.report(["n.js"], [], {"n.js": 5}, {}, unit="bytes", tolerance=0.02, slack=2048)
    assert unnamed == "n.js: 5 bytes, the baseline allows 0"


def test_the_flags_are_tighten_and_record():
    parser = argparse.ArgumentParser()
    ratchet.add_flags(parser)
    assert vars(parser.parse_args(["--tighten"])) == {"tighten": True, "record": False}
    assert vars(parser.parse_args(["--record"])) == {"tighten": False, "record": True}
