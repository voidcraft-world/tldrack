"""scripts/speed.py: the arithmetic, the baseline's keys and the machine label. Nothing is started
here: a run (`python3 scripts/speed.py --machine <label>`) starts its own sealed racks."""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed  # noqa: E402


def test_the_median_of_an_odd_count_is_its_middle_value():
    assert speed.percentile([5, 1, 3], 50) == 3


def test_the_median_of_an_even_count_is_the_mean_of_its_middle_two():
    assert speed.percentile([4, 1, 3, 2], 50) == 2.5


def test_a_percentile_lies_between_its_two_nearest_ranks():
    values = list(range(1, 101))  # 1..100
    assert speed.percentile(values, 95) == pytest.approx(95.05)
    assert speed.percentile(values, 0) == 1
    assert speed.percentile(values, 100) == 100
    assert speed.percentile([7.5], 95) == 7.5


def test_the_percentile_matches_the_standard_librarys_inclusive_method():
    values = [3.2, 9.1, 0.4, 7.7, 5.0, 1.9, 8.8, 2.6, 6.3]
    cuts = statistics.quantiles(values, n=20, method="inclusive")
    assert speed.percentile(values, 50) == pytest.approx(cuts[9])
    assert speed.percentile(values, 95) == pytest.approx(cuts[18])


def test_a_percentile_of_nothing_or_past_the_scale_is_refused():
    with pytest.raises(ValueError):
        speed.percentile([], 50)
    with pytest.raises(ValueError):
        speed.percentile([1.0], 101)


def test_a_summary_is_p50_and_p95_to_the_hundredth():
    assert speed.summary([1.0, 2.0, 3.0, 4.0]) == {"p50_ms": 2.5, "p95_ms": 3.85}
    assert speed.summary([1 / 3]) == {"p50_ms": 0.33, "p95_ms": 0.33}


def test_a_baseline_key_is_the_machine_then_the_measure():
    assert speed.baseline_key("linux-x86_64-8c", "snapshot", "p50_ms") == "linux-x86_64-8c/snapshot_p50_ms"


def test_a_run_gives_the_baseline_only_its_ratcheted_fields():
    results = {
        "snapshot": {"p50_ms": 4.0, "p95_ms": 6.5, "sessions": 50, "calls": 200},
        "events": {"p50_ms": 2.0, "p95_ms": 3.0, "clients": 16, "events": 100, "extra_reader_status": 503},
        "cold_start": {"p50_ms": 900.0, "p95_ms": 950.0, "max_ms": 960.0, "runs": 5},
    }
    assert speed.counts_for("macos-arm64-10c", results) == {
        "macos-arm64-10c/snapshot_p50_ms": 4.0,
        "macos-arm64-10c/snapshot_p95_ms": 6.5,
        "macos-arm64-10c/events_p50_ms": 2.0,
        "macos-arm64-10c/events_p95_ms": 3.0,
        "macos-arm64-10c/cold_start_p50_ms": 900.0,
    }


def test_every_key_of_the_baseline_file_has_the_shape():
    baseline = json.loads(speed.BASELINE.read_text())
    assert isinstance(baseline, dict)
    fields = {f"{measure}_{name}" for measure, names in speed.RATCHETED.items() for name in names}
    for key in baseline:
        label, _, measure = key.partition("/")
        assert speed.check_label(label, hosts=set()) == label
        assert measure in fields, key


def test_this_machines_label_is_generic():
    assert speed.machine_label("Darwin", "arm64", 10) == "macos-arm64-10c"
    assert speed.machine_label("Linux", "x86_64", 8) == "linux-x86_64-8c"
    assert speed.check_label(speed.machine_label(), hosts=set())


@pytest.mark.parametrize("label", ["linux-x86_64-8c", "macos-arm64-10c"])
def test_a_generic_label_is_taken(label):
    assert speed.check_label(label, hosts={"build-box"}) == label


def test_the_machine_flag_refuses_this_machines_host_name(monkeypatch, capsys):
    monkeypatch.setattr(speed, "host_names", lambda: {"linux-x86_64-8c", "builder"})
    with pytest.raises(SystemExit) as refused:
        speed.main(["--machine", "linux-x86_64-8c"])
    assert refused.value.code == 2
    assert "host name" in capsys.readouterr().err


def test_a_host_name_is_refused_in_any_case_and_by_its_short_form():
    hosts = {"box-arm64-4c"}
    with pytest.raises(ValueError, match="host name"):
        speed.check_label("box-arm64-4c", hosts=hosts)
    with pytest.raises(ValueError, match="host name"):
        speed.check_label("BOX-arm64-4c", hosts=hosts)


@pytest.mark.parametrize("label", ["linux-x86_64-8c.local", "host.example-x86_64-8c"])
def test_a_label_with_a_dot_is_refused(label):
    with pytest.raises(ValueError, match="dot"):
        speed.check_label(label, hosts=set())


@pytest.mark.parametrize(
    "label", ["", "linux", "linux-x86_64", "linux-x86_64-8", "linux-x86_64-0c", "Linux-x86_64-8c", "a/b-c-1c"]
)
def test_a_label_not_shaped_os_arch_cores_is_refused(label):
    with pytest.raises(ValueError):
        speed.check_label(label, hosts=set())


def test_the_machine_flag_is_required(capsys):
    with pytest.raises(SystemExit) as refused:
        speed.main([])
    assert refused.value.code == 2
    assert "--machine" in capsys.readouterr().err


def test_a_new_machine_is_recorded_and_compares_nothing():
    other = {"linux-x86_64-8c/snapshot_p50_ms": 3.0}
    counts = {"macos-arm64-10c/snapshot_p50_ms": 9.0}
    written, lines, code = speed.judge("macos-arm64-10c", counts, other, tighten_drops=False, record=False)
    assert code == 0
    assert written == {**other, **counts}
    assert "nothing compared" in lines[0]


def test_a_rise_past_the_tolerance_fails_and_one_inside_it_passes():
    baseline = {"macos-arm64-10c/snapshot_p50_ms": 10.0}
    inside = speed.judge(
        "macos-arm64-10c", {"macos-arm64-10c/snapshot_p50_ms": 12.0}, baseline, tighten_drops=False, record=False
    )
    past = speed.judge("macos-arm64-10c", {"macos-arm64-10c/snapshot_p50_ms": 12.1}, baseline, tighten_drops=False, record=False)
    assert inside[0] is None and inside[2] == 0
    assert past[0] is None and past[2] == 1
    assert any(line.startswith("macos-arm64-10c/snapshot_p50_ms: 12.1 ms") for line in past[1])


def test_only_the_runs_own_machine_is_compared_banked_or_written():
    baseline = {"linux-x86_64-8c/snapshot_p50_ms": 3.0, "macos-arm64-10c/snapshot_p50_ms": 10.0}
    counts = {"macos-arm64-10c/snapshot_p50_ms": 8.0}
    written, _, code = speed.judge("macos-arm64-10c", counts, baseline, tighten_drops=True, record=False)
    assert code == 0
    assert written == {"linux-x86_64-8c/snapshot_p50_ms": 3.0, "macos-arm64-10c/snapshot_p50_ms": 8.0}
    written, _, _ = speed.judge(
        "macos-arm64-10c", {"macos-arm64-10c/snapshot_p50_ms": 50.0}, baseline, tighten_drops=False, record=True
    )
    assert written == {"linux-x86_64-8c/snapshot_p50_ms": 3.0, "macos-arm64-10c/snapshot_p50_ms": 50.0}


def test_a_dev_port_still_held_after_the_wait_refuses_the_measure_and_stops_nothing(monkeypatch):
    looked = []
    monkeypatch.setattr(speed.dev_rack, "ports_held", lambda port, status_port: [f":{status_port} is held by pid 1"])
    monkeypatch.setattr(speed.dev_rack, "stop", lambda *a, **k: pytest.fail("stopped a rack it never started"))
    monkeypatch.setattr(speed, "wait_for_ports", lambda held, **kw: looked.append(held()) or held())
    with pytest.raises(speed.SpeedError, match="still held"):
        speed.wait_for_free_ports(speed.RackOptions(tldrack=["tldrack"]), say=lambda line: None)
    assert looked == [[":7791 is held by pid 1"]]
